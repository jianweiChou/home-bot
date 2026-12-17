"""通用唤醒词剥离、近音字模糊匹配与命令前缀提取工具。"""
import json
import re
from functools import lru_cache

PREFIX = re.compile(r"^(?:请)?让\s*(?:bot|机器人|波特|博特)[\s，,:：]*", re.I)

# The firmware's default wake word; always matched besides the one the board reports.
DEFAULT_WAKE_WORD = "你好宗主"
_GREETINGS = ("你好", "您好")
# Near-sound chars pypinyin's main reading misses but ASR returned (属 is zhǔ in 属意).
_EXTRA_SIMILAR = {"主": "属"}
_FILLER = set("个啊呀嗯哦诶唉哎嘿那")
_PUNCT = re.compile(r"[\s，。！？、,.!?~～:：]+")


def _fold(syllable: str) -> str:
    """Pinyin without the distinctions ASR often loses: z/zh, c/ch, s/sh, n/l, en/eng, in/ing."""
    for retroflex in ("zh", "ch", "sh"):
        if syllable.startswith(retroflex):
            syllable = syllable[0] + syllable[2:]
            break
    if syllable.startswith("n") and syllable not in ("n", "ng"):
        syllable = "l" + syllable[1:]
    return syllable[:-1] if syllable.endswith(("eng", "ing")) else syllable


@lru_cache(maxsize=1)
def _chars_by_sound() -> dict:
    """Every GB2312 hanzi grouped by its folded main reading (built once, ~30 ms)."""
    from pypinyin import Style, pinyin

    table = {}
    for high in range(0xB0, 0xF8):
        for low in range(0xA1, 0xFF):
            try:
                char = bytes([high, low]).decode("gb2312")
            except UnicodeDecodeError:
                continue
            table.setdefault(_fold(pinyin(char, style=Style.NORMAL)[0][0]), set()).add(char)
    return table


@lru_cache(maxsize=512)
def _similar(char: str, extra: str = "") -> frozenset:
    """`char` and the chars ASR may write for it ("中猪" for "宗主"), plus configured `extra`."""
    from pypinyin import Style, pinyin

    table = _chars_by_sound()
    readings = pinyin(char, style=Style.NORMAL, heteronym=True)[0]
    return frozenset({
        char,
        *extra,
        *_EXTRA_SIMILAR.get(char, ""),
        *(c for r in readings for c in table.get(_fold(r), ())),
    })


def _is_latin(char: str) -> bool:
    return char.isascii() and char.isalnum()


def _match_word(raw: str, i: int, word: str):
    """End index of `word` at raw[i:], ignoring punctuation and letter case; None if absent.

    A Latin word must end on a word boundary ("hi esp" is not in "hi espresso").
    """
    word = _PUNCT.sub("", word).casefold()
    for char in word:
        while i < len(raw) and _PUNCT.match(raw[i]):
            i += 1
        if i >= len(raw) or raw[i].casefold() != char:
            return None
        i += 1
    if word and _is_latin(word[-1]) and i < len(raw) and _is_latin(raw[i]):
        return None
    return i


def _split_greeting(word: str):
    """("你好", "宗主") for "你好宗主"; None for a word without a greeting or name."""
    greeting = next((g for g in _GREETINGS if word.startswith(g)), None)
    return (greeting, word[len(greeting):]) if greeting and len(word) > len(greeting) else None


def _fuzzy_name_end(raw: str, j: int, name: str, similar: dict):
    """End index of a misheard `name` at raw[j:] ("中猪" for "宗主"); None if absent.

    The first char must be at j; one stray char may sit between the others ("中x主").
    """
    if j >= len(raw) or raw[j] not in _similar(name[0], similar.get(name[0], "")):
        return None
    end, skipped = j + 1, False
    for char in name[1:]:
        chars = _similar(char, similar.get(char, ""))
        if end < len(raw) and raw[end] in chars:
            end += 1
        elif not skipped and end + 1 < len(raw) and raw[end + 1] in chars:
            end, skipped = end + 2, True
        else:
            return None
    # A trailing filler right after the name ("中猪公") belongs to the wake phrase.
    if not skipped and end < len(raw) and raw[end] in _FILLER | set("公"):
        end += 1
    return end


def _wake_end(raw: str, wake_words, similar: dict):
    """End index of one leading, possibly misheard wake phrase in `raw`; None if absent."""
    i = 0
    while i < len(raw) and (raw[i] in _FILLER or _PUNCT.match(raw[i])):
        i += 1
    for word in wake_words:
        end = _match_word(raw, i, word)
        if end is not None:
            return end
    split = [s for s in map(_split_greeting, wake_words) if s]
    # A bare name only counts on its own ("宗主。你好宗主"), not as the start of a sentence.
    for _, name in split:
        end = _match_word(raw, i, name)
        if end is not None and (end == len(raw) or _PUNCT.match(raw[end])):
            return end
    if not raw.startswith(_GREETINGS, i):
        return None
    j = i + 2
    while j < len(raw) and _PUNCT.match(raw[j]):
        j += 1
    for _, name in split:
        end = _fuzzy_name_end(raw, j, name, similar)
        if end is not None:
            return end
    return None


def wake_options(conn) -> dict:
    """strip_wake_phrase keyword arguments for this connection: the board's wake word and the
    near-sound chars added in config (`gateway.similar_chars`, e.g. {"宗": "粽"})."""
    wake = getattr(conn, "device_wake_word", None)
    similar = ((getattr(conn, "config", None) or {}).get("gateway") or {}).get("similar_chars")
    return {"wake_words": [wake] if wake else (), "similar": similar or {}}


def strip_wake_phrase(text: str, wake_words=(), similar=None) -> tuple[bool, str]:
    """Return (had_wake_phrase, remainder) for leading, possibly misheard wake phrases.

    `wake_words` (e.g. the one the board reported) and DEFAULT_WAKE_WORD are matched
    exactly; "你好<name>" words also match a name ASR misheard as near-sound chars
    (pypinyin, plus `similar` {char: extra chars}). Repeats are all removed: a wake word
    said again while the board listens can come back as "宗主。你好宗主。" (2026-10-25).
    """
    words = list(dict.fromkeys(w.strip() for w in [*wake_words, DEFAULT_WAKE_WORD] if w and w.strip()))
    similar = {k: str(v) for k, v in (similar or {}).items()}
    rest = text.strip()
    had = False
    while (end := _wake_end(rest, words, similar)) is not None:
        had, rest = True, rest[end:].strip()
    return (True, _PUNCT.sub(" ", rest).strip()) if had else (False, text)


def extract_command(text):
    """Extract normalized command text from raw utterance or JSON payload."""
    try:
        value = json.loads(text)
        if isinstance(value, dict):
            text = value.get("content", text)
    except (ValueError, TypeError):
        pass
    if not isinstance(text, str):
        return None
    match = PREFIX.match(text.strip())
    return text.strip()[match.end():].strip() if match else text.strip()
