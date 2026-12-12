"""Stage 2: Persistent isolated/global conversation logs, auto-tagging, feedback and export."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from core.gateway import control, conversations


class ConversationsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        patcher = mock.patch.object(conversations, "CONV_DIR", self.dir)
        patcher.start()
        self.addCleanup(patcher.stop)
        conversations._last_by_device.clear()

    def test_dual_view_isolation_and_query(self):
        now = time.time()
        r1 = conversations.record_turn({
            "ts": now,
            "device_id": "xiaoai-1",
            "device_name": "客厅音箱",
            "layer": "agent",
            "agent": "xmark",
            "target": "xMark 物品管家",
            "raw": "愁智在哪",
            "text": "抽纸在哪",
            "reply": "客厅茶几上有 3 包。",
            "status": "ok",
            "telemetry": {"route": "L1_FAST", "cache_hit": True},
        })
        conversations.record_turn({
            "ts": now + 1,
            "device_id": "xiaoai-1",
            "device_name": "客厅音箱",
            "layer": "agent",
            "agent": "grok_bot",
            "target": "Grok Bot",
            "text": "帮我查新闻",
            "reply": "好的。",
            "status": "ok",
        })
        conversations.record_turn({
            "ts": now + 2,
            "device_id": "xiaoai-1",
            "layer": "wake",
            "agent": "",
            "target": "唤醒问候",
            "text": "拉布布",
        })

        all_res = conversations.query()
        self.assertEqual(all_res["total"], 3)
        self.assertEqual(set(all_res["agents"]), {"grok_bot", "xmark"})

        xmark_res = conversations.query(agent="xmark")
        self.assertEqual(xmark_res["total"], 1)
        self.assertEqual(xmark_res["items"][0]["id"], r1["id"])
        self.assertEqual(xmark_res["items"][0]["telemetry"]["route"], "L1_FAST")

        grok_res = conversations.query(agent="grok_bot")
        self.assertEqual(grok_res["total"], 1)
        self.assertEqual(grok_res["items"][0]["agent"], "grok_bot")

    def test_auto_tags_retry_timeout_and_feedback(self):
        now = time.time()
        first = conversations.record_turn({
            "ts": now,
            "device_id": "dev-a",
            "layer": "agent",
            "agent": "xmark",
            "text": "酸奶什么时候过期",
            "status": "timeout",
        })
        self.assertIn("timeout", first["auto_tags"])

        second = conversations.record_turn({
            "ts": now + 5,
            "device_id": "dev-a",
            "layer": "agent",
            "agent": "xmark",
            "text": "酸奶什么时候过期啊",
            "status": "ok",
        })
        self.assertIn("retry", second["auto_tags"])

        suspect = conversations.record_turn({
            "ts": now + 25,
            "device_id": "dev-a",
            "layer": "agent",
            "agent": "xmark",
            "text": "不对你听错了",
            "status": "ok",
        })
        self.assertIn("asr_suspect", suspect["auto_tags"])

        conversations.update_turn(second["id"], {"first_audio_ms": 810, "status": "interrupted", "add_tag": "interrupted"})
        res = control.conversation_feedback({"id": second["id"], "rating": "down", "note": "回答太慢"})
        self.assertEqual(res["item"]["first_audio_ms"], 810)
        self.assertIn("interrupted", res["item"]["auto_tags"])
        self.assertEqual(res["item"]["feedback"]["rating"], "down")

        down_only = conversations.query(agent="xmark", tag="down")
        self.assertEqual(down_only["total"], 1)
        self.assertEqual(down_only["items"][0]["id"], second["id"])

        md, ctype, fname = conversations.export_text(agent="xmark", tag="anomaly", fmt="markdown")
        self.assertIn("text/markdown", ctype)
        self.assertEqual(fname, "conversations-xmark.md")
        self.assertIn("酸奶什么时候过期", md)

        jl, _, jname = conversations.export_text(agent="xmark", fmt="jsonl")
        self.assertEqual(jname, "conversations-xmark.jsonl")
        lines = [json.loads(line) for line in jl.strip().splitlines()]
        self.assertEqual(len(lines), 3)


if __name__ == "__main__":
    unittest.main()
