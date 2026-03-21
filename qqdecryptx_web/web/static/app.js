function qqxCopyText(text) {
  if (!text) return;
  const done = () => {
    const el = document.querySelector("[data-copy-toast]");
    if (!el) return;
    el.textContent = "已复制";
    el.style.opacity = "1";
    setTimeout(() => { el.style.opacity = "0"; }, 1200);
  };

  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(done).catch(() => {});
    return;
  }

  // 兼容性兜底：旧 WebView / 权限受限场景
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "readonly");
  ta.style.position = "fixed";
  ta.style.left = "-9999px";
  document.body.appendChild(ta);
  ta.select();
  try { document.execCommand("copy"); done(); } catch (_) {}
  document.body.removeChild(ta);
}

function qqxBindCopyButtons() {
  document.querySelectorAll("[data-copy-from], [data-copy-text]").forEach((btn) => {
    if (btn.getAttribute("data-copy-bound") === "1") return;
    btn.setAttribute("data-copy-bound", "1");

    btn.addEventListener("click", () => {
      const direct = btn.getAttribute("data-copy-text");
      if (direct != null) {
        qqxCopyText(direct);
        return;
      }
      const id = btn.getAttribute("data-copy-from");
      if (!id) return;
      const el = document.getElementById(id);
      if (!el) return;
      qqxCopyText(el.textContent || "");
    });
  });
}


async function qqxFetchJsonWithTimeout(url, timeoutMs) {
  const ms = Math.max(300, parseInt(timeoutMs || "0", 10) || 0);

  if (window.AbortController) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), ms);
    try {
      const r = await fetch(url, { headers: { "Accept": "application/json" }, signal: ctl.signal });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) {
        const err = (data && data.error) ? data.error : `HTTP ${r.status}`;
        throw new Error(err);
      }
      return data || {};
    } finally {
      clearTimeout(timer);
    }
  }

  // 兼容性兜底：老 WebView 可能没有 AbortController
  const timeout = new Promise((_, rej) => {
    setTimeout(() => rej(new Error(`TimeoutError: 超时（>${ms}ms）`)), ms);
  });
  const r = await Promise.race([fetch(url, { headers: { "Accept": "application/json" } }), timeout]);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const err = (data && data.error) ? data.error : `HTTP ${r.status}`;
    throw new Error(err);
  }
  return data || {};
}

function qqxBindSessionSearch() {
  const input = document.getElementById("session-search");
  if (!input) return;
  const items = Array.from(document.querySelectorAll("[data-session-item]"));
  const norm = (s) => (s || "").toString().trim().toLowerCase();

  input.addEventListener("input", () => {
    const q = norm(input.value);
    for (const item of items) {
      const hay = norm(item.getAttribute("data-search"));
      item.style.display = (!q || hay.includes(q)) ? "" : "none";
    }
  });
}

function qqxBindLoadMore() {
  const btn = document.querySelector("[data-load-more]");
  if (!btn) return;
  btn.addEventListener("click", () => {
    if (btn.disabled) return;
    // 会话页改为“原地加载更多”（不刷新），保持 QQ 习惯：底部是最新消息
    qqxLoadMoreSessionMessages().catch(() => {});
  });
}


function qqxBindDeepSearch() {
  const btn = document.querySelector("[data-deep-search]");
  if (!btn) return;
  const input = document.getElementById("message-search");

  const updateState = () => {
    const q = (input && input.value) ? input.value.toString().trim() : "";
    btn.disabled = !q;
  };

  if (input) {
    input.addEventListener("input", updateState);
    updateState();
  }

  btn.addEventListener("click", () => {
    if (btn.disabled) return;
    const q = (input && input.value) ? input.value.toString().trim() : "";
    if (!q) return;

    const url = new URL(window.location.href);
    url.searchParams.set("q", q);
    url.searchParams.set("deep", "1");
    url.searchParams.set("after_seq", "0");
    url.searchParams.set("after_rowid", "0");
    url.searchParams.delete("after");
    window.location.href = url.pathname + "?" + url.searchParams.toString();
  });
}

function qqxBindMessageSearch() {
  const input = document.getElementById("message-search");
  if (!input) return;

  // 防止异步渲染后重复绑定
  if (input.getAttribute("data-search-bound") !== "1") {
    input.setAttribute("data-search-bound", "1");

    const norm = (s) => (s || "").toString().trim().toLowerCase();
    const getItems = () => Array.from(document.querySelectorAll("[data-message-item]"));

    const applyFilter = () => {
      const q = norm(input.value);
      for (const item of getItems()) {
        const hay = norm(item.getAttribute("data-search"));
        item.style.display = (!q || hay.includes(q)) ? "" : "none";
      }

      // 同步 URL（不刷新）
      const url = new URL(window.location.href);
      if (q) url.searchParams.set("q", input.value.toString().trim());
      else url.searchParams.delete("q");
      history.replaceState(null, "", url.pathname + "?" + url.searchParams.toString());
    };

    input.addEventListener("input", applyFilter);

    // 阻止 form 全量刷新（本页过滤即可）
    const form = input.closest("form");
    if (form) {
      form.addEventListener("submit", (e) => {
        e.preventDefault();
        applyFilter();
      });
    }
  }

  // 首次进入时，根据 URL q 自动填充（不立即过滤，因为消息可能还没异步加载）
  const url = new URL(window.location.href);
  const q0 = (url.searchParams.get("q") || "").trim();
  if (q0 && !input.value) {
    input.value = q0;
  }
}

