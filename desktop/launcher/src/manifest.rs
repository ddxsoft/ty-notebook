use serde::{Deserialize, Serialize};
use std::fs;
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct BundleManifest {
    pub version: String,
    pub python_rel: String,
    pub backend_rel: String,
    pub node_rel: String,
    pub web_server_rel: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BundlePaths {
    pub root_dir: PathBuf,
    pub version: String,
    pub python_exe: PathBuf,
    pub backend_dir: PathBuf,
    pub node_exe: PathBuf,
    pub web_server_js: PathBuf,
}

impl BundlePaths {
    pub fn resolve(exe_dir: &Path) -> Result<Self, String> {
        let candidates = [
            exe_dir.to_path_buf(),
            exe_dir.join("..").join("Resources"),
        ];

        for root in candidates {
            let manifest_path = root.join("bundle-manifest.json");
            if manifest_path.is_file() {
                return Self::from_manifest_file(&root, &manifest_path);
            }
        }

        Err(format!(
            "未找到 bundle-manifest.json（搜索目录：{}）。请确认安装包文件完整。",
            exe_dir.display()
        ))
    }

    pub fn from_manifest_file(root_dir: &Path, manifest_path: &Path) -> Result<Self, String> {
        let raw = fs::read_to_string(manifest_path)
            .map_err(|e| format!("无法读取 bundle-manifest.json: {e}"))?;
        let manifest: BundleManifest = serde_json::from_str(&raw)
            .map_err(|e| format!("bundle-manifest.json 格式错误: {e}"))?;

        let python_exe = root_dir.join(&manifest.python_rel);
        let backend_dir = root_dir.join(&manifest.backend_rel);
        let node_exe = root_dir.join(&manifest.node_rel);
        let web_server_js = root_dir.join(&manifest.web_server_rel);

        if !python_exe.is_file() {
            return Err(format!("缺少内嵌 Python 运行时：{}", python_exe.display()));
        }
        if !backend_dir.is_dir() {
            return Err(format!("缺少后端目录：{}", backend_dir.display()));
        }
        if !node_exe.is_file() {
            return Err(format!("缺少内嵌 Node 运行时：{}", node_exe.display()));
        }
        if !web_server_js.is_file() {
            return Err(format!("缺少前端服务入口：{}", web_server_js.display()));
        }

        Ok(Self {
            root_dir: root_dir.to_path_buf(),
            version: manifest.version,
            python_exe,
            backend_dir,
            node_exe,
            web_server_js,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;

    #[test]
    fn bundle_manifest_resolves_all_four_runtime_paths_and_rejects_missing_files() {
        let dir = tempdir().unwrap();
        let root = dir.path();

        fs::create_dir_all(root.join("runtime/python")).unwrap();
        fs::create_dir_all(root.join("runtime/backend")).unwrap();
        fs::create_dir_all(root.join("runtime/node")).unwrap();
        fs::create_dir_all(root.join("runtime/web")).unwrap();
        fs::write(root.join("runtime/python/python.exe"), b"py").unwrap();
        fs::write(root.join("runtime/node/node.exe"), b"node").unwrap();
        fs::write(root.join("runtime/web/server.js"), b"js").unwrap();

        let manifest = BundleManifest {
            version: "0.8.0".to_string(),
            python_rel: "runtime/python/python.exe".to_string(),
            backend_rel: "runtime/backend".to_string(),
            node_rel: "runtime/node/node.exe".to_string(),
            web_server_rel: "runtime/web/server.js".to_string(),
        };
        fs::write(
            root.join("bundle-manifest.json"),
            serde_json::to_string_pretty(&manifest).unwrap(),
        )
        .unwrap();

        let resolved = BundlePaths::resolve(root).expect("manifest should resolve");
        assert_eq!(resolved.version, "0.8.0");
        assert_eq!(resolved.python_exe, root.join("runtime/python/python.exe"));
        assert_eq!(resolved.backend_dir, root.join("runtime/backend"));
        assert_eq!(resolved.node_exe, root.join("runtime/node/node.exe"));
        assert_eq!(resolved.web_server_js, root.join("runtime/web/server.js"));

        fs::remove_file(root.join("runtime/web/server.js")).unwrap();
        let err = BundlePaths::resolve(root).expect_err("missing server.js must fail");
        assert!(err.contains("缺少前端服务入口"));
    }
}
