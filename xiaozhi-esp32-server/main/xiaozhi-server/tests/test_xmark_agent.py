import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import httpx

from core import gateway
from core.gateway import control, modules, settings
from core.gateway.agent_session import Done, Error, ErrorKind, TextDelta
from core.gateway.agents.xmark_agent import XMarkAgent, XMarkSession, effective_config


class XMarkAgentTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.object(settings, "PATH", Path(tmp.name) / "gateway_settings.json")
        patcher.start()
        self.addCleanup(patcher.stop)
    def test_agent_registered_in_gateway(self):
        self.assertIn("xmark", gateway.AGENTS)
        agent = gateway.AGENTS["xmark"]
        self.assertIsInstance(agent, XMarkAgent)
        self.assertFalse(agent.enabled({}))
        self.assertTrue(agent.enabled({"xmark": {"enabled": True}}))

    async def test_session_posts_question_and_yields_reply(self):
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["secret"] = request.headers.get("X-Webhook-Secret")
            captured["body"] = json.loads(request.content.decode("utf-8"))
            return httpx.Response(200, json={"ok": True, "reply": "家里目前有抽纸 7 包。"})

        conn = SimpleNamespace(
            config={
                "xmark": {
                    "enabled": True,
                    "webhook_url": "http://192.168.31.225:3000/api/v1/xiaoai/webhook",
                    "webhook_secret": "xmark-xiaoai-2026",
                    "device_name": "客厅音箱",
                }
            },
            headers={"device-id": "oh2p-1"},
        )
        session = XMarkSession(conn, transport=httpx.MockTransport(handler))
        events = [ev async for ev in session.send("帮我查一下我有什么物品")]

        self.assertEqual(captured["url"], "http://192.168.31.225:3000/api/v1/xiaoai/webhook")
        self.assertEqual(captured["secret"], "xmark-xiaoai-2026")
        self.assertEqual(captured["body"]["question"], "帮我查一下我有什么物品")
        self.assertEqual(captured["body"]["device_name"], "客厅音箱")
        self.assertEqual(events, [TextDelta("家里目前有抽纸 7 包。"), Done()])

    async def test_session_handles_unauthorized(self):
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"code": "UNAUTHORIZED"})

        conn = SimpleNamespace(
            config={"xmark": {"enabled": True, "webhook_url": "http://127.0.0.1:3000/api/v1/xiaoai/webhook"}},
            headers={},
        )
        session = XMarkSession(conn, transport=httpx.MockTransport(handler))
        events = [ev async for ev in session.send("查物品")]
        self.assertEqual(len(events), 1)
        self.assertIsInstance(events[0], Error)
        self.assertEqual(events[0].kind, ErrorKind.AUTH)

    async def test_session_streams_sse_deltas(self):
        def handler(request: httpx.Request) -> httpx.Response:
            self.assertIn("text/event-stream", request.headers.get("Accept", ""))
            sse = (
                'event: delta\ndata: {"text": "客厅里"}\n\n'
                'event: delta\ndata: {"text": "有一袋南瓜脆。"}\n\n'
                'event: done\ndata: {"ok": true, "reply": "客厅里有一袋南瓜脆。"}\n\n'
            )
            return httpx.Response(200, text=sse, headers={"Content-Type": "text/event-stream"})

        conn = SimpleNamespace(
            config={"xmark": {"enabled": True, "webhook_url": "http://127.0.0.1:3000/api/v1/xiaoai/webhook"}},
            headers={},
        )
        session = XMarkSession(conn, transport=httpx.MockTransport(handler))
        events = [ev async for ev in session.send("晚上吃什么零食")]
        self.assertEqual(events, [TextDelta("客厅里"), TextDelta("有一袋南瓜脆。"), Done()])

    async def test_gateway_settings_override_config_and_preserve_secret(self):
        base_config = {
            "xmark": {
                "enabled": False,
                "webhook_url": "http://192.168.31.56:3000/api/v1/xiaoai/webhook",
                "webhook_secret": "initial-secret",
                "device_name": "客厅音箱",
                "timeout_seconds": 15,
            }
        }
        res = await control.settings_action(
            base_config,
            "set_xmark",
            {
                "enabled": True,
                "webhook_url": "http://127.0.0.1:3000/api/v1/xiaoai/webhook",
                "webhook_secret": "",
                "device_name": "书房音箱",
                "timeout_seconds": 20,
            },
        )
        self.assertIn("已开启并保存", res["message"])

        eff = effective_config(base_config)
        self.assertTrue(eff["enabled"])
        self.assertEqual(eff["webhook_url"], "http://127.0.0.1:3000/api/v1/xiaoai/webhook")
        self.assertEqual(eff["webhook_secret"], "initial-secret")
        self.assertEqual(eff["device_name"], "书房音箱")
        self.assertEqual(eff["timeout_seconds"], 20.0)
        self.assertTrue(gateway.AGENTS["xmark"].enabled(base_config))

        view = control.settings_view(base_config)["xmark"]
        self.assertTrue(view["has_secret"])
        self.assertNotIn("initial-secret", json.dumps(view, ensure_ascii=False))

        mod = {m["kind"]: m for m in modules.collect(base_config)}["AI（xMark）"]
        self.assertEqual(mod["state"], "ok")
        self.assertNotIn("initial-secret", json.dumps(mod, ensure_ascii=False))
        self.assertNotIn("127.0.0.1:3000", json.dumps(mod, ensure_ascii=False))

    async def test_set_xmark_validation(self):
        for bad in (
            {"enabled": True, "webhook_url": ""},
            {"enabled": True, "webhook_url": "ftp://127.0.0.1:3000/hook"},
            {"enabled": True, "webhook_url": "http://127.0.0.1:3000/hook", "timeout_seconds": 0},
        ):
            with self.assertRaises(control.ControlError, msg=bad):
                await control.settings_action({}, "set_xmark", bad)

    async def test_dynamic_webhook_agent_crud_and_modules(self):
        res = await control.settings_action({}, "set_agent", {
            "id": "finance",
            "title": "记账助手",
            "enabled": True,
            "webhook_url": "http://127.0.0.1:4100/hook",
            "webhook_secret": "fin-sec",
            "device_name": "客厅音箱",
            "timeout_seconds": 10,
            "call_names": "记账、账本",
        })
        self.assertIn("记账助手", res["message"])
        self.assertIn("finance", gateway.AGENTS)
        self.assertTrue(gateway.AGENTS["finance"].enabled({}))
        self.assertEqual(gateway.agent_call_names({})["finance"], ["记账", "账本"])

        await control.settings_action({}, "set_default_agent", "finance")
        self.assertEqual(gateway._settings({})[1], "finance")

        mod = {m["kind"]: m for m in modules.collect({})}["智能体（finance）"]
        self.assertEqual(mod["state"], "ok")
        self.assertNotIn("fin-sec", json.dumps(mod, ensure_ascii=False))
        self.assertNotIn("4100", json.dumps(mod, ensure_ascii=False))

        await control.settings_action({}, "delete_agent", {"id": "finance"})
        self.assertNotIn("finance", gateway.AGENTS)
        self.assertIsNone(gateway._settings({})[1])

    async def test_webhook_session_captures_telemetry(self):
        def handler(_request: httpx.Request) -> httpx.Response:
            sse = (
                'event: delta\ndata: {"text": "收到。"}\n\n'
                'event: done\ndata: {"ok": true, "reply": "收到。", "telemetry": {"route": "L1_FAST", "llm_ms": 0}}\n\n'
            )
            return httpx.Response(200, text=sse, headers={"Content-Type": "text/event-stream"})

        conn = SimpleNamespace(
            config={"xmark": {"enabled": True, "webhook_url": "http://127.0.0.1:3000/api/v1/xiaoai/webhook"}},
            headers={},
        )
        session = XMarkSession(conn, transport=httpx.MockTransport(handler))
        events = [ev async for ev in session.send("查一下")]
        self.assertEqual(events, [TextDelta("收到。"), Done()])
        self.assertEqual(session.last_telemetry, {"route": "L1_FAST", "llm_ms": 0})

    def test_runtime_paths_honor_homebot_data_dir(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with mock.patch.dict("os.environ", {"HOMEBOT_DATA_DIR": tmpdir}):
                from core import paths
                self.assertEqual(paths.data_dir(), Path(tmpdir))
                self.assertEqual(paths.data_path("gateway_settings.json"), Path(tmpdir) / "gateway_settings.json")


if __name__ == "__main__":
    unittest.main()
