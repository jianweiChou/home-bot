import { act, canControl, esc, state, toast } from "../api.js";
import { openModal } from "../components/modal.js";

const testResults = {};

function openModelModal(model = null) {
  const isEdit = Boolean(model);
  openModal({
    title: isEdit ? `编辑模型 · ${model.title}` : "新增 OpenAI 兼容大模型",
    submitText: isEdit ? "保存修改" : "录入并保存",
    bodyHtml: `<div class="form">
      <label>模型 ID（英文标识）
        <input name="id" value="${esc(model?.id || "")}" ${isEdit ? "readonly" : ""} placeholder="如 deepseek-chat" required>
      </label>
      <label>显示名称
        <input name="title" value="${esc(model?.title || "")}" placeholder="如 DeepSeek V3">
      </label>
      <label style="grid-column:1 / -1">Base URL
        <input name="base_url" value="${esc(model?.base_url || "")}" placeholder="https://api.deepseek.com/v1" required>
      </label>
      <label style="grid-column:1 / -1">模型标识 (model)
        <input name="model_name" value="${esc(model?.model_name || "")}" placeholder="如 deepseek-chat" required>
      </label>
      <label style="grid-column:1 / -1">API Key
        <input name="api_key" type="password" autocomplete="off"
          placeholder="${model?.has_api_key ? "已设置（留空保持不变）" : "sk-..."}" ${model?.has_api_key ? "" : "required"}>
      </label>
    </div>`,
    onSubmit: async form => {
      const fd = new FormData(form);
      const id = String(fd.get("id") || "").trim();
      const base_url = String(fd.get("base_url") || "").trim();
      const model_name = String(fd.get("model_name") || "").trim();
      const api_key = String(fd.get("api_key") || "").trim();
      if (!id || !base_url || !model_name) {
        toast("请填写完整模型信息", true);
        return false;
      }
      if (!isEdit && !api_key) {
        toast("请填写 API Key", true);
        return false;
      }
      const res = await act("set_model", "", {
        id,
        title: String(fd.get("title") || "").trim() || id,
        base_url,
        model_name,
        api_key,
      });
      return Boolean(res);
    },
  });
}

export function initModels() {
  document.addEventListener("click", async e => {
    if (e.target.closest("button[data-model-new]")) {
      openModelModal(null);
      return;
    }
    const editBtn = e.target.closest("button[data-model-edit]");
    if (editBtn) {
      const m = (state.data?.settings?.models || []).find(x => x.id === editBtn.dataset.modelEdit);
      if (m) openModelModal(m);
      return;
    }
    const delBtn = e.target.closest("button[data-model-del]");
    if (delBtn) {
      const id = delBtn.dataset.modelDel;
      return act("delete_model", "", { id }, `删除模型 ${id}？`);
    }
    const testBtn = e.target.closest("button[data-model-test]");
    if (testBtn) {
      const id = testBtn.dataset.modelTest;
      testResults[id] = { state: "running", text: "测试中…" };
      renderModels();
      const res = await act("test_model", "", { id });
      testResults[id] = res
        ? { state: "ok", text: res.message }
        : { state: "bad", text: "连接失败" };
      renderModels();
    }
  });
}

export function renderModels() {
  const el = document.getElementById("models");
  if (!el || !state.data) return;
  const models = state.data.settings?.models || [];
  const on = canControl();

  const bar = `<div class="bar">
    <span class="sub">共 ${models.length} 个已纳管模型（可用于飞轮巡检等下拉选择）</span>
    ${on ? `<button class="btn primary" data-model-new="1">+ 新增模型</button>` : ""}
  </div>`;

  const rows = models.length ? models.map(m => {
    const id = esc(m.id);
    const src = m.source === "config"
      ? `<span class="pill">.config.yaml</span>`
      : m.source === "override"
        ? `<span class="pill acc">已覆盖</span>`
        : `<span class="pill acc">网关录入</span>`;
    const tr = testResults[m.id];
    const testBadge = tr
      ? `<div class="fix" style="color:${tr.state === "ok" ? "var(--ok)" : tr.state === "bad" ? "var(--bad)" : "var(--muted)"}">${esc(tr.text)}</div>`
      : "";
    return `<tr>
      <td>
        <div><b>${esc(m.title)}</b> ${m.is_default ? `<span class="pill ok">默认对话</span>` : ""}</div>
        <div class="fix"><code>${id}</code></div>
      </td>
      <td><code>${esc(m.model_name)}</code>${testBadge}</td>
      <td><code>${esc(m.base_url || "—")}</code></td>
      <td class="nowrap">${m.has_api_key ? `<span class="pill ok">已配置</span>` : `<span class="pill">未配置</span>`}</td>
      <td class="nowrap">${src}</td>
      <td class="nowrap">
        ${on ? `<div class="actions">
          <button class="btn sm" data-model-test="${id}">测试</button>
          <button class="btn sm" data-model-edit="${id}">编辑</button>
          ${m.source === "gateway" ? `<button class="btn sm danger" data-model-del="${id}">删除</button>` : ""}
        </div>` : "—"}
      </td>
    </tr>`;
  }).join("") : `<tr><td colspan="6" class="empty">还没有录入模型，点击右上角「+ 新增模型」添加。</td></tr>`;

  el.innerHTML = `${bar}<div class="tablewrap"><table>
    <thead><tr><th>名称 / ID</th><th>模型标识</th><th>Base URL</th><th>密钥</th><th>来源</th><th>操作</th></tr></thead>
    <tbody>${rows}</tbody>
  </table></div>`;
}
