# Design: 网关模块化重构、通用多智能体与可视化数据飞轮

## 1. 总体架构分层（模块化边界）

在不破坏上游兼容性的前提下，明确 `home-bot` 内部四层职责边界：

```text
+-------------------------------------------------------------------+
|  Control Plane & Flywheel (control / gateway_ui / flywheel)       |
|  - 5 个独立前端页面 (ES Modules, 零构建)                           |
|  - 对话隔离存储 (JSONL) + 自动打标 + 规则引擎 + 巡检 Diff + 趋势图  |
+-------------------------------------------------------------------+
|  Router & Agent Bus (core/gateway/__init__.py, agents/)           |
|  - 过滤词 -> 本机技能 -> 呼名切换 -> 默认 Agent / 上游对话         |
|  - 统一 WebhookAgent 契约 (POST JSON + SSE delta/done/error)      |
+-------------------------------------------------------------------+
|  Voice Pipeline (providers: SileroVAD / SherpaXASR / EdgeTTS)     |
|  - 热词注入 + 纠错映射热更新 (支持飞轮动态刷新)                    |
+-------------------------------------------------------------------+
|  Device Adapters (core/gateway/xiaoai/, core/connection.py)       |
|  - 小米音箱 Pro (4399 WS) / ESP32 (8000 WS)                       |
+-------------------------------------------------------------------+
```

---

## 2. 标准化多智能体接入（`WebhookAgent`）

### 2.1 动态注册模型（存储在 `data/gateway_settings.json`）
```json
{
  "agents": [
    {
      "id": "xmark",
      "title": "xMark 物品管家",
      "kind": "webhook",
      "enabled": true,
      "webhook_url": "http://127.0.0.1:3000/api/v1/xiaoai/webhook",
      "webhook_secret": "xmark-xiaoai-2026",
      "device_name": "客厅音箱",
      "timeout_seconds": 15,
      "call_names": ["moli", "茉莉"]
    }
  ]
}
```
- **热生效**：保存后动态更新 `gateway.AGENTS` 注册表，并触发音箱唤醒词 `server.reload()`，无需重启进程。
- **向后兼容**：`.config.yaml` 中旧的 `xmark:` 配置自动作为默认/兜底条目；`grok_bot` 保持现有异步回传能力并纳入「智能体」Tab 统一展示。
- **连通性测试**：提供 `POST /gateway/api/control` (`action: "test_agent"`)，发送探活/测试文本并展示真实 HTTP 状态与首字耗时。
- **可选内部遥测回传（`telemetry` 契约）**：智能体在 SSE `done` 事件或普通 JSON 响应中可附带可选的 `telemetry` 对象，用于飞轮细粒度分析：
  ```json
  {
    "ok": true,
    "reply": "客厅茶几上有 3 包抽纸。",
    "telemetry": {
      "route": "L1_FAST",
      "cache_hit": true,
      "llm_ms": 0,
      "agent_total_ms": 12
    }
  }
  ```
  未返回 `telemetry` 的外部服务完全兼容，对应字段置空即可。

---

## 3. 前端组件化拆分（零构建 ES Modules）

将原 `core/gateway/page.html`（840+ 行）拆分为独立目录 `core/gateway/ui/`，由 `page.py` 托管静态文件（带 `Cache-Control: no-store`）：

```text
core/gateway/ui/
  index.html              # 侧边栏骨架 + 路由容器
  styles.css              # 主题变量与基础样式
  api.js                  # fetch/token/toast/轮询与 keepTyping 工具
  components/
    chart.js              # 原生 SVG 折线图 / 柱状图组件
    diff_card.js          # 飞轮优化建议 Diff 卡片与回滚按钮
  pages/
    overview.js           # 总览（在线板子、语音延迟、模块状态）
    devices.js            # 设备（音箱刷机/Client、ESP32 校准/固件、点歌）
    agents.js             # 智能体（N 个智能体增删改、呼名、默认路由、测试连接）
    conversations.js      # 对话与任务（全局/按智能体隔离视图、👍/👎、导出）
    flywheel.js           # 飞轮与规则（趋势图、巡检记录、规则配置）
```

---

## 4. 对话记录持久化与隔离存储

### 4.1 双视图 JSONL 存储
- **全局总流水**：`data/conversations/all-YYYY-MM-DD.jsonl`（包含唤醒、过滤、本地技能与所有智能体轮次，用于评估 ASR 识别率与路由准确度）。
- **按智能体隔离**：`data/conversations/agents/<agent_id>.jsonl`（仅记录归属该智能体的轮次，用于喂给 AI 优化该智能体的规则/Prompt，避免上下文污染）。

### 4.2 单条记录 Schema
```json
{
  "id": "conv_20261212_205500_a1b2",
  "ts": 1797080100.12,
  "device_id": "xiaoai-192.168.31.41",
  "device_name": "小米音箱 Pro",
  "layer": "agent",
  "agent": "xmark",
  "raw": "愁智放在哪儿了",
  "text": "抽纸放在哪儿了",
  "reply": "客厅茶几上有 3 包抽纸。",
  "status": "ok",
  "first_audio_ms": 920,
  "total_ms": 1350,
  "telemetry": { "route": "L1_FAST", "cache_hit": true, "llm_ms": 0 },
  "auto_tags": [],
  "feedback": null
}
```
- **自动打标（`auto_tags`）**：
  - `interrupted`：播报过程中被用户打断；
  - `retry`：同设备在可配置窗口（默认 15s）内再次提问且文本高度相似；
  - `error` / `timeout`：智能体返回异常或超时；
  - `asr_suspect`：下一句包含“听错了 / 不对 / 不是这个”等纠偏信号。
