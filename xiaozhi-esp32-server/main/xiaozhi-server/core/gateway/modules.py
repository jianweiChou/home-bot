"""G17：网关页面总览上的"模块"：每个技能和 AI 开没开、能不能用。只看，不启动任何东西。

state：ok 能用；warn 开着但现在没在运行（用到时会自己启动）或有小问题；bad 开着但用不了，要处理；
off 没开。查一次要连 go-music-dl 的网页、读模块配置这些，结果存 CACHE_SECONDS 秒。
不显示 Key、token、Webhook 地址。
"""
import time

CACHE_SECONDS = 10
_cache = {"at": 0.0, "modules": []}


def _module(name, kind, state, detail):
    return {"name": name, "kind": kind, "state": state, "detail": detail}


def _music(config):
    from core.gateway import active_skills
    from core.gateway.skills.music.player import Mpv, Service

    music = config.get("local_music") or {}
    if not music.get("enabled") or "local_music" not in [s.name for s in active_skills(config)]:
        return _module("本机点歌", "本机技能", "off", "没开")
    service = Service(music.get("go_music_dl", ""), music.get("port", 18080))
    mpv = Mpv(music.get("mpv", ""), music.get("socket", ""))
    missing = [label for label, path in (("go-music-dl", service.binary), ("mpv", mpv.binary)) if not path.is_file()]
    if missing:
        return _module("本机点歌", "本机技能", "bad", f"找不到 {'、'.join(missing)}，检查配置里的路径")
    running = [label for label, alive in (("go-music-dl", service.alive()), ("mpv", mpv.alive())) if alive]
    if len(running) == 2:
        return _module("本机点歌", "本机技能", "ok", "go-music-dl、mpv 在运行")
    return _module("本机点歌", "本机技能", "warn",
                   (f"{'、'.join(running)} 在运行，" if running else "") + "其余没在运行（有人点歌时自动启动）")


def _speaker(config):
    from core.gateway.xiaoai import control as speaker_control

    xiaoai = (config.get("gateway") or {}).get("xiaoai") or {}
    if not xiaoai.get("enabled"):
        return _module("小米音箱接入", "设备接入（4399）", "off", "没开")
    server = speaker_control.server
    if server is None or server.spotter is None:
        return _module("小米音箱接入", "设备接入（4399）", "bad", "唤醒词识别没启动（模型或 token 文件，看后端日志）")
    connected = len(speaker_control.speakers)
    return _module("小米音箱接入", "设备接入（4399）", "ok" if connected else "warn",
                   (f"{connected} 台音箱连着" if connected else "没有音箱连着（音箱开机后约 20 秒自己连上）")
                   + f" · 唤醒词 {'、'.join(server.wake_words)}")


def _xmark(config):
    from core.gateway.agents import xmark_agent

    cfg = xmark_agent.effective_config(config)
    if not cfg["enabled"]:
        return _module("xMark 物品管家", "AI（xMark）", "off", "没开")
    if not cfg["webhook_url"]:
        return _module("xMark 物品管家", "AI（xMark）", "bad", "没填服务地址（可在设备页「xMark 物品管家」填写）")
    device = cfg["device_name"] or "客厅音箱"
    return _module("xMark 物品管家", "AI（xMark）", "ok", f"设备名 {device} · 超时 {cfg['timeout_seconds']:g} 秒")


def _selected(config, kind, label):
    name = (config.get("selected_module") or {}).get(kind) or ""
    if not name:
        return _module(label, kind, "off", "没选")
    settings = (config.get(kind) or {}).get(name) or {}
    voice = settings.get("voice") or settings.get("private_voice") or ""
    return _module(name, label, "ok", f"类型 {settings.get('type') or name}" + (f" · 声音 {voice}" if voice else ""))


def _dynamic_agents(config):
    from core import gateway
    from core.gateway import models_store
    from core.gateway.agents.llm_agent import LLMAgent
    from core.gateway.agents.webhook_agent import WebhookAgent

    gateway.sync_dynamic_agents()
    result = []
    for agent_id, agent in gateway.AGENTS.items():
        if agent_id == "xmark":
            continue
        if isinstance(agent, LLMAgent):
            cfg = agent.resolve_config(config)
            title = cfg["title"] or agent_id
            if not cfg["enabled"]:
                result.append(_module(title, f"智能体（{agent_id}）", "off", "没开"))
                continue
            model = models_store.resolve_model(config, cfg["model_id"])
            if not model:
                result.append(_module(title, f"智能体（{agent_id}）", "bad", "关联的模型不可用或缺少 API Key（可在「模型」页检查）"))
            else:
                result.append(_module(title, f"智能体（{agent_id}）", "ok", f"模型 {model['title']} · 上下文 {cfg['history_turns']} 轮"))
            continue
        if not isinstance(agent, WebhookAgent):
            continue
        cfg = agent.resolve_config(config)
        title = cfg["title"] or agent_id
        if not cfg["enabled"]:
            result.append(_module(title, f"智能体（{agent_id}）", "off", "没开"))
        elif not cfg["webhook_url"]:
            result.append(_module(title, f"智能体（{agent_id}）", "bad", "没填服务地址（可在「智能体」页配置）"))
        else:
            device = cfg["device_name"] or "客厅音箱"
            result.append(_module(title, f"智能体（{agent_id}）", "ok", f"设备名 {device} · 超时 {cfg['timeout_seconds']:g} 秒"))
    return result


def collect(config, now=None) -> list:
    """All modules, checked now (blocking: a few local HTTP and file checks)."""
    result = []
    for check in (_music, _xmark, _speaker):
        try:
            result.append(check(config))
        except Exception as e:  # a broken check must not break the page
            result.append(_module("（检查出错）", "", "bad", f"{type(e).__name__}"))
    result.extend(_dynamic_agents(config))
    result.append(_selected(config, "ASR", "语音识别"))
    result.append(_selected(config, "TTS", "语音合成"))
    return result


def cached(config) -> list:
    if time.monotonic() - _cache["at"] > CACHE_SECONDS:
        _cache["modules"], _cache["at"] = collect(config), time.monotonic()
    return _cache["modules"]
