use crate::secret::generate_random_hex;
use serde::{Deserialize, Serialize};
use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::time::Duration;

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum ControlCommand {
    OpenBrowser,
    Stop,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct ControlFileRecord {
    port: u16,
    token: String,
    pid: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct ControlRequest {
    token: String,
    command: ControlCommand,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ControlReply {
    pub ok: bool,
    pub message: String,
}

pub fn control_file_path(data_dir: &Path) -> PathBuf {
    data_dir.join("files").join("logs").join("launcher-control.json")
}

pub struct InstanceControlServer {
    listener: TcpListener,
    token: String,
    control_path: PathBuf,
}

impl InstanceControlServer {
    pub fn bind(data_dir: &Path) -> Result<Self, String> {
        let control_path = control_file_path(data_dir);
        if let Some(parent) = control_path.parent() {
            fs::create_dir_all(parent)
                .map_err(|e| format!("无法创建控制日志目录 {}: {e}", parent.display()))?;
        }

        let listener = TcpListener::bind(("127.0.0.1", 0))
            .map_err(|e| format!("无法绑定单实例控制监听端口: {e}"))?;
        listener
            .set_nonblocking(true)
            .map_err(|e| format!("设置单实例监听非阻塞失败: {e}"))?;
        let port = listener
            .local_addr()
            .map_err(|e| format!("获取单实例控制端口失败: {e}"))?
            .port();
        let token = generate_random_hex(24);
        let record = ControlFileRecord {
            port,
            token: token.clone(),
            pid: std::process::id(),
        };
        let raw = serde_json::to_string(&record)
            .map_err(|e| format!("序列化单实例控制文件失败: {e}"))?;
        fs::write(&control_path, raw)
            .map_err(|e| format!("写入单实例控制文件失败: {e}"))?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = fs::set_permissions(&control_path, fs::Permissions::from_mode(0o600));
        }

        Ok(Self {
            listener,
            token,
            control_path,
        })
    }

    pub fn try_accept_command(&self) -> Option<ControlCommand> {
        let (mut stream, _) = match self.listener.accept() {
            Ok(pair) => pair,
            Err(_) => return None,
        };
        let _ = stream.set_nonblocking(false);
        let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
        let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));

        let mut line = String::new();
        let mut reader = BufReader::new(&stream);
        if reader.read_line(&mut line).is_err() {
            return None;
        }
        let req: ControlRequest = match serde_json::from_str(line.trim()) {
            Ok(r) => r,
            Err(_) => {
                let _ = write_reply(&mut stream, false, "invalid_request");
                return None;
            }
        };
        if req.token != self.token {
            let _ = write_reply(&mut stream, false, "unauthorized");
            return None;
        }
        let _ = write_reply(&mut stream, true, "accepted");
        Some(req.command)
    }

    pub fn port(&self) -> u16 {
        self.listener.local_addr().map(|a| a.port()).unwrap_or(0)
    }
}

impl Drop for InstanceControlServer {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.control_path);
    }
}

fn write_reply(stream: &mut TcpStream, ok: bool, message: &str) -> std::io::Result<()> {
    let reply = ControlReply {
        ok,
        message: message.to_string(),
    };
    let line = serde_json::to_string(&reply).unwrap_or_else(|_| "{\"ok\":false,\"message\":\"err\"}".to_string());
    writeln!(stream, "{line}")?;
    stream.flush()
}

pub fn send_control_command(
    data_dir: &Path,
    command: ControlCommand,
) -> Result<Option<ControlReply>, String> {
    let control_path = control_file_path(data_dir);
    let raw = match fs::read_to_string(&control_path) {
        Ok(s) => s,
        Err(_) => return Ok(None),
    };
    let record: ControlFileRecord = match serde_json::from_str(&raw) {
        Ok(r) => r,
        Err(_) => {
            let _ = fs::remove_file(&control_path);
            return Ok(None);
        }
    };
    send_raw_control(record.port, &record.token, command, Some(&control_path))
}

fn send_raw_control(
    port: u16,
    token: &str,
    command: ControlCommand,
    stale_file: Option<&Path>,
) -> Result<Option<ControlReply>, String> {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let mut stream = match TcpStream::connect_timeout(&addr, Duration::from_millis(600)) {
        Ok(s) => s,
        Err(_) => {
            if let Some(p) = stale_file {
                let _ = fs::remove_file(p);
            }
            return Ok(None);
        }
    };
    let _ = stream.set_read_timeout(Some(Duration::from_secs(3)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));

    let req = ControlRequest {
        token: token.to_string(),
        command,
    };
    let payload = serde_json::to_string(&req)
        .map_err(|e| format!("序列化控制命令失败: {e}"))?;
    writeln!(stream, "{payload}")
        .map_err(|e| format!("发送单实例控制命令失败: {e}"))?;
    stream
        .flush()
        .map_err(|e| format!("刷新单实例控制连接失败: {e}"))?;

    let mut line = String::new();
    let mut reader = BufReader::new(&stream);
    reader
        .read_line(&mut line)
        .map_err(|e| format!("读取单实例控制响应失败: {e}"))?;
    let reply: ControlReply = serde_json::from_str(line.trim())
        .map_err(|e| format!("解析单实例控制响应失败: {e}"))?;
    Ok(Some(reply))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::thread;
    use tempfile::tempdir;

    #[test]
    fn ipc_server_accepts_open_browser_and_stop_and_rejects_wrong_token() {
        let dir = tempdir().unwrap();
        let server = InstanceControlServer::bind(dir.path()).expect("bind ipc");
        let port = server.port();

        let data_dir = dir.path().to_path_buf();
        let client_handle = thread::spawn(move || {
            let bad = send_raw_control(port, "wrong-token", ControlCommand::OpenBrowser, None)
                .expect("wrong token returns reply")
                .expect("server is alive");
            assert!(!bad.ok);

            let ok1 = send_control_command(&data_dir, ControlCommand::OpenBrowser)
                .expect("open browser")
                .expect("reply");
            assert!(ok1.ok);

            let ok2 = send_control_command(&data_dir, ControlCommand::Stop)
                .expect("stop")
                .expect("reply");
            assert!(ok2.ok);
        });

        let mut received = Vec::new();
        for _ in 0..100 {
            if let Some(cmd) = server.try_accept_command() {
                received.push(cmd);
                if received.len() == 2 {
                    break;
                }
            }
            thread::sleep(Duration::from_millis(10));
        }
        client_handle.join().unwrap();
        assert_eq!(received, vec![ControlCommand::OpenBrowser, ControlCommand::Stop]);
    }

    #[test]
    fn ipc_recovers_from_stale_control_file_with_dead_port() {
        let dir = tempdir().unwrap();
        let path = control_file_path(dir.path());
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        // Bind and immediately release an ephemeral port so nothing is listening.
        let dead_port = TcpListener::bind(("127.0.0.1", 0))
            .unwrap()
            .local_addr()
            .unwrap()
            .port();
        let stale = ControlFileRecord {
            port: dead_port,
            token: "stale".to_string(),
            pid: 999999,
        };
        fs::write(&path, serde_json::to_string(&stale).unwrap()).unwrap();

        let reply = send_control_command(dir.path(), ControlCommand::OpenBrowser)
            .expect("stale check should not error");
        assert!(reply.is_none());
        assert!(!path.exists(), "stale control file should be cleaned up");
    }
}
