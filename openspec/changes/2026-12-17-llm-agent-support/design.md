# Design: 直连大模型智能体（LLMAgent）

## 1. 边界与配置契约

`data/gateway_settings.json` 中 `agents.<agent_id>` 扩展 `kind` 字段（缺省 `"webhook"`）：

```json
{
  "kind": "llm",
  "title": "英语口语老师",
  "enabled": true,
  "model_id": "deepseek-chat",
  "system_prompt": "你是英语口语老师，用简短自然的中文和英文回答，适合语音播报。",
  "history_turns": 6,
  "timeout_seconds": 30,
  "call_names": ["英语老师"]
}
```

职责边界：
- **模型凭证归 `models_store.py`**：`LLMAgent` 只保存 `model_id`，每次请求时通过 `models_store.resolve_model(config, model_id)` 获取 `base_url`、`model_name`、`api_key`。在「模型」页更新密钥后，所有关联的大模型智能体立即生效，且 `agents` 数据中零密钥冗余。
- **对话路由归 `gateway`**：`LLMAgent` 实现标准 `Agent` 接口（`ack = ""`、`answers_later = False`），可像 `WebhookAgent` 一样被设为默认路由，或通过音箱呼名（`嗨 <呼名>`）直达并切换当前设备会话，对话记录自动按 `agent_id` 隔离写入 `data/conversations/agents/<agent_id>.jsonl`。

---

## 2. `LLMAgent` 与流式会话实现（`core/gateway/agents/llm_agent.py`）

1. **流式请求与增量播报**：
   - 使用 `httpx.AsyncClient(timeout=timeout_seconds, trust_env=False, transport=self._transport)` 请求 `POST {base_url}/chat/completions`，载荷包含 `model`、`messages`、`stream: True`。
   - 逐行解析 OpenAI SSE `data: {...}` 中的 `choices[0].delta.content`，即时 `yield TextDelta(chunk)`；收到 `data: [DONE]` 后结束。
   - 兼容部分不遵循 `stream: True` 而直接返回 `application/json` 的上游端点，自动提取 `choices[0].message.content` 输出 `TextDelta`。
   - `LLMAgent.ack = ""`，配合 `core/gateway/agent.py` 的 `can_stream_tts` 逻辑，实现边生成边断句送入 TTS。
2. **上下文窗口管理**：
   - `LLMSession` 在连接内维护 `self._history: list[dict]`。
   - 每次发送前构造：`[system_prompt（若非空）] + self._history[-(history_turns * 2):] + [当前 user 问题]`。
   - 仅当本次成功生成非空回复后，才将 `(user, assistant)` 追加进 `self._history` 并按 `history_turns * 2` 裁剪；出错或超时时不污染上下文。
3. **错误分类与遥测**：
   - 模型不存在或缺少密钥 → `Error(ErrorKind.AUTH, ..., voice=f"{title}关联的模型不可用，请在「模型」页面检查配置。")`。
   - 超时 → `Error(ErrorKind.TIMEOUT, ..., voice=f"{title}响应超时了，请稍后再试。")`。
   - HTTP 401/403 → `Error(ErrorKind.AUTH, ..., voice=f"{title}模型鉴权失败，请检查 API Key。")`。
   - 其他 HTTP/解析异常 → `Error(ErrorKind.SERVER, ..., voice=f"{title}服务返回异常，请稍后再试。")`。
   - 成功结束前写入 `self.last_telemetry = {"route": "llm_direct", "model": model["model_name"], "llm_ms": elapsed_ms}`。

---

## 3. 控制面、模块状态与前端交互

1. **`core/gateway/__init__.py`（`sync_dynamic_agents`）**：
   - 当 `cfg.get("kind") == "llm"` 时注册 `LLMAgent(agent_id, title=..., call_names=...)`；否则注册 `WebhookAgent(...)`。
   - 每次同步按当前 `kind` 覆盖 `AGENTS[agent_id]`，支持动态修改类型或参数热生效。
2. **`core/gateway/control.py`**：
   - `_agents_view`：为 `LLMAgent` 返回 `kind: "llm"`、`model_id`、`model_title`、`system_prompt`、`history_turns`、`timeout_seconds`。
   - `_save_agent`：校验 `kind in ("webhook", "llm")`。`llm` 分支校验 `model_id` 必须在 `models_store.list_models(config)` 中存在（若启用还需 `resolve_model` 完整可用）、`history_turns` 限制 `0..20`、`timeout_seconds` 限制 `1..120`。
   - `_test_agent`：复用 `agent.session(conn).send(question)`，直接验证模型连通性与人设输出延迟。
3. **`core/gateway/modules.py`**：
   - `_dynamic_agents` 同时支持 `WebhookAgent` 与 `LLMAgent`。对于 `LLMAgent`：未开启显示 `off`；关联模型不存在或缺少 Key 显示 `bad`；正常显示 `ok`（`模型 <model_title> · 上下文 <N> 轮`）。
4. **`core/gateway/ui/pages/agents.js`**：
   - 弹窗内增加 `智能体类型` 单选/下拉（`大模型 (LLM)` / `Webhook / SSE`），动态切换表单字段。
   - 模型下拉框读取 `state.data.settings.models`，显示 `<title> (<model_name>)`。

---

## 4. 独立可测性

- 新增 `tests/test_llm_agent.py`：使用 `httpx.MockTransport` 与临时 `HOMEBOT_DATA_DIR` 隔离测试：
  - `LLMSession` OpenAI SSE 流式输出、非流式 JSON 兼容、`history_turns` 上下文保留与裁剪、失败不污染历史、模型缺失/超时/401 错误分类、`telemetry` 透传；
  - `control.settings_action`（`set_agent` 创建/更新/删除 `kind="llm"`、`test_agent` 连通测试、`modules.collect` 状态检查、`gateway.dispatch` 呼名直达与默认路由）。
