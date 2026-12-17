"""Generic HTTP/SSE Webhook Agent contract for pluggable external AI services.

Supports both `text/event-stream` (`delta` / `done` / `error`) and standard
JSON (`{"reply": ..., "telemetry": ...}`) responses, with optional `telemetry`
forwarding for the data flywheel.
"""
import json
import httpx

from core.gateway.agent import Agent
from core.gateway.agent_session import AgentSession, Done, Error, ErrorKind, TextDelta


def resolve_webhook_config(config, agent_id: str, *, config_key: str = "", default_title: str = "") -> dict:
    """Merge .config.yaml base section with gateway_settings.json overrides."""
    from core.gateway import settings

    base = (config or {}).get(config_key) or {} if config_key else {}
    saved_agents = settings.get("agents")
    saved = saved_agents.get(agent_id) if isinstance(saved_agents, dict) else None
    if not isinstance(saved, dict):
        saved = {}

    legacy = settings.get(config_key) if config_key and not saved else None
    if isinstance(legacy, dict) and not saved:
        saved = legacy

    enabled = bool(saved["enabled"]) if "enabled" in saved else bool(base.get("enabled"))
    title = str(saved.get("title") or base.get("title") or default_title or agent_id).strip()
    webhook_url = str(saved["webhook_url"] if "webhook_url" in saved else (base.get("webhook_url") or "")).strip()
    webhook_secret = str(
        saved["webhook_secret"] if "webhook_secret" in saved else (base.get("webhook_secret") or "")
    ).strip()
    device_name = str(saved["device_name"] if "device_name" in saved else (base.get("device_name") or "")).strip()

    raw_timeout = saved["timeout_seconds"] if "timeout_seconds" in saved else base.get("timeout_seconds")
    try:
        timeout_seconds = float(raw_timeout if raw_timeout not in (None, "") else 15.0)
    except (TypeError, ValueError):
        timeout_seconds = 15.0

    raw_names = saved.get("call_names") if "call_names" in saved else base.get("call_names")
    if isinstance(raw_names, (list, tuple)):
        call_names = tuple(str(x).strip() for x in raw_names if str(x).strip())
    elif isinstance(raw_names, str) and raw_names.strip():
        call_names = (raw_names.strip(),)
    else:
        call_names = ()

    return {
        "id": agent_id,
        "title": title,
        "enabled": enabled,
        "webhook_url": webhook_url,
        "webhook_secret": webhook_secret,
        "device_name": device_name,
        "timeout_seconds": timeout_seconds,
        "continuous_chat": bool(saved["continuous_chat"] if "continuous_chat" in saved else base.get("continuous_chat", False)),
        "call_names": call_names,
    }


class WebhookSession(AgentSession):
    """Generic HTTP/SSE session for external agents."""

    def __init__(self, conn, agent_id: str, *, config_key: str = "", default_title: str = "", transport=None):
        self.conn = conn
        self.agent_id = agent_id
        self.config_key = config_key
        self.default_title = default_title
        self._transport = transport
        self.last_telemetry = None

    @property
    def session_id(self):
        return None

    async def start(self):
        pass

    async def send(self, text):
        self.last_telemetry = None
        cfg = resolve_webhook_config(
            self.conn.config, self.agent_id, config_key=self.config_key, default_title=self.default_title
        )
        url = cfg["webhook_url"]
        title = cfg["title"] or self.agent_id
        if not url:
            yield Error(
                ErrorKind.UNKNOWN,
                "missing webhook_url",
                voice=f"还没有配置{title}的服务地址，请先在网关页面设置。",
            )
            return

        secret = cfg["webhook_secret"]
        timeout = cfg["timeout_seconds"]
        headers_in = getattr(self.conn, "headers", None) or {}
        device_id = str(headers_in.get("device-id") or getattr(self.conn, "device_id", "") or "xiaoai-speaker")
        device_name = str(cfg["device_name"] or headers_in.get("device-name") or "客厅音箱").strip()

        req_headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream, application/json",
        }
        if secret:
            req_headers["X-Webhook-Secret"] = secret

        payload = {
            "question": text,
            "device_id": device_id,
            "device_name": device_name,
        }

        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=False,
                trust_env=False,
                transport=self._transport,
            ) as client:
                async with client.stream("POST", url, json=payload, headers=req_headers) as resp:
                    if resp.status_code == 401:
                        yield Error(ErrorKind.AUTH, "unauthorized", voice=f"{title}接口密钥不对，请检查配置。")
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
                        yielded_any = False
                        current_event = "message"
                        async for raw_line in resp.aiter_lines():
                            line = raw_line.strip()
                            if not line:
                                current_event = "message"
                                continue
                            if line.startswith("event:"):
                                current_event = line[6:].strip()
                                continue
                            if not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if not data_str:
                                continue
                            try:
                                evt_data = json.loads(data_str)
                            except Exception:  # noqa: BLE001
                                continue

                            if current_event == "delta":
                                chunk = str(evt_data.get("text") or "") if isinstance(evt_data, dict) else ""
                                if chunk:
                                    yielded_any = True
                                    yield TextDelta(chunk)
                            elif current_event == "error":
                                msg = str(evt_data.get("message") or "stream error") if isinstance(evt_data, dict) else "stream error"
                                yield Error(ErrorKind.SERVER, msg, voice=f"{title}服务返回异常，请稍后再试。")
                                return
                            elif current_event == "done":
                                if isinstance(evt_data, dict):
                                    if isinstance(evt_data.get("telemetry"), dict):
                                        self.last_telemetry = evt_data["telemetry"]
                                    if not yielded_any:
                                        fallback = str(evt_data.get("reply") or "").strip()
                                        if fallback:
                                            yielded_any = True
                                            yield TextDelta(fallback)
                                break

                        if not yielded_any:
                            yield TextDelta("已处理完成。")
                        yield Done()
                        return

                    body_bytes = await resp.aread()
        except httpx.TimeoutException:
            yield Error(ErrorKind.TIMEOUT, f"{self.agent_id} timeout", voice=f"{title}响应超时了，请稍后再试。")
            return
        except Exception as exc:  # noqa: BLE001
            yield Error(
                ErrorKind.SERVER,
                str(exc),
                voice=f"暂时连不上{title}服务，请确认服务已经启动。",
            )
            return

        try:
            data = json.loads(body_bytes.decode("utf-8"))
        except Exception:  # noqa: BLE001
            yield Error(ErrorKind.SERVER, "invalid json", voice=f"{title}返回格式异常，请稍后再试。")
            return

        if isinstance(data, dict) and isinstance(data.get("telemetry"), dict):
            self.last_telemetry = data["telemetry"]
        reply = str(data.get("reply") or "").strip() if isinstance(data, dict) else ""
        yield TextDelta(reply or "已处理完成。")
        yield Done()

    async def interrupt(self):
        pass

    async def close(self):
        pass


class WebhookAgent(Agent):
    """Configurable external HTTP/SSE Webhook Agent."""

    ack = ""
    accepted = "已收到，正在处理。"
    answers_later = False

    def __init__(self, agent_id: str, title: str = "", *, config_key: str = "", call_names=()):
        self.name = agent_id
        self.title = title or agent_id
        self.config_key = config_key
        self.call_names = tuple(call_names)

    def resolve_config(self, config) -> dict:
        return resolve_webhook_config(
            config, self.name, config_key=self.config_key, default_title=self.title
        )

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
        return WebhookSession(conn, self.name, config_key=self.config_key, default_title=self.title)
