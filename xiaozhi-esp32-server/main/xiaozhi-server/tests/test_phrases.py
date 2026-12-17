import asyncio
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from core.gateway import phrases


class FakeTTS:
    voice = "test-voice"

    def __init__(self):
        self.calls = []

    def to_tts(self, text):
        self.calls.append(text)
        return [b"opus-1", b"opus-2"]


def _conn(tts=None):
    return SimpleNamespace(
        config={"wakeup_words": ["你好宗主"]},
        headers={"device-id": "device-1"},
        logger=mock.MagicMock(),
        tts=tts,
        sample_rate=24000,
        client_abort=False,
        session_id="session-1",
        dialogue=mock.MagicMock(),
    )


class PhraseTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        phrases._cache.clear()
        self.audio = SimpleNamespace(sendAudioMessage=mock.AsyncMock(), send_tts_message=mock.AsyncMock(),
                                     send_stt_message=mock.AsyncMock())
        patcher = mock.patch.dict(sys.modules, {
            "core.handle.sendAudioHandle": self.audio,
        })
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_warm_once_then_replay_from_memory(self):
        tts = FakeTTS()
        conn = _conn(tts)
        await phrases.warm(conn)
        await phrases.warm(conn)
        self.assertEqual(tts.calls, list(phrases.PHRASES))
        self.assertTrue(await phrases.speak(conn, phrases.ACK))
        first = self.audio.sendAudioMessage.await_args_list[0].args
        self.assertEqual(first[2], [b"opus-1", b"opus-2"])
        self.audio.send_tts_message.assert_not_awaited()

    async def test_uncached_phrase_plays_nothing_and_warms(self):
        tts = FakeTTS()
        conn = _conn(tts)
        self.assertFalse(await phrases.speak(conn, phrases.HERE))
        await asyncio.sleep(0.05)
        self.audio.sendAudioMessage.assert_not_awaited()
        self.assertEqual(tts.calls, [phrases.HERE])

    async def test_failed_synthesis_is_not_cached(self):
        tts = FakeTTS()
        tts.to_tts = lambda text: None
        conn = _conn(tts)
        await phrases.warm(conn)
        self.assertFalse(await phrases.speak(conn, phrases.ACK))


if __name__ == "__main__":
    unittest.main()