function qqxBindMessageRawDetails() {
  const blocks = Array.from(document.querySelectorAll("details[data-msg-raw-details]"));
  if (!blocks.length) return;

  const pretty = (obj) => {
    try { return JSON.stringify(obj, null, 2); } catch (_) { return String(obj); }
  };

  blocks.forEach((details) => {
    if (details.getAttribute("data-raw-bound") === "1") return;
    details.setAttribute("data-raw-bound", "1");

    details.addEventListener("toggle", async () => {
      if (!details.open) return;
      if (details.getAttribute("data-loaded") === "1") return;

      const recent = (details.getAttribute("data-recent-rowid") || "").trim();
      const msg = (details.getAttribute("data-msg-rowid") || "").trim();
      const pre = details.querySelector("[data-db-raw]");
      if (!pre) return;

      if (!recent || !msg) {
        pre.textContent = "(DB raw) 缺少 recent_rowid/msg_rowid，无法加载。";
        return;
      }

      pre.textContent = "加载中…";
      try {
        const r = await fetch(`/raw/message/${encodeURIComponent(recent)}/${encodeURIComponent(msg)}`, {
          headers: { "Accept": "application/json" },
        });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const data = await r.json();
        pre.textContent = pretty(data);
        details.setAttribute("data-loaded", "1");
      } catch (e) {
        pre.textContent = `(DB raw) 加载失败：${e && e.message ? e.message : String(e)}`;
      }
    });
  });
}

function qqxBindSettingsPage() {
  const page = document.querySelector("[data-settings-page]");
  if (!page) return;

  const msg = document.getElementById("settings-msg");
  const setMsg = (t) => {
    if (!msg) return;
    msg.textContent = (t || "").toString();
  };

  const applyCfg = (cfg) => {
    const inputs = Array.from(document.querySelectorAll("[data-cfg-key]"));
    for (const el of inputs) {
      const k = el.getAttribute("data-cfg-key");
      if (!k) continue;
      const v = (cfg && Object.prototype.hasOwnProperty.call(cfg, k)) ? cfg[k] : null;

      if (el.type === "checkbox") {
        el.checked = !!v;
        continue;
      }

      // key 在后端会被脱敏为 "***"：不回显，避免误覆盖
      if (k === "key") {
        el.value = "";
        if (v === "***") {
          el.placeholder = "已保存（不显示，留空表示保持不变）";
        }
        continue;
      }

      el.value = (v == null) ? "" : String(v);
    }
  };

  const collect = () => {
    const out = {};
    const inputs = Array.from(document.querySelectorAll("[data-cfg-key]"));
    for (const el of inputs) {
      const k = el.getAttribute("data-cfg-key");
      if (!k) continue;

      if (el.type === "checkbox") {
        out[k] = !!el.checked;
        continue;
      }

      const v = (el.value == null) ? "" : String(el.value).trim();
      // key 留空表示保持不变（由后端处理）
      out[k] = v;
    }
    return out;
  };

  const load = async () => {
    setMsg("加载中…");
    try {
      const r = await fetch("/api/settings", { headers: { "Accept": "application/json" } });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error((data && data.error) ? data.error : `HTTP ${r.status}`);
      applyCfg((data && data.config) ? data.config : {});
      setMsg("");
    } catch (e) {
      setMsg(`加载失败：${e && e.message ? e.message : String(e)}`);
    }
  };

  const save = async () => {
    setMsg("保存中…");
    const payload = collect();
    try {
      const r = await fetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Accept": "application/json" },
        body: JSON.stringify(payload || {}),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok || !(data && data.ok)) throw new Error((data && data.error) ? data.error : `HTTP ${r.status}`);
      applyCfg((data && data.config) ? data.config : {});

      // 同步 body 标志（影响媒体预览开关）
      try {
        const cfg = (data && data.config) ? data.config : null;
        if (cfg && Object.prototype.hasOwnProperty.call(cfg, "media_preview")) {
          document.body.setAttribute("data-media-preview", cfg.media_preview ? "1" : "0");
        }
      } catch (_) {}

      setMsg("已保存并应用");
      setTimeout(() => setMsg(""), 1800);
    } catch (e) {
      setMsg(`保存失败：${e && e.message ? e.message : String(e)}`);
    }
  };

  const btnSave = document.querySelector("[data-settings-save]");
  if (btnSave && btnSave.getAttribute("data-bound") !== "1") {
    btnSave.setAttribute("data-bound", "1");
    btnSave.addEventListener("click", () => { save().catch(() => {}); });
  }

  const btnReload = document.querySelector("[data-settings-reload]");
  if (btnReload && btnReload.getAttribute("data-bound") !== "1") {
    btnReload.setAttribute("data-bound", "1");
    btnReload.addEventListener("click", () => { load().catch(() => {}); });
  }

  load().catch(() => {});
}

