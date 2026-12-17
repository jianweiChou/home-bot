import {
  act, ago, built, canControl, clock, esc, joinWords, keepTyping, kv, mb, state, toast,
} from "../api.js";
import { openModal } from "../components/modal.js";

const SIGNAL = { strong: "强", medium: "中", weak: "弱" };
const PLAY = { idle: "没在放", playing: "在放", paused: "暂停" };
const INSTALL_STEPS = ["连接音箱", "看音箱的型号和版本", "写入 Client 和开机脚本", "核对", "启动"];

const slider = (label, action, dev, value, off) => `<label>${label}</label>
  <input type="range" min="0" max="100" value="${value ?? 50}" data-act="${action}" data-dev="${esc(dev || "")}" ${off ? "disabled" : ""}>
  <output>${value ?? "—"}</output>`;

const infoTip = text => `<span class="info-tip" tabindex="0" aria-label="${esc(text)}">i<span class="tip-box">${esc(text)}</span></span>`;

let uploadFor = "";

function openVoicePackModal(pack = null) {
  const isEdit = Boolean(pack);
  const engine = pack?.engine || "doubao_v3";
  openModal({
    title: isEdit ? `编辑语音包 · ${pack.label}` : "新增自定义语音包",
    submitText: isEdit ? "保存修改" : "录入并保存",
    bodyHtml: `<div class="form">
      <label>语音包 ID（英文标识）
        <input name="id" value="${esc(pack?.id || "")}" ${isEdit ? "readonly" : ""} placeholder="如 doubao_taoyao" required>
      </label>
      <label>显示名称
        <input name="label" value="${esc(pack?.label || "")}" placeholder="如 豆包 3.0 · 桃夭女声" required>
      </label>
      <label>TTS 引擎
        <select name="engine" id="vp-engine">
          <option value="doubao_v3" ${engine === "doubao_v3" ? "selected" : ""}>豆包语音合成 3.0（新版 API Key）</option>
          <option value="huoshan_double_stream" ${engine === "huoshan_double_stream" ? "selected" : ""}>火山双向流式（旧版 APP ID）</option>
          <option value="edge" ${engine === "edge" ? "selected" : ""}>微软 EdgeTTS</option>
          <option value="macos_say" ${engine === "macos_say" ? "selected" : ""}>Mac 本地离线</option>
        </select>
      </label>
      <label>音色 ID（voice_id）
        <input name="voice" value="${esc(pack?.voice || "")}" placeholder="如 zh_female_vv_uranus_bigtts" required>
      </label>
      <div data-vp-group="doubao_v3" style="display:contents">
        <label>模型 ID（model_id）
          <input name="model_id" value="${esc(pack?.model_id || "doubao-seed-tts-3.0")}" placeholder="doubao-seed-tts-3.0">
        </label>
        <label>API Key（X-Api-Key）
          <input name="api_key" type="password" autocomplete="off"
            placeholder="${pack?.has_api_key ? `已设置 (${esc(pack.api_key_masked)})，留空保持不变` : "填写火山豆包控制台 API Key"}">
        </label>
        <label style="grid-column:1 / -1">接口地址（可选，默认北京节点）
          <input name="endpoint" value="${esc(pack?.endpoint || "")}" placeholder="https://voice.cn-beijing.volces.com/api/v3/text-to-speech/{voice_id}/streaming">
        </label>
      </div>
      <div data-vp-group="huoshan_double_stream" style="display:contents">
        <label>APP ID
          <input name="app_id" value="${esc(pack?.app_id || "")}" placeholder="如 6684251281">
        </label>
        <label>Access Token
          <input name="access_token" type="password" autocomplete="off"
            placeholder="${pack?.has_access_token ? `已设置 (${esc(pack.access_token_masked)})，留空保持不变` : "填写 Access Token"}">
        </label>
        <label>Resource ID
          <input name="resource_id" value="${esc(pack?.resource_id || "volc.service_type.10029")}" placeholder="volc.service_type.10029">
        </label>
        <label>WebSocket 地址
          <input name="ws_url" value="${esc(pack?.ws_url || "wss://openspeech.bytedance.com/api/v3/tts/bidirection")}">
        </label>
      </div>
    </div>`,
    onSubmit: async form => {
      const fd = new FormData(form);
      const id = String(fd.get("id") || "").trim();
      const eng = String(fd.get("engine") || "doubao_v3").trim();
      const voice = String(fd.get("voice") || "").trim();
      if (!id || !voice) {
        toast("请填写语音包 ID 和音色 ID", true);
        return false;
      }
      const payload = {
        id,
        label: String(fd.get("label") || "").trim() || id,
        engine: eng,
        voice,
        model_id: String(fd.get("model_id") || "").trim(),
        api_key: String(fd.get("api_key") || "").trim(),
        endpoint: String(fd.get("endpoint") || "").trim(),
        app_id: String(fd.get("app_id") || "").trim(),
        access_token: String(fd.get("access_token") || "").trim(),
        resource_id: String(fd.get("resource_id") || "").trim(),
        ws_url: String(fd.get("ws_url") || "").trim(),
      };
      const res = await act("set_voice_pack", "", payload);
      return Boolean(res);
    },
  });
  const syncGroups = () => {
    const sel = document.getElementById("vp-engine")?.value || engine;
    document.querySelectorAll("[data-vp-group]").forEach(el => {
      el.style.display = el.dataset.vpGroup === sel ? "contents" : "none";
    });
  };
  syncGroups();
  document.getElementById("vp-engine")?.addEventListener("change", syncGroups);
}

