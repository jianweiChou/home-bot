import { act, canControl, esc, joinWords, keepTyping, state, toast } from "../api.js";
import { closeModal, openModal } from "../components/modal.js";

const testResults = {};

function openAgentModal(agent = null) {
  const isEdit = Boolean(agent);
  if (isEdit && agent.kind === "builtin") {
    openModal({
      title: `编辑内置智能体 · ${agent.title}`,
      submitText: "保存呼名",
      bodyHtml: `<div class="form">
        <label style="grid-column:1 / -1">呼名（顿号或逗号隔开，可直接唤醒音箱）
          <input name="call_names" value="${esc(joinWords(agent.call_names))}" placeholder="如 小助手、管家">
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

  const models = state.data?.settings?.models || [];
  const initKind = isEdit ? (agent.kind === "llm" ? "llm" : "webhook") : (models.length ? "llm" : "webhook");
  const lockWebhook = Boolean(isEdit && agent.builtin);
  const defaultPrompt = "你是语音助手，请用简洁自然的中文口语直接回答，不要使用 Markdown 符号或长列表，适合语音朗读。";
  const modelOptions = models.length
    ? models.map(m => `<option value="${esc(m.id)}" ${(agent?.model_id || models[0]?.id) === m.id ? "selected" : ""}>${esc(m.title)} (${esc(m.model_name)})</option>`).join("")
    : `<option value="">暂无已配置模型</option>`;

  openModal({
    title: isEdit ? `编辑智能体 · ${agent.title}` : "新增智能体",
    submitText: isEdit ? "保存修改" : "新增并启用",
    bodyHtml: `<div class="form">
      <label class="check"><input name="enabled" type="checkbox" ${!isEdit || agent.enabled ? "checked" : ""}> 启用此智能体</label>
      <label class="check"><input name="continuous_chat" type="checkbox" ${agent?.continuous_chat ? "checked" : ""}> 开启连续对话（回答完自动继续聆听，10 秒无说话或喊「停停停/别说了」结束）</label>
      <label style="grid-column:1 / -1">智能体类型
        <select name="kind" ${lockWebhook ? "disabled" : ""}>
          <option value="llm" ${initKind === "llm" ? "selected" : ""}>大模型直连（从「模型」页选择）</option>
          <option value="webhook" ${initKind === "webhook" ? "selected" : ""}>Webhook / SSE（外部智能体服务）</option>
        </select>
      </label>

      <div data-agent-group="llm" style="display:contents">
        <label style="grid-column:1 / -1">选择大模型
          <select name="model_id" required>${modelOptions}</select>
          <span class="sub" style="margin-top:2px">没有需要的模型？<a href="#" data-go-models style="color:var(--acc)">去「模型」页新增</a></span>
        </label>
        <label style="grid-column:1 / -1">呼名（可选，顿号/逗号隔开，如 豆包、DeepSeek）
          <input name="llm_call_names" value="${esc(joinWords(agent?.call_names))}" placeholder="留空则通过顶部「默认路由」调用">
        </label>
        <label class="check">
          <input name="disable_thinking" type="checkbox" ${agent?.disable_thinking !== false ? "checked" : ""}>
          关闭慢思考模式（建议语音开启，可把首字延迟从 6–8 秒降到约 1 秒）
        </label>
        <details style="grid-column:1 / -1;margin-top:4px" ${isEdit ? "open" : ""}>
          <summary style="cursor:pointer;color:var(--muted);font-size:12.5px">更多选项（人设、名称、上下文轮数、超时）</summary>
          <div class="form" style="margin-top:8px">
            <label>显示名称（默认同模型名）
              <input name="llm_title" value="${esc(agent?.title || "")}" placeholder="默认使用所选模型名称">
            </label>
            <label>智能体 ID（默认自动生成）
              <input name="llm_id" value="${esc(agent?.id || "")}" ${isEdit ? "readonly" : ""} placeholder="留空自动生成">
            </label>
            <label>多轮上下文（轮数）
              <input name="history_turns" type="number" min="0" max="20" step="1" value="${esc(agent?.history_turns ?? 6)}">
            </label>
            <label>超时（秒）
              <input name="llm_timeout_seconds" type="number" min="1" max="120" step="1" value="${esc(agent?.timeout_seconds ?? 30)}">
            </label>
            <label style="grid-column:1 / -1">角色人设（可选，System Prompt）
              <textarea name="system_prompt" rows="3" placeholder="${esc(defaultPrompt)}">${esc(agent?.system_prompt ?? defaultPrompt)}</textarea>
            </label>
          </div>
        </details>
      </div>

      <div data-agent-group="webhook" style="display:contents">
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
      </div>
    </div>`,
    onSubmit: async form => {
      const fd = new FormData(form);
      const kind = lockWebhook ? "webhook" : String(form.querySelector("select[name=kind]")?.value || "webhook");
      const enabled = form.querySelector("input[name=enabled]").checked;
      const continuous_chat = Boolean(form.querySelector("input[name=continuous_chat]")?.checked);
      if (kind === "llm") {
        const model_id = String(fd.get("model_id") || "").trim();
        if (!model_id) {
          toast("请先在「模型」页添加并选择一个大模型", true);
          return false;
        }
        const res = await act("set_agent", "", {
          id: String(fd.get("llm_id") || "").trim(),
          kind: "llm",
          model_id,
          title: String(fd.get("llm_title") || "").trim(),
          enabled,
          continuous_chat,
          history_turns: Number(fd.get("history_turns") ?? 6),
          timeout_seconds: Number(fd.get("llm_timeout_seconds") || 30),
          disable_thinking: Boolean(form.querySelector('input[name=disable_thinking]')?.checked),
          system_prompt: String(fd.get("system_prompt") || "").trim(),
          call_names: String(fd.get("llm_call_names") || "").trim(),
        });
        return Boolean(res);
      }
      const id = String(fd.get("id") || "").trim();
      const webhook_url = String(fd.get("webhook_url") || "").trim();
      if (!id || !webhook_url) {
        toast("请填写智能体 ID 和 Webhook 地址", true);
        return false;
      }
      const res = await act("set_agent", "", {
        id,
        kind: "webhook",
        title: String(fd.get("title") || "").trim() || id,
        enabled,
        continuous_chat,
        webhook_url,
        webhook_secret: String(fd.get("webhook_secret") || "").trim(),
        device_name: String(fd.get("device_name") || "").trim(),
        timeout_seconds: Number(fd.get("timeout_seconds") || 15),
        call_names: String(fd.get("call_names") || "").trim(),
      });
      return Boolean(res);
    },
  });

  const modalForm = document.getElementById("gw-modal-form");
  const kindSel = modalForm?.querySelector("select[name=kind]");
  const syncGroups = () => {
    const k = lockWebhook ? "webhook" : (kindSel?.value || "webhook");
    modalForm?.querySelectorAll("[data-agent-group]").forEach(group => {
      const active = group.dataset.agentGroup === k;
      group.style.display = active ? "contents" : "none";
      group.querySelectorAll("input, select, textarea").forEach(el => {
        el.disabled = !active;
      });
    });
  };
  syncGroups();
  kindSel?.addEventListener("change", syncGroups);
  modalForm?.querySelector("[data-go-models]")?.addEventListener("click", e => {
    e.preventDefault();
    closeModal();
    document.querySelector('#nav [data-go="models"]')?.click();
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
      const kindBadge = a.kind === "llm"
        ? `<span class="pill ok">大模型</span>`
        : a.kind === "builtin"
          ? `<span class="pill">内置</span>`
          : `<span class="pill acc">Webhook / SSE</span>`;
      const endpoint = a.kind === "llm"
        ? `模型: ${a.model_title || a.model_id || "未选模型"} · ${a.disable_thinking === false ? "思考模式" : "快速直答"} · ${a.history_turns ?? 6} 轮 · ${a.timeout_seconds ?? 30}s`
        : a.kind === "builtin"
          ? "内置"
          : `${a.webhook_url || "未填地址"} · ${a.timeout_seconds ?? 15}s`;
      return `<tr>
        <td>
          <div><b>${esc(a.title)}</b> ${def === a.id ? `<span class="pill ok">默认</span>` : ""}</div>
          <div class="fix"><code>${id}</code></div>
        </td>
        <td class="nowrap">${kindBadge}</td>
        <td class="nowrap"><span class="pill ${a.enabled ? "ok" : ""}">${a.enabled ? "已开启" : "已关闭"}</span>${a.continuous_chat ? ` <span class="pill acc">连续对话</span>` : ""}</td>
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
