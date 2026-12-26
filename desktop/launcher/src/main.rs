#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::env;
use std::path::PathBuf;
use std::process::{Command, ExitCode};
use std::thread;
use std::time::Duration;
use taiyi_launcher::backend_cli::BackendCli;
use taiyi_launcher::cli::CliArgs;
use taiyi_launcher::config::{
    default_os_config_and_data_dirs, resolve_runtime_paths, LaunchMode,
};
use taiyi_launcher::dialogs;
use taiyi_launcher::ipc::{send_control_command, ControlCommand, InstanceControlServer};
use taiyi_launcher::manifest::BundlePaths;
use taiyi_launcher::ports::allocate_loopback_port;
use taiyi_launcher::restore_flow::execute_restore_workflow;
use taiyi_launcher::secret::RuntimeSecret;
use taiyi_launcher::supervisor::ManagedInstance;
use taiyi_launcher::tray::{run_tray_app, TrayExitAction};

fn report_error(headless: bool, title: &str, message: &str) {
    if headless {
        eprintln!("[{title}] {message}");
    } else {
        dialogs::show_error(title, message);
    }
}

fn run_main() -> Result<(), String> {
    let cli = CliArgs::parse(env::args())?;
    let exe_path = env::current_exe().map_err(|e| format!("无法获取当前程序路径: {e}"))?;
    let exe_dir = exe_path
        .parent()
        .map(PathBuf::from)
        .ok_or_else(|| "无法解析程序所在目录".to_string())?;

    let (os_cfg_dir, os_data_dir) = default_os_config_and_data_dirs();
    let resolved = resolve_runtime_paths(&exe_dir, &os_cfg_dir, &os_data_dir, &cli);

    // 1. --stop mode: signal running instance on this data_dir and wait until stopped.
    if cli.stop {
        if let Some(reply) = send_control_command(&resolved.data_dir, ControlCommand::Stop)? {
            if !reply.ok {
                return Err(format!("停止现有实例被拒绝：{}", reply.message));
            }
            for _ in 0..80 {
                thread::sleep(Duration::from_millis(250));
                if matches!(
                    send_control_command(&resolved.data_dir, ControlCommand::Stop),
                    Ok(None)
                ) {
                    return Ok(());
                }
            }
        }
        return Ok(());
    }

    let bundle = BundlePaths::resolve(&exe_dir)?;

    // 2. --restore mode: stop live instance -> m5 restore -> freeze-restored.
    if let (Some(backup_dir), Some(target_dir)) = (&cli.restore_backup, &cli.restore_target) {
        let summary = execute_restore_workflow(
            &bundle,
            backup_dir,
            target_dir,
            &resolved.data_dir,
            &exe_dir,
        )?;
        println!(
            "{{\"status\":\"ok\",\"instance_id\":\"{}\",\"frozen_tasks\":{},\"pending_reconcile_total\":{}}}",
            summary.instance_id, summary.frozen_tasks, summary.pending_reconcile_total
        );
        return Ok(());
    }

    // 3. Single-instance check: if an instance for this data_dir is already alive, open browser and exit.
    if let Some(reply) = send_control_command(&resolved.data_dir, ControlCommand::OpenBrowser)? {
        if reply.ok {
            return Ok(());
        }
    }

    // 4. Prepare runtime secret in memory (never persisted before preflight passes).
    let mut secret = RuntimeSecret::prepare(&resolved.data_dir)?;

    // 5. Preflight inspect (pure read-only) & optional safe-upgrade.
    let inspect_res = {
        let backend_cli = BackendCli::new(&bundle, &resolved.data_dir, &secret);
        backend_cli.inspect()?
    };
    match inspect_res.state.as_str() {
        "empty_clean" | "ready" => {}
        "needs_upgrade" => {
            let from_rev = inspect_res
                .current_revision
                .as_deref()
                .unwrap_or("unknown");
            let to_rev = inspect_res.head_revision.as_str();
            let proceed = if cli.headless {
                true
            } else {
                dialogs::confirm_safe_upgrade(from_rev, to_rev)
            };
            if !proceed {
                return Ok(());
            }
            let backend_cli = BackendCli::new(&bundle, &resolved.data_dir, &secret);
            backend_cli.safe_upgrade()?;
        }
        _ => {
            return Err(format!(
                "数据目录检查未通过（{}）：{}",
                inspect_res.reason_code.as_deref().unwrap_or("blocked"),
                inspect_res.message
            ));
        }
    }

    // 6. Run prepare (--allow-init when empty_clean) & persist secret only after success.
    let prep = {
        let backend_cli = BackendCli::new(&bundle, &resolved.data_dir, &secret);
        backend_cli.prepare(inspect_res.state == "empty_clean")?
    };
    secret.persist_if_new()?;

    // 7. Bind single-instance IPC server & allocate loopback ports.
    let ipc_server = InstanceControlServer::bind(&resolved.data_dir)?;
    let preferred_api = cli.api_port.unwrap_or(resolved.config.preferred_api_port);
    let preferred_web = cli.web_port.unwrap_or(resolved.config.preferred_web_port);
    let api_port = allocate_loopback_port(preferred_api, None)?;
    let web_port = allocate_loopback_port(preferred_web, Some(api_port))?;

    // 8. Start supervised 3-process stack (API -> Runner -> Web).
    let mut instance = ManagedInstance::start(
        bundle.clone(),
        resolved.data_dir.clone(),
        secret,
        prep.instance_id,
        api_port,
        web_port,
    )?;

    if !cli.no_browser && !cli.headless {
        let _ = instance.open_in_browser();
    }

    // 9. Headless mode vs System Tray mode.
    if cli.headless {
        println!(
            "{{\"status\":\"running\",\"api_port\":{},\"web_port\":{},\"data_dir\":\"{}\"}}",
            instance.api_port,
            instance.web_port,
            resolved.data_dir.display()
        );
        loop {
            if let Some(cmd) = ipc_server.try_accept_command() {
                match cmd {
                    ControlCommand::OpenBrowser => {
                        let _ = instance.open_in_browser();
                    }
                    ControlCommand::Stop => {
                        instance.shutdown_graceful();
                        return Ok(());
                    }
                }
            }
            if let Err(err) = instance.check_children_alive() {
                instance.shutdown_graceful();
                return Err(err);
            }
            thread::sleep(Duration::from_millis(150));
        }
    }

    match run_tray_app(exe_path.clone(), exe_dir, bundle, resolved, instance, ipc_server)? {
        TrayExitAction::Quit => Ok(()),
        TrayExitAction::RestartWithDataDir(new_dir) => {
            let mut cmd = Command::new(&exe_path);
            if exe_path
                .parent()
                .map(|p| p.join("portable.flag").is_file())
                .unwrap_or(false)
            {
                cmd.arg("--data-dir").arg(&new_dir);
            } else {
                // Installed mode already persisted data_dir in launcher-config.json;
                // pass --data-dir explicitly for immediate restart clarity.
                let _ = LaunchMode::Installed;
                cmd.arg("--data-dir").arg(&new_dir);
            }
            let _ = cmd.spawn();
            Ok(())
        }
    }
}

fn main() -> ExitCode {
    let headless = env::args().any(|a| a == "--headless" || a == "--stop" || a == "--restore");
    match run_main() {
        Ok(()) => ExitCode::SUCCESS,
        Err(err) => {
            report_error(headless, "太夷智库启动失败", &err);
            ExitCode::from(1)
        }
    }
}