function qqxEscapeHtml(s) {
  return (s || "").toString()
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/\"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function qqxIsMediaPreviewEnabled() {
  try {
    const v = (document.body && document.body.getAttribute("data-media-preview")) ? String(document.body.getAttribute("data-media-preview")).trim().toLowerCase() : "0";
    return (v === "1" || v === "true" || v === "yes" || v === "on");
  } catch (_) {
    return false;
  }
}

function qqxBuildMediaDownloadUrl(src, name) {
  const s = (src || "").toString().trim();
  if (!s) return "";
  try {
    const u = new URL(s, window.location.origin);
    // 仅对本站的 /media 生效（避免污染远程 URL）
    if (u.origin !== window.location.origin) return s;
    if (u.pathname !== "/media") return s;
    u.searchParams.set("download", "1");
    if (name) u.searchParams.set("name", String(name));
    return u.pathname + "?" + u.searchParams.toString();
  } catch (_) {
    return s;
  }
}

function qqxRenderMessageBubble(m, recentRowId) {
  const rid = (m && m.rowid != null) ? String(m.rowid) : "";
  const outgoing = !!(m && m.is_outgoing);
  const sender = (m && m.sender) ? String(m.sender) : "未知";
  const timeText = (m && m.time) ? String(m.time) : "";
  const timeSec = (m && m.time_sec != null) ? String(m.time_sec) : "";
  const content = (m && m.content) ? String(m.content) : "";
  const msgTypeNum = (m && m.msg_type != null) ? String(m.msg_type) : "";
  const msgType = (m && m.type) ? String(m.type) : "text";
  const convKey = (m && m.conv_key != null) ? String(m.conv_key) : "";

  const mediaSrc = (m && m.media_src) ? String(m.media_src) : "";
  const mediaRef = (m && m.media_ref) ? String(m.media_ref) : "";
  const mediaKind = (m && m.media_kind) ? String(m.media_kind) : "";
  const mediaMd5 = (m && m.media_md5) ? String(m.media_md5) : "";
  const mediaExpectedSize = (m && m.media_expected_size != null) ? String(m.media_expected_size) : "";
  const mediaSha1 = (m && m.media_sha1) ? String(m.media_sha1) : "";
  const mediaFileid = (m && m.media_fileid) ? String(m.media_fileid) : "";
  const mediaAppid = (m && m.media_appid != null) ? String(m.media_appid) : "";
  const remoteNeedsRkey = !!(m && m.media_remote_needs_rkey);

  const search = `${sender} ${content} ${rid} ${msgTypeNum}`;

  const escSender = qqxEscapeHtml(sender);
  const escTime = qqxEscapeHtml(timeText);
  const escTimeSec = qqxEscapeHtml(timeSec);
  const escContent = qqxEscapeHtml(content);
  const escMediaSrc = qqxEscapeHtml(mediaSrc);
  const escMediaRef = qqxEscapeHtml(mediaRef);
  const escMediaMd5 = qqxEscapeHtml(mediaMd5);
  const escMediaExpectedSize = qqxEscapeHtml(mediaExpectedSize);
  const escMediaSha1 = qqxEscapeHtml(mediaSha1);
  const escMediaFileid = qqxEscapeHtml(mediaFileid);
  const escMediaAppid = qqxEscapeHtml(mediaAppid);
  const escConvKey = qqxEscapeHtml(convKey);

  const dlName = mediaMd5 ? `qqdx_${mediaMd5}` : (rid ? `qqdx_media_${rid}` : "qqdx_media");
  const mediaDownloadUrl = mediaSrc ? qqxBuildMediaDownloadUrl(mediaSrc, dlName) : "";

  let mediaHtml = "";
  if (mediaSrc) {
    const isVideo = (msgType === "video") || (mediaKind === "video");
    const isAudio = (msgType === "audio") || (mediaKind === "audio");
    if (isVideo) {
      mediaHtml = `
        <video class="msg-video" src="${escMediaSrc}" controls preload="metadata"></video>
        <a class="media-link" href="${escMediaSrc}" target="_blank" rel="noopener" title="${escMediaRef || escMediaSrc}">打开视频</a>`;
    } else if (isAudio) {
      mediaHtml = `
        <audio class="msg-audio" src="${escMediaSrc}" controls preload="none"></audio>
        <a class="media-link" href="${escMediaSrc}" target="_blank" rel="noopener" title="${escMediaRef || escMediaSrc}">打开音频</a>`;
    } else {
      mediaHtml = `
        <a class="media-link" href="${escMediaSrc}" target="_blank" rel="noopener" title="${escMediaRef || escMediaSrc}">
          <img class="msg-image" src="${escMediaSrc}" loading="lazy" alt="image" />
        </a>`;
    }
  } else if (mediaMd5) {
    if (qqxIsMediaPreviewEnabled()) {
      const k = (mediaKind || msgType || "image").toString();
      mediaHtml = `
        <div class="media-box" data-media-box data-media-md5="${escMediaMd5}" data-media-kind="${qqxEscapeHtml(k)}" data-media-ref="${escMediaRef}" data-media-time-sec="${escTimeSec}" data-media-conv-key="${escConvKey}" data-media-expected-size="${escMediaExpectedSize}" data-media-sha1="${escMediaSha1}" data-media-fileid="${escMediaFileid}" data-media-appid="${escMediaAppid}">
          <div class="media-placeholder">媒体加载中（md5=${escMediaMd5.slice(0, 10)}… size=${escMediaExpectedSize || "?"}）</div>
        </div>`;
    } else {
      const k = (mediaKind || msgType || "media").toString();
      mediaHtml = `
        <div class="media-note">媒体预览不可用（kind=${qqxEscapeHtml(k)} · md5=${escMediaMd5.slice(0, 10)}… · size=${escMediaExpectedSize || "?"}）</div>`;
    }
  
} else if (mediaRef) {
    // download URL 缺失/过期 rkey 时，打开会直接返回 invalid rkey。
    // 这里默认不提供“可点击打开”，只提供复制，避免误导。
    if (remoteNeedsRkey) {
      mediaHtml = `
        <div class="media-note">远程下载需要 rkey（当前缺失/过期），请优先命中本地缓存。</div>
        <button class="chip" type="button" data-copy-text="${escMediaRef}">复制媒体链接</button>`;
    } else {
      mediaHtml = `
        <a class="media-link" href="${escMediaRef}" target="_blank" rel="noopener" title="媒体链接">打开媒体链接</a>`;
    }
  }

  let typeTagHtml = "";
  if (msgType && msgType !== "text") {
    typeTagHtml = `
      <div class="content-tag">
        <span>类型</span>
        <code>${qqxEscapeHtml(msgType)}</code>
      </div>`;
  }

  let msgTypeNumHtml = "";
  if (msgTypeNum) {
    msgTypeNumHtml = `
      <div class="content-tag">
        <span>msgType</span>
        <code>${qqxEscapeHtml(msgTypeNum)}</code>
      </div>`;
  }

  let raw = "";
  try { raw = JSON.stringify(m, null, 2); } catch (_) { raw = String(m); }
  const escRaw = qqxEscapeHtml(raw);

  const openRawLink = (recentRowId && rid)
    ? `<a class="chip" href="/raw/message/${encodeURIComponent(recentRowId)}/${encodeURIComponent(rid)}" target="_blank" rel="noopener">打开 raw</a>`
    : "";

  const mediaExportBtn = (mediaDownloadUrl && mediaDownloadUrl !== mediaSrc)
    ? `<a class="chip" href="${qqxEscapeHtml(mediaDownloadUrl)}" download>导出媒体</a>`
    : "";

  const mediaCopyBtn = mediaRef
    ? `<button class="chip" type="button" data-copy-text="${escMediaRef}">复制媒体链接</button>`
    : "";

  return `
  <div class="msg-row ${outgoing ? 'out' : 'in'}" data-message-item data-search="${qqxEscapeHtml(search)}">
    <div class="bubble ${outgoing ? 'out' : ''}">
      <div class="bubble-meta">
        <div class="sender ${outgoing ? 'out' : ''}">${escSender}</div>
        <div class="time">${escTime}</div>
      </div>

      <div class="content-text" id="msg-text-${rid}">${escContent}</div>
      ${mediaHtml}
      ${typeTagHtml}
      ${msgTypeNumHtml}

      <div class="bubble-actions">
        <button class="chip" type="button" data-copy-from="msg-text-${rid}">复制文本</button>
        <button class="chip" type="button" data-copy-from="msg-raw-${rid}">复制源数据</button>
        ${mediaExportBtn}
        ${mediaCopyBtn}
        ${openRawLink}
      </div>

      <details
        class="details msg-details"
        data-msg-raw-details
        data-recent-rowid="${qqxEscapeHtml(recentRowId)}"
        data-msg-rowid="${qqxEscapeHtml(rid)}"
      >
        <summary class="chip">源数据</summary>
        <div class="details-body">
          <div class="details-actions">
            <button class="btn primary" type="button" data-copy-from="msg-raw-${rid}">复制（UI）</button>
            <button class="btn" type="button" data-copy-from="msg-db-raw-${rid}">复制（DB）</button>
          </div>
          <pre id="msg-raw-${rid}" class="mono-pre slim">${escRaw}</pre>
          <pre id="msg-db-raw-${rid}" class="mono-pre slim" data-db-raw>(DB raw 未加载) 展开后自动加载…</pre>
        </div>
      </details>
    </div>
  </div>`;
}