export function initDevices() {
  document.addEventListener("change", e => {
    if (e.target.id === "tts-preset") {
      const custom = document.getElementById("tts-custom");
      if (custom && e.target.value) custom.value = e.target.value;
      return;
    }
    if (e.target.id === "mac-out-sel" && e.target.value) {
      act("mac_audio_output", "", { target: e.target.value });
      return;
    }
    if (e.target.dataset.abLatency) {
      const key = e.target.dataset.abKey || "";
      const preset = (state.data?.audio_bridge?.latency_presets || []).find(p => p.id === e.target.value);
      if (preset && preset.prebuffer_ms != null) {
        const preEl = document.getElementById(`ab-pre-${key}`);
        const bufEl = document.getElementById(`ab-buf-${key}`);
        const maxEl = document.getElementById(`ab-max-${key}`);
        if (preEl) preEl.value = String(preset.prebuffer_ms);
        if (bufEl) bufEl.value = String(preset.buffer_ms);
        if (maxEl) maxEl.value = String(preset.max_buffer_ms);
      }
      if (e.target.dataset.abRunning === "1") {
        const dev = e.target.dataset.dev || "";
        const srcEl = document.getElementById(e.target.dataset.src || "");
        act("speaker_audio_start", dev, {
          source: srcEl ? srcEl.value : "",
          latency: e.target.value,
        });
      }
    }
  });

  document.addEventListener("click", e => {
    const macOutBtn = e.target.closest("button[data-mac-out]");
    if (macOutBtn) {
      const target = macOutBtn.dataset.macOut || document.getElementById("mac-out-sel")?.value || "";
      return act("mac_audio_output", "", { target });
    }
    const abStart = e.target.closest("button[data-ab-start]");
    if (abStart) {
      const k = abStart.dataset.abKey || "";
      const srcEl = document.getElementById(`ab-src-${k}`);
      const latEl = document.getElementById(`ab-lat-${k}`);
      const preEl = document.getElementById(`ab-pre-${k}`);
      const bufEl = document.getElementById(`ab-buf-${k}`);
      const maxEl = document.getElementById(`ab-max-${k}`);
      const dlyEl = document.getElementById(`ab-dly-${k}`);
      const swEl = document.getElementById(`ab-sw-${k}`);
      return act("speaker_audio_start", abStart.dataset.dev || "", {
        source: srcEl ? srcEl.value : "",
        latency: latEl ? latEl.value : "",
        prebuffer_ms: preEl ? Number(preEl.value) : undefined,
        buffer_ms: bufEl ? Number(bufEl.value) : undefined,
        max_buffer_ms: maxEl ? Number(maxEl.value) : undefined,
        extra_delay_ms: dlyEl ? Number(dlyEl.value) : undefined,
        auto_switch_output: swEl ? Boolean(swEl.checked) : undefined,
      });
    }
    const abSave = e.target.closest("button[data-ab-save]");
    if (abSave) {
      const k = abSave.dataset.abKey || "";
      const srcEl = document.getElementById(`ab-src-${k}`);
      const latEl = document.getElementById(`ab-lat-${k}`);
      const preEl = document.getElementById(`ab-pre-${k}`);
      const bufEl = document.getElementById(`ab-buf-${k}`);
      const maxEl = document.getElementById(`ab-max-${k}`);
      const dlyEl = document.getElementById(`ab-dly-${k}`);
      const swEl = document.getElementById(`ab-sw-${k}`);
      return act("set_audio_bridge_settings", "", {
        source: srcEl ? srcEl.value : "",
        latency_mode: latEl ? latEl.value : "low",
        prebuffer_ms: Number(preEl?.value ?? 50),
        buffer_ms: Number(bufEl?.value ?? 50),
        max_buffer_ms: Number(maxEl?.value ?? 120),
        extra_delay_ms: Number(dlyEl?.value ?? 0),
        auto_switch_output: swEl ? Boolean(swEl.checked) : true,
      });
    }
    if (e.target.closest("button[data-vp-new]")) {
      openVoicePackModal(null);
      return;
    }
    const vpEdit = e.target.closest("button[data-vp-edit]");
    if (vpEdit) {
      const pack = (state.data?.settings?.voice_packs || []).find(x => x.id === vpEdit.dataset.vpEdit);
      if (pack) openVoicePackModal(pack);
      return;
    }
    const vpDel = e.target.closest("button[data-vp-del]");
    if (vpDel) {
      return act("delete_voice_pack", "", { id: vpDel.dataset.vpDel }, `删除语音包 ${vpDel.dataset.vpDel}？`);
    }
    const vpUse = e.target.closest("button[data-vp-use]");
    if (vpUse) {
      return act("set_tts_voice", "", { voice: `pack:${vpUse.dataset.vpUse}` });
    }
    const ttsSave = e.target.closest("button[data-tts-save]");
    if (ttsSave) {
      const voice = (document.getElementById("tts-custom")?.value || document.getElementById("tts-preset")?.value || "").trim();
      return act("set_tts_voice", "", { voice });
    }
    const ttsPreview = e.target.closest("button[data-tts-preview]");
    if (ttsPreview) {
      const voice = (document.getElementById("tts-custom")?.value || document.getElementById("tts-preset")?.value || "").trim();
      return act("preview_tts_voice", "", { voice });
    }
    const up = e.target.closest("button[data-upload]");
    if (up) {
      uploadFor = up.dataset.dev;
      document.getElementById("fw-file").click();
      return;
    }
    const fl = e.target.closest("button[data-flash]");
    if (fl) {
      if (fl.dataset.flash === "cancel") return act("speaker_flash_cancel", "", {});
      const version = document.getElementById("fl-version").value.trim();
      const picked = document.querySelector("input[name=fl-slot]:checked")?.value;
      const slot = picked ? { slot: Number(picked) } : {};
      if (fl.dataset.flash === "dry") {
        if (!version) return toast("先填音箱现在的版本", true);
        return act("speaker_flash_start", "", { version, dry_run: true, ...slot },
          "只读试一次？做镜像、接住刷机模式、备份、选边，到这里就停，不写音箱；不用填密码。");
      }
      const pw = document.getElementById("fl-pw");
      const pw2 = document.getElementById("fl-pw2");
      if (!version) return toast("先填音箱现在的版本", true);
      if (!pw.value) return toast("先填要设的 root 密码", true);
      if (pw.value !== pw2.value) return toast("两次密码不一样", true);
      if (!document.getElementById("fl-risk").checked) return toast("先勾选「我知道刷机有变砖的可能」", true);
      const value = { version, password: pw.value, confirm: true, ...slot };
      if (document.getElementById("fl-delay").checked) value.bootdelay = 15;
      pw.value = pw2.value = "";
      act("speaker_flash_start", "", value, `开始给音箱刷 ${version} 的补丁固件${picked ? `，写 ${picked} 号` : ""}？做好镜像后会提示你拔电再插。`);
      return;
    }
    const sp = e.target.closest("button[data-setup]");
    if (sp) {
      const host = document.getElementById("sp-host").value.trim();
      if (!host) return toast("先填音箱 IP", true);
      if (sp.dataset.setup === "forget") {
        return act("speaker_forget_key", "", { host }, `忘记 ${host} 的旧 SSH 指纹？只有音箱重新刷过机时才这样做。`);
      }
      const pw = document.getElementById("sp-pw");
      const password = pw.value;
      const server = document.getElementById("sp-server").value.trim();
      pw.value = "";
      if (sp.dataset.setup === "set_server") {
        return act("speaker_set_server_ssh", "", { host, password, server },
          `仅修改 ${host} 的 Client 推送地址为 ${server || "默认地址"}？Client 会重启一次。`);
      }
      act("speaker_install", "", { host, password, server },
        `给 ${host} 装 Client？已经在跑的 Client 会重启一次。`);
    }
  });

  document.getElementById("fw-file").addEventListener("change", e => {
    const file = e.target.files && e.target.files[0];
    e.target.value = "";
    if (file) uploadFirmware(uploadFor, file);
  });
}

