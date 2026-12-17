"""G18b：在网关页面上改东西。默认打开页面就能改；配置里写了 gateway.password 时，
打开页面先输一次口令，浏览器记住，之后直接点（2026-10-30 你定：口令可选，默认不设）。

板子的设置走板子上的 MCP 工具，只有板子醒着、连着时能改；点歌控制的是这台 Mac 上的播放器和系统音量
（歌在 Mac 上放，core/gateway/skills/music/player.py），板子待机也能用。
"""
import asyncio
import hashlib
import hmac
import time

from core.gateway import board_info, board_tools, status

# action -> (tool, argument name or None, how the board may answer)
BOARD_ACTIONS = {
    "volume": ("self.audio_speaker.set_volume", "volume"),
    "brightness": ("self.screen.set_brightness", "brightness"),
    "theme": ("self.screen.set_theme", "theme"),
    "reboot": ("self.reboot", None),
    "wifi_config": ("self.system.reconfigure_wifi", None),
}
# The board drops the connection right after these, often before answering (2026-10-30).
LEAVING = {"reboot": "板子正在重启，十几秒后会自己连回来。",
           "wifi_config": "板子已进入配网模式：用手机连它的配网热点（名字在板子屏幕上），在热点页面里选新的 WiFi。"}
# 小纸壳机器人的舵机校准（2026-11-28，照原工具的"舵机校准"面板）：板子上的 [user] 工具 self.robot.calibrate
ROBOT_STEPS = {"status", "enter", "default", "custom", "nudge", "save", "exit", "stop", "resume"}
ROBOT_DONE = {"enter": "进入校准：舵机回到 90°。", "default": "回到 90°。", "custom": "回到保存的中位。",
              "nudge": "", "save": "保存好了：下次开机也用这个中位。", "exit": "回到正常运行：红外跟随、摸头点头。",
              "stop": "急停：两路舵机都断开了。", "resume": "舵机恢复供电。", "status": ""}
MUSIC_ACTIONS = {"music_previous", "music_pause", "music_resume", "music_next", "music_stop", "mac_volume"}


class ControlError(Exception):
    pass


def _password(config):
    return str((config.get("gateway") or {}).get("password") or "")


def password_required(config) -> bool:
    return bool(_password(config))


def token_for(config, password: str) -> str:
    """What the browser keeps instead of the password; changes when the password or server.auth_key does."""
    key = str((config.get("server") or {}).get("auth_key") or "").encode()
    return hmac.new(key, ("gateway:" + password).encode(), hashlib.sha256).hexdigest()


def login(config, password: str):
    """The token for a right password, None otherwise."""
    expected = _password(config)
    if not expected or not hmac.compare_digest(password.encode(), expected.encode()):
        return None
    return token_for(config, expected)


def allowed(config, token: str) -> bool:
    if not password_required(config):
        return True
    return hmac.compare_digest((token or "").encode(), token_for(config, _password(config)).encode())


def _value(action, value):
    if action in ("volume", "brightness", "mac_volume"):
        try:
            value = int(value)
        except (TypeError, ValueError):
            raise ControlError("要填 0–100 的数") from None
        if not 0 <= value <= 100:
            raise ControlError("要填 0–100 的数")
    if action == "theme" and value not in ("light", "dark"):
        raise ControlError("主题只能是 light 或 dark")
    return value


def conversation_feedback(value) -> dict:
    from core.gateway import conversations

    if not isinstance(value, dict):
        raise ControlError("请求格式不对")
    conv_id = str(value.get("id") or "").strip()
    rating = str(value.get("rating") or "").strip().lower()
    note = str(value.get("note") or "").strip()
    if not conv_id:
        raise ControlError("缺少对话 ID")
    try:
        updated = conversations.set_feedback(conv_id, rating, note)
    except ValueError:
        raise ControlError("反馈只能是 up、down 或空") from None
    if updated is None:
        raise ControlError("没有找到这条对话记录")
    label = {"up": "已标记为好评", "down": "已标记为待优化", "": "已取消标记"}[rating]
    return {"message": label, "item": updated}


def model_action(config, action: str, value) -> dict:
    from core.gateway import models_store

    try:
        if action == "set_model":
            _, msg = models_store.save_model(config, value)
            return {"message": msg}
        if action == "delete_model":
            return {"message": models_store.delete_model(config, value)}
        if action == "test_model":
            return models_store.test_model(config, value)
    except models_store.ModelError as e:
        raise ControlError(str(e)) from None
    raise ControlError(f"未知的模型操作 {action}")


