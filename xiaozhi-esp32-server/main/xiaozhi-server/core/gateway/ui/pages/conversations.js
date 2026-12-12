import { act, canControl, clock, duration, esc, state } from "../api.js";

const TAG_FILTERS = [
  ["all", "全部"],
  ["anomaly", "仅异常 / 差评"],
  ["down", "👎 差评"],
  ["up", "👍 好评"],
  ["interrupted", "被打断"],
  ["retry", "重复重问"],
  ["timeout", "超时"],
  ["error", "报错"],
  ["asr_suspect", "疑似听错"],
];

const TAG_LABELS = {
  interrupted: "被打断",
  retry: "重复重问",
  timeout: "超时",
  error: "报错",
  asr_suspect: "疑似听错",
};

let agentFilter = "all";
let tagFilter = "all";
let convData = { items: [], total: 0, agents: [] };
let lastSentenceCount = -1;
let loading = false;

export function initConversations() {
  renderToolbar();
  renderChips();

  document.getElementById("conv-toolbar").addEventListener("change", e => {
    if (e.target.id === "conv-agent") {
      agentFilter = e.target.value;
      fetchConversations();
    }
  });

  document.getElementById("conv-toolbar").addEventListener("click", e => {
    const exp = e.target.closest("[data-export]");
    if (exp) {
      const fmt = exp.dataset.export;
      const url = `/gateway/api/conversations/export?agent=${encodeURIComponent(agentFilter)}&tag=${encodeURIComponent(tagFilter)}&format=${encodeURIComponent(fmt)}`;
      window.open(url, "_blank");
      return;
    }
    if (e.target.closest("[data-conv-refresh]")) {
      fetchConversations();
    }
  });

  document.getElementById("chips").addEventListener("click", e => {
    const b = e.target.closest("[data-f]");
    if (!b) return;
    tagFilter = b.dataset.f;
    renderChips();
    fetchConversations();
  });

  document.getElementById("log").addEventListener("click", async e => {
    const fb = e.target.closest("button[data-fb]");
    if (!fb) return;
    const id = fb.dataset.id;
    const nextRating = fb.dataset.fb;
    const current = (convData.items.find(x => x.id === id)?.feedback || {}).rating || "";
    const rating = current === nextRating ? "" : nextRating;
    const res = await act("conversation_feedback", "", { id, rating });
    if (res) fetchConversations();
  });

  fetchConversations();
}

export async function fetchConversations() {
  if (loading) return;
  loading = true;
  try {
    const url = `/gateway/api/conversations?agent=${encodeURIComponent(agentFilter)}&tag=${encodeURIComponent(tagFilter)}&limit=100`;
    const resp = await fetch(url, { cache: "no-store" });
    if (resp.ok) {
      convData = await resp.json();
      renderToolbar();
      renderTable();
    }
  } catch (e) {
  } finally {
    loading = false;
  }
}

function agentLabel(id) {
  if (!id || id === "all") return "全部（全局流水）";
  if (id === "upstream") return "默认对话模型 (upstream)";
  const found = (state.data?.settings?.agents || []).find(a => a.id === id);
  return found ? `${found.title} (${id})` : id;
}

function renderToolbar() {
  const el = document.getElementById("conv-toolbar");
  if (!el) return;
  const known = new Set(["upstream"]);
  (state.data?.settings?.agents || []).forEach(a => known.add(a.id));
  (convData.agents || []).forEach(a => known.add(a));
  const options = ["all", ...known];

  el.innerHTML = `
    <span class="label">视角：</span>
    <select id="conv-agent" style="padding:4px 10px;border-radius:8px;border:1px solid var(--line);background:var(--panel);color:var(--text);font:inherit">
      ${options.map(id => `<option value="${esc(id)}" ${agentFilter === id ? "selected" : ""}>${esc(agentLabel(id))}</option>`).join("")}
    </select>
    <span class="pill">共 ${convData.total || 0} 条</span>
    <button class="btn" data-conv-refresh="1">刷新</button>
    <button class="btn" data-export="jsonl">导出 JSONL</button>
    <button class="btn" data-export="markdown">导出 Markdown</button>
  `;
}