async function uploadFirmware(device, file, force = false) {
  toast(`正在上传 ${file.name}（${mb(file.size)}）……`);
  try {
    const response = await fetch(`/gateway/api/firmware?device=${encodeURIComponent(device)}${force ? "&force=1" : ""}`, {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream", "X-Gateway-Token": state.token },
      body: file,
    });
    const result = await response.json().catch(() => ({ error: "后端没有回应" }));
    if (response.status === 409 && result.confirm) {
      if (confirm(result.confirm)) return uploadFirmware(device, file, true);
      return;
    }
    if (!response.ok) throw new Error(result.error || response.status);
    toast(`收下了：${result.version}（${result.built} 编译）。` + (result.newer
      ? "这个型号的板子下次开机会自己更新；板子醒着时也可以点「立即更新」。"
      : "不比板子上的新，开机不会自动装，要装就点「立即更新」。"));
  } catch (e) { toast(e.message, true); }
  state.onRefresh?.();
}

export function renderMusic() {
  const m = state.data.music || {};
  const ab = state.data.audio_bridge || {};
  const outDevs = ab.output_devices || [];
  const defOut = ab.default_output;
  const on = canControl();
  const now = m.title ? `${esc(m.artist)}的${esc(m.title)}` : "没有在放歌";
  const pill = { playing: `<span class="pill ok">正在放</span>`, paused: `<span class="pill">已暂停</span>` }[m.state] || "";
  const outOpts = outDevs.map(d =>
    `<option value="${esc(d.uid)}" ${d.default ? "selected" : ""}>${esc(d.name)}${d.default ? "（当前输出）" : ""}</option>`
  ).join("");
  const el = document.getElementById("music");
  keepTyping(el, () => {
    el.innerHTML = `<h3>点歌与声音输出（这台 Mac）</h3>
      <div class="sub">歌在这台 Mac 上放，板子待机也能控制；可在下方直接切换 Mac 系统的默认音频输出设备。</div>
      <dl class="kv">
        <dt>正在放</dt><dd>${now} ${pill}</dd>
        ${defOut ? `<dt>当前输出</dt><dd><b>${esc(defOut.name)}</b></dd>` : ""}
      </dl>
      ${on ? `<div class="btns">
        <button class="btn" data-act="music_previous">⏮ 上一首</button>
        ${m.state === "paused" ? `<button class="btn" data-act="music_resume">▶ 继续</button>`
          : `<button class="btn" data-act="music_pause" ${m.state === "playing" ? "" : "disabled"}>⏸ 暂停</button>`}
        <button class="btn" data-act="music_next" ${m.title ? "" : "disabled"}>下一首 ⏭</button>
        <button class="btn" data-act="music_stop" ${m.title ? "" : "disabled"}>⏹ 停止</button></div>
      <div class="ctl">${slider("电脑音量", "mac_volume", "", m.mac_volume)}</div>
      ${outDevs.length ? `<div class="say" style="margin-top:8px;flex-wrap:wrap;gap:8px">
        <select id="mac-out-sel" data-keep style="flex:1;min-width:180px;padding:5px 10px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--text);font:inherit">${outOpts}</select>
        <button class="btn" data-mac-out="">切换系统输出</button>
      </div>` : ""}` : ""}`;
  });
}

function speakerWakeEditor() {
  const st = state.data.settings || {};
  return `<h4>唤醒词</h4>
    <div class="say"><input id="wake-speaker" data-keep value="${esc(joinWords(st.speaker_wake_words))}" placeholder="比如：拉布布、茉莉">
      <button class="btn" data-act="set_speaker_wake_words" data-from="wake-speaker">保存</button></div>
    <p class="note">几个词用顿号或逗号隔开，最多 10 个；改完马上生效，不用重启。「智能体」页里每个 AI 的呼名也能直接唤醒音箱。
      ${st.skipped && st.skipped.length ? `<b>唤醒词模型认不了：${esc(joinWords(st.skipped))}</b>，音箱不会被它们唤醒。` : ""}</p>`;
}

