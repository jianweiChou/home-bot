# Specification: Runtime Data and Code Separation

## ADDED Requirements

### Requirement: Configurable Runtime Data and Model Directories
The server SHALL resolve all mutable runtime data (`data/`) and model directories (`models/`) through a central path resolver (`core/paths.py`) honoring `HOMEBOT_DATA_DIR` and `HOMEBOT_MODELS_DIR` environment variables, defaulting to the server working directory when unset.

#### Scenario: Running with externalized runtime data directory
- **WHEN** `HOMEBOT_DATA_DIR` is set to an external directory outside the source repository
- **THEN** settings, board states, sessions, conversation logs, flywheel artifacts, and private tokens SHALL be read from and written to that directory without mutating the source tree

#### Scenario: Test isolation via runtime path override
- **WHEN** automated unit tests run with `HOMEBOT_DATA_DIR` pointed to a temporary directory
- **THEN** tests SHALL NOT read or modify real production files in the repository's `data/` directory