def flywheel_action(config, action: str, value) -> dict:
    from core.gateway.flywheel import inspector, rules

    try:
        if action == "flywheel_save_rules":
            saved = rules.save_rules(value)
            return {"message": "飞轮规则已保存并生效。", "rules": saved}
        if action == "flywheel_run_inspect":
            agent = str((value or {}).get("agent") if isinstance(value, dict) else value or "all").strip() or "all"
            opt = inspector.run_inspection(config, agent=agent, trigger="manual")
            return {"message": opt["summary"], "optimization": opt}
        opt_id = str((value or {}).get("id") if isinstance(value, dict) else value or "").strip()
        if not opt_id:
            raise ControlError("缺少优化记录 ID")
        if action == "flywheel_apply_opt":
            opt = inspector.apply_optimization(opt_id)
            return {"message": "已应用优化并保存回滚快照。", "optimization": opt}
        if action == "flywheel_dismiss_opt":
            opt = inspector.dismiss_optimization(opt_id)
            return {"message": "已忽略该建议。", "optimization": opt}
        if action == "flywheel_rollback_opt":
            opt = inspector.rollback_optimization(opt_id)
            return {"message": "已回滚到优化前的配置快照。", "optimization": opt}
    except (rules.RuleError, inspector.InspectorError) as e:
        raise ControlError(str(e)) from None
    raise ControlError(f"未知的飞轮操作 {action}")


def delete_board(device_id: str) -> dict:
    needle = str(device_id or "").strip().lower()
    matches = [k for k in list(status._boards) if needle and (k.lower() == needle or k.lower().endswith(needle))]
    if not matches:
        raise ControlError("没有找到这条设备记录")
    if len(matches) > 1:
        raise ControlError("有好几台设备末尾相同，无法按简称删除")
    target = matches[0]
    if status.is_board_online(target):
        raise ControlError("设备当前在线，不能删除记录")
    status.remove_board(target)
    return {"message": "已移除设备记录。"}


async def board_action(conn, action, value=None) -> dict:
    tool, argument = BOARD_ACTIONS[action]
    value = _value(action, value)
    try:
        result = await board_tools.call_board_tool(conn, tool, {argument: value} if argument else {}, timeout=5)
    except RuntimeError as e:
        if action in LEAVING and "没有回应" in str(e):
            return {"message": LEAVING[action]}
        raise ControlError(str(e)) from None
    if action == "theme" and board_tools.tool_json(result) is False:
        raise ControlError("板子没有这个主题")
    if action in LEAVING:
        return {"message": LEAVING[action]}
    try:  # show the new value right away instead of after the next minute's read
        status.note_info(conn.device_id, await board_info.read(conn))
    except RuntimeError:
        pass
    return {"message": "已改好。"}


async def robot_calibrate(conn, value) -> dict:
    """value: {"step": ..., "pan": -10..10, "tilt": -10..10}; returns the robot's state for the page."""
    value = value if isinstance(value, dict) else {}
    step = str(value.get("step") or "")
    if step not in ROBOT_STEPS:
        raise ControlError("不认识的校准操作")
    try:
        pan, tilt = int(value.get("pan") or 0), int(value.get("tilt") or 0)
    except (TypeError, ValueError):
        raise ControlError("微调要填整数度") from None
    if not (-10 <= pan <= 10 and -10 <= tilt <= 10):
        raise ControlError("一次最多微调 10°")
    # Clicking counts as activity, so the backend does not end the conversation (and drop the board)
    # after close_connection_no_voice_time while someone is calibrating.
    conn.last_activity_time = time.time() * 1000
    try:
        result = await board_tools.call_board_tool(conn, "self.robot.calibrate",
                                                   {"action": step, "pan": pan, "tilt": tilt}, timeout=5)
    except RuntimeError as e:
        raise ControlError(str(e)) from None
    robot = board_tools.tool_json(result)
    if not isinstance(robot, dict):
        raise ControlError("板子回的不是校准状态")
    status.note_robot(conn.device_id, robot)
    if robot.get("error"):
        raise ControlError(robot["error"])
    message = ROBOT_DONE[step] or f"水平 {robot.get('pan')}°，俯仰 {robot.get('tilt')}°。"
    return {"message": message, "robot": robot}


