use crate::cli::CliArgs;
use serde::{Deserialize, Serialize};
use std::fs;
use std::path::{Component, Path, PathBuf};

pub const DEFAULT_API_PORT: u16 = 8101;
pub const DEFAULT_WEB_PORT: u16 = 8080;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LaunchMode {
    Portable,
    Installed,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct LauncherConfig {
    #[serde(default)]
    pub data_dir: Option<String>,
    #[serde(default = "default_api_port")]
    pub preferred_api_port: u16,
    #[serde(default = "default_web_port")]
    pub preferred_web_port: u16,
    #[serde(default)]
    pub auto_start: bool,
}

fn default_api_port() -> u16 {
    DEFAULT_API_PORT
}

fn default_web_port() -> u16 {
    DEFAULT_WEB_PORT
}

impl Default for LauncherConfig {
    fn default() -> Self {
        Self {
            data_dir: None,
            preferred_api_port: DEFAULT_API_PORT,
            preferred_web_port: DEFAULT_WEB_PORT,
            auto_start: false,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ResolvedPaths {
    pub mode: LaunchMode,
    pub config_path: PathBuf,
    pub data_dir: PathBuf,
    pub config: LauncherConfig,
    pub cli_data_dir_override: bool,
}

pub fn default_os_config_and_data_dirs() -> (PathBuf, PathBuf) {
    #[cfg(target_os = "windows")]
    {
        let local_app = std::env::var_os("LOCALAPPDATA")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("."));
        let root = local_app.join("TaiyiNotebook");
        return (root.clone(), root.join("data"));
    }
    #[cfg(target_os = "macos")]
    {
        let home = std::env::var_os("HOME")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("."));
        let root = home
            .join("Library")
            .join("Application Support")
            .join("TaiyiNotebook");
        return (root.clone(), root.join("data"));
    }
    #[cfg(not(any(target_os = "windows", target_os = "macos")))]
    {
        let home = std::env::var_os("HOME")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("."));
        let cfg_base = std::env::var_os("XDG_CONFIG_HOME")
            .map(PathBuf::from)
            .unwrap_or_else(|| home.join(".config"));
        let data_base = std::env::var_os("XDG_DATA_HOME")
            .map(PathBuf::from)
            .unwrap_or_else(|| home.join(".local").join("share"));
        return (
            cfg_base.join("taiyi-notebook"),
            data_base.join("taiyi-notebook").join("data"),
        );
    }
}

pub fn load_config(path: &Path) -> LauncherConfig {
    match fs::read_to_string(path) {
        Ok(raw) => serde_json::from_str(&raw).unwrap_or_default(),
        Err(_) => LauncherConfig::default(),
    }
}

pub fn save_config_atomic(path: &Path, config: &LauncherConfig) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)
            .map_err(|e| format!("无法创建配置目录 {}: {e}", parent.display()))?;
    }
    let tmp_path = path.with_extension("json.tmp");
    let content = serde_json::to_string_pretty(config)
        .map_err(|e| format!("序列化启动器配置失败: {e}"))?;
    fs::write(&tmp_path, content)
        .map_err(|e| format!("写入临时配置文件失败: {e}"))?;
    if path.exists() {
        let _ = fs::remove_file(path);
    }
    fs::rename(&tmp_path, path)
        .map_err(|e| format!("原子替换配置文件失败: {e}"))?;
    Ok(())
}

pub fn resolve_runtime_paths(
    exe_dir: &Path,
    os_config_dir: &Path,
    os_data_dir: &Path,
    cli: &CliArgs,
) -> ResolvedPaths {
    let is_portable = exe_dir.join("portable.flag").is_file();
    if is_portable {
        let config_path = exe_dir.join("launcher-config.json");
        let config = load_config(&config_path);
        let data_dir = cli
            .data_dir
            .clone()
            .unwrap_or_else(|| exe_dir.join("data"));
        return ResolvedPaths {
            mode: LaunchMode::Portable,
            config_path,
            data_dir,
            config,
            cli_data_dir_override: cli.data_dir.is_some(),
        };
    }

    let config_path = os_config_dir.join("launcher-config.json");
    let config = load_config(&config_path);
    let data_dir = if let Some(cli_dir) = &cli.data_dir {
        cli_dir.clone()
    } else if let Some(cfg_dir) = &config.data_dir {
        let trimmed = cfg_dir.trim();
        if trimmed.is_empty() {
            os_data_dir.to_path_buf()
        } else {
            PathBuf::from(trimmed)
        }
    } else {
        os_data_dir.to_path_buf()
    };

    ResolvedPaths {
        mode: LaunchMode::Installed,
        config_path,
        data_dir,
        config,
        cli_data_dir_override: cli.data_dir.is_some(),
    }
}

fn strip_verbatim_prefix(path: PathBuf) -> PathBuf {
    #[cfg(windows)]
    {
        let s = path.to_string_lossy();
        if let Some(stripped) = s.strip_prefix(r"\\?\UNC\") {
            return PathBuf::from(format!(r"\\{stripped}"));
        }
        if let Some(stripped) = s.strip_prefix(r"\\?\") {
            return PathBuf::from(stripped);
        }
    }
    path
}

