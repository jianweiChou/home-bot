"""Unit tests for core.gateway.models_store."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.gateway import models_store, settings


class ModelsStoreTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.object(settings, "PATH", Path(tmp.name) / "gateway_settings.json")
        patcher.start()
        self.addCleanup(patcher.stop)

        self.config = {
            "selected_module": {"LLM": "DoubaoLLM"},
            "LLM": {
                "DoubaoLLM": {
                    "type": "openai",
                    "base_url": "https://ark.cn-beijing.volces.com/api/v3",
                    "model_name": "doubao-seed-2-1-lite-260915",
                    "api_key": "real-doubao-key",
                },
                "LMStudioLLM": {
                    "type": "openai",
                    "url": "http://localhost:1234/v1",
                    "model_name": "deepseek-r1-distill-llama-8b@q4_k_m",
                    "api_key": "lm-studio",
                },
                "ExtraConfigLLM": {
                    "type": "openai",
                    "base_url": "https://api.example.com/v1",
                    "model_name": "example-chat",
                    "api_key": "real-extra-key",
                },
            },
        }

    def test_filters_unconfigured_lmstudio_placeholder(self):
        ids = [m["id"] for m in models_store.list_models(self.config)]
        self.assertIn("DoubaoLLM", ids)
        self.assertIn("ExtraConfigLLM", ids)
        self.assertNotIn("LMStudioLLM", ids)

    def test_delete_gateway_model(self):
        models_store.save_model(self.config, {
            "id": "custom-chat",
            "title": "Custom",
            "base_url": "https://api.custom.dev/v1",
            "model_name": "custom-1",
            "api_key": "sk-custom",
        })
        self.assertIn("custom-chat", [m["id"] for m in models_store.list_models(self.config)])

        msg = models_store.delete_model(self.config, {"id": "custom-chat"})
        self.assertIn("custom-chat", msg)
        self.assertNotIn("custom-chat", [m["id"] for m in models_store.list_models(self.config)])

    def test_delete_config_and_override_model_then_resave(self):
        # Override a config-sourced model first
        models_store.save_model(self.config, {
            "id": "ExtraConfigLLM",
            "title": "Extra Override",
            "base_url": "https://api.example.com/v1",
            "model_name": "example-chat-v2",
            "api_key": "real-extra-key-2",
        })
        entry = next(m for m in models_store.list_models(self.config) if m["id"] == "ExtraConfigLLM")
        self.assertEqual(entry["source"], "override")

        # Deleting should hide it completely instead of falling back to config
        models_store.delete_model(self.config, {"id": "ExtraConfigLLM"})
        self.assertNotIn("ExtraConfigLLM", [m["id"] for m in models_store.list_models(self.config)])

        # Re-adding the same ID brings it back
        models_store.save_model(self.config, {
            "id": "ExtraConfigLLM",
            "title": "Extra Restored",
            "base_url": "https://api.example.com/v1",
            "model_name": "example-chat-v3",
            "api_key": "real-extra-key-3",
        })
        self.assertIn("ExtraConfigLLM", [m["id"] for m in models_store.list_models(self.config)])

    def test_cannot_delete_default_selected_model(self):
        with self.assertRaises(models_store.ModelError):
            models_store.delete_model(self.config, {"id": "DoubaoLLM"})
        self.assertIn("DoubaoLLM", [m["id"] for m in models_store.list_models(self.config)])


if __name__ == "__main__":
    unittest.main()