function qqxBindLazyMedia() {
  if (!qqxIsMediaPreviewEnabled()) return;
  const boxes = Array.from(document.querySelectorAll("[data-media-box]"));
  if (!boxes.length) return;

  const root = document.querySelector(".content") || null;

  // 兼容性兜底：老 WebView 可能没有 IntersectionObserver
  if (!window.IntersectionObserver) {
    let n = 0;
    for (const el of boxes) {
      if (el.getAttribute("data-media-bound") === "1") continue;
      el.setAttribute("data-media-bound", "1");
      qqxResolveMediaBox(el);
      n += 1;
      if (n >= 12) break;
    }
    return;
  }

  if (!window.__qqxMediaObserver) {
    window.__qqxMediaObserver = new IntersectionObserver((entries) => {
      for (const e of entries) {
        if (!e.isIntersecting) continue;
        const el = e.target;
        qqxResolveMediaBox(el);
      }
    }, {
      root,
      rootMargin: "900px 0px",
      threshold: 0.01,
    });
  }

  for (const el of boxes) {
    if (el.getAttribute("data-media-bound") === "1") continue;
    el.setAttribute("data-media-bound", "1");
    window.__qqxMediaObserver.observe(el);
  }
}

async function qqxResolveMediaBox(el) {
  if (!el) return;
  if (el.getAttribute("data-media-resolved") === "1") return;
  if (el.getAttribute("data-media-resolving") === "1") return;

  const md5 = (el.getAttribute("data-media-md5") || "").trim().toLowerCase();
  if (!md5) return;

  const kind = (el.getAttribute("data-media-kind") || "").trim().toLowerCase();
  const ref = (el.getAttribute("data-media-ref") || "").trim();

  const force = (el.getAttribute("data-media-force") === "1");
  const convKey = parseInt(el.getAttribute("data-media-conv-key") || "0", 10) || 0;
  const timeSec = parseInt(el.getAttribute("data-media-time-sec") || "0", 10) || 0;
  const expectedSize = parseInt(el.getAttribute("data-media-expected-size") || "0", 10) || 0;
  const sha1 = (el.getAttribute("data-media-sha1") || "").trim().toLowerCase();
  const fileid = (el.getAttribute("data-media-fileid") || "").trim();
  const appid = parseInt(el.getAttribute("data-media-appid") || "0", 10) || 0;

  el.setAttribute("data-media-resolving", "1");
  const updatePlaceholder = (text) => {
    const t = (text || "").toString();
    const safe = qqxEscapeHtml(t);
    el.innerHTML = `<div class="media-placeholder">${safe}</div>`;
  };

  const renderError = (text) => {
    const safe = qqxEscapeHtml(text || "加载失败");
    const refHtml = ref
      ? `<div class="media-note">ref: <code class="mono">${qqxEscapeHtml(ref)}</code></div>`
      : "";
    const copyBtn = ref
      ? `<button class="chip" type="button" data-copy-text="${qqxEscapeHtml(ref)}">复制媒体链接</button>`
      : "";
    el.innerHTML = `<div class="media-error">${safe}</div>${refHtml}${copyBtn}`;
    qqxBindCopyButtons();
  };

  const fetchOnce = async () => {
    const url = new URL("/api/media/resolve", window.location.origin);
    url.searchParams.set("md5", md5);
    if (kind) url.searchParams.set("kind", kind);
    if (force) url.searchParams.set("force", "1");
    if (convKey) url.searchParams.set("conv_key", String(convKey));
    if (timeSec) url.searchParams.set("time_sec", String(timeSec));
    if (expectedSize) url.searchParams.set("expected_size", String(expectedSize));
    if (sha1) url.searchParams.set("sha1", sha1);
    if (fileid) url.searchParams.set("fileid", fileid);
    if (appid) url.searchParams.set("appid", String(appid));
    const r = await fetch(url.toString(), { headers: { "Accept": "application/json" } });
    const data = await r.json().catch(() => ({}));
    return { ok: r.ok, status: r.status, data: (data || {}) };
  };

  let attempts = parseInt(el.getAttribute("data-media-attempts") || "0", 10) || 0;
  const loop = async () => {
    attempts += 1;
    el.setAttribute("data-media-attempts", String(attempts));

    try {
      const { ok, status, data } = await fetchOnce();
      if (!ok && status >= 400 && status < 500) {
        renderError((data && data.error) ? data.error : `HTTP ${status}`);
        el.setAttribute("data-media-resolved", "1");
        el.removeAttribute("data-media-resolving");
        return;
      }

      if (data && data.status === "hit" && data.src) {
        const src = String(data.src);
        const escSrc = qqxEscapeHtml(src);
        const title = ref ? qqxEscapeHtml(ref) : escSrc;

        const dlUrl = qqxBuildMediaDownloadUrl(src, md5 ? `qqdx_${md5}` : "qqdx_media");
        const exportBtn = (dlUrl && dlUrl !== src)
          ? `<a class="chip" href="${qqxEscapeHtml(dlUrl)}" download>导出</a>`
          : "";
        const copyBtn = ref
          ? `<button class="chip" type="button" data-copy-text="${qqxEscapeHtml(ref)}">复制媒体链接</button>`
          : "";
        const actionsHtml = (exportBtn || copyBtn)
          ? `<div style="margin-top:10px;display:flex;gap:8px;flex-wrap:wrap;">${exportBtn}${copyBtn}</div>`
          : "";

        const isVideo = (kind === "video");
        const isAudio = (kind === "audio");
        if (isVideo) {
          el.innerHTML = `
            <video class="msg-video" src="${escSrc}" controls preload="metadata"></video>
            <a class="media-link" href="${escSrc}" target="_blank" rel="noopener" title="${title}">打开视频</a>
            ${actionsHtml}`;
        } else if (isAudio) {
          el.innerHTML = `
            <audio class="msg-audio" src="${escSrc}" controls preload="none"></audio>
            <a class="media-link" href="${escSrc}" target="_blank" rel="noopener" title="${title}">打开音频</a>
            ${actionsHtml}`;
        } else {
          el.innerHTML = `
            <a class="media-link" href="${escSrc}" target="_blank" rel="noopener" title="${title}">
              <img class="msg-image" src="${escSrc}" loading="lazy" alt="image" />
            </a>
            ${actionsHtml}`;
        }
        qqxBindCopyButtons();

        el.setAttribute("data-media-resolved", "1");
        el.removeAttribute("data-media-resolving");
        // 图片异步撑高时可能需要再滚到底
        qqxAutoScrollSessionBottom();
        return;
      }

      if (data && data.status === "miss") {
        const reason = (data && data.reason) ? String(data.reason) : "";
        const hitPath = (data && data.hit_path) ? String(data.hit_path) : "";
        const errDetail = (data && data.error) ? String(data.error) : "";
        const allowedRoots = (data && data.allowed_roots) ? data.allowed_roots : null;
        const best = (data && data.files_in_chat_best) ? data.files_in_chat_best : null;
        const bestText = best ? (() => { try { return JSON.stringify(best, null, 2); } catch (_) { return String(best); } })() : "";

        if (!force) {
          let msg = "本地缓存未命中（可尝试手动深度解析）";
          if (reason === "no_local_cache") {
            msg = "本地缓存未命中（离线无法拉取；可尝试手动深度解析）";
          } else if (reason === "not_allowed") {
            msg = "已命中本地文件，但被 /media 白名单拦截：请到 /settings 配置“媒体根目录”包含该路径。";
          } else if (reason === "permission") {
            msg = "已命中本地文件，但无权限读取：请确认以 root 启动，或在 /settings 配置可读的媒体根目录。";
          } else if (reason === "not_found") {
            msg = "已命中路径但文件不存在（可能已被清理）。";
          } else if (reason === "proxy_denied") {
            msg = "已命中本地文件，但 /media 代理拒绝访问（请检查媒体根目录/权限）。";
          }

          const dbg = {};
          if (hitPath) dbg.hit_path = hitPath;
          if (errDetail) dbg.error = errDetail;
          if (allowedRoots) dbg.allowed_roots = allowedRoots;
          if (best) dbg.files_in_chat_best = best;
          let dbgText = "";
          try {
            dbgText = JSON.stringify(dbg, null, 2);
          } catch (_) {
            dbgText = "";
          }

          const metaHtml = dbgText && dbgText !== "{}"
            ? `<details class="details"><summary class="chip">调试信息</summary><pre class="mono-pre slim">${qqxEscapeHtml(dbgText)}</pre></details>`
            : (bestText ? `<details class="details"><summary class="chip">files_in_chat 元数据</summary><pre class="mono-pre slim">${qqxEscapeHtml(bestText)}</pre></details>` : "");
          const copyBtn = ref ? `<button class="chip" type="button" data-copy-text="${qqxEscapeHtml(ref)}">复制媒体链接</button>` : "";
          const settingsBtn = (reason === "not_allowed" || reason === "permission" || reason === "proxy_denied")
            ? `<a class="btn" href="/settings" target="_blank" rel="noopener">去设置</a>`
            : "";
          const deepBtn = (reason === "not_allowed" || reason === "permission" || reason === "proxy_denied")
            ? ""
            : `<button class="btn primary" type="button" data-media-force-btn>深度解析</button>`;
          el.innerHTML = `
            <div class="media-note">${qqxEscapeHtml(msg)}</div>
            <div style="margin-top:10px;display:flex;gap:8px;flex-wrap:wrap;">
              ${deepBtn}
              ${settingsBtn}
              ${copyBtn}
            </div>
            ${metaHtml}
          `;
          qqxBindCopyButtons();
          const btn = el.querySelector('[data-media-force-btn]');
          if (btn) {
            btn.addEventListener('click', () => {
              el.setAttribute('data-media-force', '1');
              el.removeAttribute('data-media-resolved');
              el.removeAttribute('data-media-attempts');
              qqxResolveMediaBox(el);
            });
          }
          el.setAttribute("data-media-resolved", "1");
          el.removeAttribute("data-media-resolving");
          return;
        }

        if (reason === "cooldown") {
          const retry = (data && data.retry_after_s != null) ? String(data.retry_after_s) : "?";
          renderError(`冷却中：请 ${retry}s 后重试（避免重复扫盘）`);
        } else {
          renderError("本地缓存未命中（深度解析未找到）");
        }

        el.setAttribute("data-media-resolved", "1");
        el.removeAttribute("data-media-resolving");
        return;
      }

      // pending
      const scanned = (data && data.media_index_scanned != null) ? String(data.media_index_scanned) : "?";
      const indexed = (data && data.media_index_indexed != null) ? String(data.media_index_indexed) : "?";
      updatePlaceholder(`查找本地缓存中… scanned=${scanned} indexed=${indexed}`);

      if (attempts < 12) {
        const delay = Math.min(2200, 350 + attempts * 260);
        setTimeout(loop, delay);
        return;
      }

      // 超过次数：不再忙等，等待用户滚动/刷新再触发
      el.removeAttribute("data-media-resolving");
      updatePlaceholder("仍在查找中…（可稍后再次进入该会话/滚动触发）");
    } catch (e) {
      renderError(e && e.message ? e.message : String(e));
      el.removeAttribute("data-media-resolving");
    }
  };

  updatePlaceholder("查找本地缓存中…");
  loop();
}

