import json
import unittest
from types import SimpleNamespace

import httpx

from core import gateway
from core.gateway.agent_session import Done, Error, ErrorKind, TextDelta
from core.gateway.agents.xmark_agent import XMarkAgent, XMarkSession


class XMarkAgentTest(unittest.IsolatedAsyncioTestCase):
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


if __name__ == "__main__":
    unittest.main()
