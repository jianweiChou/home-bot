"""Bus-level config artifact application, snapshot capture, and rollback."""
from core.gateway import settings

_SNAPSHOT_KEYS = ("asr_hotwords", "asr_corrections", "call_names", "agent_prompts", "asr_fillers")


def capture_snapshot() -> dict:
    return {k: settings.get(k) for k in _SNAPSHOT_KEYS}


def restore_snapshot(snapshot: dict) -> None:
    if not isinstance(snapshot, dict):
        return
    for key in _SNAPSHOT_KEYS:
        if key in snapshot:
            settings.put(key, snapshot[key])


def apply_bus_actions(actions: list[dict], *, max_hotwords: int = 5) -> list[dict]:
    """Apply `scope == 'bus'` actions to gateway_settings.json. Returns applied actions."""
    applied = []
    hw_budget = max(0, int(max_hotwords))

    for act in actions:
        if act.get("scope") != "bus":
            continue
        kind = act.get("kind")
        after = act.get("after")

        if kind == "add_hotword" and hw_budget > 0:
            word = str(after or "").strip()
            if not word:
                continue
            words = list(settings.get("asr_hotwords") or [])
            if word not in words:
                words.append(word)
                settings.put("asr_hotwords", words)
            hw_budget -= 1
            applied.append(act)

        elif kind == "remove_hotword":
            word = str(act.get("before") or after or "").strip()
            words = [w for w in (settings.get("asr_hotwords") or []) if w != word]
            settings.put("asr_hotwords", words)
            applied.append(act)

        elif kind == "add_correction" and hw_budget > 0:
            if not isinstance(after, dict):
                continue
            wrong = str(after.get("from") or "").strip()
            right = str(after.get("to") or "").strip()
            if not wrong or not right or wrong == right:
                continue
            corr = dict(settings.get("asr_corrections") or {})
            aliases = list(corr.get(right) or [])
            if wrong not in aliases:
                aliases.append(wrong)
            corr[right] = aliases
            settings.put("asr_corrections", corr)
            hw_budget -= 1
            applied.append(act)

        elif kind == "remove_correction" and isinstance(act.get("before"), dict):
            wrong = str(act["before"].get("from") or "").strip()
            right = str(act["before"].get("to") or "").strip()
            corr = dict(settings.get("asr_corrections") or {})
            if right in corr:
                corr[right] = [a for a in (corr[right] or []) if a != wrong]
                if not corr[right]:
                    corr.pop(right, None)
                settings.put("asr_corrections", corr)
            applied.append(act)

        elif kind == "update_prompt" and isinstance(after, str):
            agent = str(act.get("target_agent") or "").strip()
            if agent:
                prompts = dict(settings.get("agent_prompts") or {})
                prompts[agent] = after.strip()
                settings.put("agent_prompts", prompts)
                applied.append(act)

        elif kind == "add_filler":
            word = str(after or "").strip()
            if word:
                fillers = list(settings.get("asr_fillers") or [])
                if word not in fillers:
                    fillers.append(word)
                    settings.put("asr_fillers", fillers)
                applied.append(act)

    return applied
