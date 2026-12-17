"""macOS 默认系统音频输出设备查询与切换（CoreAudio CLI helper 封装）。"""
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

from core.gateway.control import ControlError

REPO = Path(__file__).resolve().parents[6]
DEFAULT_DEV_BIN = REPO / "build-output" / "homebot-audio-dev"


class MacAudioError(ControlError):
    """Raised when macOS system audio output query/switch fails."""


def find_audio_dev_bin(bin_path: Optional[Path] = None) -> Optional[Path]:
    if bin_path is not None:
        return Path(bin_path)
    if sys.platform != "darwin":
        return None
    raw = str(os.environ.get("HOMEBOT_AUDIO_DEV_BIN") or "").strip()
    path = Path(raw) if raw else DEFAULT_DEV_BIN
    return path if path.is_file() else None


def _default_runner(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=5)


def list_output_devices(
    *,
    bin_path: Optional[Path] = None,
    runner: Optional[Callable[[list[str]], subprocess.CompletedProcess]] = None,
) -> list[dict]:
    """Return available macOS audio output devices, or [] on unsupported hosts."""
    exe = find_audio_dev_bin(bin_path)
    if exe is None:
        return []
    run = runner or _default_runner
    try:
        proc = run([str(exe), "--list"])
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    try:
        data = json.loads(proc.stdout or "[]")
    except ValueError:
        return []
    if not isinstance(data, list):
        return []
    out = []
    for item in data:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        out.append({
            "uid": str(item.get("uid") or item["name"]),
            "name": str(item["name"]),
            "channels": int(item.get("channels") or 2),
            "default": bool(item.get("default")),
            "virtual": bool(item.get("virtual")),
        })
    return out


def current_default_output(
    devices: Optional[list[dict]] = None,
    *,
    bin_path: Optional[Path] = None,
    runner: Optional[Callable[[list[str]], subprocess.CompletedProcess]] = None,
) -> Optional[dict]:
    items = list_output_devices(bin_path=bin_path, runner=runner) if devices is None else devices
    for item in items:
        if item.get("default"):
            return item
    return None


def set_default_output(
    target: str,
    *,
    bin_path: Optional[Path] = None,
    runner: Optional[Callable[[list[str]], subprocess.CompletedProcess]] = None,
) -> dict:
    """Switch macOS default audio output device by UID or name."""
    needle = str(target or "").strip()
    if not needle:
        raise MacAudioError("请先选择要切换的声音输出设备")
    exe = find_audio_dev_bin(bin_path)
    if exe is None:
        raise MacAudioError("本机缺少音频输出切换助手（homebot-audio-dev），请重启一次服务以自动编译")
    run = runner or _default_runner
    try:
        proc = run([str(exe), "--set", needle])
    except (OSError, subprocess.SubprocessError) as e:
        raise MacAudioError(f"切换系统声音输出失败：{e}") from None
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise MacAudioError(f"无法切换系统声音输出：{err or '未找到该设备'}")
    try:
        data = json.loads(proc.stdout or "{}")
    except ValueError:
        data = {}
    return {
        "uid": str(data.get("uid") or needle),
        "name": str(data.get("name") or needle),
        "channels": int(data.get("channels") or 2),
        "default": True,
        "virtual": bool(data.get("virtual")),
    }
