# Specification: Agent Registry and Standard Webhook Contract

## ADDED Requirements

### Requirement: Standard WebhookAgent Execution Contract
The system SHALL provide a generic `WebhookAgent` implementation capable of routing user utterances to any external HTTP/SSE endpoint configured at runtime, supporting both `text/event-stream` (`delta` / `done` / `error`) and `application/json` (`{"reply": ...}`) responses.

#### Scenario: Streamed SSE reply from a dynamically registered agent
- **WHEN** a dynamically configured webhook agent is invoked with user text
- **THEN** `WebhookAgent` sends a `POST` request with `question`, `device_id`, and `device_name`, and yields `TextDelta` chunks as SSE `delta` events arrive, ending with `Done`

#### Scenario: Legacy xmark config compatibility
- **WHEN** `data/gateway_settings.json` has no dynamic agent override for `xmark` and `.config.yaml` defines `xmark`
- **THEN** the gateway SHALL expose `xmark` with settings loaded from `.config.yaml` without breaking existing deployments

#### Scenario: Capturing optional agent telemetry
- **WHEN** an external agent includes a `telemetry` object in its SSE `done` event or JSON response (such as `route`, `cache_hit`, `llm_ms`)
- **THEN** `WebhookAgent` forwards that `telemetry` metadata to the conversation logger without breaking compatibility when `telemetry` is omitted

### Requirement: Dynamic Multi-Agent CRUD and Connectivity Test via Gateway
The gateway control API SHALL allow creating, updating, enabling/disabling, deleting, and testing connectivity for N agents stored in `data/gateway_settings.json`, taking effect immediately without restarting the server.

#### Scenario: Creating a new webhook agent in the gateway
- **WHEN** an operator submits a valid agent definition (`id`, `title`, `webhook_url`, optional `webhook_secret`, `call_names`) via `set_agent`
- **THEN** the agent is persisted to `data/gateway_settings.json`, registered into `gateway.AGENTS`, and speaker wake words are reloaded immediately

#### Scenario: Preserving existing webhook secret on partial update
- **WHEN** an operator updates an agent's URL or `call_names` with an empty `webhook_secret` field
- **THEN** the existing stored secret SHALL be preserved and MUST NOT be exposed in plaintext in `settings_view` or `modules` responses

#### Scenario: Testing agent connectivity from gateway UI
- **WHEN** an operator triggers `test_agent` for a configured agent
- **THEN** the backend executes a single non-voice probe request and returns HTTP status, latency in milliseconds, and a short reply preview or error diagnostic