function renderChips() {
  document.getElementById("chips").innerHTML = TAG_FILTERS.map(([k, v]) =>
    `<button data-f="${k}" aria-pressed="${k === tagFilter}">${v}</button>`).join("");
}

function renderTable() {
  const tbody = document.getElementById("log");
  if (!tbody) return;
  const rows = convData.items || [];
  const on = canControl();

  tbody.innerHTML = rows.length ? rows.map(r => {
    const tags = (r.auto_tags || []).map(t => `<span class="pill" style="background:var(--bad-soft);color:var(--bad)">${esc(TAG_LABELS[t] || t)}</span>`).join(" ");
    const tel = r.telemetry && r.telemetry.route ? `<span class="pill acc">${esc(r.telemetry.route)}</span>` : "";
    const timing = [
      r.first_audio_ms != null ? `首音 ${r.first_audio_ms}ms` : null,
      r.total_ms != null ? `总 ${r.total_ms}ms` : null,
    ].filter(Boolean).join(" · ") || "—";
    const fb = (r.feedback || {}).rating || "";
    return `<tr>
      <td class="nowrap">${clock(r.ts)}</td>
      <td class="nowrap">${esc(r.device_name || r.device_id || "—")}</td>
      <td>
        <div>${esc(r.text || "—")}</div>
        ${r.raw ? `<div class="fix">识别原文：${esc(r.raw)}</div>` : ""}
        ${r.reply ? `<div class="reply"><span class="who">${esc(r.target || r.agent || "AI")}</span>${esc(r.reply)}</div>` : ""}
      </td>
      <td>
        <div><span class="pill">${esc(r.agent || r.layer || "—")}</span> ${tel}</div>
        ${tags ? `<div style="margin-top:4px">${tags}</div>` : ""}
      </td>
      <td class="nowrap">${esc(timing)}</td>
      <td class="nowrap">
        ${on ? `<button class="btn ${fb === "up" ? "on" : ""}" data-fb="up" data-id="${esc(r.id)}" title="好评">👍</button>
          <button class="btn ${fb === "down" ? "on" : ""}" data-fb="down" data-id="${esc(r.id)}" title="待优化">👎</button>`
          : (fb === "up" ? "👍" : fb === "down" ? "👎" : "—")}
      </td>
    </tr>`;
  }).join("") : `<tr><td colspan="6" class="empty">还没有符合条件的持久化对话记录。</td></tr>`;
}

export function renderLog() {
  const count = state.data?.totals?.sentences ?? 0;
  if (count !== lastSentenceCount) {
    lastSentenceCount = count;
    fetchConversations();
  } else {
    renderToolbar();
    renderTable();
  }
}

export function renderTasks() {
  const el = document.getElementById("tasks");
  const t = state.data?.tasks;
  if (!t) {
    el.innerHTML = `<div class="card empty">没开 Grok Bot，或者它的配置里没有回传目录：异步任务只在开启回传目录时显示。</div>`;
    return;
  }
  const now = Date.now() / 1000;
  const card = (x, extra) => `<div class="card">
      <h3>${esc(x.question || "（这条没记下问的话）")}</h3>
      <div class="sub">${esc(x.board)} · ${clock(x.created)} 交出 · ${extra}</div>
      ${x.reply ? `<div class="reply"><span class="who">Bot</span>${esc(x.reply)}</div>` : ""}
    </div>`;
  const section = (title, items, extra, empty) => `<h2>${title} <small>${items.length}</small></h2>
    ${items.length ? `<div class="grid">${items.map(x => card(x, extra(x))).join("")}</div>` : `<p class="note">${empty}</p>`}`;
  el.innerHTML =
    section("进行中", t.running, x => `已等 ${duration(Math.max(0, Math.round(now - x.created)))}`, "没有在等的。") +
    section("等着念", t.report, x => `回复 ${clock(x.replied)} 到`, "没有。") +
    section("念过了", t.done, x => x.replied ? `用了 ${duration(Math.max(0, Math.round(x.replied - x.created)))}` : "已念", "最近 24 小时还没有。") +
    (t.timeout.length ? section("没等到回复", t.timeout, () => "超过等待时间（一天内晚到的回复照样念）", "") : "");
}
