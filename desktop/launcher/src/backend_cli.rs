use crate::manifest::BundlePaths;
use crate::secret::RuntimeSecret;
use serde::Deserialize;
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::process::Command;

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
pub const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[derive(Debug, Clone, Deserialize, PartialEq, Eq)]
pub struct InspectResult {
    pub status: String,
    pub state: String,
    pub current_revision: Option<String>,
    pub head_revision: String,
    #[serde(default)]
    pub pending_tasks: HashMap<String, u64>,
    pub reason_code: Option<String>,
    #[serde(default)]
    pub message: String,
}

#[derive(Debug, Clone, Deserialize, PartialEq, Eq)]
pub struct PrepareResult {
    pub status: String,
    pub created: bool,
    pub instance_id: String,
    pub owner_status: String,
    pub owner_user_id: Option<String>,
}

#[derive(Debug, Clone, Deserialize, PartialEq, Eq)]
pub struct SafeUpgradeResult {
    pub status: String,
    pub from_revision: String,
    pub to_revision: String,
    pub backup_dir: String,
    #[serde(default)]
    pub pending_tasks: HashMap<String, u64>,
}

#[derive(Debug, Clone, Deserialize, PartialEq, Eq)]
pub struct ActiveTaskResult {
    pub status: String,
    pub has_active_task: bool,
    pub task_id: Option<String>,
    pub task_name: Option<String>,
}

#[derive(Debug, Clone, Deserialize, PartialEq, Eq)]
pub struct FreezeRestoredResult {
    pub status: String,
    pub instance_id: String,
    pub frozen_tasks: u64,
    pub pending_reconcile_total: u64,
}

pub fn sqlite_database_url(data_dir: &Path) -> String {
    let db_path = data_dir.join("ty-notebook.db");
    let posix = db_path.to_string_lossy().replace('\\', "/");
    format!("sqlite+aiosqlite:///{posix}")
}

pub fn apply_sanitized_python_env(
    cmd: &mut Command,
    bundle: &BundlePaths,
    data_dir: &Path,
    secret: &RuntimeSecret,
) {
    cmd.current_dir(&bundle.backend_dir)
        .env_remove("PYTHONPATH")
        .env_remove("PYTHONHOME")
        .env_remove("VIRTUAL_ENV")
        .env_remove("CONDA_PREFIX")
        .env("PYTHONUTF8", "1")
        .env("APP_PROFILE", "local")
        .env("DATABASE_URL", sqlite_database_url(data_dir))
        .env(
            "DATABASE_CHECKPOINT_PATH",
            data_dir.join("ty-notebook.checkpoints.db"),
        )
        .env("TASK_FILE_ROOT", data_dir.join("files"))
        .env("WRITING_EXPORT_DIR", data_dir.join("files").join("exports"))
        .env("SECRET_KEY", secret.as_str())
        .env("TY_DESKTOP_MODE", "1");

    #[cfg(windows)]
    {
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
}

pub struct BackendCli<'a> {
    bundle: &'a BundlePaths,
    data_dir: PathBuf,
    secret: &'a RuntimeSecret,
}

impl<'a> BackendCli<'a> {
    pub fn new(bundle: &'a BundlePaths, data_dir: &Path, secret: &'a RuntimeSecret) -> Self {
        Self {
            bundle,
            data_dir: data_dir.to_path_buf(),
            secret,
        }
    }

    fn build_python_cmd(&self, args: &[&str]) -> Command {
        let mut cmd = Command::new(&self.bundle.python_exe);
        cmd.arg("-s").arg("-B");
        for arg in args {
            cmd.arg(arg);
        }
        apply_sanitized_python_env(&mut cmd, self.bundle, &self.data_dir, self.secret);
        cmd
    }

    fn run_json<T: for<'de> Deserialize<'de>>(&self, args: &[&str]) -> Result<T, String> {
        let output = self
            .build_python_cmd(args)
            .output()
            .map_err(|e| format!("无法执行内嵌 Python 命令: {e}"))?;
        let stdout = String::from_utf8_lossy(&output.stdout).to_string();
        let stderr = String::from_utf8_lossy(&output.stderr).to_string();
        if !output.status.success() {
            let detail = stderr.trim();
            let fallback = stdout.trim();
            return Err(if !detail.is_empty() {
                detail.to_string()
            } else if !fallback.is_empty() {
                fallback.to_string()
            } else {
                format!("后端辅助命令退出失败（状态码 {:?}）", output.status.code())
            });
        }
        parse_last_json_line(&stdout)
    }

    pub fn inspect(&self) -> Result<InspectResult, String> {
        let dir_str = self.data_dir.to_string_lossy().to_string();
        self.run_json(&[
            "-m",
            "app.infrastructure.local_launcher",
            "inspect",
            "--data-dir",
            &dir_str,
        ])
    }