- **人工反馈（`feedback`）**：`{"rating": "up" | "down", "note": "...", "ts": ...}`，通过网关页面一键标记。

---

## 5. 可视化数据飞轮与可配置规则

### 5.1 飞轮规则配置（`data/flywheel/rules.json`）
- **触发规则**：
  - `schedule_cron_hour`（默认凌晨 `3` 点检查前一天新增数据，无新数据则跳过）
  - `min_new_records`（增量阈值，如满 `30` 条触发）
  - `burst_error_threshold`（短时异常阈值，如 10 分钟内连续 `3` 次报错/重问触发）
- **安全护栏（Auto-Apply Guardrails）**：
  - `auto_apply_hotwords`: `true/false`（高置信度 ASR 听错词自动追加到热词/纠错表，受 `max_hotwords_per_run` 限制，默认 `5`）
  - `require_approval_for_prompt`: 固定 `true`（Prompt 与呼名路由变更只生成待确认 Diff，不自动生效）
  - `auto_rollback_error_increase_pct`: 如 `10`（自动优化后 24h 内异常率上升超阈值则自动回滚上一快照）
- **采集规则**：`retention_days`（默认 `90`）、`retry_window_seconds`（默认 `15`）、参与巡检的 `enabled_agents`。

### 5.2 优化资产归属边界（总线资产 vs 智能体内部资产）
- **总线级标准资产**（由 `home-bot` 直接管控、支持一键热应用与快照回滚）：
  - `add_hotword` / `remove_hotword`（`ASR` 热词表）
  - `add_correction` / `remove_correction`（`ASR` 纠错映射表）
  - `update_call_names`（智能体呼名路由表）
  - `add_filler`（无意义过滤词表）
- **智能体内部资产**（属于独立服务如 `xMark` 或上游 Prompt，不跨进程直接改代码）：
  - `update_prompt`（在 `home-bot` 托管的 Prompt 覆盖层内修改，必须人工审批）
  - `code_suggestion`（如 `xMark` L1 快路径规则/正则补充、内部逻辑优化——仅生成标准建议单展示在飞轮页，供人工或编程 Agent 实施）

### 5.3 AI 巡检标准输入/输出 Schema（`InspectionResult` 契约）
巡检器必须以严格 JSON Schema 输出结构化结果（禁止自由文本替代字段），确保前端 Diff、护栏校验与回滚可确定性执行：
```json
{
  "summary": "发现 1 类高频 ASR 听错与 1 条快路径遗漏",
  "actions": [
    {
      "id": "act_01",
      "kind": "add_correction",
      "scope": "bus",
      "target_agent": "xmark",
      "before": null,
      "after": { "from": "愁智", "to": "抽纸" },
      "reason": "相同读音连续被误识别并触发 2 次重问",
      "confidence": 0.92,
      "evidence_ids": ["conv_20261212_205500_a1b2"]
    },
    {
      "id": "act_02",
      "kind": "code_suggestion",
      "scope": "external",
      "target_agent": "xmark",
      "before": "当前走 L2_LLM (1650ms)",
      "after": "建议在 xmark-server fast-matcher 增加“还剩多少”同义词匹配",
      "reason": "高频库存查询未命中 L1",
      "confidence": 0.85,
      "evidence_ids": ["conv_20261212_205810_c3d4"]
    }
  ]
}
```

### 5.4 优化记录与效果回溯
- 每次巡检生成记录写入 `data/flywheel/optimizations.jsonl`：
  - 包含：触发原因、分析条数、证据原话列表、`InspectionResult` 结构化变更 Diff、应用前配置快照（供一键回滚）、状态（`pending` / `applied` / `auto_applied` / `dismissed` / `rolled_back`）。
- 每日聚合指标写入 `data/flywheel/daily_metrics.jsonl`（按全局与各 `agent` 分组统计 `count`、`p50_ms`、`p90_ms`、`error_rate`、`fast_hit_rate`），供前端 SVG 趋势图直接渲染，并自动计算优化上线前后的效果对比徽章。

---

## 6. Code / Config / Data 运行时解耦（`paths.py`）

为解决当前代码对工作目录（`Path("data")/...`）及部署环境（Mac mini / Docker）的隐式耦合，新增统一路径解析模块 `core/paths.py`：

```python
DATA_DIR = Path(os.environ.get("HOMEBOT_DATA_DIR") or "data").resolve()
MODELS_DIR = Path(os.environ.get("HOMEBOT_MODELS_DIR") or "models").resolve()
```

- **向后兼容**：未设置环境变量时，默认解析为 `xiaozhi-server/data` 与 `xiaozhi-server/models`，本地开发零配置开箱即用。
- **生产部署外置**：Mac mini `launchd` 或 Docker 容器只需注入 `HOMEBOT_DATA_DIR`（如 `~/home-bot-data`），即可将 `.config.yaml`、`gateway_settings.json`、`gateway_boards.json`、`agent_sessions.json`、`xiaoai_known_hosts.json`、`conversations/`、`flywheel/`、`private/`、`tmp/` 全部与源码树物理隔离，源码升级替换零风险。
- **测试彻底隔离**：单元测试统一通过环境变量或 `paths.data_dir()` 指向临时目录，不再受宿主真实 `data/` 污染。
