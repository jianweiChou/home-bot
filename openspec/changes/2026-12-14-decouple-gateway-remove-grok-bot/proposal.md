# Proposal: 网关公共能力解耦与移除内置 Grok Bot 智能体

## Why

当前 `home-bot` 在完成「多智能体网关 + `xMark` + `DoubaoLLM`」演进及小爱音箱原生控制分流后，存在两类历史遗留的结构性问题：

1. **公共语音总线能力与特定智能体命名/模块强耦合**：
   - 网关层（`core/gateway/__init__.py`、`agent.py`、`status.py`）以及本机技能层（`core/gateway/skills/music/command.py`）仍在直接导入 `core/handle/grokBotHandle.py`（使用其中的 `extract_command`、`strip_wake_phrase`、`wake_options`）与 `core/handle/grokBotPhrases.py`（使用其中的 `warm`、`speak`、`HERE`）。
   - `core/handle/textHandler/listenMessageHandler.py` 通过 `grok_bot.enabled` 判断是否记录设备上报的唤醒词 `device_wake_word`，将通用网关设备能力绑定在特定 Bot 开关上。
2. **已不再使用的 `grok_bot` 作为默认内置智能体残留多处特判**：
   - 智能家电控制由小米音箱原生「小爱同学」唤醒词直接处理，不进入 `home-bot`；进入 `home-bot` 的语音则由标准 `WebhookAgent`（如 `xMark`）或上游对话模型（如 `DoubaoLLM`）承接。
   - 网关仍硬编码 `DEFAULT_AGENT = "grok_bot"`，并在 `builtin.py`、`control.py`、`modules.py`、`tasks.py`、`http_server.py`（`/bot/reply`）及前端页面文案中保留 `Grok Bot` 专属分支与提示。

## What Changes

1. **抽离语音总线公共能力到网关标准模块**：
   - 新增 `core/gateway/wake_phrase.py`：承载通用唤醒词剥离、命令前缀清理、基于 `pypinyin` 的近音字模糊匹配与 `wake_options`。
   - 新增 `core/gateway/phrases.py`：承载通用固定短语（如 `ACK`、`HERE`）的 TTS 内存预合成与快速播报。
   - 更新 `core/gateway/__init__.py`、`agent.py`、`status.py`、`skills/music/command.py` 与 `listenMessageHandler.py`，彻底消除对 `grokBot*` 和 `grok_bot` 配置的依赖。
2. **移除内置 `grok_bot` 智能体及相关专有残留**：
   - 从 `core/gateway/builtin.py` 移除 `GrokWebhookAgent`，删除 `core/gateway/agents/grok_webhook.py`。
   - 将网关默认 `agent`（`core/gateway/__init__.py`、`status.py`）从 `"grok_bot"` 改为 `""`（未配置或未呼名时默认回退上游对话模型，如 `DoubaoLLM`）。
   - 清理 `modules.py`、 `control.py`、 `page.py`、`tasks.py`、`/bot/reply`（`core/api/bot_reply_handler.py`、`core/http_server.py`）以及网关 UI（`ui/index.html`、`ui/app.js`、`ui/pages/agents.js`、`ui/pages/conversations.js`、`page.html`）中的 `grok_bot` 特判与文案。
   - 清理专属于 Grok Bot 的 `core/handle/grokBotHandle.py`、`core/handle/grokBotPhrases.py`、`core/handle/grokBotReply.py`，以及 `core/utils/asr_text.py` 中的 `Grok` 默认词条。
3. **保持向后兼容与独立可测性**：
   - 若部署环境旧的 `.config.yaml` 仍保留 `grok_bot:` 字段或 `data/agent_sessions.json` 中存在 `"grok_bot"` 历史会话，网关启动与路由安全忽略并回退到当前有效智能体或上游对话，不报错。
   - 将原 `test_grok_bot*.py` 中属于总线公共能力的测试迁移至 `tests/test_wake_phrase.py` 与 `tests/test_phrases.py`，同步更新 `tests/test_gateway.py` 与 `tests/test_xiaoai.py`，全部通过 `HOMEBOT_DATA_DIR` 隔离运行。

## Non-Goals

- 不改变小米音箱 Pro（`open-xiaoai` 4399 协议）与原生「小爱同学」并行唤醒机制。
- 不删除网关通用的异步回答基础设施 `core/gateway/waiting.py` 与 `Agent.answers_later` 接口契约（仅保留通用协议，不绑定任何特定 Bot）。
- 不修改现有 `XMarkAgent` 与动态 `WebhookAgent` 的 HTTP/SSE 接口契约。

## Impact

- **Affected modules**: `core/gateway/`（`__init__.py`、`builtin.py`、`agent.py`、`status.py`、`modules.py`、`control.py`、`page.py`、`skills/music/command.py`、`ui/`）、`core/handle/`、`core/api/`、`core/http_server.py`、`core/utils/asr_text.py`、`tests/`、`examples/backend.config.yaml`、`docs/`。
- **Compatibility**: 旧 `.config.yaml` 中的残留 `grok_bot` 配置节与 `agent_sessions.json` 中的历史 `"grok_bot"` 绑定将被安全忽略并平滑回退，无需人工先清理旧数据文件即可启动。
