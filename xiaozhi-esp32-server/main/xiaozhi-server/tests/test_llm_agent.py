import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import httpx

from core import gateway
from core.gateway import agent_store, control, models_store, modules, settings
from core.gateway.agent_session import Done, Error, ErrorKind, TextDelta
from core.gateway.agents.llm_agent import LLMAgent, LLMSession


class LLMAgentTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for target, name in (
            (settings, "gateway_settings.json"),
            (agent_store, "agent_sessions.json"),
        ):
            p = mock.patch.object(target, "PATH", Path(self.temp.name) / name)
            p.start()
            self.addCleanup(p.stop)
        gateway.sync_dynamic_agents()
        self.addCleanup(gateway.sync_dynamic_agents)
        modules._cache["at"] = 0.0
        self.config = {}
        models_store.save_model(
            self.config,
            {
                "id": "ds-chat",
                "title": "DeepSeek",
                "base_url": "https://api.example.test/v1",
                "model_name": "deepseek-chat",
                "api_key": "sk-secret-key",
            },
        )

    def _conn(self):
        return SimpleNamespace(
            config=self.config,
            headers={"device-id": "speaker-1"},
            device_id="speaker-1",
            logger=mock.MagicMock(),
            client_abort=False,
        )

    async def test_sse_streaming_and_bounded_history(self):
        await control.settings_action(
            self.config,
            "set_agent",
            {
                "id": "english",
                "kind": "llm",
                "title": "英语老师",
                "enabled": True,
                "model_id": "ds-chat",
                "system_prompt": "只用简短中英文回答。",
                "history_turns": 1,
                "timeout_seconds": 20,
                "call_names": "英语老师",
            },
        )

        seen_bodies = []

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.path, "/v1/chat/completions")
            self.assertEqual(request.headers["Authorization"], "Bearer sk-secret-key")
            body = json.loads(request.content.decode("utf-8"))
            seen_bodies.append(body)
            turn = len(seen_bodies)
            sse = (
                f'data: {{"choices":[{{"delta":{{"role":"assistant"}}}}]}}\n\n'
                f'data: {{"choices":[{{"delta":{{"content":"回答{turn}前半，"}}}}]}}\n\n'
                f'data: {{"choices":[{{"delta":{{"content":"后半。"}}}}]}}\n\n'
                f"data: [DONE]\n\n"
            ).encode("utf-8")
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=sse)

        session = LLMSession(self._conn(), "english", transport=httpx.MockTransport(handler))
        for q in ("第一问", "第二问", "第三问"):
            events = [ev async for ev in session.send(q)]
            self.assertIsInstance(events[-1], Done)
            reply = "".join(ev.text for ev in events if isinstance(ev, TextDelta))
            self.assertTrue(reply.startswith("回答"))
            self.assertEqual(session.last_telemetry["route"], "llm_direct")
            self.assertEqual(session.last_telemetry["model"], "deepseek-chat")

        # 第3次请求：system + 最近1轮(第二问, 回答2前半，后半。) + 第三问 = 4条消息
        self.assertEqual(
            seen_bodies[2]["messages"],
            [
                {"role": "system", "content": "只用简短中英文回答。"},
                {"role": "user", "content": "第二问"},
                {"role": "assistant", "content": "回答2前半，后半。"},
                {"role": "user", "content": "第三问"},
            ],
        )

    async def test_json_fallback_and_errors_do_not_pollute_history(self):
        await control.settings_action(
            self.config,
            "set_agent",
            {
                "id": "qa",
                "kind": "llm",
                "title": "百科",
                "enabled": True,
                "model_id": "ds-chat",
                "system_prompt": "",
                "history_turns": 2,
            },
        )
        mode = {"kind": "json"}

        def handler(request: httpx.Request) -> httpx.Response:
            if mode["kind"] == "json":
                return httpx.Response(200, json={"choices": [{"message": {"content": "非流式回答。"}}]})
            if mode["kind"] == "401":
                return httpx.Response(401, json={"error": "bad key"})
            raise httpx.ReadTimeout("timed out", request=request)

        session = LLMSession(self._conn(), "qa", transport=httpx.MockTransport(handler))
        evs = [ev async for ev in session.send("问题一")]
        self.assertEqual([ev.text for ev in evs if isinstance(ev, TextDelta)], ["非流式回答。"])
        self.assertEqual(len(session._history), 2)

        mode["kind"] = "401"
        evs = [ev async for ev in session.send("问题二")]
        self.assertEqual(evs[0].kind, ErrorKind.AUTH)
        self.assertEqual(len(session._history), 2)

        mode["kind"] = "timeout"
        evs = [ev async for ev in session.send("问题三")]
        self.assertEqual(evs[0].kind, ErrorKind.TIMEOUT)
        self.assertEqual(len(session._history), 2)

    async def test_control_modules_dispatch_and_missing_model_diagnostics(self):
        res = await control.settings_action(
            self.config,
            "set_agent",
            {
                "id": "tutor",
                "kind": "llm",
                "title": "家庭教师",
                "enabled": True,
                "model_id": "ds-chat",
                "history_turns": 4,
                "call_names": "老师",
            },
        )
        self.assertIn("已开启", res["message"])
        self.assertIsInstance(gateway.AGENTS["tutor"], LLMAgent)

        view = control.settings_view(self.config)
        tutor_item = next(a for a in view["agents"] if a["id"] == "tutor")
        self.assertEqual(tutor_item["kind"], "llm")
        self.assertEqual(tutor_item["model_id"], "ds-chat")
        self.assertEqual(tutor_item["model_title"], "DeepSeek")
        self.assertNotIn("sk-secret-key", json.dumps(view, ensure_ascii=False))

        mods = {m["name"]: m for m in modules.collect(self.config)}
        self.assertEqual(mods["家庭教师"]["state"], "ok")
        self.assertIn("DeepSeek", mods["家庭教师"]["detail"])

        # 通过呼名直达 LLMAgent 并流式输出
        handed = []

        async def fake_hand_over(conn, agent, text):
            handed.append((agent.name, text))
            return True

        with mock.patch("core.gateway.hand_over", fake_hand_over), \
                mock.patch("core.gateway.skills.music.command.handle_local_command", mock.AsyncMock(return_value=False)):
            self.assertTrue(await gateway.dispatch(self._conn(), "嗨 老师，解释一下黑洞"))
        self.assertEqual(handed, [("tutor", "解释一下黑洞")])

        # 关联模型被删后：模块显示 bad，session.send 给出友好语音错误
        models_store.delete_model(self.config, "ds-chat")
        mods_after = {m["name"]: m for m in modules.collect(self.config)}
        self.assertEqual(mods_after["家庭教师"]["state"], "bad")
        session = gateway.AGENTS["tutor"].session(self._conn())
        evs = [ev async for ev in session.send("你好")]
        self.assertEqual(evs[0].kind, ErrorKind.AUTH)
        self.assertIn("模型不可用", evs[0].voice)

        del_res = await control.settings_action(self.config, "delete_agent", {"id": "tutor"})
        self.assertIn("已删除", del_res["message"])
        self.assertNotIn("tutor", gateway.AGENTS)

    async def test_zero_config_llm_agent_defaults_id_and_title_from_model(self):
        res1 = await control.settings_action(
            self.config,
            "set_agent",
            {"kind": "llm", "enabled": True, "model_id": "ds-chat"},
        )
        self.assertIn("DeepSeek 已开启", res1["message"])
        self.assertIn("ds-chat", gateway.AGENTS)
        # 同一模型再新建一个时自动递增后缀不冲突
        await control.settings_action(
            self.config,
            "set_agent",
            {"kind": "llm", "enabled": True, "model_id": "ds-chat"},
        )
        self.assertIn("ds-chat_2", gateway.AGENTS)

    async def test_validation_guards(self):
        with self.assertRaises(control.ControlError):
            await control.settings_action(self.config, "set_agent", {"id": "x1", "kind": "llm", "enabled": True, "model_id": ""})
        with self.assertRaises(control.ControlError):
            await control.settings_action(self.config, "set_agent", {"id": "x1", "kind": "llm", "enabled": True, "model_id": "nope"})
        with self.assertRaises(control.ControlError):
            await control.settings_action(self.config, "set_agent", {"id": "x1", "kind": "llm", "enabled": True, "model_id": "ds-chat", "history_turns": 99})
        with self.assertRaises(control.ControlError):
            await control.settings_action(self.config, "set_agent", {"id": "xmark", "kind": "llm", "enabled": True, "model_id": "ds-chat"})

    async def test_llm_session_interrupt_stops_stream(self):
        import asyncio
        import httpx

        await control.settings_action(
            self.config,
            "set_agent",
            {"id": "ds-chat", "kind": "llm", "enabled": True, "model_id": "ds-chat"},
        )

        class SlowStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'data: {"choices":[{"delta":{"content":"hello"}}]}\n\n'
                await asyncio.sleep(5)
                yield b'data: {"choices":[{"delta":{"content":"world"}}]}\n\n'

        def handler(request):
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=SlowStream(),
            )

        transport = httpx.MockTransport(handler)
        session = gateway.AGENTS["ds-chat"].session(self._conn())
        session._transport = transport

        events = []
        async for ev in session.send("hi"):
            events.append(ev)
            if isinstance(ev, TextDelta):
                await session.interrupt()
        self.assertEqual([getattr(e, "text", None) for e in events if isinstance(e, TextDelta)], ["hello"])
        self.assertIsInstance(events[-1], Done)

    async def test_disables_thinking_for_supported_domains(self):
        models_store.save_model(
            self.config,
            {
                "id": "ark-doubao",
                "title": "Doubao",
                "base_url": "https://ark.cn-beijing.volces.com/api/v3",
                "model_name": "doubao-seed-2-1-lite-260915",
                "api_key": "sk-ark",
            },
        )
        await control.settings_action(
            self.config,
            "set_agent",
            {"id": "ark-doubao", "kind": "llm", "enabled": True, "model_id": "ark-doubao"},
        )
        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content='data: {"choices":[{"delta":{"content":"你好"}}]}\n\ndata: [DONE]\n\n'.encode("utf-8"),
            )

        session = LLMSession(self._conn(), "ark-doubao", transport=httpx.MockTransport(handler))
        events = [ev async for ev in session.send("你是谁")]
        self.assertIsInstance(events[-1], Done)
        self.assertEqual(seen[0].get("thinking"), {"type": "disabled"})

        # 页面关闭「关闭慢思考模式」开关后，应允许模型开启思考
        await control.settings_action(
            self.config,
            "set_agent",
            {"id": "ark-doubao", "kind": "llm", "enabled": True, "model_id": "ark-doubao", "disable_thinking": False},
        )
        rows = {a["id"]: a for a in control.settings_view(self.config)["agents"]}
        self.assertFalse(rows["ark-doubao"]["disable_thinking"])
        events = [ev async for ev in session.send("再想想")]
        self.assertIsInstance(events[-1], Done)
        self.assertNotIn("thinking", seen[1])

    async def test_continuous_chat_flag_sets_listen_again_on_success(self):
        from core.gateway import agent as agent_mod

        await control.settings_action(
            self.config,
            "set_agent",
            {"id": "ds-chat", "kind": "llm", "enabled": True, "model_id": "ds-chat", "continuous_chat": True},
        )
        await control.settings_action(
            self.config,
            "set_agent",
            {"id": "wh-chat", "kind": "webhook", "enabled": True, "webhook_url": "http://127.0.0.1:9000/hook", "continuous_chat": True},
        )
        rows = {a["id"]: a for a in control.settings_view(self.config)["agents"]}
        self.assertTrue(rows["ds-chat"]["continuous_chat"])
        self.assertTrue(rows["wh-chat"]["continuous_chat"])

        class _FakeSession:
            def __init__(self, events):
                self._events = events

            async def send(self, text):
                for ev in self._events:
                    yield ev

        conn = SimpleNamespace(
            config=self.config,
            headers={"device-id": "speaker-1"},
            device_id="speaker-1",
            logger=mock.MagicMock(),
            client_abort=False,
            gateway_listen_again=False,
            close_after_chat=True,
            tts=None,
            dialogue=None,
        )
        ag = gateway.AGENTS["ds-chat"]
        with mock.patch("core.handle.intentHandler.speak_txt"), \
                mock.patch("core.handle.sendAudioHandle.send_stt_message", mock.AsyncMock()), \
                mock.patch.object(agent_mod, "_session", return_value=_FakeSession([TextDelta("好的。"), Done()])):
            ok = await agent_mod.hand_over(conn, ag, "讲个笑话")
        self.assertTrue(ok)
        self.assertTrue(conn.gateway_listen_again)
        self.assertFalse(conn.close_after_chat)

        # 出错时不自动继续聆听
        conn.gateway_listen_again = False
        with mock.patch("core.handle.intentHandler.speak_txt"), \
                mock.patch("core.handle.sendAudioHandle.send_stt_message", mock.AsyncMock()), \
                mock.patch.object(agent_mod, "_session", return_value=_FakeSession([Error(ErrorKind.SERVER, "boom", "出错了")])):
            await agent_mod.hand_over(conn, ag, "讲个笑话")
        self.assertFalse(conn.gateway_listen_again)


if __name__ == "__main__":
    unittest.main()
