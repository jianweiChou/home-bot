"""Central LLM model registry: merges .config.yaml `LLM` entries with gateway-managed models."""
import re
import time

import httpx

from core.gateway import settings

_MODEL_ID_RE = re.compile(r"^[a-zA-Z0-9_.-]{2,48}$")


class ModelError(Exception):
    pass


def _is_placeholder_key(api_key: str) -> bool:
    k = str(api_key or "").strip()
    if not k:
        return True
    lower = k.lower()
    return k.startswith("你的") or "your" in lower or lower in ("sk-...", "xxx", "lm-studio")


def _deleted_models() -> set[str]:
    raw = settings.get("deleted_models")
    if not isinstance(raw, list):
        return set()
    return {str(mid).strip() for mid in raw if str(mid).strip()}


def _yaml_models(config: dict, *, include_deleted: bool = False) -> dict[str, dict]:
    raw = (config or {}).get("LLM") or {}
    selected_id = str(((config or {}).get("selected_module") or {}).get("LLM") or "").strip()
    deleted = set() if include_deleted else _deleted_models()
    out = {}
    for mid, cfg in raw.items():
        if not isinstance(cfg, dict):
            continue
        mid_str = str(mid)
        if mid_str in deleted and mid_str != selected_id:
            continue
        base_url = str(cfg.get("base_url") or cfg.get("url") or "").strip().rstrip("/")
        model_name = str(cfg.get("model_name") or cfg.get("model") or "").strip()
        api_key = str(cfg.get("api_key") or "").strip()
        if not (base_url and model_name):
            continue
        # 过滤掉上游 config.yaml 里自带的未配置占位模板（如 "你的deepseek web key"、"lm-studio"）
        if _is_placeholder_key(api_key) and mid_str != selected_id:
            continue
        out[mid_str] = {
            "id": mid_str,
            "title": str(cfg.get("title") or mid),
            "base_url": base_url,
            "model_name": model_name,
            "api_key": "" if _is_placeholder_key(api_key) else api_key,
            "source": "config",
        }
    return out


def _saved_models() -> dict[str, dict]:
    raw = settings.get("models")
    if not isinstance(raw, dict):
        return {}
    out = {}
    for mid, cfg in raw.items():
        if not isinstance(cfg, dict):
            continue
        out[str(mid)] = {
            "id": str(mid),
            "title": str(cfg.get("title") or mid).strip(),
            "base_url": str(cfg.get("base_url") or "").strip().rstrip("/"),
            "model_name": str(cfg.get("model_name") or "").strip(),
            "api_key": str(cfg.get("api_key") or "").strip(),
            "source": "gateway",
        }
    return out


def list_models(config: dict, *, include_secrets: bool = False) -> list[dict]:
    merged = _yaml_models(config)
    for mid, cfg in _saved_models().items():
        if mid in merged:
            cfg = {**cfg, "source": "override"}
        merged[mid] = cfg

    selected_id = str(((config or {}).get("selected_module") or {}).get("LLM") or "")
    items = []
    for mid, cfg in merged.items():
        item = {
            "id": mid,
            "title": cfg["title"],
            "base_url": cfg["base_url"],
            "model_name": cfg["model_name"],
            "has_api_key": bool(cfg["api_key"]),
            "source": cfg["source"],
            "is_default": mid == selected_id,
        }
        if include_secrets:
            item["api_key"] = cfg["api_key"]
        items.append(item)
    return items


def resolve_model(config: dict, model_id: str = "selected") -> dict | None:
    target = str(model_id or "selected").strip()
    if target == "selected":
        target = str(((config or {}).get("selected_module") or {}).get("LLM") or "").strip()
    if not target:
        return None
    for item in list_models(config, include_secrets=True):
        if item["id"] == target:
            if item["base_url"] and item["model_name"] and item["api_key"]:
                return item
            return None
    return None


def save_model(config: dict, value: dict) -> tuple[str, str]:
    from urllib.parse import urlparse

    if not isinstance(value, dict):
        raise ModelError("请求格式不对")
    mid = str(value.get("id") or "").strip()
    if not _MODEL_ID_RE.fullmatch(mid):
        raise ModelError("模型 ID 只能用 2–48 位字母、数字、点、下划线或短横线")

    title = str(value.get("title") or mid).strip()
    if len(title) > 50:
        raise ModelError("模型名称最多 50 个字")

    base_url = str(value.get("base_url") or "").strip().rstrip("/")
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ModelError("Base URL 格式不对（需要 http:// 或 https:// 开头）")

    model_name = str(value.get("model_name") or "").strip()
    if not model_name:
        raise ModelError("请填写模型标识（如 doubao-seed-2-1-lite-260915）")

    existing = next((m for m in list_models(config, include_secrets=True) if m["id"] == mid), None)
    raw_key = value.get("api_key")
    if value.get("clear_api_key") in (True, "on", "1", 1):
        api_key = ""
    elif raw_key is not None and str(raw_key).strip():
        api_key = str(raw_key).strip()
    else:
        api_key = (existing or {}).get("api_key", "")

    if not api_key:
        raise ModelError("请填写 API Key")

    saved = dict(settings.get("models") or {})
    saved[mid] = {
        "title": title,
        "base_url": base_url,
        "model_name": model_name,
        "api_key": api_key,
    }
    settings.put("models", saved)
    deleted = _deleted_models()
    if mid in deleted:
        deleted.discard(mid)
        settings.put("deleted_models", sorted(deleted))
    return mid, f"模型 {title} 已保存。"


def delete_model(config: dict, value) -> str:
    mid = str((value or {}).get("id") if isinstance(value, dict) else value or "").strip()
    if not mid:
        raise ModelError("没有找到这个模型")
    selected_id = str(((config or {}).get("selected_module") or {}).get("LLM") or "").strip()
    if mid == selected_id:
        raise ModelError("当前默认对话模型不能删除")

    saved = dict(settings.get("models") or {})
    yaml_models = _yaml_models(config, include_deleted=True)
    in_saved = mid in saved
    in_yaml = mid in yaml_models
    if not in_saved and not in_yaml:
        raise ModelError("没有找到这个模型")

    if in_saved:
        saved.pop(mid, None)
        settings.put("models", saved)
    if in_yaml:
        deleted = _deleted_models()
        deleted.add(mid)
        settings.put("deleted_models", sorted(deleted))
    return f"已删除模型 {mid}。"


def test_model(config: dict, value, transport=None) -> dict:
    mid = str((value or {}).get("id") if isinstance(value, dict) else value or "").strip()
    model = resolve_model(config, mid)
    if not model:
        raise ModelError("模型配置不完整或不存在（需 Base URL、模型标识和 API Key）")

    started = time.monotonic()
    body = {
        "model": model["model_name"],
        "messages": [{"role": "user", "content": "请回复 OK"}],
        "max_tokens": 16,
    }
    headers = {"Authorization": f"Bearer {model['api_key']}", "Content-Type": "application/json"}
    try:
        with httpx.Client(timeout=15.0, trust_env=False, transport=transport) as client:
            resp = client.post(f"{model['base_url']}/chat/completions", json=body, headers=headers)
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:  # noqa: BLE001
        elapsed_ms = round((time.monotonic() - started) * 1000)
        raise ModelError(f"测试失败（{elapsed_ms} ms）：{e}") from None

    elapsed_ms = round((time.monotonic() - started) * 1000)
    content = (((data.get("choices") or [{}])[0]).get("message") or {}).get("content") or "OK"
    preview = str(content).strip()[:60]
    return {"message": f"模型连通正常（{elapsed_ms} ms）：{preview}", "latency_ms": elapsed_ms}
