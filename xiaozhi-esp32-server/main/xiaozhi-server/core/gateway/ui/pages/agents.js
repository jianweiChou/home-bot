import { act, canControl, esc, joinWords, keepTyping, state, toast } from "../api.js";
import { openModal } from "../components/modal.js";

const testResults = {};

function openAgentModal(agent = null) {
  const isEdit = Boolean(agent);
  if (isEdit && agent.kind === "builtin") {
    openModal({
      title: `编辑内置智能体 · ${agent.title}`,
      submitText: "保存呼名",
      bodyHtml: `<div class="form">
        <label style="grid-column:1 / -1">呼名（顿号或逗号隔开，可直接唤醒音箱）
          <input name="call_names" value="${esc(joinWords(agent.call_names))}" placeholder="如 Grok、bot">
        </label>
      </div>`,
      onSubmit: async form => {
        const fd = new FormData(form);
        const res = await act("set_call_names", "", {
          agent: agent.id,
          names: String(fd.get("call_names") || "").trim(),
        });
        return Boolean(res);
      },
    });
    return;
  }

  openModal({
    title: isEdit ? `编辑智能体 · ${agent.title}` : "新增标准智能体（Webhook / SSE）",
    submitText: isEdit ? "保存修改" : "新增并启用",
    bodyHtml: `<div class="form">
      <label class="check"><input name="enabled" type="checkbox" ${!isEdit || agent.enabled ? "checked" : ""}> 启用此智能体</label>
      <label>智能体 ID（英文标识）
        <input name="id" value="${esc(agent?.id || "")}" ${isEdit ? "readonly" : ""} placeholder="如 finance / home_ha" required>
      </label>
      <label>显示名称
        <input name="title" value="${esc(agent?.title || "")}" placeholder="如 家庭记账助手">
      </label>
      <label>呼名（顿号/逗号隔开）
        <input name="call_names" value="${esc(joinWords(agent?.call_names))}" placeholder="如 茉莉、moli">
      </label>
      <label>音箱设备名
        <input name="device_name" value="${esc(agent?.device_name || "")}" placeholder="客厅音箱">
      </label>
      <label style="grid-column:1 / -1">Webhook 地址
        <input name="webhook_url" value="${esc(agent?.webhook_url || "")}" placeholder="http://127.0.0.1:3000/api/v1/xiaoai/webhook" required>
      </label>
      <label>Webhook 密钥
        <input name="webhook_secret" type="password" autocomplete="off"
          placeholder="${agent?.has_secret ? "已设置（留空保持不变）" : "可选"}">
      </label>
      <label>超时（秒）
        <input name="timeout_seconds" type="number" min="1" max="120" step="1" value="${esc(agent?.timeout_seconds ?? 15)}">
      </label>
    </div>`,
    onSubmit: async form => {
      const fd = new FormData(form);
      const id = String(fd.get("id") || "").trim();
      const webhook_url = String(fd.get("webhook_url") || "").trim();
      if (!id || !webhook_url) {
        toast("请填写智能体 ID 和 Webhook 地址", true);
        return false;
      }
      const res = await act("set_agent", "", {
        id,
        title: String(fd.get("title") || "").trim() || id,
        enabled: form.querySelector("input[name=enabled]").checked,
        webhook_url,
        webhook_secret: String(fd.get("webhook_secret") || "").trim(),
        device_name: String(fd.get("device_name") || "").trim(),
        timeout_seconds: Number(fd.get("timeout_seconds") || 15),
        call_names: String(fd.get("call_names") || "").trim(),
      });
      return Boolean(res);
    },
  });
}

export function initAgents() {
  document.addEventListener("click", async e => {
    if (e.target.closest("button[data-agent-default]")) {
      const val = document.getElementById("ag-default")?.value ?? "";
      return act("set_default_agent", "", val);
    }
    if (e.target.closest("button[data-agent-new]")) {
      openAgentModal(null);
      return;
    }
    const editBtn = e.target.closest("button[data-agent-edit]");
    if (editBtn) {
      const ag = (state.data?.settings?.agents || []).find(x => x.id === editBtn.dataset.agentEdit);
      if (ag) openAgentModal(ag);
      return;
    }
    const delBtn = e.target.closest("button[data-agent-del]");
    if (delBtn) {
      const id = delBtn.dataset.agentDel;
      return act("delete_agent", "", { id }, `删除智能体 ${id}？`);
    }
    const testBtn = e.target.closest("button[data-agent-test]");
    if (testBtn) {
      const id = testBtn.dataset.agentTest;
      testResults[id] = { state: "running", text: "测试中…" };
      renderAgents();
      const res = await act("test_agent", "", { id });
      testResults[id] = res
        ? { state: "ok", text: res.message }
        : { state: "bad", text: "测试失败" };
      renderAgents();
    }
  });
}

