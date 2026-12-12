import { act, canControl, login, renderLogin, state } from "./api.js";
import { renderAgents, initAgents } from "./pages/agents.js";
import { initConversations, renderLog, renderTasks } from "./pages/conversations.js";
import { initDevices, renderDevices, renderMusic } from "./pages/devices.js";
import { initFlywheel, renderFlywheel } from "./pages/flywheel.js";
import { initModels, renderModels } from "./pages/models.js";
import { renderBoards, renderModules, renderStats } from "./pages/overview.js";

const PAGES = [
  ["overview", "◎", "总览"],
  ["devices", "▣", "设备"],
  ["agents", "✦", "智能体"],
  ["models", "❖", "模型"],
  ["conversations", "☰", "对话与任务"],
  ["flywheel", "⟳", "飞轮与规则"],
];

function show(id) {
  document.querySelectorAll("section").forEach(s => { s.hidden = s.dataset.page !== id; });
  document.querySelectorAll("[data-go]").forEach(b => b.setAttribute("aria-current", b.dataset.go === id));
  try { localStorage.setItem("gw-page", id); } catch (e) {}
}

function renderNav() {
  const n = state.data ? state.data.recent.length : 0;
  const t = state.data && state.data.tasks ? state.data.tasks.running.length + state.data.tasks.report.length : 0;
  for (const target of ["nav", "mnav"]) {
    const current = document.querySelector(`#${target} [aria-current="true"]`)?.dataset.go;
    document.getElementById(target).innerHTML = PAGES.map(([id, icon, name]) =>
      `<button data-go="${id}" aria-current="${id === current}">${target === "nav" ? icon + " " : ""}${name}`
      + `${id === "conversations" && (n + t) && target === "nav" ? `<span class="count">${n + t}</span>` : ""}</button>`).join("");
  }
}

function render() {
  if (!state.data) return;
  renderNav();
  renderStats();
  renderBoards();
  renderModules();
  renderLog();
  renderTasks();
  renderFlywheel();
  renderLogin();
  if (Date.now() > state.busyUntil && !document.querySelector("#devices input[type=range]:active, #music input[type=range]:active")) {
    renderDevices();
    renderMusic();
    renderAgents();
    renderModels();
  }
}

async function refresh() {
  try {
    const response = await fetch("/gateway/api/status", { cache: "no-store" });
    if (!response.ok) throw new Error(response.status);
    state.data = await response.json();
    state.fetchedAt = Date.now();
    document.getElementById("banner").hidden = true;
    render();
  } catch (e) {
    document.getElementById("banner").hidden = false;
  }
}

state.onRefresh = refresh;
state.onRedraw = render;

document.addEventListener("click", e => {
  const nav = e.target.closest("[data-go]");
  if (nav) return show(nav.dataset.go);
  if (e.target.id === "pw-go") return login();
  const b = e.target.closest("button[data-act]");
  if (!b) return;
  let value = b.dataset.from ? document.getElementById(b.dataset.from).value : b.dataset.val;
  if (b.dataset.agent) value = { agent: b.dataset.agent, names: value };
  if (b.dataset.robot) value = { step: b.dataset.robot, pan: Number(b.dataset.pan), tilt: Number(b.dataset.tilt) };
  act(b.dataset.act, b.dataset.dev, value, b.dataset.ask);
});

document.addEventListener("keydown", e => {
  if (e.target.id === "pw" && e.key === "Enter") login();
  if (e.target.matches("input[data-keep]") && e.key === "Enter") e.target.nextElementSibling?.click();
});

document.addEventListener("input", e => {
  if (e.target.matches("input[type=range]")) {
    state.busyUntil = Date.now() + 3000;
    e.target.nextElementSibling.value = e.target.value;
  }
});

document.addEventListener("change", e => {
  const r = e.target.closest("input[data-act]");
  if (r) act(r.dataset.act, r.dataset.dev, Number(r.value), null, true);
});

renderNav();
initDevices();
initAgents();
initModels();
initConversations();
initFlywheel();

let start = "overview";
try { start = localStorage.getItem("gw-page") || start; } catch (e) {}
show(PAGES.some(p => p[0] === start) ? start : "overview");

(async function poll() {
  await refresh();
  const speaking = state.data && (state.data.recent.some(r => r.reply && r.reply.state === "speaking")
    || (state.data.tasks && state.data.tasks.running.length)
    || (state.data.speaker_flash && state.data.speaker_flash.job.state === "running"));
  setTimeout(poll, speaking ? 1000 : 3000);
})();

setInterval(() => { if (state.data) renderBoards(); }, 1000);
