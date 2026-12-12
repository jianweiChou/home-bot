"""xMark 家庭物品管家直连 Agent：基于标准 WebhookAgent 契约实现。"""
from core.gateway.agents.webhook_agent import WebhookAgent, WebhookSession, resolve_webhook_config


def effective_config(config) -> dict:
    return resolve_webhook_config(config, "xmark", config_key="xmark", default_title="xMark 物品管家")


class XMarkSession(WebhookSession):
    def __init__(self, conn, transport=None):
        super().__init__(conn, "xmark", config_key="xmark", default_title="xMark 物品管家", transport=transport)


class XMarkAgent(WebhookAgent):
    name = "xmark"
    title = "xMark 物品管家"
    ack = ""
    accepted = "已收到，正在查询。"
    answers_later = False
    call_names = ("超级管家", "物品管家", "管家")

    def __init__(self):
        super().__init__("xmark", "xMark 物品管家", config_key="xmark", call_names=self.call_names)

    def session(self, conn):
        return XMarkSession(conn)
