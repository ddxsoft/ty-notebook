fn main() {
    #[cfg(windows)]
    {
        let icon_path = std::path::Path::new("../assets/icon.ico");
        if icon_path.is_file() {
            println!("cargo:rerun-if-changed=../assets/icon.ico");
            let mut res = winresource::WindowsResource::new();
            res.set_icon("../assets/icon.ico");
            res.set("ProductName", "Taiyi Notebook");
            res.set("FileDescription", "Taiyi Notebook Desktop Launcher");
            if let Err(err) = res.compile() {
                println!("cargo:warning=failed to embed Windows icon resource: {err}");
            }
        }
    }
}
