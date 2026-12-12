import { canControl, clock, duration, esc, state } from "../api.js";

function stateText(s) {
  if (s.kind === "waiting") {
    const sec = s.seconds == null ? null : s.seconds + Math.floor((Date.now() - state.fetchedAt) / 1000);
    return `<span class="pill acc">等 Bot 回复${sec == null ? "" : " " + duration(sec)}</span>`;
  }
  if (s.kind === "speaking") return `<span class="pill ok">正在说</span>`;
  if (s.kind === "listening") return `<span class="pill ok">在听</span>`;
  if (s.kind === "standby") return `<span class="pill ok">待机</span>`;
  return `<span class="pill">离线</span>`;
}

export function renderStats() {
  const data = state.data;
  const online = data.boards.filter(b => b.online).length;
  document.getElementById("s-online").textContent = `${online} / ${data.boards.length}`;
  document.getElementById("s-total").textContent = data.totals.sentences;
  document.getElementById("s-local").textContent = data.totals.sentences
    ? Math.round((100 * data.totals.local) / data.totals.sentences) + "%" : "—";
  const last = data.recent.find(r => r.layer !== "wake" && r.first_audio != null);
  document.getElementById("s-last").textContent = last ? last.first_audio + " 秒" : "—";
  document.getElementById("foot-online").innerHTML = `<span class="dot ${online ? "" : "off"}"></span>${online} 块板子在线`;
  document.getElementById("foot-up").textContent = `后端运行 ${duration(data.uptime)} · 端口 ${data.port}`;
}

export function renderBoards() {
  const data = state.data;
  const el = document.getElementById("boards");
  if (!data.boards.length) {
    el.innerHTML = `<div class="card empty">后端启动以来还没有板子连上来。</div>`;
    return;
  }
  el.innerHTML = data.boards.map(b => `
    <div class="card ${b.online ? "" : "off"}">
      <h3><span class="dot ${b.online ? "" : "off"}"></span>${esc(b.name)}</h3>
      <div class="sub">${esc([b.type, b.version].filter(Boolean).join(" · "))}</div>
      <dl class="kv"><dt>现在</dt><dd>${stateText(b.state)}</dd>
      <dt>唤醒词</dt><dd>${esc(b.wake || "—")}${b.wake_pending ? `<span class="pill">等重启下载后生效</span>` : ""}</dd>
      <dt>交给</dt><dd>${esc(b.agent)}</dd>
      <dt>地址</dt><dd>${esc(b.ip || "—")}</dd>
      ${b.online ? "" : `<dt>上次</dt><dd>${b.seen ? clock(b.seen) : "—"}</dd>`}</dl>
      ${!b.online && canControl() ? `<div class="btns"><button class="btn danger" data-act="delete_board" data-dev="${esc(b.id)}"
        data-ask="移除离线设备「${esc(b.name)}」(${esc(b.id)}) 的记录？仅清理列表记录，设备下次连接会自动重新出现。">移除记录</button></div>` : ""}
    </div>`).join("");
}

export function renderModules() {
  const list = state.data.modules || [];
  document.getElementById("modules").innerHTML = list.map(m => `
    <div class="card ${m.state === "off" ? "off" : ""}">
      <h3><span class="dot ${m.state === "ok" ? "" : m.state}"></span>${esc(m.name)}</h3>
      <div class="sub">${esc(m.kind)}</div><div class="note">${esc(m.detail)}</div>
    </div>`).join("");
}
