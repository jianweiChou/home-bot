"""Tests for custom voice pack registry, Doubao V3 TTS provider, and control integration."""
import base64
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from core.gateway import control, settings, status, voices_store
from core.providers.tts.doubao_v3 import TTSProvider as DoubaoV3TTS
from core.utils.modules_initialize import initialize_tts


class _FakeStreamResp:
    def __init__(self, status_code: int, lines: list[str], body: bytes = b""):
        self.status_code = status_code
        self._lines = lines
        self._body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def aread(self):
        return self._body

    async def aiter_lines(self):
        for line in self._lines:
            yield line


class _FakeAsyncClient:
    def __init__(self, resp: _FakeStreamResp, captured: dict):
        self._resp = resp
        self._captured = captured

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def stream(self, method, url, headers=None, json=None):
        self._captured["method"] = method
        self._captured["url"] = url
        self._captured["headers"] = headers
        self._captured["json"] = json
        return self._resp


class DoubaoV3TTSTest(unittest.IsolatedAsyncioTestCase):
    async def test_streams_jsonl_audio_and_writes_mp3(self):
        chunk1 = base64.b64encode(b"ID3").decode()
        chunk2 = base64.b64encode(b"MP3DATA").decode()
        resp = _FakeStreamResp(
            200,
            [
                json.dumps({"event": "ready", "session_id": "s1"}),
                json.dumps({"event": "audio", "audio": chunk1}),
                json.dumps({"event": "audio", "audio": chunk2}),
                json.dumps({"event": "final", "is_final": True}),
            ],
        )
        captured = {}
        provider = DoubaoV3TTS(
            {
                "voice": "zh_female_vv_uranus_bigtts",
                "api_key": "test-api-key-123",
                "model_id": "doubao-seed-tts-3.0",
                "output_dir": "tmp/",
            },
            True,
        )
        with mock.patch("core.providers.tts.doubao_v3.httpx.AsyncClient", return_value=_FakeAsyncClient(resp, captured)):
            raw = await provider.text_to_speak("你好小爱", None)

        self.assertEqual(raw, b"ID3MP3DATA")
        self.assertEqual(captured["method"], "POST")
        self.assertIn("/zh_female_vv_uranus_bigtts/streaming", captured["url"])
        self.assertEqual(captured["headers"]["X-Api-Key"], "test-api-key-123")
        self.assertEqual(captured["json"]["model_id"], "doubao-seed-tts-3.0")

    async def test_raises_on_http_error(self):
        resp = _FakeStreamResp(401, [], body=b'{"error":"unauthorized"}')
        provider = DoubaoV3TTS({"voice": "v1", "api_key": "bad", "output_dir": "tmp/"}, True)
        with mock.patch("core.providers.tts.doubao_v3.httpx.AsyncClient", return_value=_FakeAsyncClient(resp, {})):
            with self.assertRaises(RuntimeError):
                await provider.text_to_speak("hi", None)


class VoicePackStoreAndControlTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(settings, "PATH", Path(self.tmp.name) / "gateway_settings.json")
        p.start()
        self.addCleanup(p.stop)

    async def test_crud_masking_dropdown_and_initialize_tts(self):
        cfg = {"selected_module": {"TTS": "EdgeTTS"}, "TTS": {"EdgeTTS": {"type": "edge", "voice": "zh-CN-XiaoxiaoNeural"}}}

        res = await control.settings_action(
            cfg,
            "set_voice_pack",
            {
                "id": "doubao_taoyao",
                "label": "豆包 3.0 · 桃夭",
                "engine": "doubao_v3",
                "voice": "zh_female_taoyao",
                "model_id": "doubao-seed-tts-3.0",
                "api_key": "sk-secret-value-9999",
            },
        )
        self.assertIn("豆包 3.0 · 桃夭", res["message"])

        view = control.settings_view(cfg)
        self.assertEqual(len(view["voice_packs"]), 1)
        pack = view["voice_packs"][0]
        self.assertTrue(pack["has_api_key"])
        self.assertNotIn("sk-secret-value-9999", json.dumps(view))
        self.assertEqual(view["voice_presets"][0]["id"], "pack:doubao_taoyao")

        # Edit without re-entering api_key preserves existing secret
        await control.settings_action(
            cfg,
            "set_voice_pack",
            {
                "id": "doubao_taoyao",
                "label": "豆包 3.0 · 桃夭新版",
                "engine": "doubao_v3",
                "voice": "zh_female_taoyao_v2",
                "api_key": "",
            },
        )
        full_pack = voices_store.get_voice_pack("doubao_taoyao", include_secrets=True)
        self.assertEqual(full_pack["api_key"], "sk-secret-value-9999")
        self.assertEqual(full_pack["voice"], "zh_female_taoyao_v2")

        # Select the custom voice pack and verify initialize_tts creates DoubaoV3TTS
        fake_conn = SimpleNamespace(tts=SimpleNamespace(voice="zh-CN-XiaoxiaoNeural"))
        status._conns[997] = fake_conn
        self.addCleanup(status._conns.pop, 997, None)

        sel_res = await control.settings_action(cfg, "set_tts_voice", {"voice": "pack:doubao_taoyao"})
        self.assertIn("豆包 3.0 · 桃夭新版", sel_res["message"])
        self.assertEqual(control.settings_view(cfg)["tts_voice"], "pack:doubao_taoyao")
        self.assertIsInstance(fake_conn.tts, DoubaoV3TTS)
        self.assertEqual(fake_conn.tts.voice, "zh_female_taoyao_v2")
        self.assertEqual(fake_conn.tts.api_key, "sk-secret-value-9999")

        tts_inst = initialize_tts(cfg)
        self.assertIsInstance(tts_inst, DoubaoV3TTS)

        # Delete voice pack clears active pack selection
        del_res = await control.settings_action(cfg, "delete_voice_pack", {"id": "doubao_taoyao"})
        self.assertIn("已删除", del_res["message"])
        self.assertEqual(control.settings_view(cfg)["voice_packs"], [])
        self.assertEqual(control.settings_view(cfg)["tts_voice"], "zh-CN-XiaoxiaoNeural")


if __name__ == "__main__":
    unittest.main()
