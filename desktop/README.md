# 太乙笔记桌面版（v0.8.0 桌面发行版）

太乙笔记桌面版采用**纯 Rust 轻量无窗口启动器 + 系统托盘 + 内嵌独立运行时（Python 3.12 + Next.js standalone）**架构，无需预装 Python、Node.js、Docker 或数据库，双击即可在本机回环地址启动并自动打开系统默认浏览器。

## 1. 分发形态

| 平台 | 产物 | 说明 |
| --- | --- | --- |
| Windows x64（安装版） | `TaiyiNotebook-0.8.0-windows-x64-setup.exe` | 每用户安装（无需管理员权限）至 `%LOCALAPPDATA%\Programs\TaiyiNotebook`；卸载绝不删除用户数据目录。 |
| Windows x64（便携版） | `TaiyiNotebook-0.8.0-windows-x64-portable.zip` | 含 `portable.flag`，解压即用；所有配置与数据保存在解压目录内，**不写入宿主机 `%LOCALAPPDATA%`**。 |
| macOS（打包脚本） | `TaiyiNotebook-0.8.0-macos-<arch>.dmg` | 菜单栏驻留应用（`LSUIElement=true`），数据目录 `~/Library/Application Support/TaiyiNotebook/data`。 |
| Linux（打包脚本） | `TaiyiNotebook-0.8.0-linux-x64.tar.gz` | 附带 `install-desktop-entry.sh`，数据目录 `~/.local/share/taiyi-notebook/data`。 |

## 2. 安装目录与数据目录分离

- **标准安装模式**：
  - Windows：`%LOCALAPPDATA%\TaiyiNotebook\data`
  - macOS：`~/Library/Application Support/TaiyiNotebook/data`
  - Linux：`~/.local/share/taiyi-notebook/data`
  - 可在系统托盘菜单使用 **「切换数据目录…」** 与 **「开机自动启动」**。
- **便携模式（`portable.flag`）**：
  - 配置与数据固定在 `<程序目录>/launcher-config.json` 与 `<程序目录>/data`，完全隔离宿主机环境；托盘自动禁用目录切换与开机自启。

## 3. 备份恢复与安全升级

- **在线备份**：在 Web 界面右上角「设置 → 运行与维护」一键创建并校验备份快照（保存在 `<DataDir>/backups/`）。
- **托盘一键恢复**：右键系统托盘图标 → **「从备份恢复…」**，依次选择备份目录与全新空目录，启动器将自动优雅停机、校验恢复并冻结未决付费任务（不会自动重发计费请求）。
- **命令行恢复 / 自动化**：
  ```powershell
  .\TaiyiNotebook.exe --headless --no-browser
  .\TaiyiNotebook.exe --stop
  .\TaiyiNotebook.exe --restore "<备份目录>" --target-dir "<全新空目录>"
  ```
- **跨版本安全升级**：当检测到旧版本本地数据库时，启动器会弹窗确认，并先自动完成全量备份与完整性校验，校验通过后才执行数据库迁移；若备份或校验失败，原数据库不会被修改。

## 4. 轻量核心与可选能力

- **离线 PDF 导出**：自动探测并复用本机已安装的 Microsoft Edge / Google Chrome / Chromium（支持环境变量 `TY_PDF_BROWSER_PATH` 覆盖），无需额外打包 300 MB 浏览器；保留离线 KaTeX 公式与 SSRF 路由拦截。
- **云端 TTS 播客 + 按需 FFmpeg**：在「设置 → 模型与开关 → 语音与播客」配置 OpenAI 兼容云端 TTS（如 `TTS_SERVICE=openai/tts-1`、`TTS_BASE_URL`、`TTS_API_KEY`）。
  - 未安装 FFmpeg 时，自动请求 WAV 并用标准库无损拼接输出 `.wav`；
  - 可在「设置 → 运行与维护」或播客页一键下载托管 FFmpeg（安装到 `<DataDir>/tools/ffmpeg/`，支持自定义 HTTPS 镜像地址）以启用 `.mp3` 压缩合并。

## 5. 首次运行安全提示（SmartScreen / Gatekeeper）

开源未签名安装包首次运行时，Windows Defender SmartScreen 或 macOS Gatekeeper 可能弹出未知发布者提示；可核对同目录 `SHA256SUMS.txt` 后在提示框中选择「仍要运行」或右键「打开」。

## 6. 开发者本地打包命令

```powershell
# 需已安装 Python 3.12 + uv、Node.js 22、Rust 工具链（Windows 需 VS BuildTools；可选 Inno Setup 6 iscc）
ty_backend\.venv\Scripts\python.exe desktop\scripts\build_desktop.py --platform windows
```