async function qqxLoadSessionMessages() {
  const page = document.querySelector("[data-session-page]");
  if (!page) return;

  const recentRowId = (page.getAttribute("data-recent-rowid") || "").trim();
  if (!recentRowId) return;

  const mode = (page.getAttribute("data-mode") || "fast").trim() || "fast";

  const chat = document.getElementById("chat");
  if (!chat) return;

  const sourceTable = document.getElementById("source-table");
  const sourceRaw = document.getElementById("source-raw");

  const cur = new URL(window.location.href);
  const api = new URL(`/api/session/${encodeURIComponent(recentRowId)}/messages`, window.location.origin);
  for (const k of ["after_rowid", "after_seq", "after", "q", "deep"]) {
    const v = cur.searchParams.get(k);
    if (v != null && v !== "") api.searchParams.set(k, v);
  }
  api.searchParams.set("mode", mode);
  api.searchParams.set("limit", "60");

  try {
    const data = await qqxFetchJsonWithTimeout(api.toString(), 6500);

    const messages = Array.isArray(data.messages) ? data.messages : [];

    if (sourceTable) {
      sourceTable.textContent = (data.source && data.source.table) ? String(data.source.table) : "";
    }
    if (sourceRaw) {
      try { sourceRaw.textContent = JSON.stringify(data.source || {}, null, 2); }
      catch (_) { sourceRaw.textContent = String(data.source || ""); }
    }

    const nextAfterRowId = parseInt(data.next_after_rowid || "0", 10) || 0;
    const nextAfterSeq = parseInt(data.next_after_seq || "0", 10) || 0;
    const endReached = !!data.end_reached;

    const btn = document.querySelector("[data-load-more]");
    if (btn) {
      btn.setAttribute("data-next-after-rowid", String(nextAfterRowId));
      btn.setAttribute("data-next-after-seq", String(nextAfterSeq));
      btn.disabled = endReached || !nextAfterRowId;
      btn.textContent = (endReached || !nextAfterRowId) ? "已到底" : "加载更多";
    }

    const spanRowId = document.getElementById("next-after-rowid");
    if (spanRowId) spanRowId.textContent = String(nextAfterRowId);
    const spanSeq = document.getElementById("next-after-seq");
    if (spanSeq) spanSeq.textContent = String(nextAfterSeq);

    if (!messages.length) {
      chat.innerHTML = `
        <div class="msg-row system">
          <div class="bubble system">
            <div class="content-text">没有可显示的消息。</div>
          </div>
        </div>`;
    } else {
      chat.innerHTML = messages.map((m) => qqxRenderMessageBubble(m, recentRowId)).join("");
    }

    // 记录已渲染 rowid：后续“加载更多”避免重复插入
    try {
      const s = new Set();
      for (const m of messages) {
        if (m && m.rowid != null) s.add(String(m.rowid));
      }
      window.__qqxSeenMsgRowids = s;
    } catch (_) {}

    // 重新绑定异步渲染出来的按钮/详情
    qqxBindCopyButtons();
    qqxBindMessageRawDetails();
    qqxBindLazyMedia();

    // 若输入框已有 q，则触发一次过滤（消息是异步注入的）
    const input = document.getElementById("message-search");
    if (input && input.value) {
      input.dispatchEvent(new Event("input"));
    }

    // 异步注入后再滚到底
    qqxAutoScrollSessionBottom();
  } catch (e) {
    const msg = (e && e.message) ? e.message : String(e);
    if (sourceTable) sourceTable.textContent = "(加载失败)";
    if (sourceRaw) sourceRaw.textContent = msg;

    chat.innerHTML = `
      <div class="msg-row system">
        <div class="bubble system">
          <div class="content-text">加载失败：${qqxEscapeHtml(msg)}</div>
        </div>
      </div>`;
  }
}

