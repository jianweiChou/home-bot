import { act, canControl, esc, keepTyping, state } from "../api.js";
import { renderTrendChart } from "../components/chart.js";
import { renderDiffCard } from "../components/diff_card.js";

let agentFilter = "all";
let granularity = "turn";
let fwData = null;
let lastCount = -1;
let loading = false;

export function initFlywheel() {
  const root = document.getElementById("flywheel");
  if (!root) return;

  root.addEventListener("change", e => {
    if (e.target.id === "fw-agent") {
      agentFilter = e.target.value;
      fetchFlywheel();
    } else if (e.target.id === "fw-granularity") {
      granularity = e.target.value;
      fetchFlywheel();
    }
  });

  root.addEventListener("click", async e => {
    if (e.target.closest("[data-fw-inspect]")) {
      const res = await act("flywheel_run_inspect", "", { agent: agentFilter });
      if (res) fetchFlywheel();
      return;
    }
    if (e.target.closest("[data-fw-refresh]")) {
      fetchFlywheel();
      return;
    }
    if (e.target.closest("[data-fw-save-rules]")) {
      const res = await act("flywheel_save_rules", "", {
        enabled: document.getElementById("fw-r-enabled").checked,
        auto_apply_hotwords: document.getElementById("fw-r-auto-hw").checked,
        schedule_hour: Number(document.getElementById("fw-r-hour").value || 3),
        min_new_records: Number(document.getElementById("fw-r-min").value || 30),
        max_hotwords_per_run: Number(document.getElementById("fw-r-max-hw").value || 5),
        auto_rollback_error_increase_pct: Number(document.getElementById("fw-r-rb").value || 10),
        retry_window_seconds: Number(document.getElementById("fw-r-retry").value || 15),
        retention_days: Number(document.getElementById("fw-r-ret").value || 90),
        inspector_model_id: document.getElementById("fw-r-model-id").value,
      });
      if (res) fetchFlywheel();
    }
  });

  fetchFlywheel();
}

export async function fetchFlywheel() {
  if (loading) return;
  loading = true;
  try {
    const resp = await fetch(`/gateway/api/flywheel?agent=${encodeURIComponent(agentFilter)}&days=14&granularity=${encodeURIComponent(granularity)}`, { cache: "no-store" });
    if (resp.ok) {
      fwData = await resp.json();
      drawFlywheel();
    }
  } catch (e) {
  } finally {
    loading = false;
  }
}