function audioBridgeSection(b, off) {
  const ab = state.data.audio_bridge || {};
  const devices = ab.devices || [];
  const activeHere = Boolean(ab.running && (!ab.device_id || ab.device_id.toLowerCase().endsWith(String(b.id || "").toLowerCase())));
  const dev = esc(b.id);
  const key = dev.replace(/\W/g, "");
  const selId = "ab-src-" + key;
  const latId = "ab-lat-" + key;
  const preId = "ab-pre-" + key;
  const bufId = "ab-buf-" + key;
  const maxId = "ab-max-" + key;
  const dlyId = "ab-dly-" + key;
  const swId = "ab-sw-" + key;
  const curLat = ab.latency_mode || "low";
  const preMs = ab.prebuffer_ms ?? 50;
  const bufMs = ab.buffer_ms ?? 50;
  const maxMs = ab.max_buffer_ms ?? 120;
  const dlyMs = ab.extra_delay_ms ?? 0;
  const autoSw = ab.auto_switch_output !== false;
  const presets = ab.latency_presets || [
    { id: "low", label: "看视频低延迟（约 120 ms）", prebuffer_ms: 50, buffer_ms: 50, max_buffer_ms: 120 },
    { id: "balanced", label: "均衡模式（约 180 ms）", prebuffer_ms: 80, buffer_ms: 90, max_buffer_ms: 180 },
    { id: "stable", label: "抗抖动听歌（约 340 ms）", prebuffer_ms: 140, buffer_ms: 200, max_buffer_ms: 320 },
    { id: "custom", label: "自定义参数" },
  ];
  const badge = activeHere
    ? (ab.paused
        ? `<span class="pill warn">${ab.native_busy ? "小爱语音让路暂停中" : "语音让路暂停中"}</span>`
        : ab.peer_connected
      ? (ab.nonzero_frames > 0
          ? `<span class="pill ok">推流中 · ${ab.frames_sent || 0} 帧（有声）</span>`
          : `<span class="pill warn">推流中 · ${ab.frames_sent || 0} 帧（全静音）</span>`)
      : `<span class="pill warn">等待音箱 UDP 连入（端口 ${ab.udp_port || 4400}）</span>`)
    : `<span class="pill">未开启</span>`;
  const opts = devices.length
    ? devices.map(d => `<option value="${esc(d.index)}" ${ab.source_index === d.index || (!ab.source_index && d.virtual) ? "selected" : ""}>${esc(d.name)}${d.virtual ? "（推荐虚拟声卡）" : ""}</option>`).join("")
    : `<option value="">未检测到虚拟声卡（请先安装 BlackHole 2ch）</option>`;
  const latOpts = presets.map(p => `<option value="${esc(p.id)}" ${curLat === p.id ? "selected" : ""}>${esc(p.label)}</option>`).join("");
  const defOutName = ab.default_output?.name ? `当前 Mac 输出：<b>${esc(ab.default_output.name)}</b>。` : "";
  const hint = !ab.ffmpeg_ok
    ? "本机未找到 ffmpeg，请先安装。"
    : !ab.blackhole_ok
      ? "未检测到 BlackHole 虚拟声卡：请在 Mac 上运行 brew install --cask blackhole-2ch 后，将 Mac 系统输出切到 BlackHole / 多输出设备。"
      : `${defOutName}若声音比画面<b>慢</b>，实时全局推流无法对未播放音频做“负数提前”，请把「预热 / ALSA 缓冲」往下调（最低可试 30+40 ms）或仅在本地播放器（如 IINA/mpv）设负偏移；若声音比画面<b>快</b>，可调高「额外正延时 (+ms)」。`;
  return `<h4>无线音频推流（替代连接器 · 阶段 1） ${badge}</h4>
    <div class="say" style="flex-wrap:wrap;gap:8px">
      <select id="${selId}" data-keep ${off || !devices.length ? "disabled" : ""} style="flex:1;min-width:150px;padding:5px 10px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--text);font:inherit">${opts}</select>
      <select id="${latId}" data-keep data-ab-latency="1" data-ab-key="${key}" data-ab-running="${activeHere ? "1" : "0"}" data-dev="${dev}" data-src="${selId}" ${off ? "disabled" : ""} style="padding:5px 10px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--text);font:inherit">${latOpts}</select>
      ${activeHere
        ? `<button class="btn danger" data-act="speaker_audio_stop" data-dev="${dev}" ${off}>停止推流</button>`
        : `<button class="btn primary" data-ab-start="1" data-ab-key="${key}" data-dev="${dev}" ${off || !devices.length ? "disabled" : ""}>开始无线推流</button>`}
    </div>
    <div class="form" style="margin-top:8px">
      <label><span class="lbl-row">预热缓冲 (20–300 ms) ${infoTip("音箱开播前先积攒多少毫秒音频再出声。数值越小延迟越低，但 Wi-Fi 突发抖动超过此值时容易断音或出现杂音；看视频建议 40–60 ms，弱网听歌可设 120–150 ms。")}</span><input id="${preId}" type="number" min="20" max="300" step="10" data-keep value="${preMs}"></label>
      <label><span class="lbl-row">音箱 ALSA 缓冲 (30–300 ms) ${infoTip("音箱底层播放器 aplay 的硬件缓冲大小。数值越大越不容易出现 underrun 滋啦杂音，但会直接叠加到总延迟上；看视频建议 40–60 ms，听歌可设 150–200 ms。")}</span><input id="${bufId}" type="number" min="30" max="300" step="10" data-keep value="${bufMs}"></label>
      <label><span class="lbl-row">最大缓存上限 (60–500 ms) ${infoTip("音箱抖动队列最多允许积压的毫秒数。网络卡顿恢复后若积压超过此上限，会主动丢弃最旧的帧以防止延迟越拖越大（需至少比预热缓冲大 30 ms）。")}</span><input id="${maxId}" type="number" min="60" max="500" step="10" data-keep value="${maxMs}"></label>
      <label><span class="lbl-row">额外正延时 (0–500 ms) ${infoTip("在 Mac 发送端人为把声音往后推迟的毫秒数。仅用于“声音比电视画面快”时对齐口型；若声音比画面慢，无法设为负数，请调低左侧「预热缓冲」和「ALSA 缓冲」。")}</span><input id="${dlyId}" type="number" min="0" max="500" step="10" data-keep value="${dlyMs}"></label>
    </div>
    <div class="btns" style="align-items:center;justify-content:space-between;flex-wrap:wrap">
      <label style="display:flex;align-items:center;gap:6px;font-size:.9rem;margin:0">
        <input id="${swId}" type="checkbox" data-keep ${autoSw ? "checked" : ""}>
        推流时自动切到 BlackHole，停止后自动切回原设备
      </label>
      <button class="btn" data-ab-save="1" data-ab-key="${key}">保存缓冲与延时设置</button>
    </div>
    ${ab.last_error ? `<p class="note" style="color:var(--bad)">${esc(ab.last_error)}</p>` : `<p class="note">${hint}</p>`}`;
}

