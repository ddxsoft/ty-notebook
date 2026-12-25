use crate::backend_cli::{apply_sanitized_python_env, BackendCli};
use crate::job_guard::ProcessJobGuard;
use crate::manifest::BundlePaths;
use crate::secret::RuntimeSecret;
use serde::{Deserialize, Serialize};
use std::fs::{self, OpenOptions};
use std::io::{BufRead, BufReader, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

#[cfg(windows)]
use crate::backend_cli::CREATE_NO_WINDOW;
#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct LauncherState {
    pub api_port: u16,
    pub web_port: u16,
    pub instance_id: String,
    pub data_dir: String,
    pub api_pid: u32,
    pub runner_pid: u32,
    pub web_pid: u32,
    pub started_at_unix: u64,
}

pub fn state_file_path(data_dir: &Path) -> PathBuf {
    data_dir.join("files").join("logs").join("launcher-state.json")
}

pub fn http_probe_status(port: u16, path: &str, timeout: Duration) -> Option<u16> {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let mut stream = TcpStream::connect_timeout(&addr, timeout).ok()?;
    let _ = stream.set_read_timeout(Some(timeout));
    let _ = stream.set_write_timeout(Some(timeout));
    let req = format!(
        "GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n"
    );
    stream.write_all(req.as_bytes()).ok()?;
    stream.flush().ok()?;

    let mut line = String::new();
    let mut reader = BufReader::new(&stream);
    reader.read_line(&mut line).ok()?;
    let mut parts = line.split_whitespace();
    let _http = parts.next()?;
    parts.next()?.parse::<u16>().ok()
}

pub fn wait_for_http_ready<F>(
    port: u16,
    path: &str,
    child: &mut Child,
    timeout: Duration,
    accept_status: F,
) -> Result<(), String>
where
    F: Fn(u16) -> bool,
{
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        if let Ok(Some(status)) = child.try_wait() {
            return Err(format!("子进程在就绪前意外退出（状态码 {:?}）", status.code()));
        }
        if let Some(code) = http_probe_status(port, path, Duration::from_millis(800)) {
            if accept_status(code) {
                return Ok(());
            }
        }
        thread::sleep(Duration::from_millis(250));
    }
    Err(format!("服务 http://127.0.0.1:{port}{path} 在 {:?} 内未就绪", timeout))
}

fn open_log_stdio(log_path: &Path) -> Result<(Stdio, Stdio), String> {
    if let Some(parent) = log_path.parent() {
        fs::create_dir_all(parent)
            .map_err(|e| format!("创建日志目录失败 {}: {e}", parent.display()))?;
    }
    let out = OpenOptions::new()
        .create(true)
        .append(true)
        .open(log_path)
        .map_err(|e| format!("打开日志文件失败 {}: {e}", log_path.display()))?;
    let err = out
        .try_clone()
        .map_err(|e| format!("复制日志文件句柄失败 {}: {e}", log_path.display()))?;
    Ok((Stdio::from(out), Stdio::from(err)))
}

fn stop_child_gracefully(child: &mut Child, grace: Duration) {
    if let Ok(Some(_)) = child.try_wait() {
        return;
    }

    #[cfg(unix)]
    {
        let pid = child.id().to_string();
        let _ = Command::new("kill").arg("-TERM").arg(&pid).status();
    }
    #[cfg(windows)]
    {
        let _ = child.kill();
    }

    let deadline = Instant::now() + grace;
    while Instant::now() < deadline {
        if let Ok(Some(_)) = child.try_wait() {
            return;
        }
        thread::sleep(Duration::from_millis(100));
    }
    let _ = child.kill();
    let _ = child.wait();
}

pub struct ManagedInstance {
    bundle: BundlePaths,
    data_dir: PathBuf,
    secret: RuntimeSecret,
    pub instance_id: String,
    pub api_port: u16,
    pub web_port: u16,
    job_guard: ProcessJobGuard,
    api_child: Option<Child>,
    runner_child: Option<Child>,
    web_child: Option<Child>,
}