    pub fn prepare(&self, allow_init: bool) -> Result<PrepareResult, String> {
        let dir_str = self.data_dir.to_string_lossy().to_string();
        let mut args = vec![
            "-m",
            "app.infrastructure.local_launcher",
            "prepare",
            "--data-dir",
            &dir_str,
        ];
        if allow_init {
            args.push("--allow-init");
        }
        self.run_json(&args)
    }

    pub fn safe_upgrade(&self) -> Result<SafeUpgradeResult, String> {
        let dir_str = self.data_dir.to_string_lossy().to_string();
        self.run_json(&[
            "-m",
            "app.infrastructure.local_launcher",
            "safe-upgrade",
            "--data-dir",
            &dir_str,
        ])
    }

    pub fn active_task(&self) -> Result<ActiveTaskResult, String> {
        let dir_str = self.data_dir.to_string_lossy().to_string();
        self.run_json(&[
            "-m",
            "app.infrastructure.local_launcher",
            "active-task",
            "--data-dir",
            &dir_str,
        ])
    }

    pub fn issue_ticket(&self, ttl: u32) -> Result<String, String> {
        let ttl_str = ttl.to_string();
        let output = self
            .build_python_cmd(&[
                "-m",
                "app.infrastructure.local_launcher",
                "issue-ticket",
                "--ttl",
                &ttl_str,
            ])
            .output()
            .map_err(|e| format!("无法签发一次性启动票据: {e}"))?;
        if !output.status.success() {
            let stderr = String::from_utf8_lossy(&output.stderr);
            return Err(format!("签发启动票据失败: {}", stderr.trim()));
        }
        let stdout = String::from_utf8_lossy(&output.stdout);
        let token = stdout
            .lines()
            .rev()
            .find(|line| !line.trim().is_empty())
            .map(|s| s.trim().to_string())
            .ok_or_else(|| "启动票据输出为空".to_string())?;
        Ok(token)
    }

    pub fn restore_backup(&self, backup_dir: &Path, target_dir: &Path) -> Result<(), String> {
        let backup_str = backup_dir.to_string_lossy().to_string();
        let target_str = target_dir.to_string_lossy().to_string();
        let report_path = std::env::temp_dir().join(format!(
            "taiyi-restore-report-{}.json",
            std::process::id()
        ));
        let report_str = report_path.to_string_lossy().to_string();
        let output = self
            .build_python_cmd(&[
                "-m",
                "scripts.m5",
                "restore",
                "--source",
                &backup_str,
                "--target",
                &target_str,
                "--report",
                &report_str,
            ])
            .output()
            .map_err(|e| format!("无法执行备份恢复命令: {e}"))?;
        let _ = std::fs::remove_file(&report_path);
        if !output.status.success() {
            let stderr = String::from_utf8_lossy(&output.stderr);
            let stdout = String::from_utf8_lossy(&output.stdout);
            let msg = if !stderr.trim().is_empty() {
                stderr.trim().to_string()
            } else {
                stdout.trim().to_string()
            };
            return Err(format!("恢复备份失败：{msg}"));
        }
        Ok(())
    }

    pub fn freeze_restored(&self) -> Result<FreezeRestoredResult, String> {
        self.run_json(&["-m", "app.infrastructure.local_launcher", "freeze-restored"])
    }
}

pub fn parse_last_json_line<T: for<'de> Deserialize<'de>>(stdout: &str) -> Result<T, String> {
    let last_line = stdout
        .lines()
        .rev()
        .find(|line| !line.trim().is_empty())
        .ok_or_else(|| "后端命令未返回任何 JSON 输出".to_string())?;
    serde_json::from_str(last_line)
        .map_err(|e| format!("解析后端 JSON 输出失败: {e}（原始行：{last_line}）"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn backend_cli_parses_inspect_prepare_active_task_json_and_strips_host_python_env() {
        let inspect: InspectResult = parse_last_json_line(
            "some warning line\n{\"status\":\"ok\",\"state\":\"needs_upgrade\",\"current_revision\":\"0005_local_owner\",\"head_revision\":\"0006_reader_annotations\",\"pending_tasks\":{\"book_jobs\":0},\"reason_code\":\"needs_upgrade\",\"message\":\"upgrade\"}",
        )
        .expect("parse inspect");
        assert_eq!(inspect.state, "needs_upgrade");
        assert_eq!(inspect.current_revision.as_deref(), Some("0005_local_owner"));

        let active: ActiveTaskResult = parse_last_json_line(
            "{\"status\":\"ok\",\"has_active_task\":true,\"task_id\":\"t1\",\"task_name\":\"generate_podcast\"}",
        )
        .expect("parse active");
        assert!(active.has_active_task);
        assert_eq!(active.task_name.as_deref(), Some("generate_podcast"));

        let url = sqlite_database_url(Path::new(r"C:\Users\Demo\太乙 笔记\data"));
        assert_eq!(
            url,
            "sqlite+aiosqlite:///C:/Users/Demo/太乙 笔记/data/ty-notebook.db"
        );
    }
}