function speakerControls(b, s) {
  if (!canControl()) return "";
  const off = !b.online ? "disabled" : "";
  const dev = esc(b.id);
  const box = "say-" + dev.replace(/\W/g, "");
  return `<h4>控制${b.online ? "" : "（音箱没连着后端）"}</h4>
    <div class="ctl">${slider("音箱音量", "speaker_volume", b.id, s.volume, !b.online)}</div>
    <div class="btns">
      ${s.play === "playing" ? `<button class="btn" data-act="speaker_pause" data-dev="${dev}" ${off}>⏸ 暂停</button>`
        : `<button class="btn" data-act="speaker_play" data-dev="${dev}" ${off}>▶ 继续播放</button>`}
      <button class="btn danger" data-act="speaker_stop_xiaoai" data-dev="${dev}" ${off}>打断小爱</button>
    </div>
    <div class="say"><input id="${box}" data-keep maxlength="100" placeholder="让音箱说一句话（最多 100 字），回车发送" ${off}>
      <button class="btn" data-act="speaker_say" data-dev="${dev}" data-from="${box}" ${off}>说</button></div>
    ${audioBridgeSection(b, off)}
    <h4>推送地址（server.txt）</h4>
    <div class="say"><input id="srv-${dev.replace(/\W/g, "")}" data-keep value="${esc(s?.server || state.data.speaker_setup?.server || "")}" placeholder="ws://这台电脑的局域网 IP:4399" ${off}>
      <button class="btn" data-act="speaker_set_server" data-dev="${dev}" data-from="srv-${dev.replace(/\W/g, "")}"
        data-ask="把音箱的推送地址改为新地址并重启 Client？如果填了其他后端地址，音箱会切到新后端。" ${off}>修改推送地址</button></div>
    ${speakerWakeEditor()}`;
}

function removeBoardBtn(b) {
  if (!canControl() || b.online) return "";
  const dev = esc(b.id), name = esc(b.name);
  return `<div class="btns"><button class="btn danger" data-act="delete_board" data-dev="${dev}"
    data-ask="移除离线设备「${name}」(${dev}) 的记录？仅清理列表记录，设备下次连接会自动重新出现。">移除记录</button></div>`;
}

function speakerCard(b, head) {
  const s = (b.info || {}).speaker;
  const where = b.online ? "连着后端（4399 端口）" : "没连上后端：音箱关机、断网，或者 Client 没在跑";
  if (!s) {
    return `<div class="card device ${b.online ? "" : "off"}">${head}
      <p class="note">小米音箱直接接进后端，${where}。${b.online ? "连上后几秒钟内会读到设备信息。" : ""}</p>
      ${removeBoardBtn(b)}</div>`;
  }
  return `<div class="card device ${b.online ? "" : "off"}">${head}
    <div class="cols">
      <div><h4>设备</h4>${kv([["型号", esc(s.model || s.hardware) || null], ["序列号", esc(s.sn) || null],
        ["MAC", esc(s.mac) || null], ["IP", esc(b.ip) || null]])}</div>
      <div><h4>系统</h4>${kv([["版本", esc(s.rom) || null], ["渠道", esc(s.channel) || null],
        ["启动分区", esc(s.boot) || null]])}</div>
      <div><h4>声音</h4>${kv([["音量", s.volume], ["播放", PLAY[s.play] || null]])}</div>
      <div><h4>唤醒</h4>${kv([["唤醒词", esc(b.wake) || null], ["交给", esc(b.agent) || null]])}</div>
    </div>
    ${speakerControls(b, s)}${removeBoardBtn(b)}
    <p class="note">小米音箱直接接进后端，${where}；每 15 秒读一次。
      ${b.online ? "" : "下面是上次读到的，"}读取于 ${clock(s.read_at)}（${ago(s.read_at)}前）。</p>
  </div>`;
}

function boardControls(b, i) {
  if (!canControl()) return "";
  const off = !b.online;
  const tools = new Set((i?.tools || []).map(t => t.name));
  return `<h4>设置${off ? "（板子待机中：唤醒后再改）" : ""}</h4>
    <div class="ctl">${slider("板子音量", "volume", b.id, i?.volume, off)}${slider("屏幕亮度", "brightness", b.id, i?.brightness, off)}</div>
    <div class="btns">
      <button class="btn danger" data-act="reboot" data-dev="${esc(b.id)}" data-ask="重启${esc(b.name)}？重启后十几秒会自己连回来。" ${off ? "disabled" : ""}>重启板子</button>
      ${tools.has("self.system.reconfigure_wifi") ? `<button class="btn danger" data-act="wifi_config" data-dev="${esc(b.id)}"
        data-ask="让${esc(b.name)}进入配网模式？板子会断开 WiFi，要用手机连它的配网热点重新选 WiFi。" ${off ? "disabled" : ""}>WiFi 配网</button>` : ""}
    </div>
    ${tools.has("self.assets.set_download_url") ? `<h4>唤醒词</h4>
    <div class="say"><input id="wake-${esc(b.id).replace(/\W/g, "")}" data-keep value="${esc(b.wake || "")}" placeholder="中文，2–8 个字，比如 你好宗主" ${off ? "disabled" : ""}>
      <button class="btn danger" data-act="board_wake_word" data-dev="${esc(b.id)}" data-from="wake-${esc(b.id).replace(/\W/g, "")}"
        data-ask="改${esc(b.name)}的唤醒词？板子会重启，开机下载约 4–5 MB 的资源包，下载时不要断电。" ${off ? "disabled" : ""}>保存并重启</button></div>
    <p class="note">${b.wake_pending ? `<b>「${esc(b.wake)}」已发给板子，等它重启、下载资源包后生效</b>（屏幕上有进度）；用新唤醒词叫醒一次后这行提示消失。`
      : "只能是中文（2–8 个字，4–6 个字最好）。板子重启、下载资源包后生效，不用刷固件。"}</p>` : ""}`;
}