function drawFlywheel() {
  const el = document.getElementById("flywheel");
  if (!el) return;
  if (!fwData) {
    el.innerHTML = `<div class="card empty">正在加载飞轮数据…</div>`;
    return;
  }

  const m = fwData.metrics || {};
  const s = m.summary || {};
  const r = fwData.rules || {};
  const opts = fwData.optimizations || [];
  const agents = (state.data?.settings?.agents || []).map(a => a.id);
  const options = ["all", ...new Set([...agents, "upstream"])];
  const on = canControl();

  keepTyping(el, () => {
    const toolbar = `<div class="chips" style="align-items:center">
      <span class="label">视角：</span>
      <select id="fw-agent" style="padding:4px 10px;border-radius:8px;border:1px solid var(--line);background:var(--panel);color:var(--text);font:inherit">
        ${options.map(id => `<option value="${esc(id)}" ${agentFilter === id ? "selected" : ""}>${esc(id === "all" ? "全部（全局）" : id)}</option>`).join("")}
      </select>
      <span class="label">粒度：</span>
      <select id="fw-granularity" style="padding:4px 10px;border-radius:8px;border:1px solid var(--line);background:var(--panel);color:var(--text);font:inherit">
        <option value="turn" ${granularity === "turn" ? "selected" : ""}>按最近轮次（推荐）</option>
        <option value="hour" ${granularity === "hour" ? "selected" : ""}>按小时（近 24h）</option>
        <option value="day" ${granularity === "day" ? "selected" : ""}>按天（仅活跃日）</option>
      </select>
      <button class="btn" data-fw-refresh="1">刷新</button>
      ${on ? `<button class="btn on" data-fw-inspect="1">立即 AI 巡检</button>` : ""}
    </div>`;

    const summaryStats = `<div class="stats">
      <div class="card stat"><div class="n">${s.count ?? 0}</div><div class="sub">近 14 天有效对话</div></div>
      <div class="card stat"><div class="n">${s.p50_ms != null ? s.p50_ms + " ms" : "—"}</div><div class="sub">P50 首音/总延迟</div></div>
      <div class="card stat"><div class="n">${s.error_rate ?? 0}%</div><div class="sub">异常与重问率</div></div>
      <div class="card stat"><div class="n">${s.fast_hit_rate ?? 0}%</div><div class="sub">快路径直达率</div></div>
    </div>`;

    const granTitle = { turn: "最近 30 轮", hour: "近 24 小时（活跃时段）", day: "近 14 天（活跃日）" }[granularity] || "变化趋势";
    const charts = `<h2 style="margin-top:22px">变化趋势（${esc(granTitle)}）</h2>
      <div class="grid">
        ${renderTrendChart({ title: "延迟趋势", subtitle: "毫秒，越低越快", series: m.series, valueKey: "p50_ms", unit: "ms", color: "var(--accent)", maxFloor: 500 })}
        ${renderTrendChart({ title: "异常与重问率", subtitle: "滑动窗口百分比，越低越准", series: m.series, valueKey: "error_rate", unit: "%", color: "var(--bad)", maxFloor: 20 })}
        ${renderTrendChart({ title: "快路径命中率", subtitle: "L1 / 呼名 / 本机技能占比", series: m.series, valueKey: "fast_hit_rate", unit: "%", color: "var(--ok)", maxFloor: 50 })}
      </div>`;

    const optCards = `<h2 style="margin-top:24px">优化过程时间线 (${opts.length})</h2>
      <div class="devices">${opts.length ? opts.map(renderDiffCard).join("")
        : `<div class="card empty">还没有巡检记录，点击上方「立即 AI 巡检」即可分析现有对话。</div>`}</div>`;

    const rulesPanel = `<h2 style="margin-top:24px">飞轮与护栏规则</h2>
      <div class="card device">
        <h3>触发条件与安全边界</h3>
        <div class="sub">Prompt 与呼名修改强制人工确认；低风险热词/纠错可按护栏上限自动热应用并保留快照。</div>
        ${on ? `<div class="form">
          <label class="check"><input id="fw-r-enabled" type="checkbox" data-keep ${r.enabled ? "checked" : ""}> 启用飞轮巡检</label>
          <label class="check"><input id="fw-r-auto-hw" type="checkbox" data-keep ${r.auto_apply_hotwords ? "checked" : ""}> 高置信度 ASR 热词/纠错自动热应用（仅总线级）</label>
          <label>每日定时巡检（小时 0–23）<input id="fw-r-hour" type="number" min="0" max="23" data-keep value="${esc(r.schedule_hour ?? 3)}"></label>
          <label>增量触发条数<input id="fw-r-min" type="number" min="5" max="500" data-keep value="${esc(r.min_new_records ?? 30)}"></label>
          <label>单次自动热词上限<input id="fw-r-max-hw" type="number" min="1" max="20" data-keep value="${esc(r.max_hotwords_per_run ?? 5)}"></label>
          <label>自动回滚异常增幅 (%)<input id="fw-r-rb" type="number" min="1" max="100" step="1" data-keep value="${esc(r.auto_rollback_error_increase_pct ?? 10)}"></label>
          <label>重问判定窗口（秒）<input id="fw-r-retry" type="number" min="3" max="120" data-keep value="${esc(r.retry_window_seconds ?? 15)}"></label>
          <label>日志保留天数<input id="fw-r-ret" type="number" min="7" max="365" data-keep value="${esc(r.retention_days ?? 90)}"></label>
          <label style="grid-column:1 / -1">巡检大模型（来自「模型」页）
            <select id="fw-r-model-id" data-keep>
              <option value="selected" ${(r.inspector_model_id || "selected") === "selected" ? "selected" : ""}>复用当前默认对话模型</option>
              ${(state.data?.settings?.models || []).map(md => `<option value="${esc(md.id)}" ${r.inspector_model_id === md.id ? "selected" : ""}>${esc(md.title)} (${esc(md.model_name)})</option>`).join("")}
              <option value="heuristic" ${r.inspector_model_id === "heuristic" ? "selected" : ""}>仅本地规则（不调大模型）</option>
            </select>
          </label>
        </div>
        <div class="btns"><button class="btn" data-fw-save-rules="1">保存飞轮规则</button></div>` : `<p class="note">登录后可修改规则。</p>`}
      </div>`;

    el.innerHTML = toolbar + summaryStats + charts + optCards + rulesPanel;
  });
}

export function renderFlywheel() {
  const count = state.data?.totals?.sentences ?? 0;
  if (!fwData || count !== lastCount) {
    lastCount = count;
    fetchFlywheel();
  } else {
    drawFlywheel();
  }
}
