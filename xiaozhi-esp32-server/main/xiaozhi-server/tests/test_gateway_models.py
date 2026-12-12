"""Model management registry, secret masking, connectivity test, and flywheel integration."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx

from core.gateway import control, models_store, settings
from core.gateway.flywheel import inspector, rules


class ModelsStoreTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for mod, attr, fname in (
            (settings, "PATH", "gateway_settings.json"),
            (rules, "RULES_PATH", "rules.json"),
        ):
            p = mock.patch.object(mod, attr, self.dir / fname)
            p.start()
            self.addCleanup(p.stop)

    def test_crud_secret_masking_and_flywheel_resolution(self):
        base_config = {
            "selected_module": {"LLM": "DoubaoLLM"},
            "LLM": {
                "DoubaoLLM": {
                    "type": "openai",
                    "base_url": "https://ark.example.com/api/v3",
                    "model_name": "doubao-lite",
                    "api_key": "yaml-secret",
                },
                "AliLLM": {
                    "type": "openai",
                    "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                    "model_name": "qwen-flash",
                    "api_key": "你的deepseek web key",
                },
            },
        }

        res = control.model_action(base_config, "set_model", {
            "id": "deepseek-v3",
            "title": "DeepSeek V3",
            "base_url": "https://api.deepseek.com/v1",
            "model_name": "deepseek-chat",
            "api_key": "ds-secret-1",
        })
        self.assertIn("DeepSeek V3", res["message"])

        view = control.settings_view(base_config)["models"]
        self.assertEqual({m["id"] for m in view}, {"DoubaoLLM", "deepseek-v3"})
        self.assertNotIn("yaml-secret", json.dumps(view))
        self.assertNotIn("ds-secret-1", json.dumps(view))

        # Updating without api_key preserves existing secret
        control.model_action(base_config, "set_model", {
            "id": "deepseek-v3",
            "title": "DeepSeek V3.1",
            "base_url": "https://api.deepseek.com/v1",
            "model_name": "deepseek-chat",
            "api_key": "",
        })
        resolved = models_store.resolve_model(base_config, "deepseek-v3")
        self.assertEqual(resolved["api_key"], "ds-secret-1")
        self.assertEqual(resolved["title"], "DeepSeek V3.1")

        # Flywheel inspector resolves selected model by ID
        rules.save_rules({"inspector_model_id": "deepseek-v3"})
        llm_cfg = inspector._resolve_inspector_llm(base_config, rules.get_rules())
        self.assertEqual(llm_cfg["model"], "deepseek-chat")
        self.assertEqual(llm_cfg["api_key"], "ds-secret-1")

        # Cannot delete YAML builtin model; can delete gateway-added model
        with self.assertRaises(control.ControlError):
            control.model_action(base_config, "delete_model", {"id": "DoubaoLLM"})
        control.model_action(base_config, "delete_model", {"id": "deepseek-v3"})
        self.assertIsNone(models_store.resolve_model(base_config, "deepseek-v3"))

    def test_model_connectivity_test(self):
        cfg = {
            "LLM": {
                "DoubaoLLM": {
                    "base_url": "https://ark.example.com/api/v3",
                    "model_name": "doubao-lite",
                    "api_key": "k-1",
                }
            }
        }

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(str(request.url), "https://ark.example.com/api/v3/chat/completions")
            return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

        out = models_store.test_model(cfg, {"id": "DoubaoLLM"}, transport=httpx.MockTransport(handler))
        self.assertIn("模型连通正常", out["message"])


if __name__ == "__main__":
    unittest.main()
