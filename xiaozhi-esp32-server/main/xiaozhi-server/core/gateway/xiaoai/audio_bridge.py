"""Mac 端低延迟无线音频推流桥接（阶段 1：单箱 UDP `XAUD` 协议）。

通过本机 ffmpeg（AVFoundation）捕获虚拟声卡（如 BlackHole 2ch）或系统音频输入，
转为 48 kHz 单声道 16-bit PCM（每帧 10 ms / 960 bytes），经 UDP 推送给音箱端
`client` 的 `UdpAudioManager`；音箱进入语音唤醒或 TTS 播报时自动让路挂起，待机后自动恢复。
"""
import asyncio
from collections import deque
import json
import os
import re
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

from config.logger import setup_logging
from core.gateway import settings as page_settings
from core.gateway.control import ControlError
from core.gateway.xiaoai import mac_audio
from core.gateway.xiaoai.protocol import ClientError

TAG = __name__
logger = setup_logging()

MAGIC = b"XAUD"
PROTOCOL_VERSION = 1
HEADER_STRUCT = struct.Struct("<4sBBBBIII")

FLAG_AUDIO = 0x01
FLAG_REGISTER = 0x02
FLAG_MUTE = 0x04

DEFAULT_UDP_PORT = 4400
SAMPLE_RATE = 48000
CHANNELS = 1
BITS_PER_SAMPLE = 16
FRAME_MS = 10
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000  # 480
FRAME_BYTES = FRAME_SAMPLES * CHANNELS * (BITS_PER_SAMPLE // 8)  # 960
BUFFER_SAMPLES = FRAME_SAMPLES * 5  # 2400 (~50 ms ALSA buffer，看视频低延迟默认)
PREBUFFER_FRAMES = 5
MAX_BUFFER_FRAMES = 12
SILENT_ALERT_FRAMES = 300  # 连续 3 秒全 0 帧告警

LATENCY_PRESETS = {
    "low": {
        "label": "看视频低延迟（约 120 ms）",
        "buffer_samples": FRAME_SAMPLES * 5,   # 2400 (50 ms)
        "prebuffer_frames": 5,                 # 50 ms
        "max_buffer_frames": 12,               # 120 ms
    },
    "balanced": {
        "label": "均衡模式（约 180 ms）",
        "buffer_samples": FRAME_SAMPLES * 9,   # 4320 (90 ms)
        "prebuffer_frames": 8,                 # 80 ms
        "max_buffer_frames": 18,               # 180 ms
    },
    "stable": {
        "label": "抗抖动听歌（约 340 ms）",
        "buffer_samples": FRAME_SAMPLES * 20,  # 9600 (200 ms)
        "prebuffer_frames": 14,                # 140 ms
        "max_buffer_frames": 32,               # 320 ms
    },
}
DEFAULT_LATENCY_MODE = "low"
SETTINGS_KEY = "audio_bridge_settings"


def _clamp_step(val, lo: int, hi: int, default: int, step: int = 10) -> int:
    try:
        num = int(round(float(val)))
    except (TypeError, ValueError):
        return default
    num = max(lo, min(hi, num))
    if step > 1:
        num = ((num + step // 2) // step) * step
        num = max(lo, min(hi, num))
    return num


def resolve_latency_preset(mode: str = "") -> tuple[str, dict]:
    key = str(mode or "").strip().lower()
    if key in LATENCY_PRESETS:
        return key, LATENCY_PRESETS[key]
    return DEFAULT_LATENCY_MODE, LATENCY_PRESETS[DEFAULT_LATENCY_MODE]


def normalize_settings(raw: Optional[dict], base: Optional[dict] = None) -> dict:
    """Validate and normalize persisted audio_bridge settings."""
    prev = dict(base or {})
    src = dict(raw or {})
    merged = {**prev, **src}

    mode = str(merged.get("latency_mode") or DEFAULT_LATENCY_MODE).strip().lower()
    if mode not in (*LATENCY_PRESETS, "custom"):
        mode = DEFAULT_LATENCY_MODE

    if mode in LATENCY_PRESETS and any(k in src for k in ("prebuffer_ms", "buffer_ms", "max_buffer_ms")):
        # Check if numeric values differ from the named preset -> switch to custom
        preset = LATENCY_PRESETS[mode]
        p_pre = preset["prebuffer_frames"] * FRAME_MS
        p_buf = preset["buffer_samples"] * 1000 // SAMPLE_RATE
        p_max = preset["max_buffer_frames"] * FRAME_MS
        if (
            ("prebuffer_ms" in src and _clamp_step(src["prebuffer_ms"], 20, 300, p_pre) != p_pre)
            or ("buffer_ms" in src and _clamp_step(src["buffer_ms"], 30, 300, p_buf) != p_buf)
            or ("max_buffer_ms" in src and _clamp_step(src["max_buffer_ms"], 60, 500, p_max) != p_max)
        ):
            mode = "custom"

    if mode in LATENCY_PRESETS:
        preset = LATENCY_PRESETS[mode]
        prebuffer_ms = preset["prebuffer_frames"] * FRAME_MS
        buffer_ms = preset["buffer_samples"] * 1000 // SAMPLE_RATE
        max_buffer_ms = preset["max_buffer_frames"] * FRAME_MS
    else:
        default_preset = LATENCY_PRESETS[DEFAULT_LATENCY_MODE]
        prebuffer_ms = _clamp_step(merged.get("prebuffer_ms"), 20, 300, default_preset["prebuffer_frames"] * FRAME_MS)
        buffer_ms = _clamp_step(merged.get("buffer_ms"), 30, 300, default_preset["buffer_samples"] * 1000 // SAMPLE_RATE)
        max_buffer_ms = _clamp_step(merged.get("max_buffer_ms"), 60, 500, default_preset["max_buffer_frames"] * FRAME_MS)
        max_buffer_ms = max(prebuffer_ms + 30, min(500, max_buffer_ms))

    extra_delay_ms = _clamp_step(merged.get("extra_delay_ms"), 0, 500, 0)
    auto_switch = bool(merged.get("auto_switch_output", True))
    source = str(merged.get("source") or "").strip()

    return {
        "source": source,
        "latency_mode": mode,
        "prebuffer_ms": prebuffer_ms,
        "buffer_ms": buffer_ms,
        "max_buffer_ms": max_buffer_ms,
        "extra_delay_ms": extra_delay_ms,
        "auto_switch_output": auto_switch,
    }


def load_settings() -> dict:
    saved = page_settings.get(SETTINGS_KEY)
    return normalize_settings(saved if isinstance(saved, dict) else {})


def save_settings(patch: dict) -> dict:
    current = load_settings()
    updated = normalize_settings(patch, base=current)
    page_settings.put(SETTINGS_KEY, updated)
    return updated

_SILENT_CAPTURE_WARNING = (
    "采集到的音频连续静音（全为 0）：请确认 Mac 系统声音输出已选「BlackHole 2ch」、"
    "当前正在播放声音，且「系统设置 → 隐私与安全性 → 麦克风」已允许「HomeBot 音频采集」"
)

_AVF_AUDIO_HEADER = re.compile(r"AVFoundation audio devices:", re.I)
_AVF_DEVICE_LINE = re.compile(r"\[(\d+)\]\s+(.+?)\s*$")
_AVF_UID_SUFFIX = re.compile(r"\s+\[uid:[^\]]+\]$")


class AudioBridgeError(ControlError):
    """Raised when audio bridge configuration or startup fails."""


def pack_packet(
    flags: int,
    channels: int,
    session_token: int,
    seq: int,
    timestamp_ms: int,
    payload: bytes = b"",
) -> bytes:
    """Pack a 20-byte XAUD header + PCM payload."""
    header = HEADER_STRUCT.pack(
        MAGIC,
        PROTOCOL_VERSION,
        flags & 0xFF,
        channels & 0xFF,
        0,
        session_token & 0xFFFFFFFF,
        seq & 0xFFFFFFFF,
        timestamp_ms & 0xFFFFFFFF,
    )
    return header + payload


def unpack_packet(data: bytes) -> Optional[dict]:
    """Unpack an XAUD packet; returns None on invalid header or version."""
    if len(data) < HEADER_STRUCT.size:
        return None
    magic, ver, flags, channels, _res, token, seq, ts_ms = HEADER_STRUCT.unpack_from(data, 0)
    if magic != MAGIC or ver != PROTOCOL_VERSION:
        return None
    return {
        "flags": flags,
        "channels": channels,
        "session_token": token,
        "seq": seq,
        "timestamp_ms": ts_ms,
        "payload": data[HEADER_STRUCT.size:],
    }


def parse_avfoundation_audio_devices(stderr_text: str) -> list[dict]:
    """Parse `ffmpeg -f avfoundation -list_devices true -i ""` audio devices."""
    devices = []
    in_audio = False
    for raw_line in (stderr_text or "").splitlines():
        if _AVF_AUDIO_HEADER.search(raw_line):
            in_audio = True
            continue
        if not in_audio:
            continue
        if "AVFoundation video devices:" in raw_line or raw_line.strip().startswith("[in#"):
            break
        match = _AVF_DEVICE_LINE.search(raw_line)
        if not match:
            continue
        idx, name = match.group(1), _AVF_UID_SUFFIX.sub("", match.group(2)).strip()
        lower = name.lower()
        devices.append({
            "index": idx,
            "name": name,
            "virtual": "blackhole" in lower or "loopback" in lower or "soundflower" in lower,
        })
    return devices


def find_ffmpeg() -> Optional[str]:
    return shutil.which("ffmpeg")


def find_audio_app() -> Optional[Path]:
    """Locate compiled macOS HomeBotAudio.app bundle if available."""
    raw = str(os.environ.get("HOMEBOT_AUDIO_APP") or "").strip()
    app = Path(raw) if raw else (Path.home() / "Applications" / "HomeBotAudio.app")
    exe = app / "Contents" / "MacOS" / "homebot-audio"
    return app if exe.is_file() else None


def should_use_audio_app(*, ffmpeg_bin: Optional[str]) -> Optional[Path]:
    if ffmpeg_bin is not None or sys.platform != "darwin":
        return None
    if str(os.environ.get("HOMEBOT_AUDIO_CAPTURE") or "").strip().lower() == "ffmpeg":
        return None
    return find_audio_app()


def chunk_peak(chunk: bytes) -> int:
    """Return peak absolute sample amplitude of a signed 16-bit little-endian PCM chunk."""
    usable = len(chunk) - (len(chunk) % 2)
    if usable <= 0:
        return 0
    samples = memoryview(chunk[:usable]).cast("h")
    hi = max(samples)
    lo = min(samples)
    return hi if hi >= -lo else -lo


def list_audio_devices(ffmpeg_bin: Optional[str] = None) -> tuple[bool, list[dict]]:
    """Return (ffmpeg_ok, [{"index", "name", "virtual"}, ...])."""
    exe = ffmpeg_bin or find_ffmpeg()
    if not exe:
        return False, []
    try:
        proc = subprocess.run(
            [exe, "-f", "avfoundation", "-list_devices", "true", "-i", ""],
            capture_output=True,
            text=True,
            timeout=5,
        )
        output = (proc.stderr or "") + "\n" + (proc.stdout or "")
    except (OSError, subprocess.SubprocessError):
        return True, []
    return True, parse_avfoundation_audio_devices(output)


def pick_source_device(devices: list[dict], requested: str = "") -> Optional[dict]:
    req = str(requested or "").strip()
    if req:
        for dev in devices:
            if dev["index"] == req or dev["name"].lower() == req.lower():
                return dev
        return None
    for dev in devices:
        if dev.get("virtual"):
            return dev
    return devices[0] if devices else None


class _UdpProtocol(asyncio.DatagramProtocol):
    def __init__(self, manager: "AudioBridgeManager"):
        self.manager = manager

    def datagram_received(self, data: bytes, addr):
        pkt = unpack_packet(data)
        if not pkt or pkt["flags"] != FLAG_REGISTER:
            return
        self.manager.on_register(pkt["session_token"], addr)


def _speaker_is_busy(speaker) -> bool:
    if speaker is None:
        return False
    if getattr(speaker, "state", "idle") != "idle":
        return True
    player = getattr(speaker, "player", None)
    return bool(player is not None and callable(getattr(player, "busy", None)) and player.busy())


class AudioBridgeManager:
    """Manages UDP XAUD server, ffmpeg capture process, and voice-priority preemption."""

    def __init__(self, udp_port: int = DEFAULT_UDP_PORT):
        self.udp_port = udp_port
        self.transport: Optional[asyncio.DatagramTransport] = None
        self.bound_port: Optional[int] = None

        self.wanted: bool = False
        self.paused: bool = False
        self.native_busy: bool = False
        self.device_id: str = ""
        self.source_index: str = ""
        self.source_name: str = ""
        self.latency_mode: str = DEFAULT_LATENCY_MODE
        self.prebuffer_ms: int = LATENCY_PRESETS[DEFAULT_LATENCY_MODE]["prebuffer_frames"] * FRAME_MS
        self.buffer_ms: int = LATENCY_PRESETS[DEFAULT_LATENCY_MODE]["buffer_samples"] * 1000 // SAMPLE_RATE
        self.max_buffer_ms: int = LATENCY_PRESETS[DEFAULT_LATENCY_MODE]["max_buffer_frames"] * FRAME_MS
        self.extra_delay_ms: int = 0
        self.auto_switch_output: bool = True
        self._auto_switched_from_uid: str = ""
        self._auto_switched_from_name: str = ""
        self._delay_queue: deque = deque()
        self.session_token: int = 0
        self.peer_addr: Optional[tuple[str, int]] = None
        self.seq: int = 0
        self.frames_sent: int = 0
        self.nonzero_frames: int = 0
        self.peak_level: int = 0
        self.capture_backend: str = ""
        self._silent_streak: int = 0
        self.started_at: float = 0.0
        self.last_register_at: float = 0.0
        self.last_error: str = ""

        self._link = None
        self._speaker = None
        self._ffmpeg: Optional[asyncio.subprocess.Process] = None
        self._app_proc: Optional[asyncio.subprocess.Process] = None
        self._sock_server: Optional[asyncio.AbstractServer] = None
        self._sock_reader: Optional[asyncio.StreamReader] = None
        self._sock_writer: Optional[asyncio.StreamWriter] = None
        self._sock_dir: Optional[str] = None
        self._pump_task: Optional[asyncio.Task] = None
        self._resume_task: Optional[asyncio.Task] = None
        self._native_task: Optional[asyncio.Task] = None
        self._native_deadline: float = 0.0
        self._native_quiet_hold: float = 1.5
        self._started_mono: float = 0.0
        self._lock = asyncio.Lock()

    async def ensure_udp_server(self) -> int:
        if self.transport is not None and not self.transport.is_closing():
            return int(self.bound_port or self.udp_port)
        loop = asyncio.get_running_loop()
        transport, _ = await loop.create_datagram_endpoint(
            lambda: _UdpProtocol(self),
            local_addr=("0.0.0.0", self.udp_port),
        )
        self.transport = transport
        sockname = transport.get_extra_info("sockname")
        self.bound_port = int(sockname[1]) if sockname else self.udp_port
        logger.bind(tag=TAG).info(f"无线音频 UDP 服务已监听：0.0.0.0:{self.bound_port}")
        return self.bound_port

    def on_register(self, token: int, addr: tuple[str, int]) -> bool:
        if not self.wanted or token != self.session_token:
            return False
        changed = self.peer_addr != addr
        self.peer_addr = addr
        self.last_register_at = time.time()
        if changed:
            logger.bind(tag=TAG).info(f"音箱无线音频 UDP 已就绪：{addr[0]}:{addr[1]}")
        return True

    def _apply_settings_dict(self, cfg: dict):
        self.latency_mode = cfg["latency_mode"]
        self.prebuffer_ms = cfg["prebuffer_ms"]
        self.buffer_ms = cfg["buffer_ms"]
        self.max_buffer_ms = cfg["max_buffer_ms"]
        self.extra_delay_ms = cfg["extra_delay_ms"]
        self.auto_switch_output = cfg["auto_switch_output"]

    def _rpc_payload(self, udp_port: int) -> dict:
        prebuffer_frames = max(2, int(self.prebuffer_ms) // FRAME_MS)
        buffer_samples = max(FRAME_SAMPLES * 3, int(self.buffer_ms) * SAMPLE_RATE // 1000)
        max_buffer_frames = max(prebuffer_frames + 3, int(self.max_buffer_ms) // FRAME_MS)
        return {
            "udp_port": udp_port,
            "session_token": self.session_token,
            "sample_rate": SAMPLE_RATE,
            "channels": CHANNELS,
            "bits_per_sample": BITS_PER_SAMPLE,
            "frame_ms": FRAME_MS,
            "period_size": FRAME_SAMPLES,
            "buffer_size": buffer_samples,
            "prebuffer_frames": prebuffer_frames,
            "max_buffer_frames": max_buffer_frames,
        }

    async def _send_start_rpc(self, link, udp_port: int):
        try:
            await link.call("start_udp_audio", self._rpc_payload(udp_port), timeout=5)
        except ClientError as e:
            msg = str(e)
            if "command not found" in msg:
                raise AudioBridgeError("音箱 Client 版本过低，请先更新支持低延迟音频的 Client") from None
            raise AudioBridgeError(f"音箱启动无线音频失败：{msg}") from None
        except Exception as e:
            raise AudioBridgeError(f"通知音箱失败：{type(e).__name__} {e}") from None
        else:
            if hasattr(link, "mark_play_stopped"):
                link.mark_play_stopped()

    async def _send_stop_rpc(self, link):
        if link is None:
            return
        try:
            await link.call("stop_udp_audio", None, timeout=3)
        except Exception:
            pass
        finally:
            if hasattr(link, "mark_play_stopped"):
                link.mark_play_stopped()

    async def _stop_capture(self):
        if self._pump_task is not None:
            self._pump_task.cancel()
            try:
                await self._pump_task
            except BaseException:
                pass
            self._pump_task = None
        if self._sock_writer is not None:
            try:
                self._sock_writer.close()
                await self._sock_writer.wait_closed()
            except Exception:
                pass
            self._sock_writer = None
        self._sock_reader = None
        if self._sock_server is not None:
            try:
                self._sock_server.close()
                await self._sock_server.wait_closed()
            except Exception:
                pass
            self._sock_server = None
        if self._sock_dir:
            shutil.rmtree(self._sock_dir, ignore_errors=True)
            self._sock_dir = None
        for proc in (self._app_proc, self._ffmpeg):
            if proc is not None and proc.returncode is None:
                try:
                    proc.terminate()
                    await asyncio.wait_for(proc.wait(), timeout=2)
                except Exception:
                    try:
                        proc.kill()
                        await proc.wait()
                    except Exception:
                        pass
            elif proc is not None:
                try:
                    await asyncio.wait_for(proc.wait(), timeout=0.2)
                except Exception:
                    pass
        self._app_proc = None
        self._ffmpeg = None

    async def _start_capture(self, ffmpeg_bin: str, source_index: str):
        await self._stop_capture()
        self.capture_backend = "ffmpeg"
        cmd = [
            ffmpeg_bin,
            "-loglevel", "error",
            "-fflags", "nobuffer",
            "-flags", "low_delay",
            "-f", "avfoundation",
            "-i", f":{source_index}",
            "-ac", str(CHANNELS),
            "-ar", str(SAMPLE_RATE),
            "-f", "s16le",
            "-acodec", "pcm_s16le",
            "pipe:1",
        ]
        self._ffmpeg = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self._pump_task = asyncio.create_task(self._pump_loop(self._ffmpeg))

    async def _start_app_capture(self, app_path: Path, source_name: str):
        await self._stop_capture()
        self.capture_backend = "homebot_audio_app"
        sock_dir = tempfile.mkdtemp(prefix="homebot-audio-")
        sock_path = os.path.join(sock_dir, "pcm.sock")
        err_path = sock_path + ".err"
        self._sock_dir = sock_dir

        loop = asyncio.get_running_loop()
        conn_ready: asyncio.Future = loop.create_future()

        async def on_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
            if not conn_ready.done():
                self._sock_reader = reader
                self._sock_writer = writer
                conn_ready.set_result(reader)
            else:
                writer.close()

        self._sock_server = await asyncio.start_unix_server(on_client, path=sock_path)
        self._app_proc = await asyncio.create_subprocess_exec(
            "/usr/bin/open",
            "-n",
            "-W",
            "-a",
            str(app_path),
            "--args",
            sock_path,
            source_name,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        self._pump_task = asyncio.create_task(
            self._pump_loop_from_socket(conn_ready, err_path, self._app_proc)
        )

    async def _read_and_send_loop(self, reader: asyncio.StreamReader, is_alive):
        while self.wanted and is_alive():
            try:
                chunk = await reader.readexactly(FRAME_BYTES)
            except asyncio.IncompleteReadError:
                break
            if not self.wanted or self.paused or self.peer_addr is None or self.transport is None:
                self._delay_queue.clear()
                continue
            peak = chunk_peak(chunk)
            self.peak_level = peak
            if peak > 0:
                self.nonzero_frames += 1
                self._silent_streak = 0
                if self.last_error == _SILENT_CAPTURE_WARNING:
                    self.last_error = ""
            else:
                self._silent_streak += 1
                if self._silent_streak == SILENT_ALERT_FRAMES and not self.last_error:
                    self.last_error = _SILENT_CAPTURE_WARNING
                    logger.bind(tag=TAG).warning(self.last_error)

            delay_frames = max(0, int(self.extra_delay_ms) // FRAME_MS)
            if delay_frames == 0:
                if self._delay_queue:
                    self._delay_queue.clear()
                send_chunk = chunk
            else:
                self._delay_queue.append(chunk)
                if len(self._delay_queue) <= delay_frames:
                    continue
                while len(self._delay_queue) > delay_frames + 1:
                    self._delay_queue.popleft()
                send_chunk = self._delay_queue.popleft()

            self.seq = (self.seq + 1) & 0xFFFFFFFF
            ts_ms = int((time.monotonic() - self._started_mono) * 1000) & 0xFFFFFFFF
            pkt = pack_packet(FLAG_AUDIO, CHANNELS, self.session_token, self.seq, ts_ms, send_chunk)
            self.transport.sendto(pkt, self.peer_addr)
            self.frames_sent += 1

    async def _pump_loop(self, proc: asyncio.subprocess.Process):
        assert proc.stdout is not None
        try:
            await self._read_and_send_loop(proc.stdout, lambda: proc.returncode is None)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self.last_error = f"推流异常：{type(e).__name__} {e}"
            logger.bind(tag=TAG).warning(self.last_error)

    async def _pump_loop_from_socket(
        self,
        conn_ready: asyncio.Future,
        err_path: str,
        proc: asyncio.subprocess.Process,
    ):
        try:
            deadline = time.monotonic() + 60.0
            reader = None
            while self.wanted and time.monotonic() < deadline:
                if conn_ready.done():
                    reader = conn_ready.result()
                    break
                if os.path.exists(err_path):
                    msg = Path(err_path).read_text(encoding="utf-8", errors="replace").strip()
                    if msg:
                        self.last_error = msg
                        logger.bind(tag=TAG).warning(self.last_error)
                    return
                if proc.returncode is not None:
                    self.last_error = "音频采集助手已退出，请检查「系统设置 → 隐私与安全性 → 麦克风」权限"
                    logger.bind(tag=TAG).warning(self.last_error)
                    return
                try:
                    reader = await asyncio.wait_for(asyncio.shield(conn_ready), timeout=0.25)
                    break
                except asyncio.TimeoutError:
                    continue
            if reader is None:
                if self.wanted and not self.last_error:
                    self.last_error = "等待音频采集助手连接超时"
                return
            await self._read_and_send_loop(reader, lambda: True)
            if os.path.exists(err_path) and not self.last_error:
                msg = Path(err_path).read_text(encoding="utf-8", errors="replace").strip()
                if msg:
                    self.last_error = msg
                    logger.bind(tag=TAG).warning(self.last_error)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self.last_error = f"推流异常：{type(e).__name__} {e}"
            logger.bind(tag=TAG).warning(self.last_error)

    def _maybe_auto_switch_output(self, picked_name: str):
        if not self.auto_switch_output:
            return
        outputs = mac_audio.list_output_devices()
        if not outputs:
            return
        current = mac_audio.current_default_output(outputs)
        if current and current.get("virtual"):
            return
        target = next(
            (d for d in outputs if d.get("virtual") and d["name"].lower() == picked_name.lower()),
            next((d for d in outputs if d.get("virtual")), None),
        )
        if target is None:
            return
        try:
            mac_audio.set_default_output(target["uid"])
            if current and not self._auto_switched_from_uid:
                self._auto_switched_from_uid = current["uid"]
                self._auto_switched_from_name = current["name"]
            logger.bind(tag=TAG).info(
                f"已自动将 Mac 系统声音输出切换为 {target['name']}（原设备：{self._auto_switched_from_name or '未知'}）"
            )
        except Exception as e:
            logger.bind(tag=TAG).warning(f"自动切换系统声音输出失败：{e}")

    def _maybe_restore_output(self):
        prev_uid = self._auto_switched_from_uid
        prev_name = self._auto_switched_from_name
        self._auto_switched_from_uid = ""
        self._auto_switched_from_name = ""
        if not prev_uid:
            return
        try:
            mac_audio.set_default_output(prev_uid)
            logger.bind(tag=TAG).info(f"已自动恢复 Mac 系统声音输出：{prev_name or prev_uid}")
        except Exception as e:
            logger.bind(tag=TAG).warning(f"自动恢复系统声音输出失败：{e}")

    async def update_settings(self, patch: dict) -> dict:
        async with self._lock:
            before = load_settings()
            saved = save_settings(patch)
            self._apply_settings_dict(saved)
            buffer_changed = any(
                before[k] != saved[k]
                for k in ("prebuffer_ms", "buffer_ms", "max_buffer_ms")
            )
            if self.wanted and not self.paused and self._link is not None and buffer_changed:
                port = await self.ensure_udp_server()
                self.session_token = secrets.randbits(32) or 1
                self.peer_addr = None
                self._delay_queue.clear()
                await self._send_start_rpc(self._link, port)
                logger.bind(tag=TAG).info(
                    f"已实时更新推流缓冲参数：pre={saved['prebuffer_ms']}ms "
                    f"alsa={saved['buffer_ms']}ms max={saved['max_buffer_ms']}ms delay=+{saved['extra_delay_ms']}ms"
                )
            return {
                "message": "无线音频设置已保存" + ("并实时生效。" if self.wanted else "。"),
                "settings": saved,
            }

    async def start(
        self,
        device_id: str,
        link,
        speaker=None,
        source: str = "",
        latency: str = "",
        *,
        prebuffer_ms=None,
        buffer_ms=None,
        max_buffer_ms=None,
        extra_delay_ms=None,
        auto_switch_output=None,
        ffmpeg_bin: Optional[str] = None,
        devices: Optional[list[dict]] = None,
    ) -> dict:
        async with self._lock:
            if self._resume_task is not None:
                self._resume_task.cancel()
                self._resume_task = None
            if self._native_task is not None:
                self._native_task.cancel()
                self._native_task = None
            self.native_busy = False
            self._native_deadline = 0.0

            patch = {}
            if source:
                patch["source"] = source
            if latency:
                patch["latency_mode"] = latency
            if prebuffer_ms is not None:
                patch["prebuffer_ms"] = prebuffer_ms
            if buffer_ms is not None:
                patch["buffer_ms"] = buffer_ms
            if max_buffer_ms is not None:
                patch["max_buffer_ms"] = max_buffer_ms
            if extra_delay_ms is not None:
                patch["extra_delay_ms"] = extra_delay_ms
            if auto_switch_output is not None:
                patch["auto_switch_output"] = bool(auto_switch_output)

            saved = save_settings(patch) if patch else load_settings()
            self._apply_settings_dict(saved)
            eff_source = source or saved.get("source") or ""

            audio_app = should_use_audio_app(ffmpeg_bin=ffmpeg_bin)
            exe = ffmpeg_bin or find_ffmpeg()
            if not exe and audio_app is None:
                raise AudioBridgeError("本机未找到 ffmpeg，无法采集音频（请先 brew install ffmpeg）")

            if devices is None:
                _, devices = await asyncio.to_thread(list_audio_devices, exe)
            picked = pick_source_device(devices, eff_source)
            if picked is None and eff_source:
                # 若保存的旧设备序号不存在，回退到默认虚拟声卡
                picked = pick_source_device(devices, "")
            if picked is None and audio_app is not None and not eff_source:
                picked = {"index": "0", "name": "BlackHole 2ch", "virtual": True}
            if picked is None:
                raise AudioBridgeError("未检测到可用音频输入设备（请先安装虚拟声卡：brew install --cask blackhole-2ch）")
            if not eff_source and not picked.get("virtual"):
                raise AudioBridgeError(
                    f"未检测到虚拟声卡（如 BlackHole 2ch），当前只有「{picked['name']}」；"
                    "请先运行 brew install --cask blackhole-2ch 或显式指定输入设备"
                )

            await self._stop_capture()
            if self._link is not None and self._link is not link:
                await self._send_stop_rpc(self._link)

            if picked.get("virtual"):
                await asyncio.to_thread(self._maybe_auto_switch_output, picked["name"])

            port = await self.ensure_udp_server()
            self.session_token = secrets.randbits(32) or 1
            self.device_id = device_id
            self._link = link
            self._speaker = speaker
            self.source_index = picked["index"]
            self.source_name = picked["name"]
            self._delay_queue.clear()
            self.peer_addr = None
            self.seq = 0
            self.frames_sent = 0
            self.nonzero_frames = 0
            self.peak_level = 0
            self._silent_streak = 0
            self.started_at = time.time()
            self._started_mono = time.monotonic()
            self.last_register_at = 0.0
            self.last_error = ""
            self.wanted = True
            self.paused = _speaker_is_busy(speaker)

            if not self.paused:
                await self._send_start_rpc(link, port)
            if audio_app is not None:
                await self._start_app_capture(audio_app, picked["name"])
            else:
                await self._start_capture(exe, picked["index"])

            logger.bind(tag=TAG).info(
                f"无线音频推流已开启：{device_id} <- [{picked['index']}] {picked['name']} ({self.latency_mode})"
            )
            mode_label = LATENCY_PRESETS[self.latency_mode]["label"] if self.latency_mode in LATENCY_PRESETS else f"自定义（预热 {self.prebuffer_ms}ms / 缓冲 {self.buffer_ms}ms）"
            return {
                "message": f"已开启无线音频推流（音源：{picked['name']}，{mode_label}）。"
                           + ("音箱当前正在语音交互，结束后自动恢复出声。" if self.paused else "")
            }

    async def stop(self, device_id: Optional[str] = None) -> dict:
        async with self._lock:
            if device_id and self.device_id and self.device_id != device_id:
                return {"message": "当前没有向这台音箱推流。"}
            if self._resume_task is not None:
                self._resume_task.cancel()
                self._resume_task = None
            if self._native_task is not None:
                self._native_task.cancel()
                self._native_task = None
            was_running = self.wanted
            link = self._link
            self.wanted = False
            self.paused = False
            self.native_busy = False
            self._native_deadline = 0.0
            self.peer_addr = None
            self._delay_queue.clear()
            self._link = None
            self._speaker = None
            self.device_id = ""
            await self._stop_capture()
            await self._send_stop_rpc(link)
            await asyncio.to_thread(self._maybe_restore_output)
            return {"message": "已停止无线音频推流。" if was_running else "无线音频推流本就没有在运行。"}

    async def on_speaker_busy(self, device_id: str):
        """音箱触发语音唤醒或开始播报时，立即停掉 48kHz UDP 推流把 ALSA 声卡让给 TTS。"""
        async with self._lock:
            if not self.wanted or self.device_id != device_id:
                return
            if self._resume_task is not None:
                self._resume_task.cancel()
                self._resume_task = None
            if self.paused:
                return
            self.paused = True
            self.peer_addr = None
            await self._send_stop_rpc(self._link)
            logger.bind(tag=TAG).info(f"音箱语音交互优先，已暂停无线音频推流：{device_id}")

    async def on_speaker_idle(self, device_id: str, delay_seconds: float = 0.35):
        """音箱回到 idle 后，延迟一小段防尾音时间自动恢复无线音频推流。"""
        async with self._lock:
            if not self.wanted or self.device_id != device_id or not self.paused or self.native_busy:
                return
            if self._resume_task is not None and not self._resume_task.done():
                return
            self._resume_task = asyncio.create_task(self._resume_after(device_id, delay_seconds))

    async def on_native_busy(
        self,
        device_id: str,
        *,
        keyword: str = "",
        initial_hold: float = 8.0,
        quiet_hold: float = 1.5,
    ):
        """原生小爱被唤醒（如“小爱同学”）时立即让路，并在小爱结束出声/静默后自动恢复。"""
        async with self._lock:
            if not self.wanted or self.device_id != device_id:
                return
            if self._resume_task is not None:
                self._resume_task.cancel()
                self._resume_task = None
            self.native_busy = True
            self._native_quiet_hold = max(0.05, float(quiet_hold))
            self._native_deadline = max(self._native_deadline, time.monotonic() + max(0.1, float(initial_hold)))
            if not self.paused:
                self.paused = True
                self.peer_addr = None
                self._delay_queue.clear()
                await self._send_stop_rpc(self._link)
                logger.bind(tag=TAG).info(
                    f"原生小爱唤醒让路，已暂停无线音频推流：{device_id} ({keyword or 'xiaoai'})"
                )
            if self._native_task is None or self._native_task.done():
                self._native_task = asyncio.create_task(self._watch_native(device_id))

    def on_native_activity(self, device_id: str, instruction_line: str = ""):
        """收到原生小爱 instruction.log 事件时顺延让路超时。"""
        if not self.wanted or not self.native_busy or self.device_id != device_id:
            return
        extend = max(self._native_quiet_hold, 3.0)
        if instruction_line:
            try:
                msg = json.loads(instruction_line)
                name = str(((msg.get("header") or {}).get("name")) or "")
                if name in ("Speak", "Play"):
                    extend = max(extend, 4.0)
            except ValueError:
                pass
        self._native_deadline = max(self._native_deadline, time.monotonic() + extend)

    def on_native_playback(self, device_id: str):
        """原生小爱正在出声（ch3 硬件回环活跃）期间保持让路，声停后按 quiet_hold 自动恢复。"""
        if not self.wanted or not self.native_busy or self.device_id != device_id:
            return
        self._native_deadline = max(self._native_deadline, time.monotonic() + self._native_quiet_hold)

    async def _watch_native(self, device_id: str):
        try:
            step = max(0.02, min(0.25, self._native_quiet_hold / 2))
            while True:
                remaining = self._native_deadline - time.monotonic()
                if remaining > 0:
                    await asyncio.sleep(min(step, remaining))
                    continue
                async with self._lock:
                    if not self.wanted or not self.native_busy or self.device_id != device_id:
                        return
                    if time.monotonic() < self._native_deadline:
                        continue
                    self.native_busy = False
                    self._native_deadline = 0.0
                    if _speaker_is_busy(self._speaker) or self._link is None:
                        return
                    port = await self.ensure_udp_server()
                    self.session_token = secrets.randbits(32) or 1
                    self.peer_addr = None
                    self.paused = False
                    await self._send_start_rpc(self._link, port)
                    logger.bind(tag=TAG).info(f"原生小爱交互结束，已恢复无线音频推流：{device_id}")
                    return
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self.last_error = f"恢复推流失败：{e}"
            logger.bind(tag=TAG).warning(self.last_error)

    async def _resume_after(self, device_id: str, delay_seconds: float):
        try:
            await asyncio.sleep(delay_seconds)
            async with self._lock:
                if not self.wanted or self.device_id != device_id or not self.paused:
                    return
                if _speaker_is_busy(self._speaker):
                    return
                if self._link is None:
                    return
                port = await self.ensure_udp_server()
                self.session_token = secrets.randbits(32) or 1
                self.peer_addr = None
                self.paused = False
                await self._send_start_rpc(self._link, port)
                logger.bind(tag=TAG).info(f"音箱回到待机，已恢复无线音频推流：{device_id}")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self.last_error = f"恢复推流失败：{e}"
            logger.bind(tag=TAG).warning(self.last_error)

    async def on_speaker_disconnected(self, device_id: str):
        async with self._lock:
            if self.wanted and self.device_id == device_id:
                if self._resume_task is not None:
                    self._resume_task.cancel()
                    self._resume_task = None
                if self._native_task is not None:
                    self._native_task.cancel()
                    self._native_task = None
                await self._stop_capture()
                self.wanted = False
                self.paused = False
                self.native_busy = False
                self._native_deadline = 0.0
                self.peer_addr = None
                self._delay_queue.clear()
                self._link = None
                self._speaker = None
                self.device_id = ""
                await asyncio.to_thread(self._maybe_restore_output)

    def status_view(self, *, include_devices: bool = True) -> dict:
        saved = load_settings()
        if not self.wanted:
            self._apply_settings_dict(saved)
        ffmpeg_ok, devices = list_audio_devices() if include_devices else (bool(find_ffmpeg()), [])
        output_devices = mac_audio.list_output_devices() if include_devices else []
        default_out = mac_audio.current_default_output(output_devices)
        return {
            "running": self.wanted,
            "paused": self.paused,
            "native_busy": self.native_busy,
            "device_id": self.device_id,
            "source_index": self.source_index or saved.get("source", ""),
            "source_name": self.source_name,
            "latency_mode": self.latency_mode,
            "prebuffer_ms": self.prebuffer_ms,
            "buffer_ms": self.buffer_ms,
            "max_buffer_ms": self.max_buffer_ms,
            "extra_delay_ms": self.extra_delay_ms,
            "auto_switch_output": self.auto_switch_output,
            "latency_presets": [
                *[
                    {
                        "id": k,
                        "label": v["label"],
                        "prebuffer_ms": v["prebuffer_frames"] * FRAME_MS,
                        "buffer_ms": v["buffer_samples"] * 1000 // SAMPLE_RATE,
                        "max_buffer_ms": v["max_buffer_frames"] * FRAME_MS,
                    }
                    for k, v in LATENCY_PRESETS.items()
                ],
                {"id": "custom", "label": "自定义参数"},
            ],
            "udp_port": self.bound_port or self.udp_port,
            "peer_connected": self.peer_addr is not None,
            "frames_sent": self.frames_sent,
            "nonzero_frames": self.nonzero_frames,
            "peak_level": self.peak_level,
            "capture_backend": self.capture_backend,
            "last_error": self.last_error,
            "ffmpeg_ok": ffmpeg_ok,
            "blackhole_ok": any(d.get("virtual") for d in devices),
            "devices": devices,
            "output_devices": output_devices,
            "default_output": default_out,
        }


_DEFAULT_BRIDGE = AudioBridgeManager()


def get_bridge() -> AudioBridgeManager:
    return _DEFAULT_BRIDGE
