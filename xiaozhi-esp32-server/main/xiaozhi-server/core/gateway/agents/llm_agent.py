"""Direct OpenAI-compatible LLM Agent backed by models_store."""
import asyncio
from contextlib import asynccontextmanager
import json
import time
import weakref

import httpx

from core.gateway.agent import Agent
from core.gateway.agent_session import AgentSession, Done, Error, ErrorKind, TextDelta
from core.providers.llm.openai.openai import thinking_disabled_params

DEFAULT_SYSTEM_PROMPT = "你是语音助手，请用简洁自然的中文口语直接回答，不要使用 Markdown 符号或长列表，适合语音朗读。"
DEFAULT_HISTORY_TURNS = 6
DEFAULT_TIMEOUT_SECONDS = 30.0
_LOOP_CLIENTS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient]" = weakref.WeakKeyDictionary()


@asynccontextmanager
async def _borrow_client(transport, timeout_seconds: float):
    if transport is not None:
        async with httpx.AsyncClient(
            timeout=timeout_seconds,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        ) as client:
            yield client
        return
    loop = asyncio.get_running_loop()
    client = _LOOP_CLIENTS.get(loop)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            follow_redirects=False,
            trust_env=False,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10, keepalive_expiry=120.0),
        )
        _LOOP_CLIENTS[loop] = client
    yield client


def _clamp_turns(value) -> int:
    try:
        turns = int(value if value not in (None, "") else DEFAULT_HISTORY_TURNS)
    except (TypeError, ValueError):
        turns = DEFAULT_HISTORY_TURNS
    return max(0, min(20, turns))


def _clamp_timeout(value) -> float:
    try:
        timeout = float(value if value not in (None, "") else DEFAULT_TIMEOUT_SECONDS)
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT_SECONDS
    return max(1.0, min(120.0, timeout))


def resolve_llm_agent_config(agent_id: str, *, default_title: str = "") -> dict:
    """Load LLMAgent settings for `agent_id` from data/gateway_settings.json."""
    from core.gateway import settings

    saved_agents = settings.get("agents")
    saved = saved_agents.get(agent_id) if isinstance(saved_agents, dict) else None
    if not isinstance(saved, dict):
        saved = {}

    raw_names = saved.get("call_names")
    if isinstance(raw_names, (list, tuple)):
        call_names = tuple(str(x).strip() for x in raw_names if str(x).strip())
    elif isinstance(raw_names, str) and raw_names.strip():
        call_names = (raw_names.strip(),)
    else:
        call_names = ()

    prompt = saved["system_prompt"] if "system_prompt" in saved else DEFAULT_SYSTEM_PROMPT
    return {
        "id": agent_id,
        "kind": "llm",
        "title": str(saved.get("title") or default_title or agent_id).strip(),
        "enabled": bool(saved.get("enabled")),
        "model_id": str(saved.get("model_id") or "").strip(),
        "system_prompt": str(prompt or "").strip(),
        "history_turns": _clamp_turns(saved.get("history_turns")),
        "timeout_seconds": _clamp_timeout(saved.get("timeout_seconds")),
        "disable_thinking": bool(saved.get("disable_thinking", True)),
        "continuous_chat": bool(saved.get("continuous_chat", False)),
        "call_names": call_names,
    }


def _extract_stream_text(data: dict) -> str:
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    first = choices[0] or {}
    delta = first.get("delta")
    if isinstance(delta, dict) and isinstance(delta.get("content"), str):
        return delta["content"]
    message = first.get("message")
    if isinstance(message, dict) and isinstance(message.get("content"), str):
        return message["content"]
    return ""