function robotBlock(b) {
  if (!canControl() || !(b.info?.tools || []).some(t => t.name === "self.robot.calibrate")) return "";
  const r = b.robot, dev = esc(b.id), off = b.online ? "" : "disabled";
  const btn = (step, label, pan, tilt, cls) => `<button class="btn ${cls || ""}" data-act="robot_calibrate" data-dev="${dev}"
    data-robot="${step}" data-pan="${pan || 0}" data-tilt="${tilt || 0}" ${off}>${label}</button>`;
  const calib = r?.mode === "calibrate";
  const now = !r ? "还没读：点「读取状态」或「进入校准」"
    : `${calib ? "校准中" : "正常运行"}${r.stopped ? " · <b>急停中</b>" : ""}：水平 ${r.pan}°、俯仰 ${r.tilt}°；`
      + `中位 ${r.pan_center}°/${r.tilt_center}°（${r.calibrated ? "保存过" : "默认，没保存过"}）`;
  const sensors = r ? kv([["摸头", `开机以来 ${r.touches} 次${r.touch ? "，现在摸着" : ""}`],
    ["红外", `左 ${r.ir_left ? "遮住" : "空"} · 右 ${r.ir_right ? "遮住" : "空"}`]]) : "";
  return `<h4>舵机校准${b.online ? "" : "（板子待机中：唤醒后再点）"}</h4>
    <p class="note" style="margin-top:4px">${now}</p>${sensors}
    <div class="btns">${btn("enter", "进入校准（回到 90°）")}${btn("default", "回到 90°")}${btn("custom", "回到保存的中位")}${btn("status", "读取状态")}</div>
    <div class="btns">${btn("nudge", "水平向左 1°", -1, 0)}${btn("nudge", "水平向右 1°", 1, 0)}
      ${btn("nudge", "俯仰向上 1°", 0, 1)}${btn("nudge", "俯仰向下 1°", 0, -1)}
      ${btn("nudge", "左 5°", -5, 0)}${btn("nudge", "右 5°", 5, 0)}${btn("nudge", "上 5°", 0, 5)}${btn("nudge", "下 5°", 0, -5)}</div>
    <div class="btns">${btn("save", "保存为中位")}${btn("exit", "返回正常运行")}${btn("stop", "立即急停", 0, 0, "danger")}${btn("resume", "恢复舵机供电")}</div>`;
}

function firmwareBlock(b) {
  if (!canControl() || !(b.info?.tools || []).some(t => t.name === "self.upgrade_firmware")) return "";
  const files = (state.data.firmware || []).filter(f => f.type === (b.variant || b.type) || f.type === b.type);
  const dev = esc(b.id);
  return `<h4>固件 <small>板子上是 ${esc(b.version || "—")}</small></h4>
    <div class="btns"><button class="btn" data-upload data-dev="${dev}">选择固件文件并上传</button></div>
    ${files.map(f => `<div class="say"><span>${esc(f.version)} · ${mb(f.size)} · ${clock(f.time)} 传的</span>
      <button class="btn danger" data-act="firmware_now" data-dev="${dev}" data-val="${esc(f.file)}" ${b.online ? "" : "disabled"}
        data-ask="给${esc(b.name)}装 ${esc(f.version)}？板子会下载、写入、重启，下载时不要断电。">立即更新</button>
      <button class="btn" data-act="firmware_delete" data-val="${esc(f.file)}" data-ask="删掉 ${esc(f.file)}？">删除</button></div>`).join("")}`;
}

