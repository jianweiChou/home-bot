"""Stage 3: Flywheel rules, metrics, AI inspection schema, guardrails, and rollback."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from core.gateway import control, conversations, settings
from core.gateway.flywheel import inspector, metrics, rules
from core.utils import asr_text


class FlywheelTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for mod, attr, fname in (
            (settings, "PATH", "gateway_settings.json"),
            (rules, "RULES_PATH", "rules.json"),
            (inspector, "OPT_PATH", "optimizations.jsonl"),
        ):
            p = mock.patch.object(mod, attr, self.dir / fname)
            p.start()
            self.addCleanup(p.stop)
        cp = mock.patch.object(conversations, "CONV_DIR", self.dir / "conversations")
        cp.start()
        self.addCleanup(cp.stop)
        conversations._last_by_device.clear()

    def test_rules_save_and_validation(self):
        saved = rules.save_rules({"auto_apply_hotwords": False, "max_hotwords_per_run": 3, "schedule_hour": 4})
        self.assertFalse(saved["auto_apply_hotwords"])
        self.assertEqual(saved["max_hotwords_per_run"], 3)
        self.assertTrue(saved["require_approval_for_prompt"])

        with self.assertRaises(rules.RuleError):
            rules.save_rules({"schedule_hour": 25})
        with self.assertRaises(rules.RuleError):
            rules.save_rules({"max_hotwords_per_run": 0})

    def test_inspection_guardrails_asr_injection_and_rollback(self):
        now = time.time()
        conversations.record_turn({
            "ts": now - 10,
            "device_id": "d1",
            "layer": "agent",
            "agent": "xmark",
            "raw": "愁智在哪",
            "text": "抽纸在哪",
            "status": "ok",
            "first_audio_ms": 900,
            "total_ms": 1200,
            "telemetry": {"route": "L1_FAST", "cache_hit": True},
        })
        conversations.record_turn({
            "ts": now - 5,
            "device_id": "d1",
            "layer": "agent",
            "agent": "xmark",
            "raw": "愁智在哪",
            "text": "抽纸在哪",
            "status": "ok",
            "first_audio_ms": 1800,
            "total_ms": 2100,
            "telemetry": {"route": "L2_LLM", "cache_hit": False},
        })

        # 1) Auto-apply high-confidence bus correction
        def fake_llm_auto(_items, _agent):
            return {
                "summary": "发现高频听错",
                "actions": [{
                    "id": "a1",
                    "kind": "add_correction",
                    "scope": "bus",
                    "target_agent": "xmark",
                    "before": None,
                    "after": {"from": "愁智", "to": "抽纸"},
                    "reason": "重复误识别",
                    "confidence": 0.92,
                    "evidence_ids": [],
                }],
            }

        opt = inspector.run_inspection({}, agent="xmark", trigger="manual", llm_fn=fake_llm_auto)
        self.assertEqual(opt["status"], "auto_applied")
        self.assertIn("愁智", asr_text.corrections_of({}).get("抽纸", []))
        self.assertEqual(asr_text.fix_asr_result("愁智在哪", {}), "抽纸在哪")

        # Rollback restores ASR corrections
        rb = control.flywheel_action({}, "flywheel_rollback_opt", {"id": opt["id"]})
        self.assertEqual(rb["optimization"]["status"], "rolled_back")
        self.assertNotIn("愁智", asr_text.corrections_of({}).get("抽纸", []))

    def test_prompt_and_external_code_suggestion_require_approval(self):
        now = time.time()
        conversations.record_turn({
            "ts": now,
            "device_id": "d1",
            "layer": "agent",
            "agent": "xmark",
            "text": "酸奶还剩多少",
            "total_ms": 1900,
            "telemetry": {"route": "L2_LLM"},
        })

        def fake_llm_mixed(_items, _agent):
            return {
                "summary": "发现外部快路径建议",
                "actions": [{
                    "id": "a2",
                    "kind": "code_suggestion",
                    "scope": "external",
                    "target_agent": "xmark",
                    "before": "走 L2_LLM",
                    "after": "在 fast-matcher 增加同义词",
                    "reason": "高频查询",
                    "confidence": 0.95,
                    "evidence_ids": [],
                }],
            }

        opt = inspector.run_inspection({}, agent="xmark", trigger="manual", llm_fn=fake_llm_mixed)
        self.assertEqual(opt["status"], "pending")
        applied = control.flywheel_action({}, "flywheel_apply_opt", {"id": opt["id"]})
        self.assertEqual(applied["optimization"]["status"], "applied")

        m_turn = metrics.compute_metrics(agent="xmark", days=7, granularity="turn")
        self.assertEqual(m_turn["summary"]["count"], 1)
        self.assertEqual(len(m_turn["series"]), 1)

        m_day = metrics.compute_metrics(agent="xmark", days=7, granularity="day")
        self.assertEqual(len(m_day["series"]), 1)

    def test_auto_rollback_on_error_spike(self):
        now = time.time()
        # Before: 2 clean turns
        for i in range(2):
            conversations.record_turn({"ts": now - 100 + i, "device_id": "d1", "layer": "agent", "agent": "xmark", "text": f"ok{i}"})

        def fake_llm(_items, _agent):
            return {
                "summary": "自动热词",
                "actions": [{"kind": "add_hotword", "scope": "bus", "target_agent": "xmark", "after": "酸奶", "confidence": 0.95}],
            }

        opt = inspector.run_inspection({}, agent="xmark", llm_fn=fake_llm)
        self.assertEqual(opt["status"], "auto_applied")
        self.assertIn("酸奶", asr_text.hotwords_of({}))

        # After: 5 error turns -> error rate spikes from 0% to 100%
        for i in range(5):
            conversations.record_turn({
                "ts": opt["applied_at"] + 1 + i,
                "device_id": "d1",
                "layer": "agent",
                "agent": "xmark",
                "text": f"err{i}",
                "status": "error",
            })

        rolled = inspector.check_auto_rollback()
        self.assertEqual(rolled, [opt["id"]])
        self.assertNotIn("酸奶", asr_text.hotwords_of({}))

    def test_inspector_llm_config_and_custom_provider(self):
        import httpx

        rules.save_rules({
            "inspector_llm_mode": "custom",
            "inspector_base_url": "https://api.example.com/v1",
            "inspector_model": "my-inspector-model",
            "inspector_api_key": "secret-key-123",
        })
        pub = rules.get_public_rules()
        self.assertTrue(pub["has_inspector_api_key"])
        self.assertNotIn("inspector_api_key", pub)

        # Saving empty key preserves existing secret
        rules.save_rules({"inspector_model": "my-inspector-v2", "inspector_api_key": ""})
        self.assertEqual(rules.get_rules()["inspector_api_key"], "secret-key-123")

        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["auth"] = request.headers.get("Authorization")
            return httpx.Response(200, json={
                "choices": [{
                    "message": {
                        "content": '{"summary": "AI 建议", "actions": [{"kind": "add_hotword", "scope": "bus", "target_agent": "xmark", "after": "牛奶", "confidence": 0.9}]}'
                    }
                }]
            })

        res = inspector._call_llm_inspector(
            {},
            [{"id": "c1", "text": "牛乃在哪"}],
            "xmark",
            rules.get_rules(),
            transport=httpx.MockTransport(handler),
        )
        self.assertEqual(captured["url"], "https://api.example.com/v1/chat/completions")
        self.assertEqual(captured["auth"], "Bearer secret-key-123")
        self.assertEqual(res["summary"], "AI 建议")


if __name__ == "__main__":
    unittest.main()
