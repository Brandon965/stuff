/* ------------------------------------------------------------------ jobs */
function inputsList() { const v = $("#inputs").value.trim().replace(/^"|"$/g, "").trim(); return v ? [v] : []; }   // a single file
async function submit(kind, extra = {}, mutate = null) {
  const inputs = inputsList();
  const c = cleanCfg(); if (mutate) mutate(c);
  try { return (await api("/api/jobs", { method: "POST", body: { kind, config: c, inputs, live: liveEnabled(), ...extra } })).ids; }
  catch (e) { toast(e.message, "bad"); return null; }
}
function applyState(d) {
  jobs = d.jobs || []; QS = { paused: !!d.paused, order: d.order || [] };
  jobEvents(); renderJobs(); renderBench(); checkPreview(); updateStopButtons();
  if (d.log && selJob && d.log.id === selJob) {
    const L = $("#log"), stick = L.scrollTop + L.clientHeight >= L.scrollHeight - 30;
    const text = d.log.lines.join("\n");
    if (L.textContent !== text) { L.textContent = text; if (stick) L.scrollTop = L.scrollHeight; }
    const j = jobs.find(x => x.id === selJob);
    if (j) { const t = "— " + j.name + " (" + j.kind + ")"; $("#logTitle").textContent = t; $("#logTitle").title = t; }
  }
}
// ----- live updates: Server-Sent Events (/api/events), with a polling fallback if the stream cannot be opened -----
let ES = { src: null, retry: 0, timer: null };
const logTail = () => ($("#log") && $("#log").textContent.length > 120000 ? 600 : 300);
function esUrl() {
  const q = new URLSearchParams();
  if (selJob) { q.set("sel", selJob); q.set("tail", String(logTail())); }
  return "/api/events" + (q.toString() ? "?" + q : "");
}
const esLive = () => !!(ES.src && ES.src !== false);
function esStart() {
  if (typeof EventSource !== "function") { ES.src = false; return; }
  esClose();
  const es = new EventSource(esUrl());
  ES.src = es;
  es.addEventListener("state", e => {
    ES.retry = 0;
    let d; try { d = JSON.parse(e.data); } catch { return; }
    applyState(d);
  });
  es.onopen = () => { ES.retry = 0; };
  es.onerror = () => {
    // a stream that keeps failing (a proxy that buffers, an old browser): fall back to polling for a while
    if (es.readyState === EventSource.CLOSED) {
      esClose(); ES.src = false;
      ES.retry++;
      if (ES.retry > 3) { poll(); return; }
      ES.timer = setTimeout(() => { ES.src = false; esStart(); }, 1500 * ES.retry);
    }
  };
}
function esClose() { if (ES.src && ES.src !== false) { ES.src.close(); ES.src = null; } }
// picking another job for the log view: reconnect so the stream carries its lines (one request, not a poll)
function esSync() { if (esLive()) esStart(); }
async function poll() {
  if (esLive()) return;                           // the stream pushes exactly this
  try { applyState(await api(esUrl())); } catch {}
  setTimeout(poll, jobs.some(j => j.status === "running" || j.status === "queued") ? 1000 : 2500);
}
const fpsHist = new Map(), prevStatus = new Map();
let jobsSeen = false;
function jobEvents() {
  for (const j of jobs) {
    if (j.status === "running" && j.progress && j.progress.fps > 0) { const h = fpsHist.get(j.id) || []; h.push(j.progress.fps); if (h.length > 150) h.shift(); fpsHist.set(j.id, h); }
    const was = prevStatus.get(j.id);
    if (jobsSeen && was && was !== j.status) {
      if (j.kind === "encode") {
        if (j.status === "done") estSoon();
        if (j.status === "done") toast(`Finished ${j.name}` + (j.result && j.result.out_size ? ` — ${j.result.out_size} in ${fmtT(j.result.seconds || 0)}` : ""), "ok", { ms: 9000, action: { label: "Job log", fn: () => { selJob = j.id; dockOpen("log"); poll_now(); } } });
        else if (j.status === "failed") toast(`${j.name} failed: ${j.error || "see the job log"}`, "bad", { ms: 0, action: { label: "Open job log", fn: () => { selJob = j.id; dockOpen("log"); poll_now(); } } });
        else if (j.status === "cancelled") toast(`${j.name} was cancelled.`, "warn");
      } else if (j.kind === "preview" && j.status === "failed") toast(`Preview failed: ${j.error || "see the job log"}`, "bad", { ms: 0, action: { label: "Open job log", fn: () => { selJob = j.id; dockOpen("log"); poll_now(); } } });
      else if (j.kind === "bench" && j.status === "done") toast(`Benchmark finished${j.result && j.result.fps ? ": " + j.result.fps.toFixed(2) + " fps" : ""}.`, "ok");
      else if (j.kind === "bench" && j.status === "failed") toast(`Benchmark failed: ${j.error || "see the job log"}`, "bad", { ms: 0 });
    }
    prevStatus.set(j.id, j.status);
  }
  jobsSeen = true;
}
function sparkEl(h) {
  if (!h || h.length < 2) return null;
  const mx = Math.max(...h, 0.01), n = h.length, pts = h.map((v, i) => `${(i / (n - 1) * 100).toFixed(1)},${(25 - v / mx * 23).toFixed(1)}`);
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 100 26"); s.setAttribute("preserveAspectRatio", "none"); s.setAttribute("class", "qspark");
  s.innerHTML = `<path d="M0,26 L${pts.join(" L")} L100,26 Z"/><polyline points="${pts.join(" ")}"/>`;
  s.append(Object.assign(document.createElementNS("http://www.w3.org/2000/svg", "title"), { textContent: `fps over time (peak ${mx.toFixed(1)})` }));
  return s;
}
let QS = { paused: false, order: [] };
function qBarRender() {
  const b = $("#btnQPause"); if (!b) return;
  b.textContent = QS.paused ? "Resume queue" : "Pause queue";
  b.classList.toggle("primary", QS.paused);
  const waiting = jobs.filter(j => j.kind === "encode" && j.status === "queued").length;
  const n = $("#qNote");
  n.style.display = QS.paused ? "" : "none";
  n.textContent = `Queue paused: ${waiting ? waiting + " job" + (waiting > 1 ? "s" : "") + " waiting. " : ""}A running job keeps going (pause it with its own button); previews and benchmarks still run.`;
}
async function qPauseToggle() { try { QS = { ...QS, ...(await api("/api/queue/pause", { method: "POST", body: { paused: !QS.paused } })) }; } catch (e) { toast(e.message, "bad"); } qBarRender(); poll_now(); }
async function qMove(id, action, to) { try { await api("/api/queue/move", { method: "POST", body: { id, action, to } }); } catch (e) { toast(e.message, "bad"); } poll_now(); }
async function jobPause(j) { try { await api("/api/jobs/" + j.id + "/pause", { method: "POST", body: { paused: !j.paused } }); } catch (e) { toast(e.message, "bad"); } poll_now(); }
function ringEl(j, pct) {
  const C = 2 * Math.PI * 13, p = j.status === "done" ? 100 : pct, st = j.paused ? "paused" : j.status;
  const txt = j.paused ? "❚❚" : j.status === "done" ? "✓" : j.status === "failed" ? "✕" : j.status === "cancelled" ? "–" : j.status === "queued" ? (j.qpos != null && j.kind === "encode" ? (QS.order.filter(i => (jobs.find(x => x.id === i) || {}).kind === "encode").indexOf(j.id) + 1 || "…") : "…") : Math.round(p) + "";
  const r = el("div", { class: "ring " + st });
  r.innerHTML = `<svg viewBox="0 0 32 32"><circle class="bg" cx="16" cy="16" r="13"/><circle class="fg" cx="16" cy="16" r="13" stroke-dasharray="${C.toFixed(2)}" stroke-dashoffset="${(C * (1 - (j.status === "failed" || j.status === "cancelled" ? 100 : p) / 100)).toFixed(2)}"/></svg>`;
  r.append(el("b", {}, txt)); return r;
}
function renderJobs() {
  const box = $("#jobs"); box.replaceChildren();
  const all = jobs.filter(j => j.kind === "encode");
  const run = all.filter(j => j.status === "running"), queued = all.filter(j => j.status === "queued").sort((a, b) => (a.qpos ?? 1e9) - (b.qpos ?? 1e9));
  const done = all.filter(j => j.status !== "running" && j.status !== "queued").reverse();
  const list = [...run, ...queued, ...done];
  $("#jobsEmpty").style.display = list.length ? "none" : "";
  const active = run.length + queued.length;
  $("#qCount").textContent = QS.paused && queued.length ? `(paused, ${queued.length} waiting)` : active ? `(${active} active)` : list.length ? `(${list.length})` : "";
  qBarRender();
  list.forEach(j => {
    const p = j.progress, pct = p.total ? Math.min(100, p.frame / p.total * 100) : 0, live = j.status === "running" || j.status === "queued";
    const qi = queued.indexOf(j);
    const meta = [];
    if (j.paused) meta.push("paused");
    else if (live) { if (p.total) meta.push(`${p.frame}/${p.total}`); if (p.fps) meta.push(p.fps.toFixed(2) + " fps"); if (j.eta) meta.push("ETA " + fmtT(j.eta)); if (j.status === "running" && !p.total) meta.push("starting (model compile / indexing)…"); if (j.status === "queued") meta.push(QS.paused ? "waiting (queue paused)" : "waiting"); }
    if (j.status === "done") meta.push(`${j.result.out_size || ""} · ${fmtT(j.result.seconds || 0)}` + (j.result.fps ? ` · ${j.result.fps.toFixed(2)} fps avg` : ""));
    if (j.status === "failed") meta.push(j.error || "failed");
    const thumb = el("div", { class: "qthumb", style: `background-image:url('/api/thumb?path=${encodeURIComponent(j.input)}&t=1&w=168')` }, ringEl(j, pct));
    const mv = (label, title, act, dis) => el("button", { class: "small", title, disabled: dis, onclick: e => { e.stopPropagation(); qMove(j.id, act); } }, label);
    const card = el("div", { class: "qjob" + (selJob === j.id ? " sel" : "") + (j.status === "queued" ? " dq" : ""), "data-id": j.id, onclick: () => { selJob = j.id; renderJobs(); } },
      thumb,
      el("div", { class: "qbody" },
        el("div", { class: "t" }, el("span", { class: "n", title: j.input }, j.name), el("span", { class: "st " + (j.paused ? "paused" : j.status) }, j.paused ? "paused" : j.status)),
        el("div", { class: "qmeta", title: `${j.model || "?"} · ${j.backend}` }, `${j.model || "filters only"} · ${j.backend}`),
        el("div", { class: "qmeta", title: meta.join("  ·  ") }, meta.join("  ·  ") || " "),
        sparkEl(fpsHist.get(j.id)),
        j.output && j.status === "done" ? el("div", { class: "qmeta", style: "white-space:normal;word-break:break-all", title: j.output }, j.output) : null,
        el("div", { class: "qacts" },
          el("button", { class: "small", onclick: e => { e.stopPropagation(); selJob = j.id; dockOpen("log"); poll_now(); } }, "Log"),
          j.status === "running" && j.live ? el("button", { class: "small" + (LIVE.hidden.has(j.id) ? "" : " primary"), title: "Show or hide the frames as they are rendered (shown automatically)", onclick: e => { e.stopPropagation(); liveToggle(j.id); } }, "Live") : null,
          j.status === "running" ? el("button", { class: "small", title: j.paused ? "Resume this job" : "Suspend this job's processes (frees the GPU/CPU; resume any time)", onclick: e => { e.stopPropagation(); jobPause(j); } }, j.paused ? "Resume" : "Pause") : null,
          j.status === "queued" ? [mv("⤒", "Move to the front", "top", qi === 0), mv("↑", "Move up", "up", qi === 0), mv("↓", "Move down", "down", qi === queued.length - 1), mv("⤓", "Move to the back", "bottom", qi === queued.length - 1)] : null,
          live ? el("button", { class: "small danger", onclick: e => { e.stopPropagation(); api("/api/jobs/" + j.id + "/cancel", { method: "POST" }).then(poll_now); } }, "Cancel") : null)));
    if (j.status === "queued" && queued.length > 1) {          // drag a waiting job to a new place in the line
      card.draggable = true;
      card.addEventListener("dragstart", e => { e.dataTransfer.effectAllowed = "move"; try { e.dataTransfer.setData("text/plain", j.id); } catch {} card.classList.add("dragging"); });
      card.addEventListener("dragend", () => card.classList.remove("dragging"));
      card.addEventListener("dragover", e => { e.preventDefault(); card.classList.add("dropover"); });
      card.addEventListener("dragleave", () => card.classList.remove("dropover"));
      card.addEventListener("drop", e => { e.preventDefault(); card.classList.remove("dropover"); let id = ""; try { id = e.dataTransfer.getData("text/plain"); } catch {} if (id && id !== j.id) qMove(id, "to", qi); });
    }
    box.append(card);
  });
}

