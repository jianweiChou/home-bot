import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

from core.gateway.xiaoai import audio_bridge, control as speaker_control
from core.gateway.xiaoai.protocol import ClientError


class _FakeStdout:
    def __init__(self, chunks):
        self._chunks = list(chunks)

    async def readexactly(self, n):
        await asyncio.sleep(0.005)
        if not self._chunks:
            raise asyncio.IncompleteReadError(b"", n)
        return self._chunks.pop(0)


class _FakeProc:
    def __init__(self, chunks):
        self.stdout = _FakeStdout(chunks)
        self.returncode = None

    def terminate(self):
        self.returncode = 0

    def kill(self):
        self.returncode = -9

    async def wait(self):
        return 0


class _FakeTransport:
    def __init__(self):
        self.sent = []
        self.closed = False

    def is_closing(self):
        return self.closed

    def get_extra_info(self, name):
        return ("0.0.0.0", 4400) if name == "sockname" else None

    def sendto(self, data, addr):
        self.sent.append((data, addr))


class AudioBridgeTest(unittest.IsolatedAsyncioTestCase):
    def test_packet_round_trip_and_validation(self):
        pkt = audio_bridge.pack_packet(
            audio_bridge.FLAG_AUDIO, 1, 0x11223344, 7, 1234, b"\x01\x02\x03\x04"
        )
        parsed = audio_bridge.unpack_packet(pkt)
        self.assertEqual(parsed["flags"], audio_bridge.FLAG_AUDIO)
        self.assertEqual(parsed["channels"], 1)
        self.assertEqual(parsed["session_token"], 0x11223344)
        self.assertEqual(parsed["seq"], 7)
        self.assertEqual(parsed["timestamp_ms"], 1234)
        self.assertEqual(parsed["payload"], b"\x01\x02\x03\x04")
        self.assertIsNone(audio_bridge.unpack_packet(b"short"))
        self.assertIsNone(audio_bridge.unpack_packet(b"NOPE" + pkt[4:]))

    def test_parse_avfoundation_devices(self):
        stderr = """
[AVFoundation indev @ 0x1] AVFoundation video devices:
[AVFoundation indev @ 0x1] [0] FaceTime HD Camera
[AVFoundation indev @ 0x1] [1] Capture screen 0
[AVFoundation indev @ 0x1] AVFoundation audio devices:
[AVFoundation indev @ 0x1] [0] MacBook Pro Microphone
[AVFoundation indev @ 0x1] [1] BlackHole 2ch  [uid:BlackHole2ch_UID]
[in#0 @ 0x1] Error opening input
"""
        devs = audio_bridge.parse_avfoundation_audio_devices(stderr)
        self.assertEqual(len(devs), 2)
        self.assertEqual(devs[0], {"index": "0", "name": "MacBook Pro Microphone", "virtual": False})
        self.assertEqual(devs[1], {"index": "1", "name": "BlackHole 2ch", "virtual": True})
        self.assertEqual(audio_bridge.pick_source_device(devs)["index"], "1")

    async def test_missing_device_and_legacy_client_diagnostics(self):
        mgr = audio_bridge.AudioBridgeManager(udp_port=0)
        link = SimpleNamespace(call=mock.AsyncMock())
        with self.assertRaisesRegex(audio_bridge.AudioBridgeError, "虚拟声卡"):
            await mgr.start(
                "xiaoai-1",
                link,
                ffmpeg_bin="/usr/bin/true",
                devices=[{"index": "0", "name": "Built-in Mic", "virtual": False}],
            )

        mgr.transport = _FakeTransport()
        mgr.bound_port = 4400
        link.call = mock.AsyncMock(side_effect=ClientError("start_udp_audio: command not found"))
        with self.assertRaisesRegex(audio_bridge.AudioBridgeError, "版本过低"):
            await mgr.start(
                "xiaoai-1",
                link,
                ffmpeg_bin="/usr/bin/true",
                devices=[{"index": "1", "name": "BlackHole 2ch", "virtual": True}],
            )

    async def test_start_stream_preempt_and_auto_resume(self):
        mgr = audio_bridge.AudioBridgeManager(udp_port=0)
        mgr.transport = _FakeTransport()
        mgr.bound_port = 4400
        calls = []

        async def fake_call(cmd, payload=None, timeout=5):
            calls.append((cmd, payload))
            if cmd == "start_udp_audio":
                mgr.on_register(payload["session_token"], ("192.168.31.42", 55001))
            return None

        link = SimpleNamespace(call=fake_call)
        speaker = SimpleNamespace(state="idle")
        frame = b"\x11\x22" * (audio_bridge.FRAME_BYTES // 2)
        fake_proc = _FakeProc([frame, frame, frame])

        with mock.patch("asyncio.create_subprocess_exec", mock.AsyncMock(return_value=fake_proc)):
            res = await mgr.start(
                "xiaoai-192.168.31.42",
                link,
                speaker,
                ffmpeg_bin="/usr/bin/true",
                devices=[{"index": "1", "name": "BlackHole 2ch", "virtual": True}],
            )
            self.assertIn("BlackHole 2ch", res["message"])
            await asyncio.sleep(0.03)
            self.assertGreaterEqual(len(mgr.transport.sent), 1)
            pkt = audio_bridge.unpack_packet(mgr.transport.sent[0][0])
            self.assertEqual(pkt["flags"], audio_bridge.FLAG_AUDIO)
            self.assertEqual(len(pkt["payload"]), audio_bridge.FRAME_BYTES)

            # 语音交互抢占：立刻发 stop_udp_audio 并暂停推流
            speaker.state = "listening"
            await mgr.on_speaker_busy("xiaoai-192.168.31.42")
            self.assertTrue(mgr.paused)
            self.assertEqual(calls[-1][0], "stop_udp_audio")

            # 回到 idle 后自动恢复推流
            speaker.state = "idle"
            await mgr.on_speaker_idle("xiaoai-192.168.31.42", delay_seconds=0.01)
            await asyncio.sleep(0.04)
            self.assertFalse(mgr.paused)
            self.assertEqual(calls[-1][0], "start_udp_audio")

            stop_res = await mgr.stop("xiaoai-192.168.31.42")
            self.assertIn("已停止", stop_res["message"])
            self.assertFalse(mgr.wanted)

    async def test_gateway_control_dispatches_audio_bridge_actions(self):
        bridge = mock.Mock(start=mock.AsyncMock(return_value={"message": "started"}),
                           stop=mock.AsyncMock(return_value={"message": "stopped"}))
        link = SimpleNamespace()
        speaker = SimpleNamespace(state="idle")
        with mock.patch.dict(speaker_control.speakers, {"xiaoai-192.168.31.42": (link, speaker)}, clear=True), \
                mock.patch.object(audio_bridge, "get_bridge", return_value=bridge):
            r1 = await speaker_control.act({}, "31.42", "speaker_audio_start", "1")
            r2 = await speaker_control.act({}, "31.42", "speaker_audio_stop", "")
        self.assertEqual(r1, {"message": "started"})
        self.assertEqual(r2, {"message": "stopped"})
        bridge.start.assert_awaited_once_with("xiaoai-192.168.31.42", link, speaker, source="1")
        bridge.stop.assert_awaited_once_with("xiaoai-192.168.31.42")

    async def test_silence_warning_and_unix_socket_app_capture(self):
        self.assertEqual(audio_bridge.chunk_peak(b"\x00\x00\x00\x00"), 0)
        self.assertEqual(audio_bridge.chunk_peak(b"\x00\x80\x10\x00"), 32768)

        mgr = audio_bridge.AudioBridgeManager(udp_port=0)
        mgr.transport = _FakeTransport()
        mgr.bound_port = 4400

        async def fake_call(cmd, payload=None, timeout=5):
            if cmd == "start_udp_audio":
                mgr.on_register(payload["session_token"], ("192.168.31.41", 55001))
            return None

        link = SimpleNamespace(call=fake_call)
        speaker = SimpleNamespace(state="idle")
        silent = b"\x00" * audio_bridge.FRAME_BYTES
        loud = b"\x00\x10" * (audio_bridge.FRAME_BYTES // 2)

        class _FakeWriter:
            def close(self):
                pass

            async def wait_closed(self):
                pass

        class _FakeServer:
            def close(self):
                pass

            async def wait_closed(self):
                pass

        class _MockAppProc:
            def __init__(self):
                self.returncode = None

            def terminate(self):
                self.returncode = 0

            def kill(self):
                self.returncode = -9

            async def wait(self):
                return 0

        async def fake_unix_server(cb, path=None):
            asyncio.get_running_loop().call_soon(
                lambda: asyncio.create_task(cb(_FakeStdout([silent, silent, silent, silent, loud]), _FakeWriter()))
            )
            return _FakeServer()

        from pathlib import Path
        with mock.patch.object(audio_bridge, "SILENT_ALERT_FRAMES", 3), \
                mock.patch.object(audio_bridge, "should_use_audio_app", return_value=Path("/tmp/FakeAudio.app")), \
                mock.patch("asyncio.start_unix_server", side_effect=fake_unix_server), \
                mock.patch("asyncio.create_subprocess_exec", mock.AsyncMock(return_value=_MockAppProc())):
            await mgr.start(
                "xiaoai-192.168.31.41",
                link,
                speaker,
                devices=[{"index": "0", "name": "BlackHole 2ch", "virtual": True}],
            )
            for _ in range(50):
                if mgr.frames_sent >= 5:
                    break
                await asyncio.sleep(0.01)
            self.assertEqual(mgr.capture_backend, "homebot_audio_app")
            self.assertGreaterEqual(mgr.frames_sent, 5)
            self.assertGreaterEqual(mgr.nonzero_frames, 1)
            self.assertEqual(mgr.peak_level, 0x1000)
            self.assertEqual(mgr.last_error, "")
            await mgr.stop("xiaoai-192.168.31.41")

    async def test_speaker_link_restarts_play_after_udp_bridge_stops(self):
        from core.gateway.xiaoai.protocol import SpeakerLink

        commands = []

        class _FakeWs:
            def __init__(self):
                self.sent = []

            async def send(self, msg):
                self.sent.append(msg)

        link = SpeakerLink(_FakeWs())

        async def fake_call(cmd, payload=None, timeout=10):
            commands.append(cmd)
            return None

        link.call = fake_call
        link.send_play = mock.AsyncMock()

        await link.play(b"\x01\x02")
        self.assertEqual(commands, ["start_play"])
        self.assertTrue(link._playing)

        mgr = audio_bridge.AudioBridgeManager(udp_port=0)
        mgr.transport = _FakeTransport()
        mgr.bound_port = 4400
        speaker = SimpleNamespace(state="idle")
        fake_proc = _FakeProc([b"\x11\x22" * (audio_bridge.FRAME_BYTES // 2)])

        with mock.patch("asyncio.create_subprocess_exec", mock.AsyncMock(return_value=fake_proc)):
            await mgr.start(
                "xiaoai-192.168.31.41",
                link,
                speaker,
                ffmpeg_bin="/usr/bin/true",
                devices=[{"index": "0", "name": "BlackHole 2ch", "virtual": True}],
            )
            self.assertFalse(link._playing)
            await mgr.stop("xiaoai-192.168.31.41")
            self.assertFalse(link._playing)

        await link.play(b"\x03\x04")
        self.assertEqual(commands, ["start_play", "start_udp_audio", "stop_udp_audio", "start_play"])

    async def test_speaker_say_auto_resumes_when_player_finishes(self):
        from core.gateway.xiaoai.device import SpeakerDevice

        mgr = audio_bridge.AudioBridgeManager(udp_port=0)
        mgr.transport = _FakeTransport()
        mgr.bound_port = 4400
        calls = []

        async def fake_call(cmd, payload=None, timeout=10):
            calls.append(cmd)
            if cmd == "start_udp_audio":
                mgr.on_register(payload["session_token"], ("192.168.31.41", 55001))
            return None

        link = SimpleNamespace(call=fake_call, play=mock.AsyncMock(), stop_play=mock.AsyncMock())
        dev = SpeakerDevice(link, SimpleNamespace(), "xiaoai-192.168.31.41", "192.168.31.41", "宗主")
        fake_proc = _FakeProc([b"\x11\x22" * (audio_bridge.FRAME_BYTES // 2)])

        try:
            with mock.patch.object(audio_bridge, "get_bridge", return_value=mgr), \
                    mock.patch("asyncio.create_subprocess_exec", mock.AsyncMock(return_value=fake_proc)):
                await mgr.start(
                    "xiaoai-192.168.31.41",
                    link,
                    dev,
                    ffmpeg_bin="/usr/bin/true",
                    devices=[{"index": "0", "name": "BlackHole 2ch", "virtual": True}],
                )
                # 模拟文字播报（speaker_say）：interrupt 暂停推流 + player 忙一段时间后播完
                await dev.interrupt()
                self.assertTrue(mgr.paused)
                dev.player.play_end = dev.clock() + 0.15

                # 播报还没结束时不应提前恢复
                await mgr.on_speaker_idle("xiaoai-192.168.31.41", delay_seconds=0.01)
                await asyncio.sleep(0.05)
                self.assertTrue(mgr.paused)

                # 播报结束后 _watch 自动触发恢复（等 _watch 0.1s + 默认 0.35s 尾音保护）
                for _ in range(30):
                    if not mgr.paused:
                        break
                    await asyncio.sleep(0.05)
                self.assertFalse(mgr.paused)
                self.assertEqual(calls[-1], "start_udp_audio")
                await mgr.stop("xiaoai-192.168.31.41")
        finally:
            await dev.close()

    async def test_latency_presets_and_control_dispatch(self):
        mgr = audio_bridge.AudioBridgeManager(udp_port=0)
        mgr.transport = _FakeTransport()
        mgr.bound_port = 4400
        payloads = []

        async def fake_call(cmd, payload=None, timeout=5):
            if cmd == "start_udp_audio":
                payloads.append(payload)
            return None

        link = SimpleNamespace(call=fake_call)
        speaker = SimpleNamespace(state="idle")
        fake_proc = _FakeProc([b"\x11\x22" * (audio_bridge.FRAME_BYTES // 2)])

        with mock.patch("asyncio.create_subprocess_exec", mock.AsyncMock(return_value=fake_proc)):
            await mgr.start(
                "xiaoai-192.168.31.41",
                link,
                speaker,
                latency="stable",
                ffmpeg_bin="/usr/bin/true",
                devices=[{"index": "0", "name": "BlackHole 2ch", "virtual": True}],
            )
            self.assertEqual(mgr.latency_mode, "stable")
            self.assertEqual(payloads[-1]["prebuffer_frames"], 14)
            self.assertEqual(payloads[-1]["buffer_size"], audio_bridge.FRAME_SAMPLES * 20)

            await mgr.start(
                "xiaoai-192.168.31.41",
                link,
                speaker,
                latency="low",
                ffmpeg_bin="/usr/bin/true",
                devices=[{"index": "0", "name": "BlackHole 2ch", "virtual": True}],
            )
            self.assertEqual(mgr.latency_mode, "low")
            self.assertEqual(payloads[-1]["prebuffer_frames"], 5)
            self.assertEqual(payloads[-1]["buffer_size"], audio_bridge.FRAME_SAMPLES * 5)
            await mgr.stop("xiaoai-192.168.31.41")

        bridge = mock.Mock(start=mock.AsyncMock(return_value={"message": "started"}))
        with mock.patch.dict(speaker_control.speakers, {"xiaoai-192.168.31.41": (link, speaker)}, clear=True), \
                mock.patch.object(audio_bridge, "get_bridge", return_value=bridge):
            await speaker_control.act({}, "31.41", "speaker_audio_start", {"source": "0", "latency": "balanced"})
        bridge.start.assert_awaited_once_with("xiaoai-192.168.31.41", link, speaker, source="0", latency="balanced")

    async def test_persistent_settings_extra_delay_and_auto_output_switch(self):
        import json
        import subprocess
        from pathlib import Path
        from core.gateway.xiaoai import mac_audio

        fake_outputs = [
            {"uid": "tv-uid", "name": "TCL SMART TV", "channels": 8, "default": True, "virtual": False},
            {"uid": "bh-uid", "name": "BlackHole 2ch", "channels": 2, "default": False, "virtual": True},
        ]
        switched = []

        def fake_runner(args):
            if args[1] == "--list":
                return subprocess.CompletedProcess(args, 0, stdout=json.dumps(fake_outputs), stderr="")
            if args[1] == "--set":
                picked = next((i for i in fake_outputs if i["uid"] == args[2]), None)
                if not picked:
                    return subprocess.CompletedProcess(args, 3, stdout="", stderr="not found")
                switched.append(args[2])
                for item in fake_outputs:
                    item["default"] = item["uid"] == args[2]
                return subprocess.CompletedProcess(args, 0, stdout=json.dumps(picked), stderr="")
            return subprocess.CompletedProcess(args, 2, stdout="", stderr="bad")

        orig_list = mac_audio.list_output_devices
        orig_set = mac_audio.set_default_output
        listed = orig_list(bin_path=Path("/bin/echo"), runner=fake_runner)
        self.assertEqual(len(listed), 2)
        self.assertEqual(mac_audio.current_default_output(listed)["uid"], "tv-uid")
        with self.assertRaises(mac_audio.MacAudioError):
            orig_set("missing", bin_path=Path("/bin/echo"), runner=fake_runner)

        mgr = audio_bridge.AudioBridgeManager(udp_port=0)
        mgr.transport = _FakeTransport()
        mgr.bound_port = 4400
        rpc_calls = []

        async def fake_call(cmd, payload=None, timeout=5):
            rpc_calls.append((cmd, payload))
            if cmd == "start_udp_audio":
                mgr.on_register(payload["session_token"], ("192.168.31.41", 55001))
            return None

        link = SimpleNamespace(call=fake_call)
        speaker = SimpleNamespace(state="idle")
        f1 = b"\x01\x00" * (audio_bridge.FRAME_BYTES // 2)
        f2 = b"\x02\x00" * (audio_bridge.FRAME_BYTES // 2)
        f3 = b"\x03\x00" * (audio_bridge.FRAME_BYTES // 2)
        f4 = b"\x04\x00" * (audio_bridge.FRAME_BYTES // 2)
        fake_proc = _FakeProc([f1, f2, f3, f4])

        try:
            # Custom settings persistence + extra_delay_ms=20 (delays emission by 2 frames)
            res = await mgr.update_settings({
                "latency_mode": "low",
                "prebuffer_ms": 30,
                "buffer_ms": 40,
                "max_buffer_ms": 100,
                "extra_delay_ms": 20,
                "auto_switch_output": True,
            })
            self.assertEqual(res["settings"]["latency_mode"], "custom")
            self.assertEqual(res["settings"]["prebuffer_ms"], 30)
            self.assertEqual(res["settings"]["buffer_ms"], 40)
            self.assertEqual(res["settings"]["extra_delay_ms"], 20)

            with mock.patch.object(mac_audio, "list_output_devices", side_effect=lambda: orig_list(bin_path=Path("/bin/echo"), runner=fake_runner)), \
                    mock.patch.object(mac_audio, "set_default_output", side_effect=lambda t: orig_set(t, bin_path=Path("/bin/echo"), runner=fake_runner)), \
                    mock.patch("asyncio.create_subprocess_exec", mock.AsyncMock(return_value=fake_proc)):
                await mgr.start(
                    "xiaoai-192.168.31.41",
                    link,
                    speaker,
                    ffmpeg_bin="/usr/bin/true",
                    devices=[{"index": "0", "name": "BlackHole 2ch", "virtual": True}],
                )
                # 自动从 TCL TV 切到 BlackHole
                self.assertEqual(switched[-1], "bh-uid")
                self.assertEqual(rpc_calls[-1][1]["prebuffer_frames"], 3)
                self.assertEqual(rpc_calls[-1][1]["buffer_size"], audio_bridge.FRAME_SAMPLES * 4)

                await asyncio.sleep(0.05)
                # 4 帧输入，延迟 2 帧后应先吐出 f1, f2
                self.assertEqual(len(mgr.transport.sent), 2)
                self.assertEqual(audio_bridge.unpack_packet(mgr.transport.sent[0][0])["payload"], f1)
                self.assertEqual(audio_bridge.unpack_packet(mgr.transport.sent[1][0])["payload"], f2)

                # 运行中实时调整缓冲设置应触发重新协商
                await mgr.update_settings({"prebuffer_ms": 40, "buffer_ms": 50})
                self.assertEqual(rpc_calls[-1][0], "start_udp_audio")
                self.assertEqual(rpc_calls[-1][1]["prebuffer_frames"], 4)

                await mgr.stop("xiaoai-192.168.31.41")
                # 停止推流自动切回原 TCL TV
                self.assertEqual(switched[-1], "tv-uid")
        finally:
            await mgr.update_settings({"latency_mode": "low", "extra_delay_ms": 0, "auto_switch_output": True})

    async def test_echo_canceller_and_interrupt_drops_residual_tts(self):
        import json
        import numpy as np
        from core.gateway.xiaoai.device import SpeakerDevice, VirtualSocket
        from core.gateway.xiaoai.protocol import EchoCanceller, mic_mono

        # 1. EchoCanceller 静默透传 & 回声抑制
        aec = EchoCanceller()
        rng = np.random.default_rng(7)
        ref = np.convolve(rng.normal(0, 7000, 16000), np.ones(6) / 6, mode="same").astype("<i2")
        echo = np.zeros(16000, dtype=np.float32)
        echo[16:] += 0.6 * ref[:-16]
        mic = np.clip(echo, -32767, 32767).astype("<i2")
        raw4 = np.stack([mic, mic, mic, ref], axis=1).astype("<i2").tobytes()
        pcm = mic_mono(raw4)
        cleaned = aec.cancel_raw(raw4, pcm)
        cleaned_i16 = np.frombuffer(cleaned, dtype="<i2").astype(np.float32)
        raw_rms = float(np.sqrt(np.mean(mic[8000:].astype(np.float32) ** 2)))
        clean_rms = float(np.sqrt(np.mean(cleaned_i16[8000:] ** 2)))
        self.assertLess(clean_rms, raw_rms * 0.2)

        # 2. SpeakerDevice.interrupt() 在 thinking 状态也发 abort，且丢弃残留 TTS 直到下次 tts start
        link = SimpleNamespace(call=mock.AsyncMock(), play=mock.AsyncMock(), stop_play=mock.AsyncMock())
        dev = SpeakerDevice(link, SimpleNamespace(), "xiaoai-1", "192.168.31.41", "宗主")
        try:
            dev.socket = VirtualSocket({}, "192.168.31.41", mock.AsyncMock(), lambda: None)
            dev.handler = SimpleNamespace(session_id="sid-1", sample_rate=24000, close=mock.AsyncMock())
            dev.decoder = SimpleNamespace(decode=lambda b, n: b"\x11\x22" * 120)
            dev.state = "thinking"

            await dev.interrupt()
            msg = dev.socket._inbox.get_nowait()
            self.assertEqual(json.loads(msg)["type"], "abort")

            # 中断后的残留音频帧应被丢弃
            await dev._from_server(b"\x01\x02")
            self.assertEqual(len(dev.player.buffer), 0)

            # 下一次 tts start 恢复接收
            await dev._from_server(json.dumps({"type": "tts", "state": "start"}))
            await dev._from_server(b"\x01\x02")
            self.assertGreater(len(dev.player.buffer), 0)
        finally:
            await dev.close()

    async def test_native_xiaoai_wake_preempt_and_auto_resume(self):
        mgr = audio_bridge.AudioBridgeManager(udp_port=0)
        mgr.transport = _FakeTransport()
        mgr.bound_port = 4400
        calls = []

        async def fake_call(cmd, payload=None, timeout=5):
            calls.append(cmd)
            if cmd == "start_udp_audio":
                mgr.on_register(payload["session_token"], ("192.168.31.41", 55001))
            return None

        link = SimpleNamespace(call=fake_call)
        speaker = SimpleNamespace(state="idle")
        fake_proc = _FakeProc([b"\x11\x22" * (audio_bridge.FRAME_BYTES // 2)])

        with mock.patch("asyncio.create_subprocess_exec", mock.AsyncMock(return_value=fake_proc)):
            await mgr.start(
                "xiaoai-192.168.31.41",
                link,
                speaker,
                ffmpeg_bin="/usr/bin/true",
                devices=[{"index": "0", "name": "BlackHole 2ch", "virtual": True}],
            )
            self.assertFalse(mgr.paused)

            # 原生「小爱同学」唤醒：立即暂停并发送 stop_udp_audio
            await mgr.on_native_busy("xiaoai-192.168.31.41", keyword="小爱同学", initial_hold=0.12, quiet_hold=0.06)
            self.assertTrue(mgr.paused)
            self.assertTrue(mgr.native_busy)
            self.assertEqual(calls[-1], "stop_udp_audio")

            # SpeakerDevice 巡检在 native_busy 期间不应提前恢复推流
            await mgr.on_speaker_idle("xiaoai-192.168.31.41", delay_seconds=0.01)
            await asyncio.sleep(0.03)
            self.assertTrue(mgr.paused)

            # 小爱正在出声期间（ch3 活跃）顺延等待
            mgr.on_native_playback("xiaoai-192.168.31.41")
            await asyncio.sleep(0.04)
            self.assertTrue(mgr.paused)

            # 小爱说完静默超过 hold 时间后自动恢复推流
            for _ in range(25):
                if not mgr.paused:
                    break
                await asyncio.sleep(0.02)
            self.assertFalse(mgr.paused)
            self.assertFalse(mgr.native_busy)
            self.assertEqual(calls[-1], "start_udp_audio")
            await mgr.stop("xiaoai-192.168.31.41")

    async def test_self_wake_guard_and_aec_dc_passthrough(self):
        import json
        import numpy as np
        from core.gateway.xiaoai.device import SpeakerDevice
        from core.gateway.xiaoai.protocol import EchoCanceller, mic_mono
        from core.gateway.xiaoai.server import XiaoaiServer

        # 1. ch3 停放后停留恒定直流偏置 -256 时，EchoCanceller 应直接透传且不残留尾音缓存
        aec = EchoCanceller()
        mic = np.arange(1024, dtype="<i2")
        dc_ref = np.full(1024, -256, dtype="<i2")
        raw_dc = np.stack([mic, mic, mic, dc_ref], axis=1).astype("<i2").tobytes()
        pcm_dc = mic_mono(raw_dc)
        self.assertEqual(aec.cancel_raw(raw_dc, pcm_dc), pcm_dc)
        self.assertEqual(len(aec.mic_buf), 0)

        # 2. Player.recently_said 保留完整句子（超过 20 字）并在播放及尾音窗口内命中自喊唤醒词
        now = [100.0]
        link = SimpleNamespace(call=mock.AsyncMock(), play=mock.AsyncMock(), stop_play=mock.AsyncMock())
        dev = SpeakerDevice(link, SimpleNamespace(), "xiaoai-1", "192.168.31.41", "豆包", clock=lambda: now[0])
        dev.player.clock = lambda: now[0]
        try:
            long_text = "我是字节跳动自主研发训练的人工智能豆包哦"
            await dev._from_server(json.dumps({"type": "tts", "state": "start"}))
            await dev._from_server(json.dumps({"type": "tts", "state": "sentence_start", "text": long_text}))
            dev.player.add(b"\x01\x00" * 2400)  # 0.1s at 24kHz
            await asyncio.sleep(0.05)

            self.assertTrue(dev.player.recently_said("豆包"))
            self.assertFalse(dev.player.recently_said("宗主"))

            # 超过尾音窗口后不再拦截正常用户唤醒
            now[0] = 105.0
            self.assertFalse(dev.player.recently_said("豆包"))

            # 3. XiaoaiServer._woken：音箱自己刚念出"豆包"时忽略自唤醒，但正常打断词与未念出的唤醒词仍生效
            now[0] = 100.05
            srv = XiaoaiServer({}, SimpleNamespace())
            srv.stop_words = {"停停停"}
            srv._reply = mock.AsyncMock()
            srv._stop_only = mock.AsyncMock()
            notes = []
            with mock.patch("core.gateway.xiaoai.server.status.note_wake") as note_wake:
                srv._woken(link, None, "豆包", note=notes.append, device=dev)
                await asyncio.sleep(0)
                self.assertTrue(any("忽略自唤醒" in n for n in notes))
                srv._reply.assert_not_called()
                note_wake.assert_not_called()

                # 换喊未出现在播放句子里的其他呼名，应正常触发唤醒
                srv._woken(link, None, "宗主", note=notes.append, device=dev)
                await asyncio.sleep(0)
                self.assertEqual(srv._reply.call_count, 1)

                # 打断词在播放期间仍可正常打断
                srv._woken(link, None, "停停停", note=notes.append, device=dev)
                await asyncio.sleep(0)
                self.assertEqual(srv._stop_only.call_count, 1)
        finally:
            await dev.close()

    async def test_fast_mic_open_after_wake_reply_and_smooth_trim(self):
        import numpy as np
        from core.gateway.xiaoai import prompts
        from core.gateway.xiaoai.device import SpeakerDevice, VirtualSocket

        # 1. prompts.trim 对过渡边距做平滑淡入淡出，同时不破坏核心语音段
        rate = 24000
        lead_noise = np.full(rate * 40 // 1000, 120, dtype="<i2")
        core = np.tile(np.array([6000, -6000], dtype="<i2"), rate * 50 // 2000)
        tail_noise = np.full(rate * 40 // 1000, -120, dtype="<i2")
        trimmed = prompts.trim((np.concatenate([lead_noise, core, tail_noise])).tobytes(), rate)
        out = np.frombuffer(trimmed, dtype="<i2")
        self.assertEqual(abs(int(out[0])), 0)
        self.assertEqual(abs(int(out[-1])), 0)
        self.assertIn(core.tobytes(), trimmed)

        # 2. echo_tail=0.15 与 playback_seconds 上限让"在"刚说完即迅速开麦并刷新监听超时起点
        now = [10.0]
        link = SimpleNamespace(call=mock.AsyncMock(), play=mock.AsyncMock(), stop_play=mock.AsyncMock())
        dev = SpeakerDevice(link, SimpleNamespace(), "xiaoai-1", "192.168.31.41", "豆包",
                            clock=lambda: now[0], echo_tail=0.15)
        sent = []
        try:
            dev.socket = VirtualSocket({}, "192.168.31.41", mock.AsyncMock(), lambda: None)
            dev.socket.put = sent.append
            dev.handler = SimpleNamespace(session_id="sid-1", sample_rate=24000, close=mock.AsyncMock())
            dev.connect = mock.AsyncMock(return_value=True)

            await dev.start_listening(expect_playback=True, playback_seconds=0.3)
            self.assertAlmostEqual(dev.wait_limit, 0.65)
            now[0] = 10.6
            # "在"出声后仅需 0.15s 回声尾窗即可开麦，不吞掉紧接着说的前半句
            dev.on_mic(b"\x01\x00" * 960, playing=True)   # 0.06s
            dev.on_mic(b"\x01\x00" * 960, playing=False)  # +0.06s (< 0.15s)
            self.assertFalse(dev.mic_open)
            dev.on_mic(b"\x01\x00" * 1920, playing=False) # +0.12s (累计 0.18s >= 0.15s)
            self.assertTrue(dev.mic_open)
            self.assertEqual(dev.listen_since, 10.6)
            self.assertTrue(any(isinstance(m, bytes) for m in sent))
        finally:
            await dev.close()


if __name__ == "__main__":
    unittest.main()
