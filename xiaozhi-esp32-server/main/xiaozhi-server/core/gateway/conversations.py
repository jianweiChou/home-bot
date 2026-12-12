"""Persistent isolated and global conversation storage for the data flywheel.

Maintains two complementary JSONL views under `HOMEBOT_DATA_DIR/conversations`:
1. Daily global timeline: `all-YYYY-MM-DD.jsonl` (all utterances, routing, ASR raw vs fixed).
2. Per-agent isolated logs: `agents/<agent_id>.jsonl` (clean per-agent context).
"""
import json
import os
import re
import tempfile
import threading
import time
import uuid
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

from core import paths

_DEFAULT_DIR = Path("data") / "conversations"
CONV_DIR = _DEFAULT_DIR  # tests may patch CONV_DIR directly
RETRY_WINDOW_SECONDS = 15.0
_ASR_SUSPECT_PHRASES = ("听错了", "不是这个", "说错了", "听不清", "不对", "重来")

_lock = threading.Lock()
_last_by_device: dict[str, tuple[float, str]] = {}


def _base_dir() -> Path:
    return CONV_DIR if CONV_DIR != _DEFAULT_DIR else paths.data_path("conversations")


def _safe_agent(agent_id: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", str(agent_id or "").strip())
    return cleaned or "unknown"


def _daily_file(ts: float) -> Path:
    day = datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
    return _base_dir() / f"all-{day}.jsonl"


def _agent_file(agent_id: str) -> Path:
    return _base_dir() / "agents" / f"{_safe_agent(agent_id)}.jsonl"


def _append_jsonl(path: Path, item: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")


def _read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    items = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    items.append(obj)
            except json.JSONDecodeError:
                continue
    return items


def _rewrite_jsonl(path: Path, items: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for item in items:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _detect_auto_tags(entry: dict, retry_window: float = RETRY_WINDOW_SECONDS) -> list[str]:
    tags: list[str] = []
    status = entry.get("status", "ok")
    if status == "timeout":
        tags.append("timeout")
    elif status == "error":
        tags.append("error")
    elif status == "interrupted":
        tags.append("interrupted")

    text = str(entry.get("text") or "").strip()
    layer = entry.get("layer", "")
    device_id = str(entry.get("device_id") or "")
    ts = float(entry.get("ts") or time.time())

    if layer not in ("wake", "filter") and text:
        if any(p in text for p in _ASR_SUSPECT_PHRASES):
            tags.append("asr_suspect")

        if device_id:
            prev = _last_by_device.get(device_id)
            if prev is not None and 0 <= ts - prev[0] <= retry_window:
                a = re.sub(r"[\W_]", "", prev[1])
                b = re.sub(r"[\W_]", "", text)
                if a and b and (a == b or SequenceMatcher(None, a, b).ratio() >= 0.65):
                    tags.append("retry")
            _last_by_device[device_id] = (ts, text)

    return list(dict.fromkeys(tags))


def record_turn(entry: dict, *, retry_window: float = RETRY_WINDOW_SECONDS) -> dict:
    """Persist a conversation turn to daily global JSONL and (when routed to an AI) per-agent JSONL."""
    ts = float(entry.get("ts") or time.time())
    conv_id = str(entry.get("id") or f"conv_{datetime.fromtimestamp(ts).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}")
    record = {
        "id": conv_id,
        "ts": ts,
        "device_id": str(entry.get("device_id") or ""),
        "device_name": str(entry.get("device_name") or ""),
        "layer": str(entry.get("layer") or ""),
        "agent": str(entry.get("agent") or ""),
        "target": str(entry.get("target") or ""),
        "raw": str(entry.get("raw") or ""),
        "text": str(entry.get("text") or ""),
        "reply": str(entry.get("reply") or ""),
        "status": str(entry.get("status") or "ok"),
        "first_audio_ms": entry.get("first_audio_ms"),
        "total_ms": entry.get("total_ms"),
        "telemetry": entry.get("telemetry") if isinstance(entry.get("telemetry"), dict) else None,
        "auto_tags": list(entry.get("auto_tags") or []),
        "feedback": entry.get("feedback") if isinstance(entry.get("feedback"), dict) else None,
    }
    with _lock:
        for tag in _detect_auto_tags(record, retry_window=retry_window):
            if tag not in record["auto_tags"]:
                record["auto_tags"].append(tag)
        _append_jsonl(_daily_file(ts), record)
        if record["agent"] and record["layer"] not in ("wake", "filter"):
            _append_jsonl(_agent_file(record["agent"]), record)
    return record


def _update_file(path: Path, conv_id: str, updater) -> dict | None:
    if not path.is_file():
        return None
    items = _read_jsonl(path)
    updated = None
    for idx, item in enumerate(items):
        if item.get("id") == conv_id:
            updated = updater(dict(item))
            items[idx] = updated
            break
    if updated is not None:
        _rewrite_jsonl(path, items)
    return updated


def update_turn(conv_id: str, patch: dict) -> dict | None:
    """Update fields (e.g. first_audio_ms, status, auto_tags) on an existing turn."""
    if not conv_id:
        return None

    def apply(item: dict) -> dict:
        tags = list(item.get("auto_tags") or [])
        for k, v in patch.items():
            if k == "add_tag":
                if v and v not in tags:
                    tags.append(v)
            else:
                item[k] = v
        item["auto_tags"] = tags
        return item

    with _lock:
        base = _base_dir()
        found = None
        for path in sorted(base.glob("all-*.jsonl"), reverse=True):
            found = _update_file(path, conv_id, apply)
            if found is not None:
                break
        if found and found.get("agent"):
            _update_file(_agent_file(found["agent"]), conv_id, apply)
        return found


def set_feedback(conv_id: str, rating: str, note: str = "") -> dict | None:
    """Set or clear manual feedback (`up` / `down` / ``) on a conversation turn."""
    rating = str(rating or "").strip().lower()
    if rating not in ("up", "down", ""):
        raise ValueError("feedback rating must be 'up', 'down', or empty")
    feedback = {"rating": rating, "note": str(note or "").strip()[:200], "ts": time.time()} if rating else None
    return update_turn(conv_id, {"feedback": feedback})


def _matches_tag(item: dict, tag: str) -> bool:
    if not tag or tag == "all":
        return True
    fb = (item.get("feedback") or {}).get("rating")
    tags = item.get("auto_tags") or []
    if tag == "anomaly":
        return bool(tags) or fb == "down"
    if tag in ("up", "down"):
        return fb == tag
    return tag in tags


def list_agents() -> list[str]:
    agents_dir = _base_dir() / "agents"
    if not agents_dir.is_dir():
        return []
    return sorted(p.stem for p in agents_dir.glob("*.jsonl"))


def query(agent: str = "", tag: str = "", limit: int = 100, offset: int = 0) -> dict:
    """Query persisted conversations (isolated by agent when specified, else global)."""
    limit = max(1, min(int(limit or 100), 500))
    offset = max(0, int(offset or 0))
    agent = str(agent or "").strip()
    tag = str(tag or "").strip()

    with _lock:
        if agent and agent != "all":
            items = _read_jsonl(_agent_file(agent))
            items.reverse()
        else:
            items = []
            for path in sorted(_base_dir().glob("all-*.jsonl"), reverse=True):
                day_items = _read_jsonl(path)
                day_items.reverse()
                items.extend(day_items)
        agents = list_agents()

    if tag and tag != "all":
        items = [x for x in items if _matches_tag(x, tag)]
    total = len(items)
    return {
        "items": items[offset:offset + limit],
        "total": total,
        "agents": agents,
    }


def export_text(agent: str = "", tag: str = "", fmt: str = "jsonl", limit: int = 200) -> tuple[str, str, str]:
    """Return `(content, content_type, filename)` for exporting isolated or filtered conversations."""
    res = query(agent=agent, tag=tag, limit=limit, offset=0)
    items = res["items"]
    label = _safe_agent(agent) if agent and agent != "all" else "all"
    if fmt == "markdown":
        lines = [f"# 对话导出 ({label})", ""]
        for it in items:
            dt = datetime.fromtimestamp(it.get("ts", 0)).strftime("%Y-%m-%d %H:%M:%S")
            tags = ", ".join(it.get("auto_tags") or []) or "—"
            fb = (it.get("feedback") or {}).get("rating") or "—"
            lines.append(f"## [{dt}] {it.get('device_name') or it.get('device_id') or '设备'} · {it.get('target') or it.get('agent')}")
            if it.get("raw"):
                lines.append(f"- ASR 原文: {it['raw']}")
            lines.append(f"- 用户: {it.get('text', '')}")
            lines.append(f"- 回复: {it.get('reply', '')}")
            lines.append(f"- 状态: {it.get('status', 'ok')} · 首音: {it.get('first_audio_ms')}ms · 总耗时: {it.get('total_ms')}ms · 标签: {tags} · 反馈: {fb}")
            if it.get("telemetry"):
                lines.append(f"- 遥测: `{json.dumps(it['telemetry'], ensure_ascii=False)}`")
            lines.append("")
        return "\n".join(lines), "text/markdown; charset=utf-8", f"conversations-{label}.md"

    content = "".join(json.dumps(it, ensure_ascii=False) + "\n" for it in items)
    return content, "application/x-ndjson; charset=utf-8", f"conversations-{label}.jsonl"
