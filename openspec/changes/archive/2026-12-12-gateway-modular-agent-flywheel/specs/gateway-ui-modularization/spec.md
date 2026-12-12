# Specification: Gateway UI Modularization

## ADDED Requirements

### Requirement: Zero-Build ES Module Frontend Architecture
The gateway web interface SHALL be split from a single monolithic HTML file into modular static assets (`index.html`, `styles.css`, `api.js`, `components/*.js`, `pages/*.js`) served directly by `aiohttp` without any Node.js build step.

#### Scenario: Serving modular gateway assets
- **WHEN** a browser requests `/gateway` and its ES module imports under `/gateway/ui/`
- **THEN** the server responds with valid MIME types (`text/html`, `text/css`, `application/javascript`) and `Cache-Control: no-store`

### Requirement: Role-Separated 5-Tab Navigation
The gateway UI SHALL organize functionality into five dedicated tabs: `总览` (Overview), `设备` (Devices), `智能体` (Agents), `对话与任务` (Conversations & Tasks), and `飞轮与规则` (Flywheel & Rules).

#### Scenario: Separating agents from device operations
- **WHEN** the operator opens the `智能体` tab
- **THEN** all agent enable switches, default agent selection, call names, webhook configuration, and connectivity test controls are rendered independently from hardware flashing, client installation, and speaker volume controls in the `设备` tab
