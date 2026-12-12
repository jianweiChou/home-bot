"""Configurable flywheel trigger, guardrail, and retention rules."""
import json
import os
import tempfile
import threading
from pathlib import Path

from core import paths

_DEFAULT_PATH = Path("data") / "flywheel" / "rules.json"
RULES_PATH = _DEFAULT_PATH
_lock = threading.Lock()

DEFAULT_RULES = {
    "enabled": True,
    "schedule_hour": 3,
    "min_new_records": 30,
    "burst_error_threshold": 3,
    "auto_apply_hotwords": True,
    "max_hotwords_per_run": 5,
    "require_approval_for_prompt": True,
    "auto_rollback_error_increase_pct": 10.0,
    "retention_days": 90,
    "retry_window_seconds": 15,
    "enabled_agents": [],
    "inspector_model_id": "selected",  # "selected" | "heuristic" | <model_id from models_store>
    "inspector_llm_mode": "selected",  # legacy fallback
    "inspector_base_url": "",
    "inspector_model": "",
    "inspector_api_key": "",
}


class RuleError(Exception):
    pass


def _path() -> Path:
    return RULES_PATH if RULES_PATH != _DEFAULT_PATH else paths.data_path("flywheel", "rules.json")


def get_rules() -> dict:
    with _lock:
        p = _path()
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        merged = dict(DEFAULT_RULES)
        merged.update({k: data[k] for k in DEFAULT_RULES if k in data})
        return merged


def get_public_rules() -> dict:
    r = get_rules()
    out = {k: v for k, v in r.items() if k != "inspector_api_key"}
    out["has_inspector_api_key"] = bool(r.get("inspector_api_key"))
    return out


def save_rules(patch: dict) -> dict:
    if not isinstance(patch, dict):
        raise RuleError("规则格式不对")
    current = get_rules()
    updated = dict(current)

    for bkey in ("enabled", "auto_apply_hotwords"):
        if bkey in patch:
            updated[bkey] = patch[bkey] in (True, "on", "1", 1)
    # Prompt changes always require human approval per guardrail contract
    updated["require_approval_for_prompt"] = True

    def _int_range(key: str, lo: int, hi: int, label: str):
        if key in patch:
            try:
                val = int(patch[key])
            except (TypeError, ValueError):
                raise RuleError(f"{label}要填整数") from None
            if not lo <= val <= hi:
                raise RuleError(f"{label}要在 {lo}–{hi} 之间")
            updated[key] = val

    _int_range("schedule_hour", 0, 23, "定时巡检小时")
    _int_range("min_new_records", 5, 500, "增量触发条数")
    _int_range("burst_error_threshold", 1, 50, "异常突增阈值")
    _int_range("max_hotwords_per_run", 1, 20, "单次自动热词上限")
    _int_range("retention_days", 7, 365, "日志保留天数")
    _int_range("retry_window_seconds", 3, 120, "重问判定窗口")

    if "auto_rollback_error_increase_pct" in patch:
        try:
            pct = float(patch["auto_rollback_error_increase_pct"])
        except (TypeError, ValueError):
            raise RuleError("自动回滚阈值要填数字") from None
        if not 1 <= pct <= 100:
            raise RuleError("自动回滚阈值要在 1–100% 之间")
        updated["auto_rollback_error_increase_pct"] = pct

    if "enabled_agents" in patch:
        raw = patch["enabled_agents"]
        if isinstance(raw, str):
            raw = [x.strip() for x in raw.split(",") if x.strip()]
        updated["enabled_agents"] = [str(x).strip() for x in (raw or []) if str(x).strip()]

    if "inspector_model_id" in patch:
        updated["inspector_model_id"] = str(patch["inspector_model_id"] or "selected").strip() or "selected"

    if "inspector_llm_mode" in patch:
        mode = str(patch["inspector_llm_mode"] or "selected").strip().lower()
        if mode not in ("selected", "custom", "heuristic"):
            raise RuleError("巡检模型模式只能是 selected、custom 或 heuristic")
        updated["inspector_llm_mode"] = mode

    if "inspector_base_url" in patch:
        updated["inspector_base_url"] = str(patch["inspector_base_url"] or "").strip()

    if "inspector_model" in patch:
        updated["inspector_model"] = str(patch["inspector_model"] or "").strip()

    if "inspector_api_key" in patch:
        key_val = str(patch["inspector_api_key"] or "").strip()
        if key_val:
            updated["inspector_api_key"] = key_val
    if patch.get("clear_inspector_api_key") in (True, "on", "1", 1):
        updated["inspector_api_key"] = ""

    with _lock:
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".rules.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(updated, f, ensure_ascii=False, indent=2)
            os.replace(tmp, p)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
    return updated