let pollTimer = null;
function poll_now() { if (esLive()) { esSync(); return; }   // the stream pushes the change itself
  clearTimeout(pollTimer); Promise.all([api("/api/jobs"), api("/api/queue").catch(() => QS)]).then(([j, q]) => { jobs = j; QS = q; jobEvents(); renderJobs(); renderBench(); checkPreview(); updateStopButtons(); }); }
const isActive = (j, kind) => (j.status === "running" || j.status === "queued") && (!kind || j.kind === kind);
function updateStopButtons() {
  $("#btnPvCancel").style.display = jobs.some(j => isActive(j, "preview")) ? "" : "none";
  $("#btnBnCancel").style.display = jobs.some(j => isActive(j, "bench")) ? "" : "none";
  $("#btnStopAll").style.display = jobs.some(j => isActive(j)) ? "" : "none";
}
async function cancelAll(kind) { try { await api("/api/jobs/cancel_all", { method: "POST", body: kind ? { kind } : {} }); } catch (e) { toast(e.message, "bad"); } poll_now(); }

let benchEstId = null;
const STAGE_HINT = {
  decode: "Decoding the source is the limit. Try another source filter (BestSource / FFMS2 / L-SMASH) or put the file on a faster drive.",
  pre: "Your pre filters cost the most. Heavy denoisers (BM3D, KNLMeans, MVDegrain) are slow: lower the radius / strength or run them on Y only.",
  model: "The model is the bottleneck, which is normal. Try FP16, a smaller tile only if VRAM is the issue (bigger tiles are faster), more streams, or a lighter model.",
  full: "Output conversion and post filters cost the most: check the post filters and any final resize.",
  encode: "The encoder is the limit. Use a faster preset, a GPU encoder (AMF), or raise the CRF.",
};
function stageBreakdown(j) {
  const st = (j.result.stages || []).filter(x => x.fps > 0);
  if (!st.length) return null;
  const rows = []; let prev = 0;
  st.forEach(x => { const t = 1000 / x.fps; rows.push({ ...x, t, own: Math.max(0, t - prev) }); prev = Math.max(prev, t); });
  const sum = rows.reduce((a, r) => a + r.own, 0) || 1;
  rows.forEach(r => r.share = r.own / sum);
  const top = rows.reduce((a, r) => r.own > a.own ? r : a, rows[0]);
  const colors = ["#6c7bd9", "#a07be0", "#4da3ff", "#3fbf86", "#e2b04a", "#ee8a6a", "#6ac3d9"];
  const bar = el("div", { class: "stbar" }, rows.map((r, i) => el("span", { style: `flex:${Math.max(r.share, 0.01)};background:${colors[i % colors.length]}`, title: `${r.label}: ${r.own.toFixed(1)} ms/frame` }, r.share > 0.08 ? Math.round(r.share * 100) + "%" : "")));
  const kind = top.id.startsWith("model") ? "model" : top.id;
  return el("div", { class: "stages" }, bar,
    el("table", {}, el("tbody", {}, rows.map((r, i) => el("tr", {}, el("td", {}, el("i", { class: "sw", style: `background:${colors[i % colors.length]}` }), r.label),
      el("td", { style: "text-align:right" }, r.own.toFixed(1) + " ms/frame"), el("td", { style: "text-align:right" }, Math.round(r.share * 100) + "%"), el("td", { class: "dim", style: "text-align:right" }, r.fps.toFixed(1) + " fps cumulative"))))),
    el("p", { class: "note" }, el("b", {}, "Slowest part: " + top.label + ". "), STAGE_HINT[kind] || ""));
}
function renderBench() {
  const rows = jobs.filter(j => j.kind === "bench" && (j.status === "done" || j.status === "running" || j.status === "queued" || j.status === "failed")).reverse();
  const t = $("#bnTable"); t.replaceChildren();
  if (!rows.length) return;
  t.append(el("table", {}, el("thead", {}, el("tr", {}, ["Model", "Backend", "Output", "Init", "Speed"].map(h => el("th", {}, h)))),
    el("tbody", {}, rows.map(j => el("tr", {},
      el("td", {}, j.model || "?"), el("td", {}, j.backend),
      el("td", {}, j.result.out_size || "–"),
      el("td", {}, j.result.init_seconds != null ? fmtT(j.result.init_seconds) : "–"),
      el("td", {}, j.status === "done" ? (j.result.fps ? j.result.fps.toFixed(2) + " fps" : "–") : j.status === "failed" ? "failed" : (j.result.stage_now ? j.result.stage_now + "… " : "") + (j.progress.fps ? j.progress.fps.toFixed(1) + " fps" : j.status)))))));
  const last = rows.find(j => j.result && j.result.stages && j.result.stages.length);
  if (last) { const b = stageBreakdown(last); if (b) { t.append(el("h3", { style: "margin:14px 0 6px;font-size:12px;text-transform:uppercase;letter-spacing:.8px;color:var(--dim)" }, "Where the time goes" + (last.status === "running" ? " (so far)" : "")), b); }
    if (last.status === "done" && last.result.fps && benchEstId !== last.id) { benchEstId = last.id; estSoon(); } }
}