class LLMSession(AgentSession):
    """Streaming OpenAI chat/completions session with bounded per-connection history."""

    def __init__(self, conn, agent_id: str, *, default_title: str = "", transport=None):
        self.conn = conn
        self.agent_id = agent_id
        self.default_title = default_title
        self._transport = transport
        self._history: list[dict] = []
        self._abort_event: asyncio.Event | None = None
        self._active_response = None
        self.last_telemetry = None

    @property
    def session_id(self):
        return None

    async def start(self):
        pass

    def _build_messages(self, text: str, system_prompt: str, history_turns: int) -> list[dict]:
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        if history_turns > 0 and self._history:
            messages.extend(self._history[-(history_turns * 2):])
        messages.append({"role": "user", "content": text})
        return messages

    def _append_history(self, user_text: str, reply_text: str, history_turns: int) -> None:
        if history_turns <= 0 or not reply_text:
            if history_turns <= 0:
                self._history.clear()
            return
        self._history.append({"role": "user", "content": user_text})
        self._history.append({"role": "assistant", "content": reply_text})
        limit = history_turns * 2
        if len(self._history) > limit:
            self._history = self._history[-limit:]

    async def send(self, text):
        from core.gateway import models_store

        self.last_telemetry = None
        cfg = resolve_llm_agent_config(self.agent_id, default_title=self.default_title)
        title = cfg["title"] or self.agent_id
        model = models_store.resolve_model(getattr(self.conn, "config", None) or {}, cfg["model_id"])
        if not model:
            yield Error(
                ErrorKind.AUTH,
                "model not configured",
                voice=f"{title}关联的模型不可用，请在模型管理中检查配置。",
            )
            return

        url = f"{model['base_url']}/chat/completions"
        req_headers = {
            "Authorization": f"Bearer {model['api_key']}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream, application/json",
        }
        payload = {
            "model": model["model_name"],
            "messages": self._build_messages(text, cfg["system_prompt"], cfg["history_turns"]),
            "stream": True,
        }
        if cfg["disable_thinking"]:
            payload.update(thinking_disabled_params(model["base_url"]))

        started = time.monotonic()
        first_token_ms = None
        chunks: list[str] = []
        body_bytes = b""
        abort_event = asyncio.Event()
        self._abort_event = abort_event

        try:
            async with _borrow_client(self._transport, cfg["timeout_seconds"]) as client:
                async with client.stream(
                    "POST",
                    url,
                    json=payload,
                    headers=req_headers,
                    timeout=cfg["timeout_seconds"],
                ) as resp:
                    self._active_response = resp
                    if resp.status_code in (401, 403):
                        yield Error(
                            ErrorKind.AUTH,
                            f"HTTP {resp.status_code}",
                            voice=f"{title}模型鉴权失败，请检查 API Key。",
                        )
                        return
                    if resp.status_code >= 400:
                        yield Error(
                            ErrorKind.SERVER,
                            f"HTTP {resp.status_code}",
                            voice=f"{title}服务返回异常，请稍后再试。",
                        )
                        return

                    content_type = (resp.headers.get("content-type") or "").lower()
                    if "text/event-stream" in content_type:
                        async for raw_line in resp.aiter_lines():
                            if abort_event.is_set() or getattr(self.conn, "client_abort", False):
                                break
                            line = raw_line.strip()
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if not data_str:
                                continue
                            if data_str == "[DONE]":
                                break
                            try:
                                evt_data = json.loads(data_str)
                            except Exception:  # noqa: BLE001
                                continue
                            if isinstance(evt_data, dict) and evt_data.get("error"):
                                err = evt_data["error"]
                                msg = err.get("message") if isinstance(err, dict) else str(err)
                                yield Error(ErrorKind.SERVER, str(msg or "stream error"),
                                            voice=f"{title}服务返回异常，请稍后再试。")
                                return
                            if isinstance(evt_data, dict):
                                piece = _extract_stream_text(evt_data)
                                if piece:
                                    if first_token_ms is None:
                                        first_token_ms = round((time.monotonic() - started) * 1000)
                                    chunks.append(piece)
                                    yield TextDelta(piece)

                        if abort_event.is_set() or getattr(self.conn, "client_abort", False):
                            yield Done()
                            return
                        reply = "".join(chunks)
                        if not reply.strip():
                            reply = "已处理完成。"
                            yield TextDelta(reply)
                        else:
                            self._append_history(text, reply, cfg["history_turns"])
                        elapsed_ms = round((time.monotonic() - started) * 1000)
                        self.last_telemetry = {
                            "route": "llm_direct",
                            "model": model["model_name"],
                            "llm_ms": elapsed_ms,
                            **({"first_token_ms": first_token_ms} if first_token_ms is not None else {}),
                        }
                        yield Done()
                        return

                    body_bytes = await resp.aread()
        except httpx.TimeoutException:
            if abort_event.is_set() or getattr(self.conn, "client_abort", False):
                yield Done()
                return
            yield Error(ErrorKind.TIMEOUT, f"{self.agent_id} timeout", voice=f"{title}响应超时了，请稍后再试。")
            return
        except Exception as exc:  # noqa: BLE001
            if abort_event.is_set() or getattr(self.conn, "client_abort", False):
                yield Done()
                return
            yield Error(
                ErrorKind.SERVER,
                str(exc),
                voice=f"暂时连不上{title}模型，请检查网络或配置。",
            )
            return
        finally:
            self._active_response = None
            self._abort_event = None

        try:
            data = json.loads(body_bytes.decode("utf-8"))
        except Exception:  # noqa: BLE001
            yield Error(ErrorKind.SERVER, "invalid json", voice=f"{title}返回格式异常，请稍后再试。")
            return

        reply = _extract_stream_text(data).strip() if isinstance(data, dict) else ""
        if reply:
            self._append_history(text, reply, cfg["history_turns"])
        else:
            reply = "已处理完成。"
        elapsed_ms = round((time.monotonic() - started) * 1000)
        self.last_telemetry = {
            "route": "llm_direct",
            "model": model["model_name"],
            "llm_ms": elapsed_ms,
        }
        yield TextDelta(reply)
        yield Done()

    async def interrupt(self):
        if self._abort_event is not None:
            self._abort_event.set()
        resp = self._active_response
        if resp is not None:
            try:
                await resp.aclose()
            except Exception:  # noqa: BLE001
                pass

    async def close(self):
        self._history.clear()


class LLMAgent(Agent):
    """Configurable direct OpenAI-compatible LLM Agent."""

    ack = ""
    accepted = "已收到，正在思考。"
    answers_later = False

    def __init__(self, agent_id: str, title: str = "", *, call_names=()):
        self.name = agent_id
        self.title = title or agent_id
        self.call_names = tuple(call_names)

    def resolve_config(self, config=None) -> dict:
        return resolve_llm_agent_config(self.name, default_title=self.title)

    def enabled(self, config):
        return bool(self.resolve_config(config).get("enabled"))

    def continuous(self, config):
        return bool(self.resolve_config(config).get("continuous_chat", False))

    def label(self, config):
        return self.resolve_config(config).get("title") or self.title or self.name

    def names(self, config):
        custom = self.resolve_config(config).get("call_names")
        return custom if custom else self.call_names

    def session(self, conn):
        return LLMSession(conn, self.name, default_title=self.title)