async function qqxLoadMoreSessionMessages() {
  const page = document.querySelector("[data-session-page]");
  if (!page) return;

  const recentRowId = (page.getAttribute("data-recent-rowid") || "").trim();
  if (!recentRowId) return;

  const mode = (page.getAttribute("data-mode") || "fast").trim() || "fast";
  const chat = document.getElementById("chat");
  const content = document.querySelector(".content");
  const btn = document.querySelector("[data-load-more]");
  if (!chat || !content || !btn) return;
  if (btn.disabled) return;

  const nextAfterRowId = parseInt(btn.getAttribute("data-next-after-rowid") || btn.getAttribute("data-next-after") || "0", 10) || 0;
  const nextAfterSeq = parseInt(btn.getAttribute("data-next-after-seq") || "0", 10) || 0;
  if (!nextAfterRowId) return;

  const oldLabel = btn.textContent;
  btn.textContent = "加载中…";
  btn.disabled = true;

  try {
    const cur = new URL(window.location.href);
    const api = new URL(`/api/session/${encodeURIComponent(recentRowId)}/messages`, window.location.origin);
    // 拉取更旧一页：after_* 使用按钮的 next_*（keyset paging）
    api.searchParams.set("after_rowid", String(nextAfterRowId));
    if (nextAfterSeq) api.searchParams.set("after_seq", String(nextAfterSeq));
    api.searchParams.set("mode", mode);
    api.searchParams.set("limit", "60");
    // 保留 deep/q（若是深度搜索模式，继续向更旧扫描）
    for (const k of ["q", "deep"]) {
      const v = cur.searchParams.get(k);
      if (v != null && v !== "") api.searchParams.set(k, v);
    }

    const beforeH = content.scrollHeight;
    const beforeTop = content.scrollTop;

    const data = await qqxFetchJsonWithTimeout(api.toString(), 6500);
    const messages = Array.isArray(data.messages) ? data.messages : [];
    const nextAfterRowId2 = parseInt(data.next_after_rowid || "0", 10) || 0;
    const nextAfterSeq2 = parseInt(data.next_after_seq || "0", 10) || 0;
    const endReached = !!data.end_reached;

    let seen = null;
    try {
      if (!window.__qqxSeenMsgRowids) window.__qqxSeenMsgRowids = new Set();
      seen = window.__qqxSeenMsgRowids;
    } catch (_) {}

    // 过滤重复（偶发：服务器重试或 rowid 游标边界）
    const filtered = [];
    for (const m of messages) {
      const rid = (m && m.rowid != null) ? String(m.rowid) : "";
      if (!rid) continue;
      if (seen && seen.has(rid)) continue;
      filtered.push(m);
      if (seen) seen.add(rid);
    }

    if (filtered.length) {
      const html = filtered.map((m) => qqxRenderMessageBubble(m, recentRowId)).join("");
      chat.insertAdjacentHTML("afterbegin", html);

      // 重新绑定插入出来的按钮/详情
      qqxBindCopyButtons();
      qqxBindMessageRawDetails();
      qqxBindLazyMedia();

      // 保持当前位置：把“新增高度”补偿到 scrollTop，避免跳动
      const afterH = content.scrollHeight;
      const delta = afterH - beforeH;
      content.scrollTop = beforeTop + delta;
    }

    // 更新按钮游标
    btn.setAttribute("data-next-after-rowid", String(nextAfterRowId2));
    btn.setAttribute("data-next-after-seq", String(nextAfterSeq2));
    btn.disabled = endReached || !nextAfterRowId2;
    btn.textContent = (endReached || !nextAfterRowId2) ? "已到底" : (oldLabel || "加载更多");

    const spanRowId = document.getElementById("next-after-rowid");
    if (spanRowId) spanRowId.textContent = String(nextAfterRowId2);
    const spanSeq = document.getElementById("next-after-seq");
    if (spanSeq) spanSeq.textContent = String(nextAfterSeq2);
  } catch (e) {
    btn.disabled = false;
    btn.textContent = oldLabel || "加载更多";
    const msg = (e && e.message) ? e.message : String(e);
    chat.insertAdjacentHTML("afterbegin", `
      <div class="msg-row system">
        <div class="bubble system">
          <div class="content-text">加载更多失败：${qqxEscapeHtml(msg)}</div>
        </div>
      </div>`);
  }
}

