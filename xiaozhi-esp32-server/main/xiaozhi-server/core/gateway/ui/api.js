export const state = {
  data: null,
  fetchedAt: 0,
  token: "",
  busyUntil: 0,
  onRefresh: null,
  onRedraw: null,
};

try { state.token = localStorage.getItem("gw-token") || ""; } catch (e) {}

export const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[c]);

export const clock = t => new Date(t * 1000).toLocaleTimeString("zh-CN", { hour12: false });

export const duration = s => s >= 3600
  ? `${Math.floor(s / 3600)} 小时 ${Math.floor((s % 3600) / 60)} 分`
  : s >= 60 ? `${Math.floor(s / 60)} 分 ${s % 60} 秒` : `${s} 秒`;

export const ago = t => duration(Math.max(0, Math.round(Date.now() / 1000 - t)));
export const mb = n => n == null ? "—" : (n / 1048576).toFixed(n % 1048576 ? 1 : 0) + " MB";
export const built = s => s ? s.replace(/T(?=\d)/, " ").replace(/Z$/, "") : s;
export const kv = rows => `<dl class="kv">${rows.map(([k, v]) => `<dt>${k}</dt><dd>${v ?? "—"}</dd>`).join("")}</dl>`;
export const joinWords = list => (list || []).join("、");
export const canControl = () => state.data && (!state.data.password || state.token);

export function toast(text, bad = false) {
  const el = document.getElementById("toast");
  el.textContent = text;
  el.className = bad ? "bad" : "";
  el.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { el.hidden = true; }, bad ? 8000 : 4000);
}

export function renderLogin() {
  const el = document.getElementById("login");
  el.hidden = !(state.data && state.data.password && !state.token);
  if (el.hidden || el.querySelector("input")) return;
  el.innerHTML = `<div class="login"><span>输入口令后可以在这页上改设置：</span>
    <input type="password" id="pw" autocomplete="current-password"><button class="btn" id="pw-go">进入</button></div>`;
}

export async function login() {
  try {
    state.token = (await post("/gateway/api/login", { password: document.getElementById("pw").value })).token;
    try { localStorage.setItem("gw-token", state.token); } catch (e) {}
    document.getElementById("login").innerHTML = "";
    state.onRedraw?.();
  } catch (e) { toast(e.message, true); }
}

export async function post(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Gateway-Token": state.token },
    body: JSON.stringify(body),
  });
  const result = await response.json().catch(() => ({ error: "后端没有回应" }));
  if (response.status === 401) {
    state.token = "";
    try { localStorage.removeItem("gw-token"); } catch (e) {}
    renderLogin();
  }
  if (!response.ok) throw new Error(result.error || response.status);
  return result;
}

const FLIP = { speaker_play: "playing", speaker_pause: "paused" };

export async function act(action, device, value, ask, slider) {
  if (ask && !confirm(ask)) return null;
  if (slider) state.busyUntil = Date.now() + 1500;
  const s = FLIP[action] && (state.data?.boards.find(b => b.id === device)?.info || {}).speaker;
  const before = s && s.play;
  if (s) { s.play = FLIP[action]; state.onRedraw?.(); }
  try {
    const res = await post("/gateway/api/control", { action, device, value });
    toast(res.message);
    state.busyUntil = 0;
    state.onRefresh?.();
    return res;
  } catch (e) {
    if (s) { s.play = before; state.onRedraw?.(); }
    toast(e.message, true);
    return null;
  }
}

export function keepTyping(el, draw) {
  const typed = new Map([...el.querySelectorAll("input[data-keep], select[data-keep]")]
    .filter(x => x.value !== x.defaultValue || x.checked !== x.defaultChecked || x === document.activeElement)
    .map(x => [x.id, {
      value: x.value,
      checked: x.checked,
      focus: x === document.activeElement,
      start: x.selectionStart,
      end: x.selectionEnd,
    }]));
  draw();
  for (const [id, t] of typed) {
    const x = document.getElementById(id);
    if (!x) continue;
    x.value = t.value;
    x.checked = t.checked;
    if (t.focus) {
      x.focus();
      try { x.setSelectionRange(t.start, t.end); } catch (e) {}
    }
  }
}
