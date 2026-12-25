use std::path::PathBuf;

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct CliArgs {
    pub data_dir: Option<PathBuf>,
    pub api_port: Option<u16>,
    pub web_port: Option<u16>,
    pub no_browser: bool,
    pub headless: bool,
    pub stop: bool,
    pub restore_backup: Option<PathBuf>,
    pub restore_target: Option<PathBuf>,
}

impl CliArgs {
    pub fn parse<I, S>(args: I) -> Result<Self, String>
    where
        I: IntoIterator<Item = S>,
        S: Into<String>,
    {
        let mut out = Self::default();
        let mut iter = args.into_iter().map(Into::into);
        // Skip argv[0]
        let _program = iter.next();

        while let Some(arg) = iter.next() {
            match arg.as_str() {
                "--data-dir" => {
                    let val = iter
                        .next()
                        .ok_or_else(|| "--data-dir requires a path argument".to_string())?;
                    out.data_dir = Some(PathBuf::from(val));
                }
                "--api-port" => {
                    let val = iter
                        .next()
                        .ok_or_else(|| "--api-port requires a port number".to_string())?;
                    let port: u16 = val
                        .parse()
                        .map_err(|_| format!("invalid --api-port: {val}"))?;
                    if port == 0 {
                        return Err("--api-port must be > 0".to_string());
                    }
                    out.api_port = Some(port);
                }
                "--web-port" => {
                    let val = iter
                        .next()
                        .ok_or_else(|| "--web-port requires a port number".to_string())?;
                    let port: u16 = val
                        .parse()
                        .map_err(|_| format!("invalid --web-port: {val}"))?;
                    if port == 0 {
                        return Err("--web-port must be > 0".to_string());
                    }
                    out.web_port = Some(port);
                }
                "--no-browser" => out.no_browser = true,
                "--headless" => out.headless = true,
                "--stop" => out.stop = true,
                "--restore" => {
                    let val = iter
                        .next()
                        .ok_or_else(|| "--restore requires a backup directory".to_string())?;
                    out.restore_backup = Some(PathBuf::from(val));
                }
                "--target-dir" => {
                    let val = iter
                        .next()
                        .ok_or_else(|| "--target-dir requires a directory path".to_string())?;
                    out.restore_target = Some(PathBuf::from(val));
                }
                "--help" | "-h" => {
                    return Err(Self::usage());
                }
                other => {
                    return Err(format!("unknown argument: {other}\n{}", Self::usage()));
                }
            }
        }

        if out.restore_backup.is_some() && out.restore_target.is_none() {
            return Err("--restore requires --target-dir <NEW_EMPTY_DIR>".to_string());
        }
        if out.restore_target.is_some() && out.restore_backup.is_none() {
            return Err("--target-dir requires --restore <BACKUP_DIR>".to_string());
        }

        Ok(out)
    }

    pub fn usage() -> String {
        "Usage: TaiyiNotebook [--data-dir <DIR>] [--api-port <PORT>] [--web-port <PORT>] [--no-browser] [--headless] [--stop] [--restore <BACKUP_DIR> --target-dir <NEW_DIR>]".to_string()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_all_supported_flags() {
        let parsed = CliArgs::parse([
            "TaiyiNotebook.exe",
            "--data-dir",
            "C:\\Data\\Taiyi",
            "--api-port",
            "18101",
            "--web-port",
            "18080",
            "--no-browser",
            "--headless",
        ])
        .expect("parse should succeed");
        assert_eq!(parsed.data_dir, Some(PathBuf::from("C:\\Data\\Taiyi")));
        assert_eq!(parsed.api_port, Some(18101));
        assert_eq!(parsed.web_port, Some(18080));
        assert!(parsed.no_browser);
        assert!(parsed.headless);
        assert!(!parsed.stop);
    }

    #[test]
    fn restore_requires_target_dir() {
        let err = CliArgs::parse(["TaiyiNotebook", "--restore", "/tmp/bak"])
            .expect_err("must require target-dir");
        assert!(err.contains("--target-dir"));
    }
}
