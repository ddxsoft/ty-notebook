use std::path::Path;

pub fn format_windows_run_command(exe_path: &Path) -> String {
    format!("\"{}\" --no-browser", exe_path.display())
}

pub fn render_macos_plist(exe_path: &Path) -> String {
    let exe = exe_path.to_string_lossy();
    format!(
        r#"<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.taiyi.notebook</string>
  <key>ProgramArguments</key>
  <array>
    <string>{exe}</string>
    <string>--no-browser</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
</dict>
</plist>
"#
    )
}

pub fn render_linux_desktop_entry(exe_path: &Path) -> String {
    let exe = exe_path.to_string_lossy();
    format!(
        "[Desktop Entry]\nType=Application\nName=Taiyi Notebook\nExec=\"{exe}\" --no-browser\nX-GNOME-Autostart-enabled=true\n"
    )
}

#[cfg(target_os = "windows")]
fn to_wide_null(s: &str) -> Vec<u16> {
    use std::ffi::OsStr;
    use std::os::windows::ffi::OsStrExt;
    OsStr::new(s)
        .encode_wide()
        .chain(std::iter::once(0))
        .collect()
}

#[cfg(target_os = "windows")]
pub fn is_autostart_enabled() -> bool {
    use std::ptr::null_mut;
    use windows_sys::Win32::System::Registry::{
        RegCloseKey, RegOpenKeyExW, RegQueryValueExW, HKEY, HKEY_CURRENT_USER, KEY_READ,
    };

    let subkey = to_wide_null(r"Software\Microsoft\Windows\CurrentVersion\Run");
    let value_name = to_wide_null("TaiyiNotebook");
    let mut hkey: HKEY = null_mut();
    unsafe {
        if RegOpenKeyExW(HKEY_CURRENT_USER, subkey.as_ptr(), 0, KEY_READ, &mut hkey) != 0 {
            return false;
        }
        let mut data_len: u32 = 0;
        let status = RegQueryValueExW(
            hkey,
            value_name.as_ptr(),
            null_mut(),
            null_mut(),
            null_mut(),
            &mut data_len,
        );
        RegCloseKey(hkey);
        status == 0 && data_len > 0
    }
}

#[cfg(target_os = "windows")]
pub fn set_autostart(exe_path: &Path, enabled: bool) -> Result<(), String> {
    use std::ptr::null_mut;
    use windows_sys::Win32::System::Registry::{
        RegCloseKey, RegCreateKeyExW, RegDeleteValueW, RegSetValueExW, HKEY, HKEY_CURRENT_USER,
        KEY_WRITE, REG_OPTION_NON_VOLATILE, REG_SZ,
    };

    let subkey = to_wide_null(r"Software\Microsoft\Windows\CurrentVersion\Run");
    let value_name = to_wide_null("TaiyiNotebook");
    let mut hkey: HKEY = null_mut();
    unsafe {
        let rc = RegCreateKeyExW(
            HKEY_CURRENT_USER,
            subkey.as_ptr(),
            0,
            null_mut(),
            REG_OPTION_NON_VOLATILE,
            KEY_WRITE,
            null_mut(),
            &mut hkey,
            null_mut(),
        );
        if rc != 0 {
            return Err(format!("无法打开用户开机自启注册表项（错误码 {rc}）"));
        }
        let op_result = if enabled {
            let cmd_wide = to_wide_null(&format_windows_run_command(exe_path));
            let byte_len = (cmd_wide.len() * 2) as u32;
            let set_rc = RegSetValueExW(
                hkey,
                value_name.as_ptr(),
                0,
                REG_SZ,
                cmd_wide.as_ptr() as *const u8,
                byte_len,
            );
            if set_rc == 0 {
                Ok(())
            } else {
                Err(format!("写入开机自启项失败（错误码 {set_rc}）"))
            }
        } else {
            let del_rc = RegDeleteValueW(hkey, value_name.as_ptr());
            // ERROR_FILE_NOT_FOUND (2) is fine when disabling
            if del_rc == 0 || del_rc == 2 {
                Ok(())
            } else {
                Err(format!("移除开机自启项失败（错误码 {del_rc}）"))
            }
        };
        RegCloseKey(hkey);
        op_result
    }
}

#[cfg(target_os = "macos")]
fn macos_plist_path() -> std::path::PathBuf {
    let home = std::env::var_os("HOME")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| std::path::PathBuf::from("."));
    home.join("Library")
        .join("LaunchAgents")
        .join("com.taiyi.notebook.plist")
}

#[cfg(target_os = "macos")]
pub fn is_autostart_enabled() -> bool {
    macos_plist_path().is_file()
}

#[cfg(target_os = "macos")]
pub fn set_autostart(exe_path: &Path, enabled: bool) -> Result<(), String> {
    let path = macos_plist_path();
    if enabled {
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent).map_err(|e| format!("创建 LaunchAgents 目录失败: {e}"))?;
        }
        std::fs::write(&path, render_macos_plist(exe_path))
            .map_err(|e| format!("写入开机自启 plist 失败: {e}"))?;
    } else if path.exists() {
        std::fs::remove_file(&path).map_err(|e| format!("删除开机自启 plist 失败: {e}"))?;
    }
    Ok(())
}

#[cfg(not(any(target_os = "windows", target_os = "macos")))]
fn linux_desktop_path() -> std::path::PathBuf {
    let home = std::env::var_os("HOME")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| std::path::PathBuf::from("."));
    let cfg = std::env::var_os("XDG_CONFIG_HOME")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| home.join(".config"));
    cfg.join("autostart").join("taiyi-notebook.desktop")
}

#[cfg(not(any(target_os = "windows", target_os = "macos")))]
pub fn is_autostart_enabled() -> bool {
    linux_desktop_path().is_file()
}

#[cfg(not(any(target_os = "windows", target_os = "macos")))]
pub fn set_autostart(exe_path: &Path, enabled: bool) -> Result<(), String> {
    let path = linux_desktop_path();
    if enabled {
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent).map_err(|e| format!("创建 autostart 目录失败: {e}"))?;
        }
        std::fs::write(&path, render_linux_desktop_entry(exe_path))
            .map_err(|e| format!("写入开机自启 desktop 文件失败: {e}"))?;
    } else if path.exists() {
        std::fs::remove_file(&path).map_err(|e| format!("删除开机自启 desktop 文件失败: {e}"))?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn autostart_command_includes_no_browser_flag_and_quotes_spaces() {
        let cmd = format_windows_run_command(Path::new(r"C:\Program Files\Taiyi Notebook\TaiyiNotebook.exe"));
        assert_eq!(
            cmd,
            "\"C:\\Program Files\\Taiyi Notebook\\TaiyiNotebook.exe\" --no-browser"
        );
    }

    #[test]
    fn macos_plist_and_linux_desktop_entry_render_valid_content() {
        let plist = render_macos_plist(Path::new("/Applications/TaiyiNotebook.app/Contents/MacOS/taiyi-notebook"));
        assert!(plist.contains("com.taiyi.notebook"));
        assert!(plist.contains("<string>--no-browser</string>"));

        let desktop = render_linux_desktop_entry(Path::new("/opt/taiyi notebook/taiyi-notebook"));
        assert!(desktop.contains("X-GNOME-Autostart-enabled=true"));
        assert!(desktop.contains("\"/opt/taiyi notebook/taiyi-notebook\" --no-browser"));
    }
}
