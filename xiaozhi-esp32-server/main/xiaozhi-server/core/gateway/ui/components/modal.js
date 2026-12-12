import { esc } from "../api.js";

let currentHandler = null;
let initialized = false;

function ensureRoot() {
  let root = document.getElementById("gw-modal-root");
  if (!root) {
    root = document.createElement("div");
    root.id = "gw-modal-root";
    root.className = "modal-backdrop";
    root.hidden = true;
    document.body.appendChild(root);
  }
  if (!initialized) {
    initialized = true;
    root.addEventListener("click", e => {
      if (e.target === root || e.target.closest("[data-modal-close]")) closeModal();
    });
    document.addEventListener("keydown", e => {
      if (e.key === "Escape" && !root.hidden) closeModal();
    });
    root.addEventListener("submit", async e => {
      const form = e.target.closest("#gw-modal-form");
      if (!form || !currentHandler) return;
      e.preventDefault();
      const ok = await currentHandler(form);
      if (ok !== false) closeModal();
    });
  }
  return root;
}

export function openModal({ title, bodyHtml, submitText = "保存", onSubmit }) {
  const root = ensureRoot();
  currentHandler = onSubmit;
  root.innerHTML = `<div class="modal" role="dialog" aria-modal="true">
    <div class="modal-head">
      <h3>${esc(title)}</h3>
      <button type="button" class="btn sm" data-modal-close>✕</button>
    </div>
    <form id="gw-modal-form">
      ${bodyHtml}
      <div class="modal-foot">
        <button type="button" class="btn" data-modal-close>取消</button>
        <button type="submit" class="btn primary">${esc(submitText)}</button>
      </div>
    </form>
  </div>`;
  root.hidden = false;
  const first = root.querySelector("input:not([disabled]):not([type=checkbox]), select");
  if (first) first.focus();
}

export function closeModal() {
  const root = document.getElementById("gw-modal-root");
  if (root) {
    root.hidden = true;
    root.innerHTML = "";
  }
  currentHandler = null;
}
