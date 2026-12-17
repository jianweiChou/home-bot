import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from core.gateway.agent import Agent, hand_over
from core.gateway.agent_session import AgentSession, Done, TextDelta
from core.gateway.wake_phrase import _similar, extract_command, strip_wake_phrase, wake_options


class _DummySession(AgentSession):
    def __init__(self, sink):
        self.sink = sink

    @property
    def session_id(self):
        return None

    async def start(self):
        pass

    async def send(self, text):
        self.sink.append(text)
        yield TextDelta("收到。")
        yield Done()

    async def interrupt(self):
        pass

    async def close(self):
        pass


class _DummyAgent(Agent):
    name = "dummy"
    title = "测试助手"

    def __init__(self, sink):
        self.sink = sink

    def session(self, conn):
        return _DummySession(self.sink)


class WakePhraseTest(unittest.IsolatedAsyncioTestCase):
    def test_extract_command_preserves_negation_and_optional_prefix(self):
        self.assertEqual(extract_command("让 Bot，整理新闻。"), "整理新闻。")
        self.assertEqual(extract_command("请让机器人整理新闻"), "整理新闻")
        self.assertEqual(extract_command('{"content":"让波特回复成功","speaker":"甲"}'), "回复成功")
        self.assertEqual(extract_command("不要让 Bot 删除文件"), "不要让 Bot 删除文件")
        self.assertEqual(extract_command("什么是 Bot"), "什么是 Bot")
        self.assertEqual(extract_command("请回复宗主测试成功"), "请回复宗主测试成功")

    def test_misheard_wake_phrase_is_recognised(self):
        for text in ["个你好，中猪公", "你好，中主", "你好总主。", "嗯，你好宗主"]:
            self.assertEqual(strip_wake_phrase(text), (True, ""), text)
        self.assertEqual(strip_wake_phrase("你好宗主，帮我查天气"), (True, "帮我查天气"))
        self.assertEqual(strip_wake_phrase("你好中主 整理新闻。"), (True, "整理新闻"))
        for text in ["你好", "你好，请整理新闻", "你好中午吃什么", "宗主你好", "整理你好宗主的文件"]:
            self.assertEqual(strip_wake_phrase(text)[0], False, text)

    def test_board_wake_word_is_matched_exactly(self):
        self.assertEqual(strip_wake_phrase("嗯，小志，帮我查天气", ["小志"]), (True, "帮我查天气"))
        self.assertEqual(strip_wake_phrase("你好，小雨。", ["你好小雨"]), (True, ""))
        self.assertEqual(strip_wake_phrase("小雨伞在哪", ["你好小雨"])[0], False)
        self.assertEqual(strip_wake_phrase("你好中主", ["你好小雨"]), (True, ""))

    def test_repeated_and_cut_off_wake_phrases_are_all_stripped(self):
        for text in ["宗主。你好宗主。", "宗主", "你好宗主，你好宗主", "嗯，宗主，你好中主"]:
            self.assertEqual(strip_wake_phrase(text, ["你好宗主"]), (True, ""), text)
        self.assertEqual(strip_wake_phrase("宗主，帮我查天气", ["你好宗主"]), (True, "帮我查天气"))
        self.assertEqual(strip_wake_phrase("小雨。你好小雨，整理新闻", ["你好小雨"]), (True, "整理新闻"))
        for text in ["宗主你好", "小雨伞在哪", "种猪价格"]:
            self.assertFalse(strip_wake_phrase(text, ["你好宗主", "你好小雨"])[0], text)

    def test_near_sound_chars_come_from_pinyin(self):
        self.assertLessEqual(set("宗总综踪棕纵中钟忠终种众重肿仲粽"), _similar("宗"))
        self.assertLessEqual(set("主住注猪朱珠竹逐助祝煮柱著诸蛛驻铸筑属嘱"), _similar("主"))
        for text in ["你好晓宇", "你好，小语。", "嗯，你好消雨", "你好晓宇啊"]:
            self.assertEqual(strip_wake_phrase(text, ["你好小雨"]), (True, ""), text)
        self.assertEqual(strip_wake_phrase("你好晓宇，帮我查天气", ["你好小雨"]), (True, "帮我查天气"))
        for text in ["你好小明", "你好，笑话讲一个"]:
            self.assertFalse(strip_wake_phrase(text, ["你好小雨"])[0], text)

    def test_similar_chars_can_be_added_in_config(self):
        self.assertFalse(strip_wake_phrase("你好钢主", ["你好宗主"])[0])
        self.assertEqual(strip_wake_phrase("你好钢主", ["你好宗主"], {"宗": "钢"}), (True, ""))
        conn = SimpleNamespace(device_wake_word="你好小雨", config={"gateway": {"similar_chars": {"雨": "鱼"}}})
        self.assertEqual(wake_options(conn), {"wake_words": ["你好小雨"], "similar": {"雨": "鱼"}})
        self.assertEqual(strip_wake_phrase("你好小鱼，放歌", **wake_options(conn)), (True, "放歌"))

    def test_latin_wake_word_is_matched_as_lowercase_words(self):
        for text in ["Hi ESP", "hi, esp.", "嗯，HI ESP"]:
            self.assertEqual(strip_wake_phrase(text, ["Hi ESP"]), (True, ""), text)
        self.assertEqual(strip_wake_phrase("hi esp, play music", ["Hi ESP"]), (True, "play music"))
        self.assertFalse(strip_wake_phrase("hi espresso please", ["Hi ESP"])[0])

    async def test_wake_phrase_stays_local_and_strips_before_agent(self):
        sent = []
        agent = _DummyAgent(sent)
        speak = mock.MagicMock()
        audio = SimpleNamespace(send_stt_message=mock.AsyncMock(), send_tts_message=mock.AsyncMock())
        with mock.patch.dict(sys.modules, {
            "core.handle.sendAudioHandle": audio,
            "core.handle.intentHandler": SimpleNamespace(speak_txt=speak),
        }), mock.patch("core.gateway.phrases.speak", mock.AsyncMock(return_value=False)):
            conn = SimpleNamespace(config={"wakeup_words": ["你好宗主"]}, logger=mock.MagicMock(),
                                   client_abort=False, device_wake_word="你好小雨")
            self.assertFalse(await hand_over(conn, agent, "你好，宗主。"))
            self.assertFalse(await hand_over(conn, agent, "你好，小雨。"))
            self.assertTrue(await hand_over(conn, agent, "你好小雨，整理新闻"))
            self.assertEqual(sent, ["整理新闻"])
            self.assertTrue(await hand_over(conn, agent, "个你好，中猪公"))
            speak.assert_called_with(conn, "我在。")


if __name__ == "__main__":
    unittest.main()
