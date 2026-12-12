# Tasks: gateway-modular-agent-flywheel

## Stage 1: 运行时解耦、标准化多智能体与网关前端组件化

- [x] 1.0 新建 `core/paths.py`（支持 `HOMEBOT_DATA_DIR` / `HOMEBOT_MODELS_DIR`），替换 `core/gateway/` 中硬编码的 `Path("data")` 相对路径，确保测试与生产数据隔离
- [x] 1.1 在 `core/gateway/agents/` 实现通用 `WebhookAgent`（兼容现有 `xmark` 配置与动态注册列表），支持 SSE 流式与 JSON 响应及可选 `telemetry` 透传
- [x] 1.2 扩展 `core/gateway/settings.py` 与 `control.py`，支持动态智能体 CRUD（`set_agent` / `delete_agent`）、默认智能体切换（`set_default_agent`）与 `test_agent` 连通性测试，并保证密钥不回显
- [x] 1.3 更新 `core/gateway/modules.py` 与 `flow.py`，动态展示所有已启用智能体的模块状态与路由拓扑
- [x] 1.4 将 `core/gateway/page.html` 拆分为 `core/gateway/ui/` 下的零构建 ES Modules（`index.html`、`styles.css`、`api.js`、`pages/{overview,devices,agents,conversations,flywheel}.js`），并在 `page.py` 注册静态资源路由
- [x] 1.5 补充单元测试并验证小爱音箱与 `xMark` 联调正常

## Stage 2: 对话记录隔离持久化与反馈体系

- [x] 2.1 新建 `core/gateway/conversations.py`（JSONL 双视图写入：`data/conversations/all-YYYY-MM-DD.jsonl` 与 `data/conversations/agents/<agent_id>.jsonl`）
- [x] 2.2 在 `status.py` 与语音调度链路接入 `raw`、`text`、`reply`、`first_audio_ms`、`total_ms` 与自动异常打标（`interrupted`、`retry`、`error`、`timeout`、`asr_suspect`）
- [x] 2.3 新增对话查询、按智能体/异常标签筛选、👍/👎 人工反馈标记与 JSONL/Markdown 导出接口
- [x] 2.4 在 `ui/pages/conversations.js` 落地「对话与任务」页面与测试

## Stage 3: 可配置规则引擎与可视化数据飞轮

- [x] 3.1 新建 `core/gateway/flywheel/`（`rules.py` 规则配置、`metrics.py` 每日指标聚合、`inspector.py` 异步 AI 巡检与 Diff 生成、`rollback.py` 快照与回滚）
- [x] 3.2 实现热词/纠错自动热更新与护栏校验（`max_hotwords_per_run`、Prompt 变更强制人工审批、异常率上升自动回滚）
- [x] 3.3 实现「飞轮与规则」页面（`ui/pages/flywheel.js` + `ui/components/chart.js` + `diff_card.js`）：趋势折线图、Diff 卡片、前后对比徽章、规则配置面板与手动触发「AI 巡检」按钮
- [x] 3.4 端到端回归测试后执行 OpenSpec 归档