function qqxAutoScrollSessionBottom() {
  if (!window.location.pathname.startsWith("/session/")) return;

  const url = new URL(window.location.href);
  const afterRowId = parseInt(url.searchParams.get("after_rowid") || url.searchParams.get("after") || "0", 10) || 0;
  const afterSeq = parseInt(url.searchParams.get("after_seq") || "0", 10) || 0;
  // 仅在第一页自动滚到底（避免用户在翻旧消息时被强制拉回底部）
  if (afterRowId > 0 || afterSeq > 0) return;

  const content = document.querySelector(".content");
  const scroller = (() => {
    if (content && (content.scrollHeight - content.clientHeight > 4)) return content;
    return document.scrollingElement || document.documentElement || document.body;
  })();

  const scroll = () => {
    try { scroller.scrollTop = scroller.scrollHeight; } catch (_) {}
    const last = document.querySelector('.chat .msg-row:last-child');
    if (last && last.scrollIntoView) {
      try { last.scrollIntoView({ block: 'end' }); } catch (_) {}
    }
  };
  const schedule = () => { requestAnimationFrame(() => requestAnimationFrame(scroll)); };
  // 两帧确保布局稳定
  schedule();
  // 图片/视频等资源异步撑高时再补几次（移动端 WebView 更常见）
  setTimeout(scroll, 160);
  setTimeout(scroll, 600);
  window.addEventListener("load", scroll, { once: true });
  document.querySelectorAll(".chat img").forEach((img) => {
    img.addEventListener("load", scroll, { once: true });
    img.addEventListener("error", scroll, { once: true });
  });
}

document.addEventListener("DOMContentLoaded", () => {
  qqxBindCopyButtons();
  qqxBindSessionSearch();
  qqxBindLoadMore();
  qqxBindMessageSearch();
  qqxBindDeepSearch();
  qqxBindMessageRawDetails();
  qqxBindSettingsPage();
  qqxLoadSessionMessages();
  qqxAutoScrollSessionBottom();
  qqxBindLazyMedia();
});