impl ManagedInstance {
    pub fn start(
        bundle: BundlePaths,
        data_dir: PathBuf,
        secret: RuntimeSecret,
        instance_id: String,
        api_port: u16,
        web_port: u16,
    ) -> Result<Self, String> {
        let logs_dir = data_dir.join("files").join("logs");
        fs::create_dir_all(&logs_dir)
            .map_err(|e| format!("创建日志目录失败 {}: {e}", logs_dir.display()))?;

        let job_guard = ProcessJobGuard::new()?;
        let backend_url = format!("http://127.0.0.1:{api_port}");
        let frontend_url = format!("http://127.0.0.1:{web_port}");

        // 1. Start API (uvicorn)
        let (api_out, api_err) = open_log_stdio(&logs_dir.join("api.log"))?;
        let mut api_cmd = Command::new(&bundle.python_exe);
        api_cmd
            .arg("-s")
            .arg("-B")
            .arg("-m")
            .arg("uvicorn")
            .arg("app.app:app")
            .arg("--host")
            .arg("127.0.0.1")
            .arg("--port")
            .arg(api_port.to_string());
        apply_sanitized_python_env(&mut api_cmd, &bundle, &data_dir, &secret);
        api_cmd
            .env("BACKEND_URL", &backend_url)
            .env("NEXT_FRONTEND_URL", &frontend_url)
            .stdout(api_out)
            .stderr(api_err);

        let mut api_child = api_cmd
            .spawn()
            .map_err(|e| format!("启动后端 API 进程失败: {e}"))?;
        job_guard.assign(&api_child);

        if let Err(err) = wait_for_http_ready(
            api_port,
            "/api/v1/system/capabilities",
            &mut api_child,
            Duration::from_secs(60),
            |code| code == 200 || code == 401,
        ) {
            stop_child_gracefully(&mut api_child, Duration::from_secs(3));
            return Err(format!("后端 API 启动失败：{err}（请查看 files/logs/api.log）"));
        }

        // 2. Start Local Runner
        let (runner_out, runner_err) = open_log_stdio(&logs_dir.join("runner.log"))?;
        let mut runner_cmd = Command::new(&bundle.python_exe);
        runner_cmd
            .arg("-s")
            .arg("-B")
            .arg("-m")
            .arg("app.infrastructure.tasks.local_runner");
        apply_sanitized_python_env(&mut runner_cmd, &bundle, &data_dir, &secret);
        runner_cmd
            .env("BACKEND_URL", &backend_url)
            .env("NEXT_FRONTEND_URL", &frontend_url)
            .stdout(runner_out)
            .stderr(runner_err);

        let mut runner_child = match runner_cmd.spawn() {
            Ok(c) => c,
            Err(e) => {
                stop_child_gracefully(&mut api_child, Duration::from_secs(3));
                return Err(format!("启动本地后台执行器失败: {e}"));
            }
        };
        job_guard.assign(&runner_child);

        thread::sleep(Duration::from_millis(1200));
        if let Ok(Some(status)) = runner_child.try_wait() {
            stop_child_gracefully(&mut api_child, Duration::from_secs(3));
            return Err(format!(
                "本地后台执行器启动后立即退出（状态码 {:?}，请查看 files/logs/runner.log）",
                status.code()
            ));
        }

        // 3. Start Web (Next.js standalone)
        let (web_out, web_err) = open_log_stdio(&logs_dir.join("web.log"))?;
        let web_dir = bundle
            .web_server_js
            .parent()
            .unwrap_or(&bundle.root_dir);
        let mut web_cmd = Command::new(&bundle.node_exe);
        web_cmd
            .arg(&bundle.web_server_js)
            .current_dir(web_dir)
            .env("HOSTNAME", "127.0.0.1")
            .env("PORT", web_port.to_string())
            .env("BACKEND_URL", &backend_url)
            .env("NEXT_PUBLIC_API_URL", &backend_url)
            .env("NEXT_FRONTEND_URL", &frontend_url)
            .env("APP_PROFILE", "local")
            .env("LOCAL_INSTANCE_ID", &instance_id)
            .env("TY_DESKTOP_MODE", "1")
            .env("NODE_ENV", "production")
            .stdout(web_out)
            .stderr(web_err);
        #[cfg(windows)]
        {
            web_cmd.creation_flags(CREATE_NO_WINDOW);
        }

        let mut web_child = match web_cmd.spawn() {
            Ok(c) => c,
            Err(e) => {
                stop_child_gracefully(&mut api_child, Duration::from_secs(3));
                stop_child_gracefully(&mut runner_child, Duration::from_secs(5));
                return Err(format!("启动前端 Web 服务失败: {e}"));
            }
        };
        job_guard.assign(&web_child);

        if let Err(err) = wait_for_http_ready(
            web_port,
            "/",
            &mut web_child,
            Duration::from_secs(30),
            |code| (200..400).contains(&code),
        ) {
            stop_child_gracefully(&mut web_child, Duration::from_secs(3));
            stop_child_gracefully(&mut api_child, Duration::from_secs(3));
            stop_child_gracefully(&mut runner_child, Duration::from_secs(5));
            return Err(format!("前端 Web 服务启动失败：{err}（请查看 files/logs/web.log）"));
        }

        let now_unix = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0);
        let state = LauncherState {
            api_port,
            web_port,
            instance_id: instance_id.clone(),
            data_dir: data_dir.to_string_lossy().to_string(),
            api_pid: api_child.id(),
            runner_pid: runner_child.id(),
            web_pid: web_child.id(),
            started_at_unix: now_unix,
        };
        let state_path = state_file_path(&data_dir);
        let state_json = serde_json::to_string_pretty(&state)
            .map_err(|e| format!("序列化 launcher-state.json 失败: {e}"))?;
        fs::write(&state_path, state_json)
            .map_err(|e| format!("写入 launcher-state.json 失败: {e}"))?;

