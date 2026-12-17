# Specification: Agent Registry and Standard Webhook Contract (Delta)

## ADDED Requirements

### Requirement: Direct OpenAI-Compatible LLM Agent (`LLMAgent`)
The gateway SHALL support registering dynamic `LLMAgent` entries (`kind: "llm"`) in `data/gateway_settings.json` that bind directly to a model managed in `models_store`, streaming responses from OpenAI-compatible `/chat/completions` (`stream: true`) directly into the gateway's real-time TTS pipeline without requiring an intermediate webhook server.

#### Scenario: Streaming reply and telemetry from an LLM agent
- **WHEN** an enabled `LLMAgent` is invoked via default routing or call-name matching
- **THEN** `LLMSession` sends a streaming `POST {base_url}/chat/completions` request using the resolved model credentials, optional `system_prompt`, and bounded conversation history (`history_turns`), yields `TextDelta` chunks as SSE deltas arrive, records `llm_direct` telemetry, and ends with `Done`

#### Scenario: Bounded multi-turn history per connection
- **WHEN** a user sends multiple turns to an `LLMAgent` within the same connection and `history_turns > 0`
- **THEN** subsequent requests include up to the most recent `history_turns` user/assistant pairs, and failed or timed-out turns do not append incomplete entries to history

#### Scenario: Missing or incomplete referenced model
- **WHEN** an `LLMAgent` references a `model_id` that does not exist in `models_store` or lacks an API key
- **THEN** `modules.collect` reports state `bad` for that agent and `LLMSession.send` yields an `Error(ErrorKind.AUTH, ...)` with a clear spoken diagnostic instead of crashing

### Requirement: Unified Agent Creation and Editing in Gateway Control & UI
The gateway control API (`set_agent`) and UI modal SHALL allow operators to create, edit, enable/disable, test, and delete both `webhook` and `llm` dynamic agents, preserving backward compatibility for existing `agents` entries without an explicit `kind` field.

#### Scenario: Creating an LLM agent in gateway settings
- **WHEN** an operator submits `set_agent` with `kind: "llm"` and a valid `model_id` (optionally omitting `id`, `title`, `system_prompt`, `history_turns`, and `timeout_seconds`)
- **THEN** the gateway derives a unique `id` and default `title` from the referenced model if omitted, persists the agent configuration without duplicating model API keys, registers it into `gateway.AGENTS` as `LLMAgent`, reloads speaker wake words immediately, and `test_agent` probes the model directly
