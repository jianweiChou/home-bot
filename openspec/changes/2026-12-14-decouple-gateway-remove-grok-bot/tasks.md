# Tasks: decouple-gateway-remove-grok-bot

## Stage 1: 抽离语音总线公共能力

- [x] 1.1 新建 `core/gateway/wake_phrase.py`，从 `core/handle/grokBotHandle.py` 迁移 `DEFAULT_WAKE_WORD`、`extract_command`、`strip_wake_phrase`、`wake_options` 及拼音近音字匹配工具
- [x] 1.2 新建 `core/gateway/phrases.py`，从 `core/handle/grokBotPhrases.py` 迁移 `ACK`、`HERE`、`PHRASES`、`warm`、`speak`
- [x] 1.3 更新 `core/gateway/__init__.py`、`agent.py`、`status.py`、`skills/music/command.py` 改用 `wake_phrase.py` 与 `phrases.py`
- [x] 1.4 更新 `core/handle/textHandler/listenMessageHandler.py`，解除 `device_wake_word` 记录对 `grok_bot.enabled` 的耦合

## Stage 2: 清理内置 `grok_bot` 及其专有残留

- [x] 2.1 从 `core/gateway/builtin.py` 移除 `GrokWebhookAgent`，删除 `core/gateway/agents/grok_webhook.py`
- [x] 2.2 将 `core/gateway/__init__.py`（`DEFAULT_AGENT`）与 `core/gateway/status.py` 的默认智能体兜底改为 `""`（回退上游对话模型）
- [x] 2.3 清理 `core/gateway/modules.py`、`control.py`、`page.py` 中的 `grok_bot` 特判与 `tasks` 依赖；删除 `core/gateway/tasks.py`
- [x] 2.4 清理 `core/http_server.py` 中的 `/bot/reply` 路由，删除 `core/api/bot_reply_handler.py` 及 `core/handle/grokBot{Handle,Phrases,Reply}.py`
- [x] 2.5 清理网关前端 UI（`ui/index.html`、`ui/app.js`、`ui/pages/agents.js`、`ui/pages/conversations.js`、`page.html`）、`core/utils/asr_text.py` 与 `examples/backend.config.yaml` 中的 `Grok Bot` 残留

## Stage 3: 测试迁移、隔离验证与归档

- [x] 3.1 新增 `tests/test_wake_phrase.py` 与 `tests/test_phrases.py`，覆盖唤醒词剥离、近音字模糊匹配与短语缓存播报
- [x] 3.2 更新 `tests/test_gateway.py`、`tests/test_gateway_modules.py`、`tests/test_gateway_status.py`、`tests/test_xiaoai.py` 脱离 `grok_bot`，并补充旧配置/旧会话兼容回归用例；移除 `tests/test_grok_bot*.py` 与 `tests/test_gateway_tasks.py`
- [ ] 3.3 在 `HOMEBOT_DATA_DIR` 隔离环境下运行单元测试并实机重启验证 `/gateway` 页面正常后，归档本 OpenSpec 变更（单元测试已通过 174 项，待实机重启验证后归档）
