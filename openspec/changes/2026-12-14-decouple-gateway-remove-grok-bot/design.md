# Design: 网关公共能力解耦与移除内置 Grok Bot 智能体

## 1. 架构目标与边界

遵循仓库解耦规范：
- **总线能力归总线**：唤醒词剥离（`wake_phrase.py`）、固定短语预缓存播报（`phrases.py`）属于语音网关通用能力，独立于任何下游智能体存在。
- **路由层零私有特判**：`core/gateway/` 仅面向 `Skill` 与标准 `Agent` / `WebhookAgent` 契约编程，不再出现特定外部 Bot（`grok_bot`）的硬编码分支、默认兜底或 UI 特判。
- **默认对话模型作为零配置兜底**：当未显式配置 `gateway.agent` 且未通过呼名切换设备会话时，默认返回 `""`（走上游配置的 LLM，如 `DoubaoLLM`），而不是强绑定某个外部 Webhook。

---

## 2. 模块拆分与迁移映射

### 2.1 公共总线能力抽离

| 原位置（强耦合命名） | 新位置（总线标准模块） | 迁移内容 |
| --- | --- | --- |
| `core/handle/grokBotHandle.py` | `core/gateway/wake_phrase.py` | `DEFAULT_WAKE_WORD`、`extract_command`、`strip_wake_phrase`、`wake_options` 及拼音近音字匹配工具（`_fold`、`_similar`、`_wake_end` 等） |
| `core/handle/grokBotPhrases.py` | `core/gateway/phrases.py` | `ACK`、`HERE`、`PHRASES`、`warm`、`speak`、`clear_cache`（如有需要） |

依赖方统一切换导入路径：
- `core/gateway/__init__.py` → `from core.gateway import phrases`、`from core.gateway.wake_phrase import extract_command, strip_wake_phrase, wake_options`
- `core/gateway/agent.py` → `from core.gateway import phrases`、`from core.gateway.wake_phrase import ...`
- `core/gateway/status.py` → `from core.gateway.wake_phrase import ...`
- `core/gateway/skills/music/command.py` → `from core.gateway import phrases`、`from core.gateway.wake_phrase import ...`

### 2.2 设备唤醒词上报条件解耦

在 `core/handle/textHandler/listenMessageHandler.py` 中：
- **原逻辑**：`if conn.config.get("grok_bot", {}).get("enabled"): conn.device_wake_word = filtered_text`
- **新逻辑**：改为由网关状态决定——只要存在已启用的网关智能体或技能，或硬件唤醒词由固件上报（非单纯依赖 `.config.yaml` 静态列表），即记录 `conn.device_wake_word = filtered_text`。具体而言，可由 `gateway.has_active_modules(conn.config)`（或 `bool(gateway.active_skills(conn.config) or gateway.agent_call_names(conn.config) or gateway._settings(conn.config)[1])`）判定，或者直接当连接来自启用了网关的设备时记录 `device_wake_word`。为保持上游原生行为兼容：当网关没有任何启用模块且 `gateway.agent` 为空时可沿用 `wakeup_words` 校验；只要网关有启用技能或智能体（如 `xmark`、`local_music` 或任意动态 `WebhookAgent`），即记录 `conn.device_wake_word`。

### 2.3 移除 `grok_bot` 及其专有残留

1. **移除的模块与文件**：
   - `core/gateway/agents/grok_webhook.py`
   - `core/handle/grokBotHandle.py`
   - `core/handle/grokBotPhrases.py`
   - `core/handle/grokBotReply.py`
   - `core/api/bot_reply_handler.py`
   - `core/gateway/tasks.py`（仅服务于 `grok_bot` 异步 `reply_dir` 目录轮询；`xMark` 与标准 `WebhookAgent` 均为 HTTP/SSE 实时契约）
