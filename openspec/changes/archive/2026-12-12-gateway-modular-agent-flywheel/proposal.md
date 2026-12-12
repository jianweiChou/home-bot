# Proposal: 网关模块化重构、通用多智能体接入与可视化数据飞轮

## Why

当前 `home-bot` 分叉自上游 `xiaozhi-esp32-server`，在从“单一小智板子 + 单一 Grok Bot”演进为“小米音箱 Pro 原生能力 + N 个独立智能体（如 `xMark`）”的过程中，出现了明显的结构性摩擦：
1. **架构定位与前端页面错位**：网关 `/gateway` 将智能体配置、呼名、音箱刷机、Client 安装和点歌全塞在「设备」页中；单文件 `page.html` 已超过 840 行（61 KB），缺乏组件化拆分。
2. **智能体接入未标准化配置化**：每接入一个外部智能体都需要修改 Python 代码并硬编码模块检查与页面表单，无法在网关里动态增删 N 个智能体。
3. **对话记录缺少隔离与持久化**：`status.py` 仅在内存中保留最近 30 条记录，重启即丢，且不同智能体的对话混在一起，无法沉淀为可用于 AI 优化的数据飞轮。
4. **缺少可感知的优化过程与护栏规则**：无法直观看到延迟/异常率变化趋势，也缺少可配置的触发条件、自动应用边界与回滚兜底机制。

## What Changes

1. **明确 `home-bot` 产品与架构定位**：确立为「家庭语音交互总线 + 多智能体网关（Voice Bus & Agent Gateway）」，保持语音底层内核稳定，对外围控制面与智能体总线进行标准化、组件化、模块化重构。
2. **标准化多智能体动态注册（`WebhookAgent`）**：
   - 抽象统一的 HTTP/SSE Webhook 智能体契约，支持在网关页面动态新增、编辑、启停、删除与连通性测试 N 个智能体（并将现有 `xMark` 纳入统一体系或平滑兼容）。
3. **网关前端组件化与信息架构重组**：
   - 将单文件 `page.html` 拆分为零构建的原生 ES Modules（`index.html` + `styles.css` + `api.js` + `components/` + `pages/`）。
   - 重组为 5 个职责清晰的 Tab：**总览 / 设备 / 智能体 / 对话与任务 / 飞轮与规则**。
4. **对话记录持久化与按智能体隔离**：
   - 升级为 JSONL 持久化存储，同时维护 **全局总流水**（用于 ASR/路由/误唤醒分析）与 **按智能体隔离的对话文件**（上下文互不污染）。
   - 支持系统自动异常/隐式负样本打标（打断、连续重问、超时、报错）+ 人工 👍/👎 标记 + 按智能体导出。
5. **可视化数据飞轮与可配置规则**：
   - 支持在网关设置 **触发规则**（定时 / 增量 / 异常阈值）、**自动应用护栏**（热词/纠错可自动追加 vs Prompt/路由需人工确认）、**自动回滚条件**。
   - 每次巡检产出结构化 Diff 卡片（证据原话 + 改动对比 + 一键应用/回滚 + 应用前后效果对比），并在前端展示延迟、异常率、快路径命中率趋势图。
6. **Code / Config / Data 运行时解耦**：
   - 引入统一路径解析层（`paths.py`），支持 `HOMEBOT_DATA_DIR` 与 `HOMEBOT_MODELS_DIR` 环境变量外置运行时数据与模型目录（默认回退仓库内 `data/` 与 `models/`），实现源码与部署状态分离及测试环境彻底隔离。

## Non-Goals

- 不重写或替换现有的底层语音内核（`SileroVAD`、`SherpaXASR`、`EdgeTTS`、`open-xiaoai` 4399 通信协议）。
- 不引入 Node.js / Vite / React 等前端构建工具链（继续保持 Python 原生静态托管，零 `node_modules` 依赖）。
- 不允许 AI 巡检直接修改 `.py` 源码并自动重启线上进程（代码级改动仅输出优化建议报告，由人工或编程 Agent 审核后实施）。

## Impact

- **Affected modules**: `core/gateway/` 及其子模块（`control.py`、`modules.py`、`status.py`、`page.py`、`page.html`、`agents/`）。
- **Data storage**: 新增 `data/conversations/` 与 `data/flywheel/` 本地 JSONL 存储目录；扩展 `data/gateway_settings.json` 存储动态智能体列表与飞轮规则。
- **Compatibility**: 100% 兼容现有 `data/.config.yaml` 配置与小爱音箱 / ESP32 接入流程。