fn normalize_for_compare(path: &Path) -> PathBuf {
    if let Ok(canon) = fs::canonicalize(path) {
        return strip_verbatim_prefix(canon);
    }
    let mut tail: Vec<std::ffi::OsString> = Vec::new();
    let mut cursor = path;
    while !cursor.exists() {
        if let Some(name) = cursor.file_name() {
            tail.push(name.to_os_string());
        } else {
            break;
        }
        match cursor.parent() {
            Some(parent) if parent != cursor => cursor = parent,
            _ => break,
        }
    }
    let mut base = if cursor.exists() {
        fs::canonicalize(cursor)
            .map(strip_verbatim_prefix)
            .unwrap_or_else(|_| cursor.to_path_buf())
    } else {
        let mut normalized = PathBuf::new();
        for comp in path.components() {
            match comp {
                Component::CurDir => {}
                Component::ParentDir => {
                    normalized.pop();
                }
                other => normalized.push(other.as_os_str()),
            }
        }
        return strip_verbatim_prefix(normalized);
    };
    for part in tail.into_iter().rev() {
        base.push(part);
    }
    base
}

fn paths_overlap(a: &Path, b: &Path) -> bool {
    let na = normalize_for_compare(a);
    let nb = normalize_for_compare(b);
    #[cfg(windows)]
    {
        let sa = na.to_string_lossy().to_lowercase();
        let sb = nb.to_string_lossy().to_lowercase();
        if sa == sb {
            return true;
        }
        let sa_slash = if sa.ends_with('\\') { sa } else { format!("{sa}\\") };
        let sb_slash = if sb.ends_with('\\') { sb } else { format!("{sb}\\") };
        return sb_slash.starts_with(&sa_slash) || sa_slash.starts_with(&sb_slash);
    }
    #[cfg(not(windows))]
    {
        na == nb || na.starts_with(&nb) || nb.starts_with(&na)
    }
}

pub fn validate_switch_data_dir(
    candidate: &Path,
    exe_dir: &Path,
    current_data_dir: &Path,
) -> Result<(), String> {
    if candidate.as_os_str().is_empty() {
        return Err("请选择有效的数据目录。".to_string());
    }
    if normalize_for_compare(candidate) == normalize_for_compare(current_data_dir) {
        return Err("所选目录与当前数据目录相同，无需切换。".to_string());
    }
    if paths_overlap(candidate, exe_dir) {
        return Err("数据目录不能位于程序安装目录内部，请选择独立的用户目录。".to_string());
    }
    Ok(())
}

