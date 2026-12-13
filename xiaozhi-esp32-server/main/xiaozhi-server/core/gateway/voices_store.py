"""Gateway-managed TTS voice pack registry (custom engines + built-in presets)."""
import re

from core.gateway import settings

_PACK_ID_RE = re.compile(r"^[a-zA-Z0-9_.-]{2,48}$")

ENGINE_LABELS = {
    "doubao_v3": "豆包语音合成 3.0（API Key）",
    "huoshan_double_stream": "火山双向流式（APP ID）",
    "edge": "微软 EdgeTTS",
    "macos_say": "Mac 本地离线",
}

BUILTIN_PRESETS = [
    {"id": "macos:Tingting", "label": "Mac 本地离线 · 婷婷（普通话 · 0.2秒极速）"},
    {"id": "macos:Meijia", "label": "Mac 本地离线 · 美佳（台湾国语 · 0.2秒极速）"},
    {"id": "macos:Sinji", "label": "Mac 本地离线 · 善怡（粤语 · 0.2秒极速）"},
    {"id": "zh-CN-XiaoxiaoNeural", "label": "在线 EdgeTTS · 晓晓（温柔女声）"},
    {"id": "zh-CN-XiaoyiNeural", "label": "在线 EdgeTTS · 晓伊（活泼女声）"},
    {"id": "zh-CN-YunxiNeural", "label": "在线 EdgeTTS · 云希（阳光男声）"},
    {"id": "zh-CN-YunjianNeural", "label": "在线 EdgeTTS · 云健（沉稳男声）"},
    {"id": "zh-CN-YunyangNeural", "label": "在线 EdgeTTS · 云扬（专业男声）"},
    {"id": "zh-CN-YunxiaNeural", "label": "在线 EdgeTTS · 云夏（少年童声）"},
    {"id": "zh-CN-liaoning-XiaobeiNeural", "label": "在线 EdgeTTS · 晓北（东北话）"},
    {"id": "zh-CN-shaanxi-XiaoniNeural", "label": "在线 EdgeTTS · 晓妮（陕西话）"},
]


class VoicePackError(Exception):
    pass


