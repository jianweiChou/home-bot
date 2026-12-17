#!/bin/bash
# 编译 macOS 无线音频采集 helper：~/Applications/HomeBotAudio.app
# 独立 .app bundle 带 NSMicrophoneUsageDescription 与签名，以便 LaunchServices 弹出一次麦克风授权并持久化到 TCC。
set -euo pipefail

TOOLS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
SRC="$TOOLS_DIR/audio_capture.swift"
DEV_SRC="$TOOLS_DIR/audio_device.c"
APP="${HOMEBOT_AUDIO_APP:-$HOME/Applications/HomeBotAudio.app}"
BIN="$APP/Contents/MacOS/homebot-audio"
DEV_BIN="${HOMEBOT_AUDIO_DEV_BIN:-$TOOLS_DIR/../build-output/homebot-audio-dev}"

[ "$(uname -s)" = Darwin ] || { echo "仅支持 macOS" >&2; exit 1; }
[ -f "$SRC" ] || { echo "未找到源码：$SRC" >&2; exit 1; }

if [ -f "$DEV_SRC" ] && { [ ! -x "$DEV_BIN" ] || [ "$DEV_SRC" -nt "$DEV_BIN" ]; }; then
  command -v clang >/dev/null 2>&1 || { echo "未找到 clang，请安装 Xcode Command Line Tools" >&2; exit 1; }
  mkdir -p "$(dirname "$DEV_BIN")"
  clang -O2 -Wall -framework CoreAudio -framework CoreFoundation -o "$DEV_BIN" "$DEV_SRC"
fi

if [ -x "$BIN" ] && [ "$BIN" -nt "$SRC" ] && [ -f "$APP/Contents/Info.plist" ]; then
  echo "$APP"
  exit 0
fi

command -v swiftc >/dev/null 2>&1 || { echo "未找到 swiftc，请安装 Xcode Command Line Tools" >&2; exit 1; }

mkdir -p "$APP/Contents/MacOS"
swiftc -O -o "$BIN" "$SRC"

cat > "$APP/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>com.homebot.audio</string>
  <key>CFBundleName</key><string>HomeBotAudio</string>
  <key>CFBundleDisplayName</key><string>HomeBot 音频采集</string>
  <key>CFBundleExecutable</key><string>homebot-audio</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSUIElement</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>HomeBot 需要采集虚拟声卡（如 BlackHole 2ch）或音频输入设备，并通过局域网无线推送到小米音箱。</string>
</dict>
</plist>
EOF

codesign --force --sign - "$APP" >/dev/null 2>&1 || true
echo "$APP"
