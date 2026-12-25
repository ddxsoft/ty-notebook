#!/usr/bin/env bash
set -euo pipefail

STAGE_DIR="${1:?stage dir required}"
OUTPUT_DIR="${2:?output dir required}"
VERSION="${3:?version required}"

PKG_ROOT="${OUTPUT_DIR}/TaiyiNotebook-${VERSION}-linux-x64"
rm -rf "${PKG_ROOT}"
mkdir -p "${PKG_ROOT}"

cp -a "${STAGE_DIR}/." "${PKG_ROOT}/"
chmod +x "${PKG_ROOT}/taiyi-notebook"

cat > "${PKG_ROOT}/install-desktop-entry.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")" && pwd)"
DESKTOP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "${DESKTOP_DIR}"
cat > "${DESKTOP_DIR}/taiyi-notebook.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Taiyi Notebook (太乙笔记)
Comment=Local-first AI Research & Writing Notebook
Exec="${APP_DIR}/taiyi-notebook"
Terminal=false
Categories=Office;Utility;
DESKTOP
echo "Installed desktop entry to ${DESKTOP_DIR}/taiyi-notebook.desktop"
EOF
chmod +x "${PKG_ROOT}/install-desktop-entry.sh"

TAR_PATH="${OUTPUT_DIR}/TaiyiNotebook-${VERSION}-linux-x64.tar.gz"
rm -f "${TAR_PATH}"
tar -C "${OUTPUT_DIR}" -czf "${TAR_PATH}" "$(basename "${PKG_ROOT}")"
echo "Created ${TAR_PATH}"
