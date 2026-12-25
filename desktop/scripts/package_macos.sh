#!/usr/bin/env bash
set -euo pipefail

STAGE_DIR="${1:?stage dir required}"
OUTPUT_DIR="${2:?output dir required}"
VERSION="${3:?version required}"
ARCH="$(uname -m)"

APP_DIR="${OUTPUT_DIR}/TaiyiNotebook.app"
rm -rf "${APP_DIR}"
mkdir -p "${APP_DIR}/Contents/MacOS" "${APP_DIR}/Contents/Resources"

cp "${STAGE_DIR}/taiyi-notebook" "${APP_DIR}/Contents/MacOS/taiyi-notebook"
chmod +x "${APP_DIR}/Contents/MacOS/taiyi-notebook"
cp -R "${STAGE_DIR}/runtime" "${APP_DIR}/Contents/Resources/runtime"
cp "${STAGE_DIR}/bundle-manifest.json" "${APP_DIR}/Contents/Resources/bundle-manifest.json"

cat > "${APP_DIR}/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>zh_CN</string>
  <key>CFBundleExecutable</key>
  <string>taiyi-notebook</string>
  <key>CFBundleIdentifier</key>
  <string>com.taiyi.notebook</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>TaiyiNotebook</string>
  <key>CFBundleDisplayName</key>
  <string>太乙笔记</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>${VERSION}</string>
  <key>CFBundleVersion</key>
  <string>${VERSION}</string>
  <key>LSUIElement</key>
  <true/>
  <key>NSHighResolutionCapable</key>
  <true/>
</dict>
</plist>
EOF

DMG_PATH="${OUTPUT_DIR}/TaiyiNotebook-${VERSION}-macos-${ARCH}.dmg"
rm -f "${DMG_PATH}"
hdiutil create -volname "TaiyiNotebook" -srcfolder "${APP_DIR}" -ov -format UDZO "${DMG_PATH}"
echo "Created ${DMG_PATH}"