def _music_action(action, value):
    from core.gateway.skills.music.player import MusicError, current_music, set_system_volume

    try:
        if action == "mac_volume":
            return f"电脑音量调到 {set_system_volume(value)}。"
        music = current_music()
        if music is None or (action != "music_previous" and not music.current):
            raise ControlError("现在没有在放歌：先对板子说一句点歌，比如“放周杰伦的晴天”。")
        if action == "music_pause":
            music.pause()
            return "已暂停。"
        if action == "music_resume":
            music.resume()
            return "继续播放。"
        if action == "music_stop":
            music.stop()
            return "已停止播放。"
        song = music.next() if action == "music_next" else music.previous()
        if song is None:
            raise ControlError("没有下一首了。" if action == "music_next" else "没有上一首了。")
        return f"正在播放：{song.artist}的{song.name}。"
    except MusicError as e:
        raise ControlError(str(e)) from None


async def music_action(action, value=None) -> dict:
    value = _value(action, value)
    return {"message": await asyncio.to_thread(_music_action, action, value)}


def music_status() -> dict:
    """Now playing and the Mac's volume, for the page; never starts the player. Blocking (osascript, mpv)."""
    from core.gateway.skills.music.player import current_music, system_volume

    try:
        volume = system_volume()
    except Exception:  # osascript failed; the page is only a view
        volume = None
    music = current_music()
    song = music.current if music else None
    if song is None:
        return {"state": "stopped", "mac_volume": volume}
    try:
        state = "playing" if music.playing() else "paused" if music.paused() else "stopped"
    except Exception:  # mpv went away
        state = "stopped"
    return {"state": state, "title": song.name, "artist": song.artist, "mac_volume": volume}


# G8b step 5: wake words and call names set on this page (core/gateway/settings.py), in effect at once
SETTING_ACTIONS = {
    "set_speaker_wake_words", "set_call_names", "set_auto_firmware", "check_releases",
    "set_xmark", "set_agent", "delete_agent", "set_default_agent", "test_agent",
    "set_tts_voice", "preview_tts_voice", "set_voice_pack", "delete_voice_pack",
}

from core.gateway import voices_store

VOICE_PRESETS = voices_store.BUILTIN_PRESETS


def _parse_voice_spec(raw: str) -> tuple[str, str, str, str]:
    text = str(raw or "").strip()
    if text.startswith("pack:"):
        pid = text[5:].strip()
        pack = voices_store.get_voice_pack(pid)
        if not pack:
            raise ControlError(f"没有找到语音包：{pid}")
        return pack["engine"], pack["voice"], f"pack:{pid}", pid
    if text.startswith("macos:"):
        voice = text[6:].strip() or "Tingting"
        return "macos_say", voice, f"macos:{voice}", ""
    return "edge", text, text, ""


def _current_tts_voice(config) -> str:
    from core.gateway import settings

    pack_id = str(settings.get("tts_pack_id") or "").strip()
    if pack_id and voices_store.get_voice_pack(pack_id):
        return f"pack:{pack_id}"
    engine = str(settings.get("tts_engine") or "").strip()
    saved = str(settings.get("tts_voice") or "").strip()
    if engine == "macos_say":
        return f"macos:{saved or 'Tingting'}"
    if saved:
        return saved
    sel = ((config or {}).get("selected_module") or {}).get("TTS") or ""
    tts_cfg = ((config or {}).get("TTS") or {}).get(sel) or {}
    return str(tts_cfg.get("private_voice") or tts_cfg.get("voice") or "zh-CN-XiaoxiaoNeural").strip()


async def _set_tts_voice(config, value) -> str:
    from core.gateway import modules, settings
    from core.gateway.xiaoai import control as speaker_control, prompts
    from core.utils.modules_initialize import initialize_tts

    raw = str((value or {}).get("voice") if isinstance(value, dict) else value or "").strip()
    if not raw or len(raw) > 80 or any(c.isspace() for c in raw):
        raise ControlError("语音包 ID 格式不对（不能含空格）")
    engine, voice, spec, pack_id = _parse_voice_spec(raw)
    settings.put("tts_pack_id", pack_id)
    settings.put("tts_engine", engine)
    settings.put("tts_voice", voice)

    sel = ((config or {}).get("selected_module") or {}).get("TTS") or ""
    if not pack_id and engine == "edge" and sel and isinstance((config or {}).get("TTS"), dict) and isinstance(config["TTS"].get(sel), dict):
        config["TTS"][sel]["voice"] = voice
        config["TTS"][sel].pop("private_voice", None)

    async def _refresh_conn_tts(conn):
        if conn is None or getattr(conn, "tts", None) is None:
            return
        if pack_id or (sel and isinstance((config or {}).get("TTS"), dict) and config["TTS"].get(sel)):
            old_tts = conn.tts
            new_tts = initialize_tts(config)
            if callable(getattr(new_tts, "open_audio_channels", None)) and hasattr(conn, "sample_rate"):
                await new_tts.open_audio_channels(conn)
            conn.tts = new_tts
            if callable(getattr(old_tts, "close", None)):
                try:
                    await old_tts.close()
                except Exception:
                    pass
        else:
            conn.tts.voice = voice

    seen_conns: set[int] = set()
    for conn in list(status._conns.values()):
        if conn is not None and id(conn) not in seen_conns:
            seen_conns.add(id(conn))
            await _refresh_conn_tts(conn)
    for _link, dev in list(speaker_control.speakers.values()):
        conn = getattr(dev, "conn", None) if dev else None
        if conn is not None and id(conn) not in seen_conns:
            seen_conns.add(id(conn))
            await _refresh_conn_tts(conn)

    prompts._cache.clear()
    modules._cache["at"] = 0.0
    label = next((v["label"] for v in voices_store.list_all_voice_options() if v["id"] == spec), spec)
    return f"语音包已切换为：{label}（立即生效）。"