function speakerFlashCard() {
  const f = state.data.speaker_flash;
  if (!f || !canControl()) return "";
  const c = f.check || {}, j = f.job || {}, steps = j.steps || [], running = j.state === "running";
  const names = (j.dry_run ? f.dry_run_steps : f.steps) || [];
  const pills = j.state === "idle" ? "" : `<div class="tools">${names.map((t, i) => {
    const st = (steps[i] || {}).state;
    return `<span class="pill ${st === "done" ? "ok" : st === "running" ? "acc" : ""}">${st === "done" ? "✓ "
      : st === "running" ? "… " : st === "error" ? "✗ " : ""}${t}</span>`;
  }).join("")}</div>`;
  const now = steps[steps.length - 1] || {};
  const plug = running && now.name === "等音箱进刷机模式";
  const r = j.result || {};
  const outcome = plug ? `<p class="note"><b style="color:var(--accent)">现在拔掉音箱的电源，等 3 秒再插上</b>（数据线一直插着这台电脑）。</p>`
    : running ? `<p class="note">${esc(now.name || "")}${now.detail ? "：" + esc(now.detail) : ""}</p>`
    : j.state === "error" ? `<p class="note"><b style="color:var(--bad)">没刷成：${esc(j.error)}</b></p>`
    : j.state === "cancelled" ? `<p class="note">${esc(j.error)}</p>`
    : j.state === "done" && r.dry_run ? `<p class="note"><b>只读试过了，什么都没写</b>：按 ${esc(r.version)} 比对，只读备份在 <code>${esc(r.backup)}</code>。</p>`
    : j.state === "done" ? `<p class="note"><b>刷好了</b>：${esc(r.version)} 写在 ${r.slot} 号，备份在 <code>${esc(r.backup)}</code>。</p>` : "";
  const form = !c.ok ? `<p class="note"><b style="color:var(--warn)">这台电脑还不能刷：</b></p>
      <ul class="note">${(c.missing || []).map(m => `<li>${esc(m)}</li>`).join("")}</ul>` : `
    <div class="form">
      <label>音箱现在的版本<input id="fl-version" data-keep value="${esc((f.tested || [])[0] || "")}" placeholder="比如 1.62.2"></label>
      <label>要设的 root 密码<input id="fl-pw" type="password" data-keep autocomplete="new-password" placeholder="SSH 登录用"></label>
      <label>再输一次<input id="fl-pw2" type="password" data-keep autocomplete="new-password"></label>
    </div>
    <div class="form">
      <label class="check"><span>写哪一边：
        <input id="fl-slot-auto" type="radio" name="fl-slot" value="" data-keep checked> 自动（推荐）
        <input id="fl-slot-0" type="radio" name="fl-slot" value="0" data-keep> 0 号
        <input id="fl-slot-1" type="radio" name="fl-slot" value="1" data-keep> 1 号</span></label>
      <label class="check"><span><input id="fl-delay" type="checkbox" data-keep> 设 bootdelay 15（以后更容易再进刷机模式）</span></label>
      <label class="check"><span><input id="fl-risk" type="checkbox" data-keep> 我知道刷机有变砖的可能，风险自负</span></label>
    </div>
    <div class="btns">
      <button class="btn" data-flash="start" ${running ? "disabled" : ""}>开始</button>
      <button class="btn" data-flash="dry" ${running ? "disabled" : ""}>只读试一次（不写）</button>
      ${running && !j.writing ? `<button class="btn danger" data-flash="cancel">停下</button>` : ""}</div>`;
  return `<div class="card device"><h3>给小米音箱刷补丁固件</h3>
    <div class="sub">开 SSH、关小米自动升级、开机运行 xHub Client</div>${form}${pills}${outcome}</div>`;
}

function speakerSetupCard() {
  const s = state.data.speaker_setup;
  if (!s) return "";
  const m = s.model_job || {}, j = s.install || {}, on = canControl();
  const model = {
    done: "已有", extracting: "下好了，正在解压", idle: "没有",
    downloading: `正在下载 ${mb(m.done)}${m.total ? " / " + mb(m.total) : ""}`,
    error: `下载失败：${esc(m.error)}`,
  }[s.model] || esc(s.model);
  const link = !s.enabled ? "关" : s.listening ? "开，4399 端口在等音箱连接"
    : s.model !== "done" ? "开，唤醒词模型下好后开始等音箱连接" : "开，4399 端口还没开（看后端日志）";
  const done = j.state === "done" ? INSTALL_STEPS.length : Math.max(0, (j.steps || []).length - 1);
  const steps = j.state === "idle" ? "" : `<div class="tools">${INSTALL_STEPS.map((t, i) => `<span class="pill ${i < done ? "ok"
    : i === done && j.state === "running" ? "acc" : ""}">${i < done ? "✓ " : i === done && j.state === "running" ? "… "
    : i === done && j.state === "error" ? "✗ " : ""}${t}</span>`).join("")}</div>`;
  const r = j.result || {};
  const outcome = j.state === "running" ? `<p class="note">正在给 ${esc(j.host)} 装……</p>`
    : j.state === "error" ? `<p class="note"><b style="color:var(--bad)">${esc(j.host)} 没装成：${esc(j.error)}</b></p>`
    : j.state === "done" ? `<p class="note"><b>${esc(j.host)} 装好了</b>：${esc(r.model)} · 系统 ${esc(r.rom)} · ${esc(r.boot || "—")}。</p>` : "";
  const knownHost = j.host || (state.data.boards || []).find(b => b.bridge && b.ip)?.ip || "";
  return `<div class="card device"><h3>接入小米音箱 Pro</h3>
    <div class="sub">给刷好补丁固件的小米智能音箱 Pro（OH2P）装上 Client，让它连这台后端</div>
    ${kv([["音箱接入", link], ["唤醒词模型", model], ["token", s.token ? "已有" : "打开时生成"]])}
    ${on ? `<div class="btns">
      ${s.enabled ? "" : `<button class="btn" data-act="speaker_enable">打开音箱接入</button>`}
      ${s.enabled && s.model === "error" ? `<button class="btn" data-act="speaker_model_download">重新下载唤醒词模型</button>` : ""}</div>
    <h4>装 Client</h4>
    <div class="form">
      <label>音箱 IP<input id="sp-host" data-keep value="${esc(knownHost)}" placeholder="比如 192.168.31.41"></label>
      <label>root 密码<input id="sp-pw" type="password" data-keep autocomplete="off" placeholder="刷补丁固件时设的"></label>
      <label>后端地址<input id="sp-server" data-keep value="${esc(s.server)}" placeholder="ws://这台电脑的局域网 IP:4399"></label>
    </div>
    <div class="btns">
      <button class="btn" data-setup="install" ${j.state === "running" ? "disabled" : ""}>装到音箱上</button>
      <button class="btn" data-setup="set_server" ${j.state === "running" ? "disabled" : ""}>仅改推送地址</button>
      <button class="btn danger" data-setup="forget">忘记旧指纹</button></div>
    ${steps}${outcome}` : ""}
  </div>`;
}

function releasesCard() {
  const r = (state.data.settings || {}).releases;
  if (!r) return "";
  const when = r.checked_at ? `上次查：${clock(r.checked_at)}（${ago(r.checked_at)}前）· ${esc(r.result)}` : esc(r.result);
  return `<div class="card device"><h3>项目发布的固件</h3>
    <div class="sub">${r.source ? when : "这台后端没开（配置 gateway.firmware_releases: false）"}</div>
    ${canControl() && r.source ? `<div class="btns">
      <button class="btn ${r.auto ? "on" : ""}" data-act="set_auto_firmware" data-val="${r.auto ? "off" : "on"}">${r.auto ? "自动更新：开（点一下关）" : "自动更新：关（点一下开）"}</button>
      <button class="btn" data-act="check_releases">现在查</button></div>` : ""}
  </div>`;
}

