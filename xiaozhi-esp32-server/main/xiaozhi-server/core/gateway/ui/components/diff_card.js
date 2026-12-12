import { canControl, clock, esc } from "../api.js";

const STATUS_META = {
  pending: ["待确认", "acc"],
  applied: ["已应用", "ok"],
  auto_applied: ["已自动应用", "ok"],
  dismissed: ["已忽略", ""],
  rolled_back: ["已回滚", ""],
};

function fmtVal(v) {
  if (v == null) return "—";
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

export function renderDiffCard(opt) {
  const [stLabel, stClass] = STATUS_META[opt.status] || [opt.status, ""];
  const on = canControl();
  const id = esc(opt.id);

  const actionsHtml = (opt.actions || []).map(a => {
    const scopeBadge = a.scope === "external"
      ? `<span class="pill">外部建议单</span>`
      : `<span class="pill acc">总线配置</span>`;
    return `<div style="margin-top:8px;padding:8px 10px;border-radius:8px;background:var(--bg);border:1px solid var(--line)">
      <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
        <b>${esc(a.kind)}</b> ${scopeBadge}
        <span class="pill">目标: ${esc(a.target_agent || "all")}</span>
        <span class="pill">置信度 ${Math.round((a.confidence || 0) * 100)}%</span>
      </div>
      ${a.before != null ? `<div class="note" style="color:var(--bad);margin-top:4px">- ${esc(fmtVal(a.before))}</div>` : ""}
      <div class="note" style="color:var(--ok);margin-top:4px">+ ${esc(fmtVal(a.after))}</div>
      ${a.reason ? `<div class="note" style="margin-top:4px">${esc(a.reason)}</div>` : ""}
    </div>`;
  }).join("");

  const evidenceHtml = (opt.evidence || []).length
    ? `<div class="note"><b>证据原话：</b>${opt.evidence.map(ev =>
        `「${esc(ev.text)}${ev.raw ? `（原: ${esc(ev.raw)}）` : ""}」`
      ).join("、")}</div>`
    : "";

  const cmp = opt.compare;
  const compareHtml = cmp && (cmp.before_count || cmp.after_count)
    ? `<div class="note"><b>应用前后对比：</b>异常率 ${cmp.before_error_rate ?? "—"}% (${cmp.before_count}条) → ${cmp.after_error_rate ?? "—"}% (${cmp.after_count}条) · P50 ${cmp.before_p50_ms ?? "—"}ms → ${cmp.after_p50_ms ?? "—"}ms</div>`
    : "";

  const btns = on ? `<div class="btns">
    ${opt.status === "pending" ? `<button class="btn" data-act="flywheel_apply_opt" data-val="${id}">应用</button>
      <button class="btn" data-act="flywheel_dismiss_opt" data-val="${id}">忽略</button>` : ""}
    ${(opt.status === "applied" || opt.status === "auto_applied") && opt.has_snapshot
      ? `<button class="btn danger" data-act="flywheel_rollback_opt" data-val="${id}" data-ask="回滚本次优化？将恢复应用前的配置快照。">一键回滚</button>`
      : ""}
  </div>` : "";

  return `<div class="card device">
    <h3><span class="pill ${stClass}">${esc(stLabel)}</span> ${esc(opt.summary)}</h3>
    <div class="sub">${clock(opt.ts)} · 触发: ${esc(opt.trigger)} · 视角: ${esc(opt.agent)} · 分析 ${opt.analyzed_count || 0} 条</div>
    ${actionsHtml}
    ${evidenceHtml}
    ${compareHtml}
    ${btns}
  </div>`;
}