async def _preview_tts_voice(config, value) -> dict:
    import copy
    import os
    import tempfile
    from core.gateway.xiaoai import control as speaker_control, prompts
    from core.utils import tts as tts_factory

    raw = str((value or {}).get("voice") if isinstance(value, dict) else value or "").strip() or _current_tts_voice(config)
    engine, voice, spec, pack_id = _parse_voice_spec(raw)
    if not speaker_control.speakers:
        raise ControlError("当前没有在线的小米音箱，请先连接音箱再试听")
    link, dev = next(iter(speaker_control.speakers.values()))

    sample_text = "你好，我是新的语音包，以后就由我来陪你聊天。"
    try:
        if pack_id:
            tts_type, tts_cfg = voices_store.build_tts_config(pack_id, config)
            provider = tts_factory.create_instance(tts_type, tts_cfg, True)
            if tts_type in ("macos_say", "doubao_v3"):
                audio = await provider.text_to_speak(sample_text, None)
            else:
                fd, tmp_path = tempfile.mkstemp(prefix="tts_preview_", suffix=f".{provider.audio_file_type}")
                os.close(fd)
                try:
                    audio = await provider.text_to_speak(sample_text, tmp_path)
                    if audio is None and os.path.exists(tmp_path):
                        with open(tmp_path, "rb") as f:
                            audio = f.read()
                finally:
                    if os.path.exists(tmp_path):
                        os.unlink(tmp_path)
            pcm = await asyncio.to_thread(prompts._to_pcm, audio, provider.audio_file_type, prompts.PLAY_CONFIG["sample_rate"])
        elif engine == "macos_say":
            provider = tts_factory.create_instance("macos_say", {"type": "macos_say", "voice": voice, "output_dir": "tmp/"}, True)
            audio = await provider.text_to_speak("你好，我是本地离线语音包，以后就由我来陪你聊天。", None)
            pcm = await asyncio.to_thread(prompts._to_pcm, audio, provider.audio_file_type, prompts.PLAY_CONFIG["sample_rate"])
        else:
            preview_cfg = copy.deepcopy(config or {})
            sel = (preview_cfg.get("selected_module") or {}).get("TTS") or "EdgeTTS"
            preview_cfg.setdefault("selected_module", {})["TTS"] = sel
            preview_cfg.setdefault("TTS", {}).setdefault(sel, {"type": "edge"})
            preview_cfg["TTS"][sel]["voice"] = voice
            preview_cfg["TTS"][sel].pop("private_voice", None)
            pcm = await prompts.speech(preview_cfg, sample_text)
    except ControlError:
        raise
    except voices_store.VoicePackError as e:
        raise ControlError(str(e))
    except Exception as e:
        raise ControlError(f"试听失败：{e}")

    if dev is not None:
        await dev.interrupt()
        dev.player.add(pcm)
    else:
        await link.play(pcm)
    label = next((v["label"] for v in voices_store.list_all_voice_options() if v["id"] == spec), spec)
    return {"message": f"正在音箱试听：{label}"}

_AGENT_ID_RE = None


def _valid_agent_id(agent_id: str) -> str:
    import re
    aid = str(agent_id or "").strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{2,32}", aid):
        raise ControlError("智能体 ID 只能用 2–32 位字母、数字、下划线或短横线")
    return aid


