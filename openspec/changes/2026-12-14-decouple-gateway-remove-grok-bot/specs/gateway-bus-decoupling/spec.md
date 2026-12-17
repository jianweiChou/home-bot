# Specification: Gateway Bus Decoupling

## ADDED Requirements

### Requirement: Agent-Agnostic Wake Phrase Processing
The gateway SHALL provide a standalone wake-phrase processing module (`core/gateway/wake_phrase.py`) decoupled from any specific agent implementation, supporting command extraction, leading wake-phrase stripping (including repeated wake words and homophone fuzzy matching), and connection-scoped wake options.

#### Scenario: Stripping repeated or homophone wake phrases
- **WHEN** a transcribed utterance begins with a repeated or near-sound wake phrase (e.g., `"你好中主，你好宗主，帮我查一下牛奶"`)
- **THEN** `strip_wake_phrase` returns `(True, "帮我查一下牛奶")` regardless of which agent is active

#### Scenario: Recording device-reported wake words without agent-specific flags
- **WHEN** a hardware board reports its wake word during detection and the gateway has any active skill or agent enabled
- **THEN** `listenMessageHandler` records `conn.device_wake_word` without checking any `grok_bot`-specific configuration key

### Requirement: Agent-Agnostic Fixed Phrase Cache
The gateway SHALL provide a standalone fixed-phrase TTS cache module (`core/gateway/phrases.py`) decoupled from any specific agent, allowing skills and agents to pre-synthesize and replay short confirmation phrases from memory.

#### Scenario: Replaying cached confirmation phrase
- **WHEN** a skill or agent invokes `phrases.speak(conn, phrases.HERE)` after `phrases.warm` has cached the audio packets
- **THEN** the cached Opus packets are dispatched immediately without invoking live TTS synthesis

### Requirement: Upstream Chat Default When No Gateway Agent Is Configured
The gateway SHALL default `DEFAULT_AGENT` to an empty string (`""`) so that unmatched utterances fall back to the configured upstream chat pipeline unless an explicit default agent or device call-name session is active.

#### Scenario: Unmatched utterance with no configured default agent
- **WHEN** `gateway.agent` is unset or empty and no skill or call-name matches the utterance
- **THEN** `gateway.dispatch` returns `False` and hands control to the upstream LLM/intent pipeline
