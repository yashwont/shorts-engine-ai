(() => {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];

  const store = {
    get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* storage unavailable */ } },
  };

  const state = {
    tab: "link", file: null, cfg: null, jobId: null, pollTimer: null, logSeen: 0,
    opts: Object.assign({ mode: "local", aspect_ratio: "9:16", quality: "1080", num_clips: 3, language: "", captions: "none", framing: "fit" }, store.get("opts", {})),
    rr: { aspect_ratio: "9:16", captions: "none", framing: "fit", num_clips: 3 },  // re-render panel
    rrJob: null,
  };
  const STAGES = ["download", "transcribe", "highlights", "clip"];

  // ---- helpers -----------------------------------------------------------
  function toast(msg) {
    const el = document.createElement("div");
    el.className = "toast"; el.textContent = msg;
    $("#toasts").appendChild(el);
    setTimeout(() => el.remove(), 4500);
  }
  const fmtTime = (s) => {
    s = Math.max(0, Math.round(s || 0));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  };
  const ago = (t) => {
    const d = Date.now() / 1000 - t;
    if (d < 60) return "just now";
    if (d < 3600) return `${Math.floor(d / 60)} min ago`;
    if (d < 86400) return `${Math.floor(d / 3600)} h ago`;
    return new Date(t * 1000).toLocaleDateString();
  };
  async function api(url, opts) {
    const r = await fetch(url, opts);
    let data = {};
    try { data = await r.json(); } catch { /* non-JSON */ }
    if (!r.ok) throw new Error(data.error || `Request failed (${r.status})`);
    return data;
  }

  // ---- theme -------------------------------------------------------------
  const root = document.documentElement;
  const savedTheme = store.get("theme", null);
  if (savedTheme) root.dataset.theme = savedTheme;
  $("#theme-btn").addEventListener("click", () => {
    const dark = root.dataset.theme
      ? root.dataset.theme === "dark"
      : matchMedia("(prefers-color-scheme: dark)").matches;
    root.dataset.theme = dark ? "light" : "dark";
    store.set("theme", root.dataset.theme);
  });

  // ---- option controls ---------------------------------------------------
  function syncSeg(id, key, obj = state.opts) {
    $$(`#${id} button`).forEach((b) => b.setAttribute("aria-checked", String(b.dataset.v === obj[key])));
  }
  function bindSeg(id, key, obj = state.opts, save = persist) {
    $(`#${id}`).addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b || b.disabled) return;
      obj[key] = b.dataset.v; syncSeg(id, key, obj); save();
    });
  }
  function persist() { store.set("opts", state.opts); }
  bindSeg("seg-mode", "mode"); bindSeg("seg-aspect", "aspect_ratio"); bindSeg("seg-quality", "quality");
  bindSeg("seg-captions", "captions"); bindSeg("seg-framing", "framing");

  // Captions are burned in by the Local engine only.
  function syncEngineDependent() {
    const api = state.opts.mode === "api";
    $$("#seg-captions button").forEach((b) => {
      b.disabled = api;
      b.title = api ? "Captions need the Local engine" : "";
    });
    $$("#seg-framing button").forEach((b) => { b.disabled = api; });
  }

  function syncClips() { $("#clips-val").textContent = state.opts.num_clips; }
  $("#clips-minus").addEventListener("click", () => { state.opts.num_clips = Math.max(1, state.opts.num_clips - 1); syncClips(); persist(); });
  $("#clips-plus").addEventListener("click", () => { state.opts.num_clips = Math.min(10, state.opts.num_clips + 1); syncClips(); persist(); });
  $("#language").addEventListener("change", (e) => { state.opts.language = e.target.value; persist(); });

  function syncAll() {
    syncSeg("seg-mode", "mode"); syncSeg("seg-aspect", "aspect_ratio"); syncSeg("seg-quality", "quality");
    syncSeg("seg-captions", "captions"); syncSeg("seg-framing", "framing"); syncEngineDependent();
    syncClips(); $("#language").value = state.opts.language || "";
  }

  // ---- tabs & file drop --------------------------------------------------
  function setTab(tab) {
    state.tab = tab;
    $$(".tab").forEach((t) => { const on = t.dataset.tab === tab; t.classList.toggle("active", on); t.setAttribute("aria-selected", on); });
    $("#pane-link").hidden = tab !== "link";
    $("#pane-file").hidden = tab !== "file";
  }
  $$(".tab").forEach((t) => t.addEventListener("click", () => setTab(t.dataset.tab)));

  const drop = $("#drop"), fileInput = $("#file");
  function setFile(f) {
    state.file = f;
    drop.classList.toggle("has-file", !!f);
    $("#drop-text").textContent = f ? `${f.name} (${(f.size / 1048576).toFixed(1)} MB)` : "Drop a video here or browse";
    if (f && state.opts.mode === "api") { state.opts.mode = "local"; syncSeg("seg-mode", "mode"); syncEngineDependent(); }
  }
  fileInput.addEventListener("change", () => setFile(fileInput.files[0] || null));
  drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fileInput.click(); } });
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => { const f = e.dataTransfer.files[0]; if (f) setFile(f); });
  // Dropping a file anywhere on the page switches to the File tab.
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", (e) => { e.preventDefault(); const f = e.dataTransfer.files[0]; if (f && e.target !== drop) { setTab("file"); setFile(f); } });

  // ---- config / engine chip ---------------------------------------------
  async function loadConfig() {
    try { state.cfg = await api("/api/config"); } catch { state.cfg = null; return; }
    const c = state.cfg;
    const chip = $("#engine-chip");
    const ready = state.opts.mode === "local" ? c.local_ready : c.api_ready;
    chip.className = "chip " + (ready ? "ok" : "bad");
    chip.textContent = state.opts.mode === "local"
      ? `Local · ${c.provider} ${c.local_ready ? "ready" : "key missing"}`
      : `Cloud API ${c.api_ready ? "ready" : "key missing"}`;
    chip.title = ready ? "" : "Add the key to your .env file and restart the app.";
    $$("#seg-mode button").forEach((b) => {
      const ok = b.dataset.v === "local" ? c.local_ready : c.api_ready;
      b.disabled = !ok;
      b.title = ok ? "" : "Key missing in .env";
    });
    // If the saved engine isn't usable, pick one that is.
    if (!c.local_ready && c.api_ready) state.opts.mode = "api";
    if (c.local_ready && !c.api_ready) state.opts.mode = "local";
    syncSeg("seg-mode", "mode");
    syncEngineDependent();
    return c;
  }
  $("#seg-mode").addEventListener("click", () => setTimeout(loadConfig, 0));

  // ---- submit ------------------------------------------------------------
  function showError(msg) { const e = $("#form-error"); e.textContent = msg || ""; e.hidden = !msg; }

  $("#form").addEventListener("submit", async (e) => {
    e.preventDefault(); showError("");
    const fd = new FormData();
    if (state.tab === "file") {
      if (!state.file) return showError("Choose a video file first.");
      fd.append("file", state.file);
    } else {
      const src = $("#source").value.trim();
      if (!src) return showError("Paste a video link first.");
      fd.append("source", src);
    }
    const o = state.opts;
    fd.append("mode", o.mode); fd.append("aspect_ratio", o.aspect_ratio); fd.append("quality", o.quality);
    fd.append("num_clips", o.num_clips); fd.append("language", o.language || "");
    fd.append("captions", o.mode === "api" ? "none" : o.captions);
    fd.append("framing", o.framing || "fit");
    const btn = $("#go"); btn.disabled = true; btn.textContent = "Starting…";
    try {
      const { id } = await api("/api/jobs", { method: "POST", body: fd });
      startWatching(id);
    } catch (err) { showError(err.message); }
    finally { btn.disabled = false; btn.textContent = "Generate shorts"; }
  });

  // ---- progress ----------------------------------------------------------
  function startWatching(id) {
    clearTimeout(state.pollTimer);
    state.jobId = id; state.logSeen = 0; $("#log").textContent = "";
    $("#results").hidden = true; $("#progress-card").hidden = false; $("#create-card").hidden = true;
    $("#cancel").hidden = false;
    poll();
  }

  function renderSteps(job) {
    const idx = job.status === "done" ? STAGES.length : STAGES.indexOf(job.stage);
    $$("#steps li").forEach((li) => {
      const i = STAGES.indexOf(li.dataset.s);
      li.classList.toggle("done", i < idx);
      li.classList.toggle("active", i === idx && job.status === "running");
    });
    const cp = job.clip_progress;
    $("#clip-count").textContent = cp && job.status === "running" ? `${cp.current}/${cp.total}` : "";
    let pct = (Math.max(idx, 0) / STAGES.length) * 100;
    if (cp && idx === STAGES.indexOf("clip")) pct = ((3 + (cp.current - 1) / cp.total) / STAGES.length) * 100;
    $("#bar-fill").style.width = `${job.status === "done" ? 100 : Math.max(pct, 4)}%`;
  }

  async function poll() {
    let job;
    try { job = await api(`/api/jobs/${state.jobId}?since=${state.logSeen}`); }
    catch (err) { toast(err.message); state.pollTimer = setTimeout(poll, 2000); return; }
    if (job.log.length) {
      const pre = $("#log"), atEnd = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 20;
      pre.textContent += job.log.join("\n") + "\n";
      if (atEnd) pre.scrollTop = pre.scrollHeight;
    }
    state.logSeen = job.log_total;
    $("#job-source").textContent = job.label;
    renderSteps(job);

    if (job.status === "queued" || job.status === "running") {
      $("#job-title").textContent = "Working…";
      state.pollTimer = setTimeout(poll, 900);
      return;
    }
    // finished
    $("#cancel").hidden = true;
    if (job.status === "done") { $("#progress-card").hidden = true; renderResults(job); }
    else {
      $("#job-title").textContent = job.status === "cancelled" ? "Cancelled" : "Something went wrong";
      if (job.error) { const el = $("#log"); el.textContent += `\n${job.error}\n`; $("#log-wrap").open = true; toast(job.error); }
      $("#create-card").hidden = false;
      showError(job.status === "failed" ? job.error : "");
    }
    loadHistory();
  }

  $("#cancel").addEventListener("click", async () => {
    try { await api(`/api/jobs/${state.jobId}/cancel`, { method: "POST" }); $("#job-title").textContent = "Cancelling…"; }
    catch (err) { toast(err.message); }
  });

  // ---- re-render panel ---------------------------------------------------
  const noop = () => {};
  bindSeg("rr-aspect", "aspect_ratio", state.rr, noop);
  bindSeg("rr-captions", "captions", state.rr, noop);
  bindSeg("rr-framing", "framing", state.rr, noop);
  $("#rr-clips").addEventListener("change", (e) => { state.rr.num_clips = Number(e.target.value); });

  function setupRerun(job) {
    const panel = $("#rerun");
    const ok = job.status === "done" && job.options.mode === "local";
    panel.hidden = !ok;
    if (!ok) return;
    panel.open = false;
    state.rrJob = job.id;
    const max = Math.max(1, Math.min(10, job.candidates || job.shorts.length || 1));
    Object.assign(state.rr, {
      aspect_ratio: job.options.aspect_ratio,
      captions: job.options.captions || "none",
      framing: job.options.framing || "crop",  // jobs from before this option were crops
      num_clips: Math.min(job.shorts.length || job.options.num_clips, max),
    });
    syncSeg("rr-aspect", "aspect_ratio", state.rr);
    syncSeg("rr-captions", "captions", state.rr);
    syncSeg("rr-framing", "framing", state.rr);
    const sel = $("#rr-clips"); sel.replaceChildren();
    for (let i = 1; i <= max; i++) {
      const o = document.createElement("option");
      o.value = i; o.textContent = i === 1 ? "1 clip" : `${i} clips`; sel.appendChild(o);
    }
    sel.value = state.rr.num_clips;
    $("#rr-error").hidden = true;
  }

  $("#rr-go").addEventListener("click", async () => {
    const err = $("#rr-error"); err.hidden = true;
    const btn = $("#rr-go"); btn.disabled = true; btn.textContent = "Starting…";
    try {
      const { id } = await api(`/api/jobs/${state.rrJob}/rerun`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(state.rr),
      });
      $$("#grid video").forEach((v) => v.pause());
      startWatching(id);
    } catch (e) { err.textContent = e.message; err.hidden = false; }
    finally { btn.disabled = false; btn.textContent = "Re-render"; }
  });

  // ---- results -----------------------------------------------------------
  function renderResults(job) {
    $("#create-card").hidden = true;
    $("#progress-card").hidden = true;
    const res = $("#results"); res.hidden = false;
    setupRerun(job);
    $("#results-h").textContent = `${job.shorts.filter((s) => s.file || s.remote_url).length} shorts · ${job.label.length > 50 ? job.label.slice(0, 47) + "…" : job.label}`;
    const n = $("#notice");
    n.hidden = !job.fallback;
    n.textContent = job.fallback ? "No speech was detected, so these are evenly spaced clips rather than ranked highlights." : "";

    const [aw, ah] = job.options.aspect_ratio.split(":").map(Number);
    const grid = $("#grid"); grid.replaceChildren();
    job.shorts.forEach((s, i) => {
      const card = document.createElement("article"); card.className = "clip";
      const url = s.file ? `/media/${job.id}/${s.file}` : s.remote_url;
      if (!url) {
        card.classList.add("failed");
        card.textContent = `Clip ${i + 1} failed: ${s.error || "unknown error"}`;
        grid.appendChild(card); return;
      }
      const v = document.createElement("video");
      v.src = url; v.controls = true; v.preload = "metadata"; v.playsInline = true;
      v.style.aspectRatio = `${aw} / ${ah}`;
      const body = document.createElement("div"); body.className = "body";
      const h = document.createElement("h3"); h.textContent = s.title;
      const meta = document.createElement("div"); meta.className = "meta";
      const tag = (t, c) => { const x = document.createElement("span"); x.className = "tag " + (c || ""); x.textContent = t; meta.appendChild(x); };
      if (s.score) tag(`Score ${s.score}`, "score");
      if (s.start != null) tag(`${fmtTime(s.start)} – ${fmtTime(s.end)}`);
      body.append(h, meta);
      if (s.hook) { const p = document.createElement("p"); p.className = "hook"; p.textContent = `“${s.hook}”`; body.appendChild(p); }
      const tags = Array.isArray(s.hashtags) ? s.hashtags : [];
      if (s.description) { const p = document.createElement("p"); p.className = "desc"; p.textContent = s.description; body.appendChild(p); }
      if (tags.length) { const p = document.createElement("p"); p.className = "tags"; p.textContent = tags.join(" "); body.appendChild(p); }
      const actions = document.createElement("div"); actions.className = "actions";
      const dl = document.createElement("a"); dl.className = "btn"; dl.textContent = "Download";
      dl.href = s.file ? `${url}?download=1` : url; dl.download = ""; if (!s.file) dl.target = "_blank";
      const cp = document.createElement("button"); cp.type = "button"; cp.className = "btn"; cp.textContent = "Copy title";
      cp.addEventListener("click", () => navigator.clipboard.writeText(s.title).then(() => toast("Title copied"), () => toast("Couldn't copy")));
      actions.append(dl, cp);
      if (s.description || tags.length) {
        const cd = document.createElement("button"); cd.type = "button"; cd.className = "btn"; cd.textContent = "Copy description";
        const text = [s.description, tags.join(" ")].filter(Boolean).join("\n\n");
        cd.addEventListener("click", () => navigator.clipboard.writeText(text).then(() => toast("Description copied"), () => toast("Couldn't copy")));
        actions.append(cd);
      }
      card.append(v, body, actions);
      grid.appendChild(card);
    });
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  $("#new-job").addEventListener("click", () => {
    $$("#grid video").forEach((v) => v.pause());
    $("#results").hidden = true; $("#create-card").hidden = false; showError("");
  });

  // ---- history -----------------------------------------------------------
  async function loadHistory() {
    let jobs = [];
    try { jobs = await api("/api/jobs"); } catch { return; }
    const ul = $("#history"); ul.replaceChildren();
    if (!jobs.length) { const li = document.createElement("li"); li.textContent = "Nothing here yet."; li.style.cursor = "default"; ul.appendChild(li); return; }
    jobs.forEach((j) => {
      const li = document.createElement("li");
      const t = document.createElement("span"); t.className = "t ellipsis"; t.textContent = j.label;
      const m = document.createElement("span"); m.className = "m";
      const st = document.createElement("b"); st.className = `st-${j.status}`; st.textContent = j.status;
      m.append(st, ` · ${j.clips} clips · ${j.options.aspect_ratio} · ${ago(j.created)}`);
      const del = document.createElement("button"); del.className = "del"; del.type = "button"; del.textContent = "✕"; del.title = "Delete";
      del.addEventListener("click", async (e) => {
        e.stopPropagation();
        if (!confirm("Delete this job and its clips?")) return;
        try { await api(`/api/jobs/${j.id}`, { method: "DELETE" }); loadHistory(); } catch (err) { toast(err.message); }
      });
      li.append(t, m, del);
      li.addEventListener("click", async () => {
        closeDrawer();
        if (j.status === "running" || j.status === "queued") return startWatching(j.id);
        try {
          const job = await api(`/api/jobs/${j.id}`);
          if (job.status === "done") { state.jobId = job.id; renderResults(job); }
          else toast(job.error || `That job ${job.status}.`);
        } catch (err) { toast(err.message); }
      });
      ul.appendChild(li);
    });
  }
  const drawer = $("#drawer");
  function closeDrawer() { drawer.hidden = true; $("#history-btn").setAttribute("aria-expanded", "false"); }
  $("#history-btn").addEventListener("click", () => {
    const open = drawer.hidden; drawer.hidden = !open;
    $("#history-btn").setAttribute("aria-expanded", String(open)); if (open) loadHistory();
  });
  $("#drawer-close").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });

  // ---- boot --------------------------------------------------------------
  syncAll();
  loadConfig().then((c) => { if (c && c.active_job) startWatching(c.active_job); });
})();