def _agents_view(config) -> list:
    from core import gateway
    from core.gateway import models_store
    from core.gateway.agents.llm_agent import LLMAgent
    from core.gateway.agents.webhook_agent import WebhookAgent

    gateway.sync_dynamic_agents()
    call_names = gateway.agent_call_names(config)
    model_titles = {m["id"]: m["title"] for m in models_store.list_models(config)}
    items = []
    for agent_id, agent in gateway.AGENTS.items():
        raw_names = call_names.get(agent_id)
        if raw_names is None:
            raw_names = agent.names(config)
        names_list = [raw_names] if isinstance(raw_names, str) else list(raw_names or [])
        base = {
            "id": agent_id,
            "title": agent.label(config),
            "builtin": agent_id in gateway.BUILTIN_AGENT_NAMES,
            "enabled": bool(agent.enabled(config)),
            "continuous_chat": bool(agent.continuous(config)),
            "call_names": names_list,
        }
        if isinstance(agent, LLMAgent):
            cfg = agent.resolve_config(config)
            base.update({
                "kind": "llm",
                "model_id": cfg["model_id"],
                "model_title": model_titles.get(cfg["model_id"], cfg["model_id"]),
                "system_prompt": cfg["system_prompt"],
                "history_turns": cfg["history_turns"],
                "timeout_seconds": cfg["timeout_seconds"],
                "disable_thinking": cfg["disable_thinking"],
            })
        elif isinstance(agent, WebhookAgent):
            cfg = agent.resolve_config(config)
            base.update({
                "kind": "webhook",
                "webhook_url": cfg["webhook_url"],
                "has_secret": bool(cfg["webhook_secret"]),
                "device_name": cfg["device_name"],
                "timeout_seconds": cfg["timeout_seconds"],
            })
        else:
            base["kind"] = "builtin"
        items.append(base)
    return items


def _parse_timeout(raw, default: float) -> float:
    if raw in (None, ""):
        return default
    try:
        timeout = float(raw)
    except (TypeError, ValueError):
        raise ControlError("超时时间要填数字（秒）") from None
    if not 1 <= timeout <= 120:
        raise ControlError("超时时间要在 1–120 秒之间")
    return timeout


def _build_webhook_entry(config, agent_id: str, value: dict, title: str, enabled: bool) -> dict:
    from urllib.parse import urlparse
    from core.gateway.agents.webhook_agent import resolve_webhook_config

    config_key = "xmark" if agent_id == "xmark" else ""
    default_title = "xMark 物品管家" if agent_id == "xmark" else agent_id
    current = resolve_webhook_config(config, agent_id, config_key=config_key, default_title=default_title)

    url = str(value.get("webhook_url") or "").strip()
    if enabled and not url:
        raise ControlError(f"启用 {title} 时请填写 Webhook 地址")
    if url:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ControlError("Webhook 地址格式不对（需要 http:// 或 https:// 开头）")

    raw_secret = value.get("webhook_secret")
    if value.get("clear_secret") in (True, "on", "1", 1):
        secret = ""
    elif raw_secret is not None and str(raw_secret).strip():
        secret = str(raw_secret).strip()
    else:
        secret = current["webhook_secret"]

    device_name = str(value.get("device_name") or "").strip()
    if len(device_name) > 50:
        raise ControlError("设备名最多 50 个字")

    return {
        "kind": "webhook",
        "title": title,
        "enabled": enabled,
        "webhook_url": url,
        "webhook_secret": secret,
        "device_name": device_name,
        "timeout_seconds": _parse_timeout(value.get("timeout_seconds"), 15.0),
        "continuous_chat": value.get("continuous_chat") in (True, "on", "1", 1),
    }