function voiceCard() {
  const st = state.data.settings || {};
  const presets = st.voice_presets || [];
  const packs = st.voice_packs || [];
  const current = st.tts_voice || "zh-CN-XiaoxiaoNeural";
  const on = canControl();
  const hasSpeaker = (state.data.boards || []).some(b => b.bridge && b.online);

  return `<div class="card device">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap">
      <div>
        <h3>语音包（TTS 音色）</h3>
        <div class="sub">切换音箱播报声音，支持自定义豆包 3.0 / 火山流式等语音包，保存后立即生效</div>
      </div>
      ${on ? `<button class="btn primary" data-vp-new="1">+ 新增语音包</button>` : ""}
    </div>
    ${on ? `<div class="form">
      <label>选择语音包
        <select id="tts-preset" data-keep>
          ${presets.map(v => `<option value="${esc(v.id)}" ${current === v.id ? "selected" : ""}>${esc(v.label)}</option>`).join("")}
          ${presets.some(v => v.id === current) ? "" : `<option value="${esc(current)}" selected>自定义 (${esc(current)})</option>`}
        </select>
      </label>
      <label>音色 ID / 规格（支持 pack:ID、macos:音色 或 EdgeTTS）
        <input id="tts-custom" data-keep value="${esc(current)}" placeholder="zh-CN-XiaoxiaoNeural">
      </label>
    </div>
    <div class="btns">
      <button class="btn primary" data-tts-save="1">保存语音包</button>
      <button class="btn" data-tts-preview="1" ${hasSpeaker ? "" : "disabled"}>音箱试听</button>
    </div>` : `<p class="note">当前音色：<code>${esc(current)}</code></p>`}
    ${packs.length ? `<div class="tablewrap" style="margin-top:14px"><table>
      <thead><tr><th>语音包</th><th>引擎</th><th>音色 ID</th><th>凭证状态</th><th>操作</th></tr></thead>
      <tbody>${packs.map(p => {
        const active = current === p.spec;
        const cred = p.engine === "doubao_v3"
          ? (p.has_api_key ? `API Key: ${esc(p.api_key_masked)}` : "未设 Key")
          : p.engine === "huoshan_double_stream"
            ? (p.has_access_token ? `APP ID: ${esc(p.app_id)}` : "未设 Token")
            : "内置免密";
        return `<tr>
          <td><strong>${esc(p.label)}</strong><div class="sub"><code>${esc(p.id)}</code> ${active ? '<span class="pill ok">当前使用</span>' : ""}</div></td>
          <td>${esc(p.engine_label)}</td>
          <td><code>${esc(p.voice)}</code></td>
          <td>${cred}</td>
          <td style="white-space:nowrap">
            ${on ? `<button class="btn" data-vp-use="${esc(p.id)}" ${active ? "disabled" : ""}>${active ? "已启用" : "启用"}</button>
            <button class="btn" data-vp-edit="${esc(p.id)}">编辑</button>
            <button class="btn danger" data-vp-del="${esc(p.id)}">删除</button>` : "—"}
          </td>
        </tr>`;
      }).join("")}</tbody>
    </table></div>` : ""}
  </div>`;
}

export function renderDevices() {
  const el = document.getElementById("devices");
  const boards = state.data.boards;
  if (!boards.length) {
    keepTyping(el, () => {
      el.innerHTML = `<div class="card empty">后端启动以来还没有板子连上来。</div>` + voiceCard() + speakerFlashCard() + speakerSetupCard();
    });
    return;
  }
  keepTyping(el, () => {
    el.innerHTML = boards.map(b => {
      const i = b.info;
      const head = `<h3><span class="dot ${b.online ? "" : "off"}"></span>${esc(b.name)}</h3>
        <div class="sub">${esc([b.id, b.type].filter(Boolean).join(" · "))}</div>`;
      if (b.bridge) return speakerCard(b, head);
      if (!i) return `<div class="card device ${b.online ? "" : "off"}">${head}
        <p class="note">${b.online ? "正在读……板子连上后几秒钟内会读到。" : "还没读到过：唤醒板子后几秒钟内自动读取。"}</p>
        ${removeBoardBtn(b)}</div>`;
      const w = i.wifi || {}, f = i.firmware || {}, tools = i.tools || [];
      const signal = w.rssi != null ? `${w.rssi} dBm${w.signal ? "（" + (SIGNAL[w.signal] || w.signal) + "）" : ""}`
        : SIGNAL[w.signal] || w.signal;
      return `<div class="card device ${b.online ? "" : "off"}">${head}
        <div class="cols">
          <div><h4>网络</h4>${kv([["WiFi", esc(w.ssid) || null], ["信号", esc(signal) || null], ["IP", esc(i.ip || b.ip) || null]])}</div>
          <div><h4>固件</h4>${kv([["版本", esc(f.version) || null], ["编译于", esc(built(f.built)) || null]])}</div>
          <div><h4>声音和屏幕</h4>${kv([["音量", i.volume], ["亮度", i.brightness]])}</div>
        </div>
        ${boardControls(b, i)}${robotBlock(b)}${firmwareBlock(b)}${removeBoardBtn(b)}
        <h4>MCP 工具（${tools.length}）</h4>
        <div class="tools">${tools.length ? tools.map(t => `<span class="pill ${t.user_only ? "" : "acc"}" title="${esc(t.description)}">${esc(t.name)}</span>`).join("") : `<span class="note">没读到</span>`}</div>
      </div>`;
    }).join("") + voiceCard() + speakerFlashCard() + speakerSetupCard() + releasesCard();
  });
}