def _mask(secret: str) -> str:
    s = str(secret or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "*" * len(s)
    return f"{s[:4]}...{s[-4:]}"


def _raw_packs() -> dict[str, dict]:
    raw = settings.get("custom_voices")
    if not isinstance(raw, dict):
        return {}
    return {str(k): v for k, v in raw.items() if isinstance(v, dict)}


def list_custom_voices(*, include_secrets: bool = False) -> list[dict]:
    items = []
    for pid, cfg in _raw_packs().items():
        engine = str(cfg.get("engine") or "doubao_v3").strip()
        api_key = str(cfg.get("api_key") or "").strip()
        access_token = str(cfg.get("access_token") or "").strip()
        item = {
            "id": pid,
            "spec": f"pack:{pid}",
            "label": str(cfg.get("label") or pid).strip(),
            "engine": engine,
            "engine_label": ENGINE_LABELS.get(engine, engine),
            "voice": str(cfg.get("voice") or "").strip(),
            "model_id": str(cfg.get("model_id") or "doubao-seed-tts-3.0").strip(),
            "endpoint": str(cfg.get("endpoint") or "").strip(),
            "app_id": str(cfg.get("app_id") or "").strip(),
            "resource_id": str(cfg.get("resource_id") or "volc.service_type.10029").strip(),
            "ws_url": str(cfg.get("ws_url") or "wss://openspeech.bytedance.com/api/v3/tts/bidirection").strip(),
            "has_api_key": bool(api_key),
            "api_key_masked": _mask(api_key),
            "has_access_token": bool(access_token),
            "access_token_masked": _mask(access_token),
        }
        if include_secrets:
            item["api_key"] = api_key
            item["access_token"] = access_token
        items.append(item)
    return items


def get_voice_pack(pack_id: str, *, include_secrets: bool = False) -> dict | None:
    pid = str(pack_id or "").strip()
    if not pid:
        return None
    for item in list_custom_voices(include_secrets=include_secrets):
        if item["id"] == pid:
            return item
    return None


def list_all_voice_options() -> list[dict]:
    custom = [
        {"id": p["spec"], "label": f"{p['label']}（{p['engine_label']}）", "custom": True}
        for p in list_custom_voices(include_secrets=False)
    ]
    return custom + list(BUILTIN_PRESETS)


def save_voice_pack(value: dict) -> tuple[dict, str]:
    if not isinstance(value, dict):
        raise VoicePackError("语音包参数格式不对")
    pid = str(value.get("id") or "").strip()
    if not _PACK_ID_RE.match(pid):
        raise VoicePackError("语音包 ID 需为 2-48 位字母/数字/下划线/点/横线")

    engine = str(value.get("engine") or "doubao_v3").strip()
    if engine not in ENGINE_LABELS:
        raise VoicePackError(f"不支持的 TTS 引擎：{engine}")

    voice = str(value.get("voice") or "").strip()
    if not voice:
        raise VoicePackError("请填写音色 ID")

    label = str(value.get("label") or pid).strip()
    existing = _raw_packs().get(pid) or {}

    api_key = str(value.get("api_key") or "").strip() or str(existing.get("api_key") or "").strip()
    access_token = str(value.get("access_token") or "").strip() or str(existing.get("access_token") or "").strip()
    app_id = str(value.get("app_id") or "").strip()

    if engine == "doubao_v3" and not api_key:
        raise VoicePackError("豆包语音合成 3.0 需要填写 API Key")
    if engine == "huoshan_double_stream" and (not app_id or not access_token):
        raise VoicePackError("火山双向流式需要填写 APP ID 和 Access Token")

    entry = {
        "id": pid,
        "label": label,
        "engine": engine,
        "voice": voice,
        "model_id": str(value.get("model_id") or "doubao-seed-tts-3.0").strip(),
        "endpoint": str(value.get("endpoint") or "").strip(),
        "api_key": api_key,
        "app_id": app_id,
        "access_token": access_token,
        "resource_id": str(value.get("resource_id") or "volc.service_type.10029").strip(),
        "ws_url": str(value.get("ws_url") or "wss://openspeech.bytedance.com/api/v3/tts/bidirection").strip(),
    }

    packs = _raw_packs()
    is_new = pid not in packs
    packs[pid] = entry
    settings.put("custom_voices", packs)
    return entry, f"语音包「{label}」已{'新增' if is_new else '更新'}，可在下拉列表中选择使用。"


def delete_voice_pack(value) -> str:
    pid = str((value or {}).get("id") if isinstance(value, dict) else value or "").strip()
    packs = _raw_packs()
    if pid not in packs:
        raise VoicePackError(f"没有找到语音包：{pid}")
    label = packs[pid].get("label") or pid
    del packs[pid]
    settings.put("custom_voices", packs)
    if str(settings.get("tts_pack_id") or "").strip() == pid:
        settings.put("tts_pack_id", "")
        settings.put("tts_engine", "")
        settings.put("tts_voice", "")
    return f"语音包「{label}」已删除。"


def build_tts_config(pack_id: str, base_config: dict | None = None) -> tuple[str, dict]:
    """Build (tts_type, tts_config) for `tts.create_instance` from a saved custom voice pack."""
    pack = get_voice_pack(pack_id, include_secrets=True)
    if not pack:
        raise VoicePackError(f"没有找到自定义语音包：{pack_id}")

    engine = pack["engine"]
    timeout = (base_config or {}).get("tts_timeout", 15)
    if engine == "doubao_v3":
        cfg = {
            "type": "doubao_v3",
            "voice": pack["voice"],
            "api_key": pack["api_key"],
            "model_id": pack["model_id"] or "doubao-seed-tts-3.0",
            "output_dir": "tmp/",
            "tts_timeout": timeout,
        }
        if pack.get("endpoint"):
            cfg["endpoint"] = pack["endpoint"]
        return "doubao_v3", cfg

    if engine == "huoshan_double_stream":
        return "huoshan_double_stream", {
            "type": "huoshan_double_stream",
            "voice": pack["voice"],
            "appid": pack["app_id"],
            "access_token": pack["access_token"],
            "resource_id": pack["resource_id"] or "volc.service_type.10029",
            "ws_url": pack["ws_url"] or "wss://openspeech.bytedance.com/api/v3/tts/bidirection",
            "output_dir": "tmp/",
            "tts_timeout": timeout,
        }

    if engine == "macos_say":
        return "macos_say", {
            "type": "macos_say",
            "voice": pack["voice"] or "Tingting",
            "output_dir": "tmp/",
        }

    # edge
    return "edge", {
        "type": "edge",
        "voice": pack["voice"],
        "output_dir": "tmp/",
        "tts_timeout": timeout,
    }
