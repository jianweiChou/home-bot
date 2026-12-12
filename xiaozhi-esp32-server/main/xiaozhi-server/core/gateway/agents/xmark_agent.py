"""xMark 家庭物品管家直连 Agent：通过局域网 HTTP 同步调用 xmark-server Webhook。

在 data/.config.yaml 中启用：

    gateway:
      agent: xmark
    xmark:
      enabled: true
      webhook_url: http://192.168.31.225:3000/api/v1/xiaoai/webhook
      webhook_secret: xmark-xiaoai-2026
      device_name: 客厅音箱
      timeout_seconds: 15
"""
import json
import httpx

from core.gateway.agent import Agent
from core.gateway.agent_session import AgentSession, Done, Error, ErrorKind, TextDelta


class XMarkSession(AgentSession):
    """每次对话向 xmark-server 发送请求：优先 SSE 流式边收边播报，自动兼容普通 JSON 响应。"""

    def __init__(self, conn, transport=None):
        self.conn = conn
        self._transport = transport

    @property
    def session_id(self):
        return None

    async def start(self):
        pass

    async def send(self, text):
        cfg = (self.conn.config or {}).get("xmark") or {}
        url = str(cfg.get("webhook_url") or "").strip()
        if not url:
            yield Error(
                ErrorKind.UNKNOWN,
                "missing webhook_url",
                voice="还没有配置物品管家的服务地址，请先检查配置文件。",
            )
            return

        secret = str(cfg.get("webhook_secret") or "").strip()
        timeout = float(cfg.get("timeout_seconds") or 15.0)
        headers_in = getattr(self.conn, "headers", None) or {}
        device_id = str(headers_in.get("device-id") or getattr(self.conn, "device_id", "") or "zongzhu-speaker")
        device_name = str(cfg.get("device_name") or headers_in.get("device-name") or "客厅音箱").strip()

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
                        yield Error(ErrorKind.AUTH, "unauthorized", voice="物品管家接口密钥不对，请检查配置。")
                        return
                    if resp.status_code >= 400:
                        yield Error(
                            ErrorKind.SERVER,
                            f"HTTP {resp.status_code}",
                            voice="物品管家服务返回异常，请稍后再试。",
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
                                yield Error(ErrorKind.SERVER, msg, voice="物品管家服务返回异常，请稍后再试。")
                                return
                            elif current_event == "done":
                                if not yielded_any and isinstance(evt_data, dict):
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
            yield Error(ErrorKind.TIMEOUT, "xmark timeout", voice="物品管家响应超时了，请稍后再试。")
            return
        except Exception as exc:  # noqa: BLE001
            yield Error(
                ErrorKind.SERVER,
                str(exc),
                voice="暂时连不上物品管家服务，请确认电脑上的服务已经启动。",
            )
            return

        try:
            data = json.loads(body_bytes.decode("utf-8"))
        except Exception:  # noqa: BLE001
            yield Error(ErrorKind.SERVER, "invalid json", voice="物品管家返回格式异常，请稍后再试。")
            return

        reply = str(data.get("reply") or "").strip() if isinstance(data, dict) else ""
        yield TextDelta(reply or "已处理完成。")
        yield Done()

    async def interrupt(self):
        pass

    async def close(self):
        pass


class XMarkAgent(Agent):
    name = "xmark"
    title = "xMark 物品管家"
    ack = ""
    accepted = "已收到，正在查询。"
    answers_later = False
    call_names = ("超级管家", "物品管家", "管家")

    def enabled(self, config):
        return bool((config.get("xmark") or {}).get("enabled"))

    def names(self, config):
        custom = (config.get("xmark") or {}).get("call_names")
        if isinstance(custom, (list, tuple)) and custom:
            return tuple(str(x).strip() for x in custom if str(x).strip())
        return self.call_names

    def session(self, conn):
        return XMarkSession(conn)
