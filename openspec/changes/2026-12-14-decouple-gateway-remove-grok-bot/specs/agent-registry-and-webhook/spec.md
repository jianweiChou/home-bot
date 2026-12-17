# Specification: Agent Registry and Standard Webhook Contract (Delta)

## REMOVED Requirements

### Requirement: Built-in Grok Bot Webhook Agent and File-Reply Endpoint
**Reason**: 智能家电控制已由小米音箱原生「小爱同学」独立承接，外部智能体已统一收敛至标准 `WebhookAgent` 与 `XMarkAgent` 契约，不再需要内置 `grok_bot`、专属文件回传轮询及 `/bot/reply` 接口。
**Migration**: 若仍有外部异步任务需求，可通过标准 `WebhookAgent` HTTP/SSE 接口接入；既有 `.config.yaml` 中残留的 `grok_bot` 字段及 `data/agent_sessions.json` 中的 `"grok_bot"` 历史绑定将被安全忽略并平滑回退。

## MODIFIED Requirements

### Requirement: Dynamic Multi-Agent CRUD and Connectivity Test via Gateway
The gateway control API SHALL allow creating, updating, enabling/disabling, deleting, and testing connectivity for N agents stored in `data/gateway_settings.json`, taking effect immediately without restarting the server, without special-casing any removed `grok_bot` identifier.

#### Scenario: Legacy grok_bot config and session tolerance
- **WHEN** `.config.yaml` still contains a `grok_bot` block or `data/agent_sessions.json` contains `"grok_bot"` for a device
- **THEN** the gateway ignores the legacy block, safely falls back to the configured default agent or upstream chat model, and does not raise an error in status, modules, or dispatch paths