def _build_llm_entry(config, value: dict, title: str, enabled: bool) -> dict:
    from core.gateway import models_store
    from core.gateway.agents.llm_agent import DEFAULT_HISTORY_TURNS, DEFAULT_SYSTEM_PROMPT, DEFAULT_TIMEOUT_SECONDS

    model_id = str(value.get("model_id") or "").strip()
    if not model_id:
        raise ControlError("请选择一个模型")
    models = {m["id"]: m for m in models_store.list_models(config)}
    if model_id not in models:
        raise ControlError(f"模型 {model_id} 不存在，请先在「模型」页录入")
    if enabled and not models_store.resolve_model(config, model_id):
        raise ControlError(f"模型 {models[model_id]['title']} 缺少 API Key 或地址配置，请先在「模型」页完善")

    raw_prompt = value.get("system_prompt")
    system_prompt = DEFAULT_SYSTEM_PROMPT if raw_prompt is None else str(raw_prompt).strip()
    if len(system_prompt) > 2000:
        raise ControlError("角色人设最多 2000 个字")

    raw_turns = value.get("history_turns")
    if raw_turns in (None, ""):
        history_turns = DEFAULT_HISTORY_TURNS
    else:
        try:
            history_turns = int(raw_turns)
        except (TypeError, ValueError):
            raise ControlError("上下文轮数要填整数") from None
        if not 0 <= history_turns <= 20:
            raise ControlError("上下文轮数要在 0–20 之间")

    raw_disable = value.get("disable_thinking")
    disable_thinking = True if raw_disable is None else (raw_disable in (True, "on", "1", 1))
    return {
        "kind": "llm",
        "title": title,
        "enabled": enabled,
        "model_id": model_id,
        "system_prompt": system_prompt,
        "history_turns": history_turns,
        "timeout_seconds": _parse_timeout(value.get("timeout_seconds"), DEFAULT_TIMEOUT_SECONDS),
        "disable_thinking": disable_thinking,
        "continuous_chat": value.get("continuous_chat") in (True, "on", "1", 1),
    }


def _auto_llm_agent_id(model_id: str, existing_ids: set[str]) -> str:
    import re

    base = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(model_id or "")).strip("_-")[:28] or "llm"
    if len(base) < 2:
        base = f"llm_{base}"
    if base not in existing_ids:
        return base
    for idx in range(2, 100):
        cand = f"{base[:28]}_{idx}"
        if cand not in existing_ids:
            return cand
    raise ControlError("请手动指定智能体 ID")


def _save_agent(config, value, *, force_id: str = "") -> tuple[str, str]:
    from core import gateway
    from core.gateway import models_store, modules, settings

    if not isinstance(value, dict):
        raise ControlError("请求格式不对")
    kind = str(value.get("kind") or "webhook").strip().lower()
    if kind not in ("webhook", "llm"):
        raise ControlError("智能体类型只支持 webhook 或 llm")

    gateway.sync_dynamic_agents()
    saved_agents = settings.get("agents")
    saved_agents = dict(saved_agents) if isinstance(saved_agents, dict) else {}

    raw_id = str(value.get("id") or "").strip()
    if force_id:
        agent_id = force_id
    elif raw_id:
        agent_id = _valid_agent_id(raw_id)
    elif kind == "llm":
        model_id = str(value.get("model_id") or "").strip()
        if not model_id:
            raise ControlError("请选择一个模型")
        agent_id = _auto_llm_agent_id(model_id, set(gateway.AGENTS) | set(saved_agents))
    else:
        agent_id = _valid_agent_id(raw_id)

    if kind == "llm" and agent_id in gateway.BUILTIN_AGENT_NAMES:
        raise ControlError("内置智能体不支持改为大模型类型")

    enabled = value.get("enabled") in (True, "on", "1", 1)
    existing = saved_agents.get(agent_id) if isinstance(saved_agents.get(agent_id), dict) else {}
    if kind == "llm":
        model_id = str(value.get("model_id") or "").strip()
        model_titles = {m["id"]: m["title"] for m in models_store.list_models(config)}
        fallback_title = existing.get("title") or model_titles.get(model_id) or agent_id
    else:
        fallback_title = "xMark 物品管家" if agent_id == "xmark" else (existing.get("title") or agent_id)
    title = str(value.get("title") or fallback_title).strip()
    if len(title) > 40:
        raise ControlError("智能体名称最多 40 个字")

    if kind == "llm":
        entry = _build_llm_entry(config, value, title, enabled)
    else:
        entry = _build_webhook_entry(config, agent_id, value, title, enabled)

    if "call_names" in value:
        try:
            names_list = settings.words(value.get("call_names") or "", allow_empty=True)
        except settings.SettingError as e:
            raise ControlError(str(e)) from None
        entry["call_names"] = names_list
        saved_names = settings.get("call_names")
        saved_names = dict(saved_names) if isinstance(saved_names, dict) else {}
        saved_names[agent_id] = names_list
        settings.put("call_names", saved_names)
    elif isinstance(existing.get("call_names"), list):
        entry["call_names"] = existing["call_names"]

    saved_agents[agent_id] = entry
    settings.put("agents", saved_agents)
    if agent_id == "xmark":
        settings.put("xmark", entry)

    gateway.sync_dynamic_agents()
    modules._cache["at"] = 0.0
    return agent_id, f"{title} 已{'开启' if enabled else '关闭'}并保存，立即生效。"


