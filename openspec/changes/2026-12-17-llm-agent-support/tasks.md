# Tasks: llm-agent-support

## Stage 1: 实现 `LLMAgent` 核心契约

- [x] 1.1 新建 `core/gateway/agents/llm_agent.py`，实现 `resolve_llm_agent_config`、`LLMSession`（OpenAI SSE 流式输出、JSON 兼容、上下文裁剪、错误分类与 `telemetry`）与 `LLMAgent`

## Stage 2: 接入网关注册、控制面与模块检查

- [x] 2.1 更新 `core/gateway/__init__.py` 的 `sync_dynamic_agents()`，按 `kind`（`llm` / `webhook`）动态注册对应 `Agent`
- [x] 2.2 更新 `core/gateway/control.py` 的 `_agents_view` 与 `_save_agent`，支持 `kind="llm"` 的校验、保存、热重载与 `test_agent`
- [x] 2.3 更新 `core/gateway/modules.py` 的 `_dynamic_agents`，支持展示 `LLMAgent` 状态与异常诊断

## Stage 3: 前端 UI 扩展与隔离验证

- [x] 3.1 更新 `core/gateway/ui/pages/agents.js`、`ui/pages/models.js` 与 `ui/index.html`，支持在「智能体」页选择大模型类型并关联「模型」页纳管模型
- [x] 3.2 新建 `tests/test_llm_agent.py`，在 `HOMEBOT_DATA_DIR` 隔离环境下运行测试并验证全部网关单测通过（178 项通过）