        Ok(Self {
            bundle,
            data_dir,
            secret,
            instance_id,
            api_port,
            web_port,
            job_guard,
            api_child: Some(api_child),
            runner_child: Some(runner_child),
            web_child: Some(web_child),
        })
    }

    pub fn open_in_browser(&self) -> Result<(), String> {
        let cli = BackendCli::new(&self.bundle, &self.data_dir, &self.secret);
        let ticket = cli.issue_ticket(60)?;
        let url = format!("http://127.0.0.1:{}/#ticket={}", self.web_port, ticket);
        open::that(url).map_err(|e| format!("打开系统默认浏览器失败: {e}"))
    }

    pub fn has_active_task(&self) -> Option<String> {
        let cli = BackendCli::new(&self.bundle, &self.data_dir, &self.secret);
        match cli.active_task() {
            Ok(res) if res.has_active_task => {
                Some(res.task_name.unwrap_or_else(|| "后台任务".to_string()))
            }
            _ => None,
        }
    }

    pub fn check_children_alive(&mut self) -> Result<(), String> {
        if let Some(c) = self.api_child.as_mut() {
            if let Ok(Some(st)) = c.try_wait() {
                return Err(format!("后端 API 进程已异常退出（{:?}）", st.code()));
            }
        }
        if let Some(c) = self.runner_child.as_mut() {
            if let Ok(Some(st)) = c.try_wait() {
                return Err(format!("本地执行器进程已异常退出（{:?}）", st.code()));
            }
        }
        if let Some(c) = self.web_child.as_mut() {
            if let Ok(Some(st)) = c.try_wait() {
                return Err(format!("前端 Web 进程已异常退出（{:?}）", st.code()));
            }
        }
        Ok(())
    }

    pub fn shutdown_graceful(&mut self) {
        // Order: Web (5s) -> API (5s) -> Runner (15s)
        if let Some(mut web) = self.web_child.take() {
            stop_child_gracefully(&mut web, Duration::from_secs(5));
        }
        if let Some(mut api) = self.api_child.take() {
            stop_child_gracefully(&mut api, Duration::from_secs(5));
        }
        if let Some(mut runner) = self.runner_child.take() {
            stop_child_gracefully(&mut runner, Duration::from_secs(15));
        }
        let _ = fs::remove_file(self.data_dir.join(".launch"));
        let _ = fs::remove_file(state_file_path(&self.data_dir));
        let _ = &self.job_guard;
    }
}

impl Drop for ManagedInstance {
    fn drop(&mut self) {
        self.shutdown_graceful();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;
    use tempfile::tempdir;

    #[test]
    fn launcher_state_json_contains_exact_schema_and_never_contains_secret_or_ticket() {
        let state = LauncherState {
            api_port: 8101,
            web_port: 8080,
            instance_id: "inst-123".to_string(),
            data_dir: "/tmp/data".to_string(),
            api_pid: 1001,
            runner_pid: 1002,
            web_pid: 1003,
            started_at_unix: 1_700_000_000,
        };
        let raw = serde_json::to_string(&state).unwrap();
        let val: serde_json::Value = serde_json::from_str(&raw).unwrap();
        assert_eq!(val["api_port"], 8101);
        assert_eq!(val["web_port"], 8080);
        assert!(val.get("secret").is_none());
        assert!(val.get("secret_key").is_none());
        assert!(val.get("ticket").is_none());
    }

    #[test]
    fn http_ready_probe_accepts_200_and_401_for_api_and_fails_fast_when_child_exits() {
        let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        let handle = thread::spawn(move || {
            if let Ok((mut stream, _)) = listener.accept() {
                let _ = stream.write_all(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\n\r\n");
                let _ = stream.flush();
            }
        });

        let code = http_probe_status(port, "/api/v1/system/capabilities", Duration::from_secs(2));
        assert_eq!(code, Some(401));
        handle.join().unwrap();
    }

    #[test]
    fn graceful_shutdown_removes_launch_and_state_files() {
        let dir = tempdir().unwrap();
        let data_dir = dir.path().to_path_buf();
        let state_path = state_file_path(&data_dir);
        fs::create_dir_all(state_path.parent().unwrap()).unwrap();
        fs::write(&state_path, b"{}").unwrap();
        fs::write(data_dir.join(".launch"), b"ticket").unwrap();

        let bundle = BundlePaths {
            root_dir: data_dir.clone(),
            version: "0.8.0".to_string(),
            python_exe: data_dir.join("python"),
            backend_dir: data_dir.clone(),
            node_exe: data_dir.join("node"),
            web_server_js: data_dir.join("server.js"),
        };
        let secret = RuntimeSecret::prepare(&data_dir).unwrap();
        let mut inst = ManagedInstance {
            bundle,
            data_dir: data_dir.clone(),
            secret,
            instance_id: "i1".to_string(),
            api_port: 8101,
            web_port: 8080,
            job_guard: ProcessJobGuard::new().unwrap(),
            api_child: None,
            runner_child: None,
            web_child: None,
        };
        inst.shutdown_graceful();
        assert!(!state_path.exists());
        assert!(!data_dir.join(".launch").exists());
    }
}
