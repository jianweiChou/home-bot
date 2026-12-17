# Proposal: 支持在网关直接创建 OpenAI 兼容大模型智能体（LLMAgent）

## Why

当前网关的「智能体」管理仅支持接入外部 HTTP/SSE 服务（`WebhookAgent`），而「模型」页中纳管的多个 OpenAI 兼容大模型（`models_store.py`）仅用于飞轮巡检下拉选择。用户如果希望让音箱直接与某个特定大模型对话（例如用不同模型+独立人设 Prompt 承担英语口语陪练、知识百科等角色，并支持专属呼名唤醒与隔离的对话记录），目前只能改 `.config.yaml` 里的唯一全局默认 `LLM`，无法在网关动态创建多个直连大模型的智能体。

## What Changes

1. **新增直连大模型智能体类型（`LLMAgent`）**：
   - 新增 `core/gateway/agents/llm_agent.py`，实现标准的 `Agent` / `AgentSession` 接口。
   - 复用 `core/gateway/models_store.py` 的 `resolve_model` 解析 `base_url`、`model_name` 和 `api_key`，直接发起 OpenAI 兼容 `/chat/completions` 流式请求（`stream: true`），并将增量文本 `TextDelta` 实时交由 `agent.py` 进行低延迟流式语音合成播报。
   - 支持配置 `model_id`、角色人设 `system_prompt`、连接内多轮上下文轮数 `history_turns` 与超时时间 `timeout_seconds`，并记录 `telemetry`（`route: "llm_direct"`、`model`、`llm_ms`）到对话持久化流水。
2. **统一网关控制面与模块状态检查**：
   - 扩展 `core/gateway/__init__.py` 的 `sync_dynamic_agents()`，按 `kind`（`"llm"` / `"webhook"`）动态实例化 `LLMAgent` 或 `WebhookAgent`。
   - 扩展 `core/gateway/control.py` 的 `set_agent` / `_agents_view` 与 `core/gateway/modules.py` 的 `_dynamic_agents`，支持大模型智能体的创建、编辑、启停、删除、连通性测试及模块健康检查；API Key 统一由 `models_store` 托管，不在智能体配置中重复存储或回显。
3. **网关前端 UI 扩展**：
   - 更新 `core/gateway/ui/pages/agents.js`，在新增/编辑智能体弹窗中支持切换「大模型 (LLM)」与「Webhook / SSE」两种类型；选择大模型时可直接下拉选用「模型」页已纳管的模型、填写角色人设 `system_prompt`、上下文轮数与呼名。

## Non-Goals

- 不重写或替换 `.config.yaml` 原有的全局上游对话通道（`gateway.agent == ""` 时仍沿用上游 `conn.chat`）。
- 不把大模型智能体的多轮上下文持久化到磁盘重启恢复（仅在连接会话内按 `history_turns` 保留短期对话上下文；对话流水仍照常持久化到 `data/conversations/`）。
- 不在智能体配置中重复录入 API Key（统一复用「模型」页纳管的模型密钥）。

## Impact

- **Affected modules**: `core/gateway/agents/llm_agent.py`（新增）、`core/gateway/__init__.py`、`core/gateway/control.py`、`core/gateway/modules.py`、`core/gateway/ui/pages/agents.js`、`core/gateway/ui/pages/models.js`、`core/gateway/ui/index.html`、`tests/`。
- **Compatibility**: 现有 `data/gateway_settings.json` 中未包含 `kind` 字段的动态智能体默认视为 `"webhook"`，100% 向后兼容。
