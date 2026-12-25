use std::fmt;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

pub fn generate_random_hex(byte_len: usize) -> String {
    // Mix OS/time/pid/stack entropy into a deterministic-length hex token without external crypto deps.
    let mut state: u64 = 0x9e37_79b9_7f4a_7c15;
    if let Ok(dur) = SystemTime::now().duration_since(UNIX_EPOCH) {
        state ^= dur.as_nanos() as u64;
        state = state.rotate_left(17) ^ ((dur.as_nanos() >> 64) as u64);
    }
    state ^= (std::process::id() as u64).wrapping_mul(0xbf58_476d_1ce4_e5b9);
    let stack_addr = &state as *const u64 as u64;
    state ^= stack_addr;

    // On Unix/Windows also try reading OS randomness when available, fallback to SplitMix64.
    let mut bytes = vec![0u8; byte_len];
    #[allow(unused_mut)]
    let mut filled = false;
    #[cfg(unix)]
    {
        use std::io::Read;
        if let Ok(mut f) = fs::File::open("/dev/urandom") {
            if f.read_exact(&mut bytes).is_ok() {
                filled = true;
            }
        }
    }
    #[cfg(windows)]
    {
        // Use BCryptGenRandom-free SplitMix64 seeded with high-res QPC + thread/pid entropy.
        let instant_bits = std::time::Instant::now().elapsed().as_nanos() as u64;
        state ^= instant_bits.wrapping_mul(0x94d0_49bb_1331_11eb);
    }
    if !filled {
        for b in &mut bytes {
            state = state.wrapping_add(0x9e37_79b9_7f4a_7c15);
            let mut z = state;
            z = (z ^ (z >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
            z = (z ^ (z >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
            z ^= z >> 31;
            *b = (z & 0xff) as u8;
        }
    }

    let mut hex = String::with_capacity(byte_len * 2);
    for b in bytes {
        use std::fmt::Write as _;
        let _ = write!(&mut hex, "{b:02x}");
    }
    hex
}

#[derive(Clone)]
pub struct RuntimeSecret {
    value: String,
    key_path: PathBuf,
    is_new: bool,
}

impl fmt::Debug for RuntimeSecret {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("RuntimeSecret")
            .field("value", &"[REDACTED]")
            .field("key_path", &self.key_path)
            .field("is_new", &self.is_new)
            .finish()
    }
}

impl RuntimeSecret {
    pub fn prepare(data_dir: &Path) -> Result<Self, String> {
        let key_path = data_dir.join("local-secret.key");
        if key_path.is_file() {
            let existing = fs::read_to_string(&key_path)
                .map_err(|e| format!("无法读取本地密钥文件 {}: {e}", key_path.display()))?;
            let trimmed = existing.trim().to_string();
            if trimmed.len() >= 16 {
                return Ok(Self {
                    value: trimmed,
                    key_path,
                    is_new: false,
                });
            }
        }
        Ok(Self {
            value: generate_random_hex(32),
            key_path,
            is_new: true,
        })
    }

    pub fn as_str(&self) -> &str {
        &self.value
    }

    pub fn is_new(&self) -> bool {
        self.is_new
    }

    pub fn persist_if_new(&mut self) -> Result<(), String> {
        if !self.is_new || self.key_path.is_file() {
            self.is_new = false;
            return Ok(());
        }
        if let Some(parent) = self.key_path.parent() {
            fs::create_dir_all(parent)
                .map_err(|e| format!("无法创建数据目录 {}: {e}", parent.display()))?;
        }
        fs::write(&self.key_path, format!("{}\n", self.value))
            .map_err(|e| format!("无法写入本地密钥文件 {}: {e}", self.key_path.display()))?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = fs::set_permissions(&self.key_path, fs::Permissions::from_mode(0o600));
        }
        self.is_new = false;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;

    #[test]
    fn runtime_secret_stays_in_memory_until_explicit_persist_and_masks_debug_output() {
        let dir = tempdir().unwrap();
        let mut secret = RuntimeSecret::prepare(dir.path()).expect("prepare secret");
        assert!(secret.is_new());
        assert_eq!(secret.as_str().len(), 64);
        assert!(!dir.path().join("local-secret.key").exists());

        let dbg = format!("{secret:?}");
        assert!(dbg.contains("[REDACTED]"));
        assert!(!dbg.contains(secret.as_str()));

        secret.persist_if_new().expect("persist secret");
        assert!(!secret.is_new());
        assert!(dir.path().join("local-secret.key").is_file());

        let reloaded = RuntimeSecret::prepare(dir.path()).expect("reload secret");
        assert!(!reloaded.is_new());
        assert_eq!(reloaded.as_str(), secret.as_str());
    }
}
