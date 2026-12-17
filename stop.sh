#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd -P)"
CONFIG="$ROOT/xiaozhi-esp32-server/main/xiaozhi-server/data/.config.yaml"
DOMAIN="gui/$(id -u)"

config_value() {
  [ -f "$CONFIG" ] || return 0
  sed -n "s/^[[:space:]]*$1:[[:space:]]*//p" "$CONFIG" | head -n 1 | sed 's/[[:space:]]#.*//; s/^["'\'']//; s/["'\'']$//'
}

HTTP_PORT="$(config_value http_port)"
HTTP_PORT="${HTTP_PORT:-8003}"
WS_PORT="$(config_value port)"
WS_PORT="${WS_PORT:-8000}"

for LABEL in "com.homebot.backend" "com.zongzhu.backend"; do
  PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
  # 若服务是由 tools/autostart.sh (launchd) 托管启动，先卸载它以防 KeepAlive 自动拉起
  if [ "$(uname -s)" = "Darwin" ] && command -v launchctl >/dev/null 2>&1 && [ -f "$PLIST" ]; then
    OWNER="$(/usr/libexec/PlistBuddy -c 'Print :ProgramArguments:1' "$PLIST" 2>/dev/null || true)"
    if [ "$OWNER" = "$ROOT" ] && launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then
      echo "[INFO] 检测到由 tools/autostart.sh 托管的服务 ($LABEL)，正在停止..."
      launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
      sleep 1
    fi
  fi
done

find_pids() {
  {
    lsof -nP -ti tcp:"$HTTP_PORT" -sTCP:LISTEN 2>/dev/null || true
    lsof -nP -ti tcp:"$WS_PORT" -sTCP:LISTEN 2>/dev/null || true
  } | awk 'NF && !seen[$0]++'
}

PIDS="$(find_pids)"
if [ -z "$PIDS" ]; then
  echo "[INFO] 端口 $WS_PORT / $HTTP_PORT 上未发现运行中的服务。"
  exit 0
fi

for PID in $PIDS; do
  echo "[INFO] 正在停止服务进程 PID $PID..."
  kill "$PID" 2>/dev/null || true
done

for _ in $(seq 1 10); do
  REMAINING="$(find_pids)"
  if [ -z "$REMAINING" ]; then
    echo "[OK] 服务已停止（端口 $WS_PORT / $HTTP_PORT 已释放）。"
    exit 0
  fi
  sleep 0.5
done

REMAINING="$(find_pids)"
if [ -n "$REMAINING" ]; then
  for PID in $REMAINING; do
    echo "[INFO] 进程未在预期时间内退出，强制停止 PID $PID..."
    kill -9 "$PID" 2>/dev/null || true
  done
  sleep 0.5
fi

if [ -n "$(find_pids)" ]; then
  echo "[ERROR] 仍有进程占用端口 $WS_PORT / $HTTP_PORT，请手动检查。" >&2
  exit 1
fi

echo "[OK] 服务已停止（端口 $WS_PORT / $HTTP_PORT 已释放）。"