def _save_webhook_agent(config, value, *, force_id: str = "") -> tuple[str, str]:
    payload = {**(value or {}), "kind": "webhook"} if isinstance(value, dict) else value
    return _save_agent(config, payload, force_id=force_id)


def _delete_agent(value) -> str:
    from core import gateway
    from core.gateway import modules, settings

    agent_id = _valid_agent_id((value or {}).get("id") if isinstance(value, dict) else value)
    if agent_id in gateway.BUILTIN_AGENT_NAMES:
        raise ControlError("内置智能体不能删除，只能关闭")
    saved_agents = settings.get("agents")
    saved_agents = dict(saved_agents) if isinstance(saved_agents, dict) else {}
    if agent_id not in saved_agents:
        raise ControlError("没有找到这个智能体")
    saved_agents.pop(agent_id, None)
    settings.put("agents", saved_agents)

    saved_names = settings.get("call_names")
    if isinstance(saved_names, dict) and agent_id in saved_names:
        saved_names = dict(saved_names)
        saved_names.pop(agent_id, None)
        settings.put("call_names", saved_names)
    if settings.get("default_agent") == agent_id:
        settings.put("default_agent", "")

    gateway.sync_dynamic_agents()
    modules._cache["at"] = 0.0
    return f"已删除智能体 {agent_id}。"


async def _test_agent(config, value) -> dict:
    from types import SimpleNamespace
    from core import gateway
    from core.gateway.agent_session import Error, TextDelta

    gateway.sync_dynamic_agents()
    agent_id = str((value or {}).get("id") if isinstance(value, dict) else value or "").strip()
    question = str((value or {}).get("question") if isinstance(value, dict) else "" or "").strip()
    question = question or "你好，请简短回复测试连通性。"

    agent = gateway.AGENTS.get(agent_id)
    if agent is None:
        raise ControlError("没有这个智能体")
    if not agent.enabled(config):
        raise ControlError("该智能体未开启，请先开启后再测试")

    conn = SimpleNamespace(
        config=config,
        headers={"device-id": "gateway-test", "device-name": "网关测试"},
        device_id="gateway-test",
    )
    session = agent.session(conn)
    started = time.monotonic()
    chunks = []
    err_msg = ""
    try:
        async for ev in session.send(question):
            if isinstance(ev, TextDelta):
                chunks.append(ev.text)
            elif isinstance(ev, Error):
                err_msg = ev.voice or ev.message or "调用失败"
                break
    finally:
        await session.close()
    elapsed_ms = round((time.monotonic() - started) * 1000)
    if err_msg:
        raise ControlError(f"测试失败（{elapsed_ms} ms）：{err_msg}")
    reply = "".join(chunks).strip() or "已收到响应"
    preview = reply if len(reply) <= 80 else reply[:80] + "…"
    return {"message": f"连通正常（{elapsed_ms} ms）：{preview}", "latency_ms": elapsed_ms, "reply": reply}


def _xmark_view(config) -> dict:
    from core.gateway import settings
    from core.gateway.agents import xmark_agent

    cfg = xmark_agent.effective_config(config)
    return {
        "enabled": bool(cfg["enabled"]),
        "webhook_url": cfg["webhook_url"],
        "has_secret": bool(cfg["webhook_secret"]),
        "device_name": cfg["device_name"],
        "timeout_seconds": cfg["timeout_seconds"],
        "from_page": settings.get("xmark") is not None,
    }


def _save_xmark(config, value) -> str:
    _, msg = _save_webhook_agent(config, value, force_id="xmark")
    return msg.replace("xMark 物品管家 已", "xMark 物品管家已")


def settings_view(config) -> dict:
    """What the page shows and edits."""
    from core import gateway
    from core.gateway import models_store
    from core.gateway.xiaoai import control as speaker_control, server as speaker_server

    server = speaker_control.server
    names = gateway.agent_call_names(config)
    from core.gateway import releases

    return {
        "releases": {"source": releases.source(config) is not None, "auto": releases.auto_update(),
                     "checked_at": releases.state["checked_at"], "result": releases.state["result"]},
        "speaker": server is not None,
        "speaker_wake_words": speaker_server.wake_words(config),
        "skipped": list(server.skipped) if server else [],
        "call_names": [{"agent": name, "label": gateway.AGENTS[name].label(config),
                        "names": [names[name]] if isinstance(names[name], str) else list(names[name] or [])}
                       for name in names],
        "xmark": _xmark_view(config),
        "default_agent": gateway._settings(config)[1] or "",
        "agents": _agents_view(config),
        "models": models_store.list_models(config),
        "tts_voice": _current_tts_voice(config),
        "voice_presets": voices_store.list_all_voice_options(),
        "voice_packs": voices_store.list_custom_voices(),
    }


