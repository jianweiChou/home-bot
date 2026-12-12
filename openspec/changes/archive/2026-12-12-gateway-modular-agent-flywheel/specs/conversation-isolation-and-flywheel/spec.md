# Specification: Conversation Isolation and Visual Data Flywheel

## ADDED Requirements

### Requirement: Persistent Isolated and Global Conversation Logs
The system SHALL persist every voice interaction turn to disk in JSONL format, maintaining both a daily global timeline (`data/conversations/all-YYYY-MM-DD.jsonl`) and per-agent isolated logs (`data/conversations/agents/<agent_id>.jsonl`).

#### Scenario: Isolating utterances by target agent
- **WHEN** a user utterance is routed to `xmark` and completes with a reply
- **THEN** the structured record (including `raw`, `text`, `reply`, `status`, `first_audio_ms`, `total_ms`, `auto_tags`) is appended to both today's global log and `data/conversations/agents/xmark.jsonl`, and NOT to any other agent's isolated log

#### Scenario: Filtering and exporting isolated conversations
- **WHEN** an operator filters the `对话与任务` view by agent `xmark` or requests an export
- **THEN** only records belonging to `xmark` are returned, across server restarts

### Requirement: Automatic Anomaly Tagging and Manual Feedback
The system SHALL automatically attach anomaly tags (`interrupted`, `retry`, `error`, `timeout`, `asr_suspect`) to conversation records based on runtime events, and SHALL allow manual `up` / `down` feedback marking from the gateway UI.

#### Scenario: Detecting implicit retry within configured window
- **WHEN** the same device submits a new utterance within the configured `retry_window_seconds` after a previous turn with high similarity or correction phrasing
- **THEN** the system tags the turn appropriately so it is surfaced in flywheel diagnostics

### Requirement: Configurable Flywheel Rules and Guardrails
Operators SHALL be able to configure flywheel trigger rules, auto-apply boundaries, and auto-rollback thresholds via the gateway UI (`data/flywheel/rules.json`).

#### Scenario: Guardrail blocks unapproved prompt mutation
- **WHEN** an offline AI inspection proposes a System Prompt or call-name change and `require_approval_for_prompt` is enabled
- **THEN** the system MUST store the proposal as `pending` with a visual diff card and MUST NOT apply it until explicitly approved by the operator

#### Scenario: Auto-applying low-risk hotwords with rollback snapshot
- **WHEN** an ASR misrecognition pattern exceeds the configured threshold and `auto_apply_hotwords` is enabled
- **THEN** the system saves a pre-change configuration snapshot, appends the hotword/correction within `max_hotwords_per_run`, reloads ASR hotwords, and records an entry in `data/flywheel/optimizations.jsonl`

### Requirement: Visual Trend Metrics and Optimization Diffs
The gateway SHALL expose daily aggregated metrics and optimization history APIs so the UI renders latency/anomaly trend charts, diff cards with evidence utterances, before/after comparison badges, and one-click rollback.

#### Scenario: Rolling back an applied optimization
- **WHEN** an operator clicks rollback on an applied optimization card (or auto-rollback triggers due to anomaly rate spike)
- **THEN** the configuration is restored from the saved snapshot, ASR/agent settings reload immediately, and the optimization record status updates to `rolled_back`

### Requirement: Standardized Inspection Output Schema and Asset Boundaries
The AI flywheel inspector SHALL output a deterministic JSON schema (`InspectionResult` with typed `actions[]` and `evidence_ids`) and MUST distinguish bus-managed config artifacts (auto-applicable and rollbackable by `home-bot`) from external service code suggestions (`code_suggestion`, read-only proposal only).

#### Scenario: Separating bus config artifacts from external code suggestions
- **WHEN** an inspection returns both an `add_correction` action (`scope: "bus"`) and a `code_suggestion` action (`scope: "external"`)
- **THEN** the bus correction action can be applied and rolled back by `home-bot`, while the external code suggestion is surfaced solely as a reviewable optimization ticket without mutating external files
