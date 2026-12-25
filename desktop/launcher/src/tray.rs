use crate::autostart;
use crate::config::{
    save_config_atomic, validate_restore_paths, validate_switch_data_dir, LaunchMode, ResolvedPaths,
};
use crate::dialogs;
use crate::ipc::{ControlCommand, InstanceControlServer};
use crate::manifest::BundlePaths;
use crate::restore_flow::execute_restore_workflow;
use crate::supervisor::ManagedInstance;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;
use tao::event::Event;
use tao::event_loop::{ControlFlow, EventLoopBuilder};
use tray_icon::menu::{CheckMenuItem, Menu, MenuEvent, MenuItem, PredefinedMenuItem};
use tray_icon::{Icon, MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};

const EMBEDDED_ICON_PNG: &[u8] = include_bytes!("../../assets/icon.png");

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TrayStatus {
    Starting,
    Running(u16),
    Degraded,
}

pub fn format_status_label(status: TrayStatus) -> String {
    match status {
        TrayStatus::Starting => "状态：正在启动…".to_string(),
        TrayStatus::Running(port) => format!("状态：运行中 (127.0.0.1:{port})"),
        TrayStatus::Degraded => "状态：异常（请查看运行日志）".to_string(),
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TrayMenuCapabilities {
    pub switch_dir_enabled: bool,
    pub autostart_enabled: bool,
}

pub fn menu_capabilities_for_mode(mode: LaunchMode) -> TrayMenuCapabilities {
    match mode {
        LaunchMode::Installed => TrayMenuCapabilities {
            switch_dir_enabled: true,
            autostart_enabled: true,
        },
        LaunchMode::Portable => TrayMenuCapabilities {
            switch_dir_enabled: false,
            autostart_enabled: false,
        },
    }
}

fn load_embedded_tray_icon() -> Result<Icon, String> {
    let decoder = png::Decoder::new(std::io::Cursor::new(EMBEDDED_ICON_PNG));
    let mut reader = decoder
        .read_info()
        .map_err(|e| format!("解码托盘图标失败: {e}"))?;
    let mut buf = vec![0; reader.output_buffer_size()];
    let info = reader
        .next_frame(&mut buf)
        .map_err(|e| format!("读取托盘图标帧失败: {e}"))?;
    let rgba = buf[..info.buffer_size()].to_vec();
    Icon::from_rgba(rgba, info.width, info.height)
        .map_err(|e| format!("构建系统托盘图标失败: {e}"))
}

#[derive(Debug)]
enum UserEvent {
    Control(ControlCommand),
    ChildExited(String),
}

pub enum TrayExitAction {
    Quit,
    RestartWithDataDir(PathBuf),
}

pub fn run_tray_app(
    exe_path: PathBuf,
    exe_dir: PathBuf,
    bundle: BundlePaths,
    mut resolved: ResolvedPaths,
    instance: ManagedInstance,
    ipc_server: InstanceControlServer,
) -> Result<TrayExitAction, String> {
    let event_loop = EventLoopBuilder::<UserEvent>::with_user_event().build();
    let proxy = event_loop.create_proxy();

    let caps = menu_capabilities_for_mode(resolved.mode);
    let menu = Menu::new();
    let status_item = MenuItem::new(format_status_label(TrayStatus::Running(instance.web_port)), false, None);
    let open_item = MenuItem::new("打开太乙笔记", true, None);
    let open_data_item = MenuItem::new("打开数据目录", true, None);
    let open_backups_item = MenuItem::new("打开备份目录", true, None);
    let open_logs_item = MenuItem::new("查看运行日志", true, None);
    let switch_label = if caps.switch_dir_enabled {
        "切换数据目录…"
    } else {
        "切换数据目录（便携模式已固定）"
    };
    let switch_dir_item = MenuItem::new(switch_label, caps.switch_dir_enabled, None);
    let restore_item = MenuItem::new("从备份恢复…", true, None);
    let initial_autostart = if caps.autostart_enabled {
        autostart::is_autostart_enabled()
    } else {
        false
    };
    let autostart_label = if caps.autostart_enabled {
        "开机自动启动"
    } else {
        "开机自动启动（便携模式不可用）"
    };
    let autostart_item = CheckMenuItem::new(autostart_label, caps.autostart_enabled, initial_autostart, None);
    let about_item = MenuItem::new("关于太乙笔记", true, None);
    let exit_item = MenuItem::new("安全退出", true, None);

    let _ = menu.append(&status_item);
    let _ = menu.append(&PredefinedMenuItem::separator());
    let _ = menu.append(&open_item);
    let _ = menu.append(&PredefinedMenuItem::separator());
    let _ = menu.append(&open_data_item);
    let _ = menu.append(&open_backups_item);
    let _ = menu.append(&open_logs_item);
    let _ = menu.append(&PredefinedMenuItem::separator());
    let _ = menu.append(&switch_dir_item);
    let _ = menu.append(&restore_item);
    let _ = menu.append(&autostart_item);
    let _ = menu.append(&PredefinedMenuItem::separator());
    let _ = menu.append(&about_item);
    let _ = menu.append(&exit_item);

    let icon = load_embedded_tray_icon()?;
    let _tray_icon = TrayIconBuilder::new()
        .with_menu(Box::new(menu))
        .with_tooltip(format!("太乙笔记 v{} - 运行中", bundle.version))
        .with_icon(icon)
        .build()
        .map_err(|e| format!("初始化系统托盘失败: {e}"))?;

    let shared_instance = Arc::new(Mutex::new(Some(instance)));
    let stop_monitor = Arc::new(AtomicBool::new(false));
    let next_action: Arc<Mutex<TrayExitAction>> = Arc::new(Mutex::new(TrayExitAction::Quit));

    // Background monitor thread: polls IPC commands and child liveness.
    let monitor_instance = Arc::clone(&shared_instance);
    let monitor_stop = Arc::clone(&stop_monitor);
    let monitor_proxy = proxy.clone();
    thread::spawn(move || {
        let mut ticks: u32 = 0;
        while !monitor_stop.load(Ordering::Relaxed) {
            if let Some(cmd) = ipc_server.try_accept_command() {
                let _ = monitor_proxy.send_event(UserEvent::Control(cmd));
                if cmd == ControlCommand::Stop {
                    break;
                }
            }
            ticks = ticks.wrapping_add(1);
            if ticks % 20 == 0 {
                if let Ok(mut guard) = monitor_instance.lock() {
                    if let Some(inst) = guard.as_mut() {
                        if let Err(err) = inst.check_children_alive() {
                            let _ = monitor_proxy.send_event(UserEvent::ChildExited(err));
                            break;
                        }
                    }
                }
            }
            thread::sleep(Duration::from_millis(100));
        }
        drop(ipc_server);
    });

    let open_id = open_item.id().clone();
    let open_data_id = open_data_item.id().clone();
    let open_backups_id = open_backups_item.id().clone();
    let open_logs_id = open_logs_item.id().clone();
    let switch_dir_id = switch_dir_item.id().clone();
    let restore_id = restore_item.id().clone();
    let autostart_id = autostart_item.id().clone();
    let about_id = about_item.id().clone();
    let exit_id = exit_item.id().clone();

    let action_slot = Arc::clone(&next_action);
    let inst_ref = Arc::clone(&shared_instance);
    let stop_flag = Arc::clone(&stop_monitor);

    event_loop.run(move |event, _, control_flow| {
        *control_flow = ControlFlow::WaitUntil(std::time::Instant::now() + Duration::from_millis(150));

        // Drain menu events
        while let Ok(menu_ev) = MenuEvent::receiver().try_recv() {
            if menu_ev.id == open_id {
                if let Ok(guard) = inst_ref.lock() {
                    if let Some(inst) = guard.as_ref() {
                        if let Err(e) = inst.open_in_browser() {
                            dialogs::show_error("打开浏览器失败", &e);
                        }
                    }
                }
            } else if menu_ev.id == open_data_id {
                let _ = std::fs::create_dir_all(&resolved.data_dir);
                let _ = open::that(&resolved.data_dir);
            } else if menu_ev.id == open_backups_id {
                let backups = resolved.data_dir.join("backups");
                let _ = std::fs::create_dir_all(&backups);
                let _ = open::that(backups);
            } else if menu_ev.id == open_logs_id {
                let logs = resolved.data_dir.join("files").join("logs");
                let _ = std::fs::create_dir_all(&logs);
                let _ = open::that(logs);
            } else if menu_ev.id == switch_dir_id && caps.switch_dir_enabled {
                if let Some(chosen) = dialogs::pick_directory("选择新的太乙笔记数据目录", Some(&resolved.data_dir)) {
                    if let Err(err) = validate_switch_data_dir(&chosen, &exe_dir, &resolved.data_dir) {
                        dialogs::show_error("无法切换数据目录", &err);
                    } else {
                        resolved.config.data_dir = Some(chosen.to_string_lossy().to_string());
                        if let Err(err) = save_config_atomic(&resolved.config_path, &resolved.config) {
                            dialogs::show_error("保存配置失败", &err);
                        } else {
                            stop_flag.store(true, Ordering::Relaxed);
                            if let Ok(mut guard) = inst_ref.lock() {
                                if let Some(mut inst) = guard.take() {
                                    inst.shutdown_graceful();
                                }
                            }
                            if let Ok(mut slot) = action_slot.lock() {
                                *slot = TrayExitAction::RestartWithDataDir(chosen);
                            }
                            *control_flow = ControlFlow::Exit;
                            return;
                        }
                    }
                }
            } else if menu_ev.id == restore_id {
                let backups_hint = resolved.data_dir.join("backups");
                if let Some(backup_dir) = dialogs::pick_directory("第一步：选择要恢复的备份目录（含 manifest.json）", Some(&backups_hint)) {
                    if let Some(target_dir) = dialogs::pick_directory("第二步：选择全新空目录作为恢复目标", resolved.data_dir.parent()) {
                        if let Err(err) = validate_restore_paths(&backup_dir, &target_dir, &resolved.data_dir, &exe_dir) {
                            dialogs::show_error("备份恢复校验失败", &err);
                        } else {
                            stop_flag.store(true, Ordering::Relaxed);
                            if let Ok(mut guard) = inst_ref.lock() {
                                if let Some(mut inst) = guard.take() {
                                    inst.shutdown_graceful();
                                }
                            }
                            match execute_restore_workflow(&bundle, &backup_dir, &target_dir, &resolved.data_dir, &exe_dir) {
                                Ok(summary) => {
                                    if resolved.mode == LaunchMode::Installed {
                                        resolved.config.data_dir = Some(target_dir.to_string_lossy().to_string());
                                        let _ = save_config_atomic(&resolved.config_path, &resolved.config);
                                    }
                                    dialogs::show_info(
                                        "备份恢复成功",
                                        &format!(
                                            "已恢复到 {}\n已冻结未决付费任务 {} 项，即将自动启动新数据目录。",
                                            target_dir.display(),
                                            summary.frozen_tasks
                                        ),
                                    );
                                    if let Ok(mut slot) = action_slot.lock() {
                                        *slot = TrayExitAction::RestartWithDataDir(target_dir);
                                    }
                                    *control_flow = ControlFlow::Exit;
                                    return;
                                }
                                Err(err) => {
                                    dialogs::show_error("备份恢复失败", &err);
                                    *control_flow = ControlFlow::Exit;
                                    return;
                                }
                            }
                        }
                    }
                }
            } else if menu_ev.id == autostart_id && caps.autostart_enabled {
                let desired = autostart_item.is_checked();
                if let Err(err) = autostart::set_autostart(&exe_path, desired) {
                    autostart_item.set_checked(!desired);
                    dialogs::show_error("设置开机自启失败", &err);
                } else {
                    resolved.config.auto_start = desired;
                    let _ = save_config_atomic(&resolved.config_path, &resolved.config);
                }
            } else if menu_ev.id == about_id {
                let mode_str = match resolved.mode {
                    LaunchMode::Installed => "标准安装模式",
                    LaunchMode::Portable => "便携模式（portable.flag）",
                };
                dialogs::show_info(
                    "关于太乙笔记",
                    &format!(
                        "太乙笔记（Taiyi Notebook）v{}\n运行形态：{}\n数据目录：{}",
                        bundle.version,
                        mode_str,
                        resolved.data_dir.display()
                    ),
                );
            } else if menu_ev.id == exit_id {
                let active = inst_ref
                    .lock()
                    .ok()
                    .and_then(|g| g.as_ref().and_then(|i| i.has_active_task()));
                if let Some(task_name) = active {
                    if !dialogs::confirm_exit_with_active_task(&task_name) {
                        continue;
                    }
                }
                stop_flag.store(true, Ordering::Relaxed);
                if let Ok(mut guard) = inst_ref.lock() {
                    if let Some(mut inst) = guard.take() {
                        inst.shutdown_graceful();
                    }
                }
                *control_flow = ControlFlow::Exit;
                return;
            }
        }

        // Drain tray icon click events (double-click opens browser)
        while let Ok(tray_ev) = TrayIconEvent::receiver().try_recv() {
            if let TrayIconEvent::DoubleClick {
                button: MouseButton::Left,
                ..
            }
            | TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = tray_ev
            {
                if matches!(tray_ev, TrayIconEvent::DoubleClick { .. }) {
                    if let Ok(guard) = inst_ref.lock() {
                        if let Some(inst) = guard.as_ref() {
                            let _ = inst.open_in_browser();
                        }
                    }
                }
            }
        }

        if let Event::UserEvent(user_ev) = event {
            match user_ev {
                UserEvent::Control(ControlCommand::OpenBrowser) => {
                    if let Ok(guard) = inst_ref.lock() {
                        if let Some(inst) = guard.as_ref() {
                            let _ = inst.open_in_browser();
                        }
                    }
                }
                UserEvent::Control(ControlCommand::Stop) => {
                    stop_flag.store(true, Ordering::Relaxed);
                    if let Ok(mut guard) = inst_ref.lock() {
                        if let Some(mut inst) = guard.take() {
                            inst.shutdown_graceful();
                        }
                    }
                    *control_flow = ControlFlow::Exit;
                }
                UserEvent::ChildExited(reason) => {
                    status_item.set_text(format_status_label(TrayStatus::Degraded));
                    dialogs::show_error("太乙笔记后台服务异常", &reason);
                }
            }
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tray_status_label_formats_starting_running_and_degraded_states() {
        assert_eq!(format_status_label(TrayStatus::Starting), "状态：正在启动…");
        assert_eq!(
            format_status_label(TrayStatus::Running(8080)),
            "状态：运行中 (127.0.0.1:8080)"
        );
        assert!(format_status_label(TrayStatus::Degraded).contains("异常"));
    }

    #[test]
    fn portable_mode_disables_switch_dir_and_autostart_menu_flags() {
        let installed = menu_capabilities_for_mode(LaunchMode::Installed);
        assert!(installed.switch_dir_enabled);
        assert!(installed.autostart_enabled);

        let portable = menu_capabilities_for_mode(LaunchMode::Portable);
        assert!(!portable.switch_dir_enabled);
        assert!(!portable.autostart_enabled);
    }
}