async def settings_action(config, action, value) -> dict:
    from core import gateway
    from core.gateway import settings
    from core.gateway.xiaoai import control as speaker_control

    if action in ("set_auto_firmware", "check_releases"):
        from core.gateway import releases

        if action == "set_auto_firmware":
            settings.put("auto_firmware", value in (True, "on", "1", 1))
            return {"message": "自动更新项目发布的固件：" + ("开" if releases.auto_update() else "关")}
        return {"message": await releases.run_check(config)}
    if action == "test_agent":
        return await _test_agent(config, value)
    if action == "set_tts_voice":
        return {"message": await _set_tts_voice(config, value)}
    if action == "preview_tts_voice":
        return await _preview_tts_voice(config, value)
    if action in ("set_voice_pack", "delete_voice_pack"):
        try:
            if action == "set_voice_pack":
                _, msg = voices_store.save_voice_pack(value)
                return {"message": msg}
            return {"message": voices_store.delete_voice_pack(value)}
        except voices_store.VoicePackError as e:
            raise ControlError(str(e))
    if action == "set_default_agent":
        gateway.sync_dynamic_agents()
        agent_id = str(value or "").strip()
        if agent_id and agent_id not in gateway.AGENTS:
            raise ControlError("没有这个智能体")
        settings.put("default_agent", agent_id)
        label = gateway.AGENTS[agent_id].label(config) if agent_id else "默认对话模型"
        return {"message": f"默认路由已设为：{label}。"}
    if action in ("set_xmark", "set_agent", "delete_agent"):
        if action == "set_xmark":
            message = _save_xmark(config, value)
        elif action == "set_agent":
            _, message = _save_agent(config, value)
        else:
            message = _delete_agent(value)
        server = speaker_control.server
        if server:
            _, skipped = await server.reload()
            if skipped:
                message += f" 唤醒词模型认不了这些：{ '、'.join(skipped) }。"
        return {"message": message}
    try:
        if action == "set_speaker_wake_words":
            words = settings.words(value)
            settings.put("speaker_wake_words", words)
            message = f"音箱唤醒词改成：{'、'.join(words)}。"
        else:
            agent = (value or {}).get("agent") if isinstance(value, dict) else None
            if agent not in gateway.agent_call_names(config):
                raise ControlError("没有这个 AI")
            words = settings.words((value or {}).get("names", ""), allow_empty=True)
            saved = settings.get("call_names") or {}
            saved[agent] = words
            settings.put("call_names", saved)
            label = gateway.AGENTS[agent].label(config)
            message = f"{label} 的呼名改成：{'、'.join(words)}。" if words else f"{label} 不再能用名字叫。"
    except settings.SettingError as e:
        raise ControlError(str(e)) from None
    server = speaker_control.server
    if server:
        # 呼名也是音箱的唤醒词，两种改动都要重载音箱的唤醒词识别
        _, skipped = await server.reload()
        if skipped:
            message += f"唤醒词模型认不了这些，音箱不会被它们唤醒：{'、'.join(skipped)}。"
    return {"message": message}


async def board_wake_word(config, conn, text) -> dict:
    """G8b step 5: a new wake word for this board, from the page. Same as tools/wake_word.py: the
    resource package of the board's firmware version gets the new word, the board reboots and downloads it."""
    from core.gateway import wake_assets

    text = str(text or "").strip()
    command = wake_assets.pinyin_command(text) if text else ""
    reason = wake_assets.check_wake_word(text, command)
    if reason:
        raise ControlError(reason)
    board = status._boards.get(conn.device_id, {})
    source, reason = wake_assets.package_assets(wake_assets.firmware_root(config), board.get("type", ""),
                                                board.get("version", ""))
    if reason:
        raise ControlError(reason)
    try:
        image = await asyncio.to_thread(source.read_bytes)
        result = await wake_assets.change_wake_word(conn, image, text, command, reboot=True)
    except (ValueError, RuntimeError) as e:
        raise ControlError(f"没改成：{e}") from None
    status.note_new_wake_word(conn.device_id, text)
    return {"message": f"板子正在重启，开机下载资源包（约 {result['size'] / 1024 / 1024:.1f} MB，屏幕显示进度，"
                       f"下载时不要断电）。之后说「{text}」唤醒。" + (result.get("note") or "")}