pub fn validate_restore_paths(
    backup_dir: &Path,
    target_dir: &Path,
    current_data_dir: &Path,
    exe_dir: &Path,
) -> Result<(), String> {
    if !backup_dir.is_dir() || !backup_dir.join("manifest.json").is_file() {
        return Err("所选备份目录无效：缺少 manifest.json，请选择有效的太夷智库备份目录。".to_string());
    }
    if paths_overlap(target_dir, exe_dir) {
        return Err("恢复目标目录不能位于程序安装目录内部。".to_string());
    }
    if paths_overlap(target_dir, current_data_dir) {
        return Err("恢复目标目录不能与当前运行的数据目录重叠，请选择全新空目录。".to_string());
    }
    if paths_overlap(target_dir, backup_dir) {
        return Err("恢复目标目录不能与源备份目录重叠。".to_string());
    }
    if target_dir.exists() {
        if !target_dir.is_dir() {
            return Err("恢复目标路径不是目录。".to_string());
        }
        let mut entries = fs::read_dir(target_dir)
            .map_err(|e| format!("无法读取恢复目标目录: {e}"))?;
        if entries.next().is_some() {
            return Err("恢复目标目录必须为空目录，请新建一个空文件夹后重试。".to_string());
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;

    #[test]
    fn installed_mode_precedence_cli_over_config_over_os_default() {
        let tmp = tempdir().unwrap();
        let exe_dir = tmp.path().join("app");
        let os_cfg = tmp.path().join("os_cfg");
        let os_data = tmp.path().join("os_data");
        fs::create_dir_all(&exe_dir).unwrap();

        // 1. OS default
        let r1 = resolve_runtime_paths(&exe_dir, &os_cfg, &os_data, &CliArgs::default());
        assert_eq!(r1.mode, LaunchMode::Installed);
        assert_eq!(r1.data_dir, os_data);

        // 2. Config overrides OS default
        let custom_dir = tmp.path().join("custom_data");
        save_config_atomic(
            &os_cfg.join("launcher-config.json"),
            &LauncherConfig {
                data_dir: Some(custom_dir.to_string_lossy().to_string()),
                ..Default::default()
            },
        )
        .unwrap();
        let r2 = resolve_runtime_paths(&exe_dir, &os_cfg, &os_data, &CliArgs::default());
        assert_eq!(r2.data_dir, custom_dir);

        // 3. CLI overrides config
        let cli_dir = tmp.path().join("cli_data");
        let r3 = resolve_runtime_paths(
            &exe_dir,
            &os_cfg,
            &os_data,
            &CliArgs {
                data_dir: Some(cli_dir.clone()),
                ..Default::default()
            },
        );
        assert_eq!(r3.data_dir, cli_dir);
    }

    #[test]
    fn portable_mode_ignores_host_os_config_and_uses_exe_dir_data_and_config() {
        let tmp = tempdir().unwrap();
        let exe_dir = tmp.path().join("portable_app");
        let os_cfg = tmp.path().join("os_cfg");
        let os_data = tmp.path().join("os_data");
        fs::create_dir_all(&exe_dir).unwrap();
        fs::write(exe_dir.join("portable.flag"), b"").unwrap();

        // Plant a host OS config pointing elsewhere; portable mode MUST ignore it.
        save_config_atomic(
            &os_cfg.join("launcher-config.json"),
            &LauncherConfig {
                data_dir: Some(tmp.path().join("host_other").to_string_lossy().to_string()),
                preferred_api_port: 19999,
                ..Default::default()
            },
        )
        .unwrap();

        let resolved = resolve_runtime_paths(&exe_dir, &os_cfg, &os_data, &CliArgs::default());
        assert_eq!(resolved.mode, LaunchMode::Portable);
        assert_eq!(resolved.config_path, exe_dir.join("launcher-config.json"));
        assert_eq!(resolved.data_dir, exe_dir.join("data"));
        assert_eq!(resolved.config.preferred_api_port, DEFAULT_API_PORT);
    }

    #[test]
    fn portable_mode_allows_ephemeral_cli_data_dir_override_without_writing_host_config() {
        let tmp = tempdir().unwrap();
        let exe_dir = tmp.path().join("portable_app");
        let os_cfg = tmp.path().join("os_cfg");
        let os_data = tmp.path().join("os_data");
        fs::create_dir_all(&exe_dir).unwrap();
        fs::write(exe_dir.join("portable.flag"), b"").unwrap();

        let cli_dir = tmp.path().join("ephemeral_data");
        let resolved = resolve_runtime_paths(
            &exe_dir,
            &os_cfg,
            &os_data,
            &CliArgs {
                data_dir: Some(cli_dir.clone()),
                ..Default::default()
            },
        );
        assert_eq!(resolved.mode, LaunchMode::Portable);
        assert_eq!(resolved.data_dir, cli_dir);
        assert!(!os_cfg.exists());
    }

    #[test]
    fn validate_switch_data_dir_rejects_inside_install_dir_and_same_dir() {
        let tmp = tempdir().unwrap();
        let exe_dir = tmp.path().join("install");
        let cur_dir = tmp.path().join("current_data");
        let new_dir = tmp.path().join("new_data");
        fs::create_dir_all(&exe_dir).unwrap();
        fs::create_dir_all(&cur_dir).unwrap();
        fs::create_dir_all(&new_dir).unwrap();

        assert!(validate_switch_data_dir(&cur_dir, &exe_dir, &cur_dir).is_err());
        assert!(validate_switch_data_dir(&exe_dir.join("sub"), &exe_dir, &cur_dir).is_err());
        assert!(validate_switch_data_dir(&new_dir, &exe_dir, &cur_dir).is_ok());
    }

    #[test]
    fn validate_restore_paths_rejects_missing_manifest_nonempty_target_and_overlapping_dirs() {
        let tmp = tempdir().unwrap();
        let exe_dir = tmp.path().join("install");
        let cur_dir = tmp.path().join("current_data");
        let bak_dir = tmp.path().join("backup-1");
        let empty_target = tmp.path().join("restored_new");
        let nonempty_target = tmp.path().join("nonempty");
        fs::create_dir_all(&exe_dir).unwrap();
        fs::create_dir_all(&cur_dir).unwrap();
        fs::create_dir_all(&bak_dir).unwrap();
        fs::create_dir_all(&empty_target).unwrap();
        fs::create_dir_all(&nonempty_target).unwrap();
        fs::write(nonempty_target.join("file.txt"), b"x").unwrap();

        // Missing manifest.json
        assert!(validate_restore_paths(&bak_dir, &empty_target, &cur_dir, &exe_dir).is_err());

        fs::write(bak_dir.join("manifest.json"), b"{}").unwrap();
        // Non-empty target
        assert!(validate_restore_paths(&bak_dir, &nonempty_target, &cur_dir, &exe_dir).is_err());
        // Overlapping current data dir
        assert!(validate_restore_paths(&bak_dir, &cur_dir.join("sub"), &cur_dir, &exe_dir).is_err());
        // Inside install dir
        assert!(validate_restore_paths(&bak_dir, &exe_dir.join("sub"), &cur_dir, &exe_dir).is_err());
        // Valid empty target
        assert!(validate_restore_paths(&bak_dir, &empty_target, &cur_dir, &exe_dir).is_ok());
    }
}