export function renderAgents() {
  const el = document.getElementById("agents");
  if (!el || !state.data) return;
  const st = state.data.settings || {};
  const agents = st.agents || [];
  const def = st.default_agent || "";
  const on = canControl();

  keepTyping(el, () => {
    const bar = `<div class="bar">
      <div class="say" style="margin-top:0;align-items:center">
        <span class="sub" style="white-space:nowrap">默认路由：</span>
        ${on ? `<select id="ag-default" data-keep style="padding:5px 10px;border-radius:8px;border:1px solid var(--line);background:var(--panel);color:var(--text);font:inherit">
          <option value="" ${def === "" ? "selected" : ""}>默认对话模型</option>
          ${agents.map(a => `<option value="${esc(a.id)}" ${def === a.id ? "selected" : ""}>${esc(a.title)} (${esc(a.id)})</option>`).join("")}
        </select>
        <button class="btn sm" data-agent-default="1">保存默认</button>` : `<b>${esc(def || "默认对话模型")}</b>`}
      </div>
      ${on ? `<button class="btn primary" data-agent-new="1">+ 新增智能体</button>` : ""}
    </div>`;

    const rows = agents.length ? agents.map(a => {
      const id = esc(a.id);
      const tr = testResults[a.id];
      const testBadge = tr
        ? `<div class="fix" style="color:${tr.state === "ok" ? "var(--ok)" : tr.state === "bad" ? "var(--bad)" : "var(--muted)"}">${esc(tr.text)}</div>`
        : "";
      const kindBadge = a.kind === "builtin"
        ? `<span class="pill">内置</span>`
        : `<span class="pill acc">Webhook / SSE</span>`;
      const endpoint = a.kind === "builtin"
        ? "异步回传 / 内置"
        : `${a.webhook_url || "未填地址"} · ${a.timeout_seconds ?? 15}s`;
      return `<tr>
        <td>
          <div><b>${esc(a.title)}</b> ${def === a.id ? `<span class="pill ok">默认</span>` : ""}</div>
          <div class="fix"><code>${id}</code></div>
        </td>
        <td class="nowrap">${kindBadge}</td>
        <td class="nowrap"><span class="pill ${a.enabled ? "ok" : ""}">${a.enabled ? "已开启" : "已关闭"}</span></td>
        <td>${esc(joinWords(a.call_names) || "—")}</td>
        <td><code>${esc(endpoint)}</code>${testBadge}</td>
        <td class="nowrap">
          ${on ? `<div class="actions">
            <button class="btn sm" data-agent-test="${id}" ${a.enabled ? "" : "disabled"}>测试</button>
            <button class="btn sm" data-agent-edit="${id}">编辑</button>
            ${!a.builtin ? `<button class="btn sm danger" data-agent-del="${id}">删除</button>` : ""}
          </div>` : "—"}
        </td>
      </tr>`;
    }).join("") : `<tr><td colspan="6" class="empty">还没有接入智能体。</td></tr>`;

    el.innerHTML = `${bar}<div class="tablewrap"><table>
      <thead><tr><th>名称 / ID</th><th>类型</th><th>状态</th><th>呼名</th><th>接入地址</th><th>操作</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>`;
  });

  renderFlow();
}

function renderFlow() {
  const f = state.data.flow;
  const el = document.getElementById("flow");
  if (!f || !el) return;
  const pill = (text, kind) => `<span class="pill ${kind}">${esc(text)}</span>`;
  const steps = f.steps.map(s => `<div class="step"><b>${s.icon} ${esc(s.name)}</b><div class="v">${esc(s.value)}</div>
    <div class="sub">${esc(s.note)}</div></div>`).join(`<div class="arrow">→</div>`);
  const calls = f.calls.flatMap(c => c.names.length ? [pill(`${c.names.join("、")} → ${c.agent}`, "acc")] : [pill(`${c.agent}（没设呼名）`, "off")]);
  el.innerHTML = `
    <h2>一句话路由拓扑</h2>
    <div class="flow">${steps}</div>
    <div class="branches">
      <div class="card branch rule ${f.skills.length ? "" : "off"}"><h3>① 本机技能</h3><div class="sub">固定说法直接办；小米音箱不走这一层</div>
        <div class="targets">${f.skills.length ? f.skills.map(s => pill(s.name, "ok")).join("") : pill("没开", "off")}</div></div>
      <div class="card branch name"><h3>② 呼名路由</h3><div class="sub">喊 AI 的名字直接交给它，并记住当前会话</div>
        <div class="targets">${calls.join("") || pill("没有开启的 AI", "off")}</div></div>
      <div class="card branch front ${f.agent ? "" : "off"}"><h3>③ 默认智能体</h3><div class="sub">未呼名时兜底处理</div>
        <div class="targets">${f.agent ? pill(f.agent, "acc") : pill("默认对话模型", "off")}</div></div>
    </div>`;
}
