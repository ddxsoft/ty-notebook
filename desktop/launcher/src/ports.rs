use std::net::TcpListener;

pub fn allocate_loopback_port(preferred: u16, exclude: Option<u16>) -> Result<u16, String> {
    if preferred > 0 && exclude != Some(preferred) {
        if let Ok(listener) = TcpListener::bind(("127.0.0.1", preferred)) {
            let port = listener
                .local_addr()
                .map_err(|e| format!("获取监听端口失败: {e}"))?
                .port();
            drop(listener);
            return Ok(port);
        }
    }

    for _ in 0..32 {
        let listener = TcpListener::bind(("127.0.0.1", 0))
            .map_err(|e| format!("无法分配本机回环端口: {e}"))?;
        let port = listener
            .local_addr()
            .map_err(|e| format!("获取动态回环端口失败: {e}"))?
            .port();
        drop(listener);
        if exclude != Some(port) {
            return Ok(port);
        }
    }

    Err("无法分配可用的本机回环端口，请检查防火墙或本地端口占用。".to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn allocate_loopback_port_falls_back_when_preferred_port_busy() {
        let occupied = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let busy_port = occupied.local_addr().unwrap().port();

        let allocated = allocate_loopback_port(busy_port, None).expect("fallback port");
        assert_ne!(allocated, busy_port);
        assert!(allocated > 0);

        let distinct = allocate_loopback_port(allocated, Some(allocated)).expect("distinct port");
        assert_ne!(distinct, allocated);
        drop(occupied);
    }
}