2. **路由与 HTTP 入口清理**：
   - `core/gateway/builtin.py`：`AGENTS = [XMarkAgent()]`
   - `core/gateway/__init__.py`：`DEFAULT_AGENT = ""`
   - `core/gateway/status.py`：`agent = gateway.get("agent") or None`
   - `core/http_server.py`：移除 `BotReplyHandler` 与 `POST /bot/reply` 路由
3. **控制面与模块检查清理**：
   - `core/gateway/modules.py`：移除 `_grok()` 与 `agent_id in ("grok_bot", ...)` 特判
   - `core/gateway/control.py`：移除 `if agent_id == "grok_bot"` 特判
   - `core/gateway/page.py`：移除 `tasks` 采集与返回字段（或仅在未来有通用异步任务源时扩展）
4. **前端 UI 与配置模板清理**：
   - `core/gateway/ui/index.html`、`ui/app.js`、`ui/pages/conversations.js`：移除仅用于展示 Grok `reply_dir` 的「转交任务（异步）」区块与 `"没开 Grok Bot..."` 提示文案；`ui/pages/agents.js` 的呼名占位提示改为通用示例（如 `如 小助手、管家`）。
   - `core/gateway/page.html`：同步清理残留文案（或确认仅作兜底保留时的去 Grok 化）。
   - `core/utils/asr_text.py`：从 `DEFAULT_CORRECTIONS` 与 `DEFAULT_HOTWORDS` 移除 `"Grok"` / `"Grok Bot"`。
   - `examples/backend.config.yaml`：移除 `grok_bot` 与 `BotOnly` 示例，改为展示通用 `gateway` + `WebhookAgent` / 上游 LLM 配置说明。

---

## 3. 兼容性与边界处理

1. **旧配置 `.config.yaml` 残留 `grok_bot:`**：
   - 任何核心逻辑不再读取 `config["grok_bot"]`，旧配置文件无需修改即可正常启动。
   - 若旧配置中 `gateway.agent` 未显式写为 `""` 且未启用任何外部智能体，新默认值为 `""`，直接走上游 LLM（如 `DoubaoLLM`）；若旧配置显式写了 `gateway.agent: grok_bot`，`AGENTS.get("grok_bot")` 为 `None`，`_route` 会记录一次 warning 并安全回退到上游对话。
2. **旧 `data/agent_sessions.json` 残留 `"grok_bot"`**：
   - `gateway.agent_name(conn)` 校验 `AGENTS.get(chosen)` 为 `None` 时自动回退到 `_settings(conn.config)[1]`，不会影响既有设备会话。
3. **通用异步等待能力（`core/gateway/waiting.py`）**：
   - 保留 `waiting.py` 与 `Agent.answers_later` 接口契约及对应单元测试（`WaitingTest`），确保未来若接入任何新的异步长耗时 `Agent` 时能力仍在，但不再存在任何 `grok_bot` 实现耦合。

---

## 4. 测试策略

1. **独立单元测试**：
   - 新增 `tests/test_wake_phrase.py`：覆盖 `extract_command`、`strip_wake_phrase`（含拼音近音字如 `"你好中主"`、重复唤醒词、自定义 `similar_chars`）与 `wake_options`。
   - 新增 `tests/test_phrases.py`：覆盖 `warm` 与 `speak` 的 TTS 内存缓存与播报回退逻辑。
   - 更新 `tests/test_gateway.py`、`tests/test_gateway_control.py`、`tests/test_xiaoai.py`：将原引用 `grok_bot` 的用例替换为通用 `WebhookAgent` 或 `FakeAgent`，验证默认 `agent == ""` 时走上游对话模型。
   - 删除专属于 `grok_bot` Webhook/文件回传的旧测试文件 `tests/test_grok_bot.py`、`tests/test_grok_bot_phrases.py`、`tests/test_grok_bot_reply.py`。
2. **隔离运行**：
   - 全部单元测试均通过 `HOMEBOT_DATA_DIR=<tempdir>` 执行，确保不读取、不污染真实 `data/` 配置与状态。
