import { esc } from "../api.js";

/**
 * Render a lightweight responsive inline SVG line chart for daily flywheel metrics.
 */
export function renderTrendChart({ title, subtitle, series, valueKey, unit = "", color = "var(--accent)", maxFloor = 10 }) {
  const pts = (series || []).map((d, idx) => ({
    idx,
    date: d.label || (d.date || "").slice(5),
    val: d[valueKey],
  }));
  const valid = pts.filter(p => p.val != null);
  const w = 360, h = 110, padL = 38, padR = 12, padT = 12, padB = 22;
  const innerW = w - padL - padR;
  const innerH = h - padT - padB;
  const maxVal = Math.max(maxFloor, ...valid.map(p => Number(p.val) || 0));

  const xOf = idx => pts.length <= 1 ? padL + innerW / 2 : padL + (idx / (pts.length - 1)) * innerW;
  const yOf = val => padT + innerH - (Math.min(maxVal, Math.max(0, val)) / maxVal) * innerH;

  let pathD = "";
  const circles = [];
  valid.forEach((p, i) => {
    const x = xOf(p.idx).toFixed(1);
    const y = yOf(Number(p.val)).toFixed(1);
    pathD += (i === 0 ? `M ${x} ${y}` : ` L ${x} ${y}`);
    circles.push(`<circle cx="${x}" cy="${y}" r="3" fill="${color}"><title>${esc(p.date)}: ${esc(p.val)}${esc(unit)}</title></circle>`);
  });

  const firstLabel = pts[0]?.date || "";
  const lastLabel = pts.length > 1 ? (pts[pts.length - 1]?.date || "") : "";
  const latestVal = valid.length ? `${valid[valid.length - 1].val}${unit}` : "—";

  return `<div class="card">
    <h3>${esc(title)} <span class="pill" style="margin-left:auto">${esc(latestVal)}</span></h3>
    <div class="sub">${esc(subtitle)}</div>
    <svg viewBox="0 0 ${w} ${h}" style="width:100%;height:auto;margin-top:8px;display:block">
      <line x1="${padL}" y1="${padT}" x2="${w - padR}" y2="${padT}" stroke="var(--line)" stroke-dasharray="3 3"/>
      <line x1="${padL}" y1="${padT + innerH}" x2="${w - padR}" y2="${padT + innerH}" stroke="var(--line)"/>
      <text x="2" y="${padT + 4}" font-size="10" fill="var(--muted)">${esc(Math.round(maxVal))}${esc(unit)}</text>
      <text x="2" y="${padT + innerH}" font-size="10" fill="var(--muted)">0</text>
      <text x="${padL}" y="${h - 4}" font-size="10" fill="var(--muted)">${esc(firstLabel)}</text>
      ${lastLabel ? `<text x="${w - padR}" y="${h - 4}" text-anchor="end" font-size="10" fill="var(--muted)">${esc(lastLabel)}</text>` : ""}
      ${pathD ? `<path d="${pathD}" fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>` : ""}
      ${circles.join("")}
    </svg>
  </div>`;
}
