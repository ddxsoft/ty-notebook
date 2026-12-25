use crate::backend_cli::BackendCli;
use crate::config::validate_restore_paths;
use crate::ipc::{send_control_command, ControlCommand};
use crate::manifest::BundlePaths;
use crate::secret::RuntimeSecret;
use std::path::Path;
use std::thread;
use std::time::Duration;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RestoreSummary {
    pub instance_id: String,
    pub frozen_tasks: u64,
    pub pending_reconcile_total: u64,
}

pub fn execute_restore_workflow(
    bundle: &BundlePaths,
    backup_dir: &Path,
    target_dir: &Path,
    current_data_dir: &Path,
    exe_dir: &Path,
) -> Result<RestoreSummary, String> {
    validate_restore_paths(backup_dir, target_dir, current_data_dir, exe_dir)?;

    // If a live instance is running on current_data_dir, stop it gracefully first.
    if let Ok(Some(_reply)) = send_control_command(current_data_dir, ControlCommand::Stop) {
        for _ in 0..40 {
            thread::sleep(Duration::from_millis(250));
            if matches!(
                send_control_command(current_data_dir, ControlCommand::Stop),
                Ok(None)
            ) {
                break;
            }
        }
    }

    // m5 restore atomically renames its staging directory onto target_dir.
    // If the user pre-created an empty directory (e.g. via folder picker),
    // remove the empty directory first so rename succeeds on Windows.
    if target_dir.is_dir() {
        std::fs::remove_dir(target_dir)
            .map_err(|e| format!("无法准备空目标目录 {}: {e}", target_dir.display()))?;
    }

    let mut target_secret = RuntimeSecret::prepare(target_dir)?;
    {
        let cli = BackendCli::new(bundle, target_dir, &target_secret);
        cli.restore_backup(backup_dir, target_dir)?;
    }
    target_secret.persist_if_new()?;

    let cli = BackendCli::new(bundle, target_dir, &target_secret);
    let frozen = cli.freeze_restored()?;
    Ok(RestoreSummary {
        instance_id: frozen.instance_id,
        frozen_tasks: frozen.frozen_tasks,
        pending_reconcile_total: frozen.pending_reconcile_total,
    })
}
