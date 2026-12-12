/* ------------------------------------------------------------------ preview */
function previewLabel(path) {
  const stem = x => x ? x.split(/[\\/]/).pop().replace(/\.onnx$/i, "") : "";
  const models = (cfg.chain || []).filter(n => n.type === "model" && n.enabled !== false && n.path);
  const first = models[0] || cfg.model;
  const name = path != null ? ((S.models.find(x => x.path === path) || {}).name || stem(path)) : (models.map(n => stem(n.path)).join(" + ") || "filters only");
  const b = S.backends.find(x => x.id === first.backend);
  const bp = (first.backend_params || {})[first.backend] || {};
  const bits = [name, b ? b.name : first.backend];
  const f = b && b.params.find(p => p.key === "fp16");
  if (f) bits.push((bp.fp16 ?? f.default) ? "FP16" : "FP32");
  if (Number(first.tile)) bits.push("tile " + first.tile);
  return bits.join(" · ");
}
function updatePvStatus(extra) {
  $("#btnPreview").disabled = pvPending.size > 0;
  $("#btnPvMulti").disabled = pvPending.size > 0;
  if (extra) $("#pvStatus").textContent = extra;
}
/* ------------------------------------------------------------------ source frame on the timeline
   Clicking / dragging the timeline asks for that frame of the source alone (no model, no filters) and shows it as
   side A in the preview. Requests are coalesced: while one renders, only the newest frame is kept. */
let pvSrcJob = null, pvSrcWant = null, pvSrcTimer = 0, pvSrcFrame = 0, pvSrcShown = -1, pvSrcFps = 24;
function pvShowSource(frame) {
  pvSrcWant = Math.max(0, Math.round(Number(frame) || 0));
  if (pvSrcJob) return;                       // the running one will pick up the newest frame when it finishes
  pvSrcRequest();
}
function pvSrcRequest() {
  clearTimeout(pvSrcTimer);
  const frame = pvSrcWant; pvSrcWant = null;
  if (frame == null) return;
  if (pvSrcShown >= 0 && Math.abs(frame - pvSrcShown) < pvSrcFps / 2) return;   // same picture (the track head moves by a few frames)
  pvSrcFrame = frame;
  submit("preview", { frame, count: 1, src_only: true }).then(ids => {
    if (!ids || !ids.length) { pvSrcJob = null; return; }
    pvSrcJob = ids[0]; selJob = ids[0]; pvPending.set(ids[0], { label: "source", frame, count: 1 });
    updatePvStatus(`Reading source frame ${frame}…`);
    poll_now();
  }).catch(() => { pvSrcJob = null; });
}
function pvSourceDone(j) {
  pvSrcJob = null;
  if (j.status === "done" && j.result.src_img) {
    pvSrcShown = pvSrcFrame;                 // one frame is already on screen: the next request waits for a real step
    pvSrcFps = Math.max(1, Number(j.result.fps) || 24);
    const e = { id: j.id, label: "source", frame: pvSrcFrame, img: j.result.out_img || j.result.src_img,
      size: j.result.out_size || j.result.src_size, srcImg: j.result.src_img, srcSize: j.result.src_size, frames: 1, fps: 24 };
    if (!pvHist.some(x => x.id === e.id)) pvHist.push(e);
    if (pvHist.length > 24) pvHist.shift();
    // The clicked frame becomes side A and a finished result stays on side B, so a click on the timeline shows the
    // original against the upscale. (It used to become B itself - a source against the source - which also hid the
    // result the user had just rendered.)
    const prevB = pvEntry(pvB);
    pvA = e.id;
    if (!prevB) { pvB = e.id; pvShowA = true; }          // nothing rendered yet: both sides are this frame
    renderCompare();
    updatePvStatus("");
  } else if (j.status === "failed" || j.status === "cancelled") {
    updatePvStatus("Could not read that frame — see the log.");
  }
  if (pvSrcWant != null) pvSrcTimer = setTimeout(pvSrcRequest, 40);   // a newer frame was asked for meanwhile
}
window.pvSourceDebug = () => ({ job: pvSrcJob, want: pvSrcWant, frame: pvSrcFrame, pending: [...pvPending.entries()].map(([k, v]) => k + ":" + v.label), res: (j => j ? j.result : null)(pvSrcJob && jobs.find(x => x.id === pvSrcJob)), jobs: jobs.map(x => x.id + ":" + x.status + ":" + (x.result && x.result.out_img || "-")) });
// paths: one or more model paths; each becomes its own preview job (the server runs them one after another)
async function startPreview(paths) {
  const frame = Number($("#pvFrame").value || 0);
  const count = Math.max(1, Math.min(480, Math.round(Number($("#pvCount").value) || 1)));
  const list = paths && paths.length ? paths : [null];      // null = the pipeline exactly as it is
  // A new preview of the same pipeline at the same frames replaces one that has not finished yet (double-clicking,
  // changing the model twice in a row): the old one is cancelled so it does not hold the GPU while the new one waits.
  const supersede = paths && paths.length ? null : samePreviewKey(frame, count);
  if (supersede) await cancelSamePreview(supersede);
  for (const p of list) {
    const label = previewLabel(p);
    const ids = await submit("preview", { frame, count }, p == null ? null : c => {
      const mn = (c.chain || []).find(x => x.type === "model" && x.enabled !== false);
      if (mn) mn.path = p; else (c.chain ||= []).push({ ...newModelNode(), path: p });
    });
    if (!ids) break;
    pvPending.set(ids[0], { label, frame, count, key: paths && paths.length ? "model:" + p : "main" });
    selJob = ids[0];
  }
  updatePvStatus(pvPending.size ? `Rendering ${pvPending.size} preview${pvPending.size > 1 ? "s" : ""}${count > 1 ? " of " + count + " frames" : ""}… (the first run may compile the model)` : "");
  poll_now();
}
// a preview always shows "what I want to see now": an unfinished preview of the same frames is obsolete
function samePreviewKey(frame, count) { return { frame, count }; }
// cancel queued / running previews of the same frame range; returns how many were stopped
async function cancelSamePreview(key) {
  const doomed = [];
  for (const [id, meta] of pvPending) {
    if (meta.key !== "main" || meta.frame !== key.frame || meta.count !== key.count) continue;
    const j = jobs.find(x => x.id === id);
    if (!j || j.kind !== "preview" || !["queued", "running"].includes(j.status)) continue;
    doomed.push(id);
  }
  for (const id of doomed) {
    pvPending.delete(id);
    try { await api("/api/jobs/" + id + "/cancel", { method: "POST" }); } catch {}
  }
  return doomed.length;
}
function checkPreview() {
  if (!pvPending.size) return;
  let added = null, failed = 0;
  for (const [id, meta] of [...pvPending]) {
    const j = jobs.find(x => x.id === id);
    if (!j) { pvPending.delete(id); continue; }
    if (j.status === "done") {
      pvPending.delete(id);
      if (meta.label === "source") { pvSourceDone(j); continue; }
      pvHist.push({ id, label: meta.label, frame: meta.frame, img: j.result.out_img, size: j.result.out_size, srcImg: j.result.src_img, srcSize: j.result.src_size,
        video: j.result.out_video, srcVideo: j.result.src_video, frames: j.result.frames || 1, fps: j.result.fps || 24 });
      if (pvHist.length > 24) pvHist.shift();
      added = pvHist[pvHist.length - 1];
    } else if (j.status === "failed" || j.status === "cancelled") { pvPending.delete(id); if (meta.label === "source") pvSourceDone(j); else failed++; }
  }
  if (added) {
    pvB = added.id;
    const prev = pvHist.slice(0, -1).reverse().find(e => e.frame === added.frame);
    pvA = prev ? prev.id : "src";
    renderCompare();
  }
  const left = pvPending.size;
  updatePvStatus(left ? `Rendering… ${left} preview${left > 1 ? "s" : ""} left` : failed ? "A preview failed or was cancelled — see log below." : "Done.");
}
const pvEntry = id => pvHist.find(e => e.id === id);
let pvImgWarned = false;
function pvImgFailed(d) {      // a picture the window could not decode: a message on the dark box, never a silent black screen
  if (pvImgWarned) return;
  pvImgWarned = true;
  const box = $("#pvBox");
  if (!box || box.querySelector(".ph:not(.pvimgfail)")) return;
  box.append(el("div", { class: "ph pvimgfail" }, `This window could not show ${d && d.label ? d.label : "the picture"}. ` +
    `Run the preview again (the server now caps previews so 4K frames fit), and use a smaller frame size in Settings if it keeps happening.`));
}
function pvSide(key, ref) {   // -> {img, size, label}; "src" = the source frame of the reference (B) preview
  if (key === "src") return { img: ref.srcImg, size: ref.srcSize, label: `source ${ref.srcSize}`, video: ref.srcVideo, frames: ref.frames, fps: ref.fps };
  const e = pvEntry(key) || ref;
  return { img: e.img, size: e.size, label: `${e.label} · ${e.size}`, video: e.video, frames: e.frames, fps: e.fps };
}
let pvMode = "slider", pvSplit = 50, pvShowA = false;
const pvZ = { s: 1, x: 0, y: 0 };
const PV_MODES = ["slider", "click", "side", "zoom", "diff"];
try { const m = localStorage.getItem("vsu.pvmode"); if (PV_MODES.includes(m)) pvMode = m; } catch {}
function setPvMode(m) { if (!PV_MODES.includes(m)) return; pvMode = m; try { localStorage.setItem("vsu.pvmode", m); } catch {} renderCompare(); }
function renderCompare() {
  try { tlDraw(); } catch (e) { /* timeline not initialised yet */ }
  const box = $("#pvBox"), sel = $("#pvSel"); box.replaceChildren(); sel.replaceChildren(); box.className = "pvview"; box.onclick = null; box.onkeydown = null; box.removeAttribute("tabindex");
  pvImgWarned = false;
  for (const b of document.querySelectorAll("#pvModes .ddmenu button")) { const on = b.dataset.m === pvMode; b.classList.toggle("on", on); if (on) $("#pvModeLabel").textContent = b.textContent; }
  if (!pvHist.length) { box.append(el("div", { class: "ph" }, "Click a frame on the timeline, or render a preview, to see it here.")); return; }
  if (!pvEntry(pvB)) pvB = pvHist[pvHist.length - 1].id;
  if (pvA !== "src" && !pvEntry(pvA)) pvA = "src";
  const ref = pvEntry(pvB), A = pvSide(pvA, ref), B = pvSide(pvB, ref), t = Date.now();
  const opt = (e, i) => ({ value: e.id, label: `#${i + 1}  ${e.label}  ·  frame ${e.frame}${e.video ? "–" + (e.frame + e.frames - 1) + " (clip)" : ""}` });
  const selA = el("select", {}), selB = el("select", {});
  fillSelect(selA, [{ value: "src", label: "Source (original frame)" }, ...pvHist.map(opt)], pvA);
  fillSelect(selB, pvHist.map(opt), pvB);
  selA.onchange = () => { pvA = selA.value; renderCompare(); };
  selB.onchange = () => { pvB = selB.value; renderCompare(); };
  sel.append(el("div", { class: "field" }, el("label", {}, "A"), selA),
    el("button", { class: "small", title: "Swap A and B", disabled: pvA === "src", onclick: () => { if (pvA !== "src") { [pvA, pvB] = [pvB, pvA]; renderCompare(); } } }, "⇄"),
    el("div", { class: "field" }, el("label", {}, "B"), selB),
    el("button", { class: "small", onclick: () => { pvHist.length = 0; pvA = "src"; pvB = null; renderCompare(); } }, "Clear"),
    saveMenu("Save frame", "Save the frame on screen as a PNG", w => pvSaveSides(w, pvSave), true, A, B),
    (A.video || B.video) ? saveMenu("Save clip", "Save the preview clip (near-lossless MP4)", w => pvSaveSides(w, pvSaveClip), false, A, B) : null);
  const chip = el("span", { class: "metric dim small", title: "Compared on luma at B's size (max 960 px wide). When A is the source it is upscaled by the browser first, so against the source this shows how far the result departs from a plain resize, not absolute quality; between two model results it is a similarity score." }, "metrics…");
  sel.append(chip);
  const kA = pvA, kB = pvB;
  const vid = !!(A.video && B.video) && ["slider", "click", "side"].includes(pvMode);
  pvCur = { A, B };
  pvVid = null; pvVToken++;      // stops the previous player's sync loop
  if (vid) chip.textContent = "";
  else metricsFor(A, B).then(m => { if (kA === pvA && kB === pvB) chip.textContent = metricsText(m); }).catch(() => { chip.textContent = ""; });
  if (vid) { pvVideoView(box, A, B, t); return; }
  const img = (d, cls) => el("img", { src: d.img + "?t=" + t, alt: "", draggable: "false", class: cls || "",
    onerror: () => pvImgFailed(d) });
  const tag = (txt, side, d) => el("span", { class: "tag", style: side + ":8px", title: d.label }, txt + " · " + d.label);
  if (pvMode === "slider") {
    const layerB = el("div", { class: "layer" }, img(B)), layerA = el("div", { class: "layer" }, img(A));
    const tA = tag("A", "left", A), tB = tag("B", "right", B), dv = el("div", { class: "divider" });
    const set = p => { pvSplit = Math.max(0, Math.min(100, p)); layerA.style.clipPath = `inset(0 ${100 - pvSplit}% 0 0)`; dv.style.left = pvSplit + "%"; };
    const at = e => { const r = box.getBoundingClientRect(); set((e.clientX - r.left) / r.width * 100); };
    let down = false;
    box.addEventListener("pointerdown", e => { down = true; box.setPointerCapture(e.pointerId); at(e); });
    box.addEventListener("pointermove", e => { if (down) at(e); });
    box.addEventListener("pointerup", () => { down = false; });
    box.append(layerB, layerA, tA, tB, dv); set(pvSplit);
  } else if (pvMode === "click") {
    box.classList.add("click"); box.tabIndex = 0;
    const layerB = el("div", { class: "layer" }, img(B)), layerA = el("div", { class: "layer" }, img(A));
    const tg = el("span", { class: "tag", style: "left:8px;max-width:92%" });
    const show = () => { layerA.style.visibility = pvShowA ? "visible" : "hidden"; const d = pvShowA ? A : B; tg.textContent = (pvShowA ? "A" : "B") + " · " + d.label; tg.title = d.label; };
    const flip = () => { pvShowA = !pvShowA; show(); };
    box.onclick = flip; box.onkeydown = e => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); flip(); } };
    box.append(layerB, layerA, tg); show();
  } else if (pvMode === "side") {
    box.append(el("div", { class: "grid2" }, el("div", {}, el("div", { class: "layer" }, img(A)), tag("A", "left", A)), el("div", {}, el("div", { class: "layer" }, img(B)), tag("B", "left", B))));
  } else if (pvMode === "diff") {
    const wrap = el("div", { class: "layer", style: "background:#07080b" });
    box.append(wrap, el("span", { class: "tag", style: "left:8px;max-width:92%" }, `|A − B| luma ×4 · A ${A.label} vs B ${B.label}`),
      el("div", { class: "legend" }, el("span", {}, "identical"), el("i", {}), el("span", {}, "different")));
    metricsFor(A, B).then(m => { if (kA !== pvA || kB !== pvB || pvMode !== "diff") return;
      if (!m.heat) { wrap.append(el("div", { class: "ph" }, "The two pictures could not be compared in this window (one of them did not decode). Use the A/B or side-by-side mode to see them.")); return; }
      m.heat.className = "heat"; wrap.replaceChildren(m.heat); }).catch(() => wrap.append(el("div", { class: "ph" }, "Could not load the images.")));
  } else {                                   // zoom sync: two panes, one shared zoom and pan
    const iA = img(A), iB = img(B), pA = el("div", { class: "pane" }, iA, tag("A", "left", A)), pB = el("div", { class: "pane" }, iB, tag("B", "left", B));
    const lbl = el("span", {}), apply = () => {
      for (const im of [iA, iB]) { im.style.transform = `translate(${pvZ.x}px,${pvZ.y}px) scale(${pvZ.s})`; im.classList.toggle("px", pvZ.s >= 2.5); }
      lbl.textContent = Math.round(pvZ.s * 100) + "%";
    };
    const clampPan = () => { const r = pA.getBoundingClientRect(); pvZ.x = Math.min(0, Math.max(r.width * (1 - pvZ.s), pvZ.x)); pvZ.y = Math.min(0, Math.max(r.height * (1 - pvZ.s), pvZ.y)); };
    const zoomAt = (px, py, ns) => { ns = Math.max(1, Math.min(64, ns)); pvZ.x = px - (px - pvZ.x) * (ns / pvZ.s); pvZ.y = py - (py - pvZ.y) * (ns / pvZ.s); pvZ.s = ns; clampPan(); apply(); };
    for (const pane of [pA, pB]) {
      pane.addEventListener("wheel", e => { e.preventDefault(); const r = pane.getBoundingClientRect(); zoomAt(e.clientX - r.left, e.clientY - r.top, pvZ.s * Math.exp(-e.deltaY * 0.0016)); }, { passive: false });
      let drag = null;
      pane.addEventListener("pointerdown", e => { drag = { x: e.clientX, y: e.clientY, ox: pvZ.x, oy: pvZ.y }; pane.setPointerCapture(e.pointerId); pane.classList.add("drag"); });
      pane.addEventListener("pointermove", e => { if (!drag) return; pvZ.x = drag.ox + e.clientX - drag.x; pvZ.y = drag.oy + e.clientY - drag.y; clampPan(); apply(); });
      const end = () => { drag = null; pane.classList.remove("drag"); };
      pane.addEventListener("pointerup", end); pane.addEventListener("pointercancel", end);
      pane.addEventListener("dblclick", () => { pvZ.s = 1; pvZ.x = pvZ.y = 0; apply(); });
    }
    const nat = () => {                      // 1:1 = one source-of-B pixel per screen pixel
      const m = String(B.size || "").match(/^(\d+)x(\d+)/), r = pA.getBoundingClientRect();
      if (!m) return; const fit = Math.min(r.width / Number(m[1]), r.height / Number(m[2]));
      zoomAt(r.width / 2, r.height / 2, 1 / fit);
    };
    box.append(el("div", { class: "grid2" }, pA, pB),
      el("div", { class: "zbar" }, el("button", { class: "small", onclick: () => { pvZ.s = 1; pvZ.x = pvZ.y = 0; apply(); } }, "Fit"), el("button", { class: "small", onclick: nat, title: "One pixel of B per screen pixel" }, "1:1"), lbl,
        el("span", { class: "dim" }, "wheel = zoom · drag = pan · double-click = fit")));
    requestAnimationFrame(() => { clampPan(); apply(); });
  }
}
/* small dropdown menus (compare mode, preset actions): .dd > .ddbtn + .ddmenu */
function ddInit(root) {
  const btn = root.querySelector(".ddbtn"), menu = root.querySelector(".ddmenu");
  const close = () => { root.classList.remove("open"); btn.setAttribute("aria-expanded", "false"); };
  btn.addEventListener("click", e => {
    e.stopPropagation();
    document.querySelectorAll(".dd.open").forEach(d => { if (d !== root) d.classList.remove("open"); });
    btn.setAttribute("aria-expanded", String(root.classList.toggle("open")));
  });
  menu.addEventListener("click", e => { if (!e.target.closest(".ddchk")) close(); });      // toggles keep the menu open
  document.addEventListener("click", e => { if (!root.contains(e.target)) close(); });
  document.addEventListener("keydown", e => { if (e.key === "Escape") close(); });
}
ddInit($("#pvModes"));
for (const b of document.querySelectorAll("#pvModes .ddmenu button")) b.onclick = () => setPvMode(b.dataset.m);
document.addEventListener("keydown", e => {
  if (e.target !== document.body || e.ctrlKey || e.metaKey || e.altKey) return;
  if (pvVid && pvVid.key(e)) { e.preventDefault(); return; }
  if (e.key >= "1" && e.key <= "5") setPvMode(PV_MODES[Number(e.key) - 1]);
  else if (e.key === " " && pvMode === "click" && pvHist.length) { e.preventDefault(); pvShowA = !pvShowA; renderCompare(); }
  else if (e.key === "ArrowLeft") tlSetFrame((Number($("#pvFrame").value) || 0) - 1);
  else if (e.key === "ArrowRight") tlSetFrame((Number($("#pvFrame").value) || 0) + 1);
});

function renderPvModels() {
  const box = $("#pvModels"); if (!box) return; box.replaceChildren();
  if (!S.models.length) { box.append(el("div", { class: "dim small" }, "No models found.")); return; }
  S.models.forEach(m => {
    const cb = el("input", { type: "checkbox" }); cb.checked = pvPick.has(m.path);
    cb.onchange = () => { cb.checked ? pvPick.add(m.path) : pvPick.delete(m.path); $("#btnPvMulti").textContent = `Render ${pvPick.size || ""} selected`.replace("  ", " "); };
    box.append(el("label", { class: "small", style: "display:block;padding:2px 0" }, cb, ` ${m.rel}`));
  });
}

/* ------------------------------------------------------------------ frame-range clips: play A and B in sync */
let pvVid = null, pvVToken = 0, pvVFrame = 0, pvVRate = 1, pvVLoop = true;
function pvVideoView(box, A, B, t) {
  const token = ++pvVToken, fps = B.fps || 24, n = Math.max(1, B.frames || 1);
  const mk = d => { const v = el("video", { src: d.video + "?t=" + t, preload: "auto", playsinline: "" }); v.muted = true; v.loop = false; v.disablePictureInPicture = true; return v; };
  const vA = mk(A), vB = mk(B), vids = [vA, vB];
  const tag = (txt, side, d) => el("span", { class: "tag", style: side + ":8px", title: d.label }, txt + " · " + d.label);
  const bar = el("div", { class: "vbar" });
  bar.addEventListener("pointerdown", e => e.stopPropagation());
  bar.addEventListener("click", e => { e.stopPropagation(); if (e.target.tagName === "BUTTON") e.target.blur(); });   // keep the arrow / space keys working
  if (pvMode === "slider") {
    const layerB = el("div", { class: "layer" }, vB), layerA = el("div", { class: "layer" }, vA), dv = el("div", { class: "divider" });
    const set = p => { pvSplit = Math.max(0, Math.min(100, p)); layerA.style.clipPath = `inset(0 ${100 - pvSplit}% 0 0)`; dv.style.left = pvSplit + "%"; };
    const at = e => { const r = box.getBoundingClientRect(); set((e.clientX - r.left) / r.width * 100); };
    let down = false;
    box.addEventListener("pointerdown", e => { down = true; box.setPointerCapture(e.pointerId); at(e); });
    box.addEventListener("pointermove", e => { if (down) at(e); });
    box.addEventListener("pointerup", () => { down = false; });
    box.append(layerB, layerA, tag("A", "left", A), tag("B", "right", B), dv, bar); set(pvSplit);
  } else if (pvMode === "click") {
    box.classList.add("click");
    const layerB = el("div", { class: "layer" }, vB), layerA = el("div", { class: "layer" }, vA);
    const tg = el("span", { class: "tag", style: "left:8px;max-width:92%" });
    const show = () => { layerA.style.visibility = pvShowA ? "visible" : "hidden"; const d = pvShowA ? A : B; tg.textContent = (pvShowA ? "A" : "B") + " · " + d.label; tg.title = d.label; };
    box.onclick = () => { pvShowA = !pvShowA; show(); };
    box.append(layerB, layerA, tg, bar); show();
  } else {
    box.append(el("div", { class: "grid2" }, el("div", {}, el("div", { class: "layer" }, vA), tag("A", "left", A)), el("div", {}, el("div", { class: "layer" }, vB), tag("B", "left", B))), bar);
  }
  const frameOf = () => Math.max(0, Math.min(n - 1, Math.floor(vB.currentTime * fps + 1e-6)));
  const playBtn = el("button", { class: "small", title: "Play / pause (Space)" }, "▶");
  const scrub = el("input", { type: "range", min: 0, max: n - 1, step: 1, value: 0, class: "vscrub" });
  const lbl = el("span", { class: "vlbl" });
  const ui = () => { const f = frameOf(); scrub.value = f; lbl.textContent = `${f + 1} / ${n}  ·  frame ${(pvEntry(pvB)?.frame || 0) + f}`; playBtn.textContent = vB.paused ? "▶" : "⏸"; };
  const seek = f => { pvVFrame = Math.max(0, Math.min(n - 1, Math.round(f))); const tt = (pvVFrame + 0.5) / fps; vids.forEach(v => { v.currentTime = tt; }); ui(); };
  const pause = () => { vids.forEach(v => v.pause()); ui(); };
  const play = () => {
    if (frameOf() >= n - 1) seek(0);
    vA.currentTime = vB.currentTime; vids.forEach(v => { v.playbackRate = pvVRate; v.play().catch(() => {}); }); ui();
  };
  const toggle = () => (vB.paused ? play() : pause());
  const step = d => { pause(); seek(frameOf() + d); };
  playBtn.onclick = toggle;
  scrub.oninput = () => { pause(); seek(Number(scrub.value)); };
  const rate = el("select", { title: "Playback speed" }); fillSelect(rate, [0.1, 0.25, 0.5, 1, 2].map(r => ({ value: String(r), label: r + "×" })), String(pvVRate));
  rate.onchange = () => { pvVRate = Number(rate.value); vids.forEach(v => { v.playbackRate = pvVRate; }); };
  const loop = el("input", { type: "checkbox" }); loop.checked = pvVLoop; loop.onchange = () => { pvVLoop = loop.checked; };
  bar.append(el("button", { class: "small", title: "First frame", onclick: () => { pause(); seek(0); } }, "⏮"),
    el("button", { class: "small", title: "Previous frame (←)", onclick: () => step(-1) }, "‹"), playBtn,
    el("button", { class: "small", title: "Next frame (→)", onclick: () => step(1) }, "›"), scrub, lbl, rate,
    el("label", { class: "small", style: "display:flex;gap:3px;align-items:center" }, loop, "loop"));
  vB.addEventListener("ended", () => { if (pvVLoop) { seek(0); play(); } else { pause(); seek(n - 1); } });
  const tick = () => {
    if (token !== pvVToken) return;
    if (!vB.paused) {
      if (Math.abs(vA.currentTime - vB.currentTime) > 0.6 / fps) vA.currentTime = vB.currentTime;   // keep A locked to B
      ui();
    }
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
  let ready = 0;
  const onReady = () => { if (++ready === 2) seek(pvVFrame); };
  vids.forEach(v => v.addEventListener("loadeddata", onReady, { once: true }));
  pvVid = { key(e) {
    if (token !== pvVToken) return false;
    if (e.key === " ") { toggle(); return true; }
    if (e.key === "ArrowLeft") { step(-1); return true; }
    if (e.key === "ArrowRight") { step(1); return true; }
    return false;
  } };
  ui();
}

/* ------------------------------------------------------------------ colour picker (eyedropper on the preview) */
let pvCur = null, pvPicking = null;
const PV_K = { kr: 0.2126, kb: 0.0722 };
function rgb2hsv(r, g, b) {                     // 0..255 -> h 0..360, s,v 0..1
  r /= 255; g /= 255; b /= 255;
  const mx = Math.max(r, g, b), mn = Math.min(r, g, b), d = mx - mn;
  let h = 0;
  if (d) h = mx === r ? ((g - b) / d) % 6 : mx === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return { h: (h * 60 + 360) % 360, s: mx ? d / mx : 0, v: mx };
}
function hsv2rgb(h, s, v) {
  const f = n => { const k = (n + h / 60) % 6; return v - v * s * Math.max(0, Math.min(k, 4 - k, 1)); };
  return [f(5), f(3), f(1)];
}
function rgb2yuv(r, g, b) {                     // 0..1 -> Y 0..1, U/V -0.5..0.5 (BT.709, like the filters)
  const { kr, kb } = PV_K, y = kr * r + (1 - kr - kb) * g + kb * b;
  return { y, u: (b - y) / (2 * (1 - kb)), v: (r - y) / (2 * (1 - kr)) };
}
const HUE_NAMES = [[15, "red"], [45, "orange"], [75, "yellow"], [105, "yellow-green"], [150, "green"], [195, "cyan"], [255, "blue"], [285, "purple"], [330, "magenta"], [361, "red"]];
const hueName = h => (HUE_NAMES.find(([m]) => h < m) || [0, "red"])[1];

// the <img>/<video> in the preview that is visible at a screen position, and whether it is the result (B)
function pvElAt(x, y) {
  const box = $("#pvBox"), r = box.getBoundingClientRect();
  const els = [...box.querySelectorAll("img, video")].filter(e => { const q = e.getBoundingClientRect(); return x >= q.left && x <= q.right && y >= q.top && y <= q.bottom; });
  if (!els.length) return null;
  const idOf = d => d && (d.video || d.img);
  const match = d => els.find(e => idOf(d) && (e.getAttribute("src") || "").startsWith(idOf(d)));
  const a = pvCur && match(pvCur.A), b = pvCur && match(pvCur.B);
  let pick;
  if (a && b) {                                // layers on top of each other: take the one that is visible there
    if (pvMode === "slider") pick = ((x - r.left) / r.width * 100) < pvSplit ? a : b;
    else pick = pvShowA ? a : b;
  } else pick = els[0];
  return { el: pick, isB: !!b && pick === b };
}
function pvSampleAt(x, y) {                     // average colour of a 7x7 patch -> {r,g,b (0..255), isB} | null
  const hit = pvElAt(x, y); if (!hit) return null;
  const e = hit.el, nw = e.naturalWidth || e.videoWidth, nh = e.naturalHeight || e.videoHeight;
  if (!nw || !nh) return null;
  const q = e.getBoundingClientRect(), sc = Math.min(q.width / nw, q.height / nh);
  const px = (x - (q.left + (q.width - nw * sc) / 2)) / sc, py = (y - (q.top + (q.height - nh * sc) / 2)) / sc;
  if (px < 0 || py < 0 || px >= nw || py >= nh) return null;
  const x0 = Math.max(0, Math.min(nw - 7, Math.round(px) - 3)), y0 = Math.max(0, Math.min(nh - 7, Math.round(py) - 3));
  const w = Math.min(7, nw), h = Math.min(7, nh), cv = document.createElement("canvas"); cv.width = w; cv.height = h;
  const c = cv.getContext("2d", { willReadFrequently: true });
  try { c.drawImage(e, x0, y0, w, h, 0, 0, w, h); const d = c.getImageData(0, 0, w, h).data; let R = 0, G = 0, B = 0, n = 0;
    for (let i = 0; i < d.length; i += 4) { R += d[i]; G += d[i + 1]; B += d[i + 2]; n++; }
    return { r: R / n, g: G / n, b: B / n, isB: hit.isB };
  } catch { toast("The browser would not let the page read that image.", "bad"); return null; }
}
function pvStopPick() { pvPicking = null; $("#pvBox").classList.remove("picking"); untoast("pick"); }
function pvStartPick(fn) {
  if (!pvHist.length) { toast("Render a preview first, then pick a colour from it.", "warn"); return; }
  pvPicking = fn; $("#pvBox").classList.add("picking");
  toast("Click the colour in the preview (Esc cancels).", "ok", { ms: 0, key: "pick" });
}
(() => {
  const box = $("#pvBox");
  const eat = e => { if (pvPicking && !e.target.closest(".vbar")) { e.stopPropagation(); e.preventDefault(); return true; } return false; };
  box.addEventListener("pointerdown", eat, true);
  box.addEventListener("click", e => {
    if (!eat(e)) return;
    const s = pvSampleAt(e.clientX, e.clientY); if (!s) return;
    const fn = pvPicking; pvStopPick(); fn(s);
  }, true);
  document.addEventListener("keydown", e => { if (e.key === "Escape" && pvPicking) pvStopPick(); });
})();

function pickRow(n, spec) {
  const sw = el("span", { class: "swatch", title: "Current target colour" });
  const paint = () => {
    if (n.id !== "colorselect") { sw.style.display = "none"; return; }
    const names = { Red: 0, Orange: 30, "Skin tones": 22, Yellow: 60, Green: 120, Cyan: 180, Blue: 225, Purple: 275, Magenta: 320 };
    const t = n.params.target ?? "Green", h = t in names ? names[t] : (n.params.hue_c ?? 120);
    const [r, g, b] = hsv2rgb(h, 1, 1); sw.style.background = `rgb(${r * 255 | 0},${g * 255 | 0},${b * 255 | 0})`;
  };
  paint();
  const done = (msg) => { renderInspector(); changed(); toast(msg, "ok", { ms: 6000 }); };
  const acts = {
    hue: () => pvStartPick(s => {
      const c = rgb2hsv(s.r, s.g, s.b);
      if (c.s < 0.08) return toast("That pixel is almost grey, so it has no clear hue. Click a more colourful spot.", "warn");
      Object.assign(n.params, { target: "Custom hue", hue_c: Math.round(c.h) });
      done(`Target colour set to ${Math.round(c.h)}° (${hueName(c.h)}).`);
    }),
    huerange: () => pvStartPick(s => {
      const c = rgb2hsv(s.r, s.g, s.b);
      if (c.s < 0.08) return toast("That pixel is almost grey, so it has no clear hue. Click a more colourful spot.", "warn");
      const yuv = rgb2yuv(s.r / 255, s.g / 255, s.b / 255), [fr, fg, fb] = hsv2rgb(c.h, 1, 1), full = rgb2yuv(fr, fg, fb);
      const luma = yuv.y * 100, chroma = Math.hypot(yuv.u, yuv.v) / Math.hypot(full.u, full.v) * 100;
      const cl = v => Math.round(Math.max(0, Math.min(100, v)));
      Object.assign(n.params, { target: "Custom hue", hue_c: Math.round(c.h), luma_lo: cl(luma - 20), luma_hi: cl(luma + 20),
        sat_lo: cl(chroma - 25), sat_hi: cl(chroma + 25) });
      done(`Picked ${Math.round(c.h)}° (${hueName(c.h)}), brightness ${cl(luma - 20)}–${cl(luma + 20)}%, colourfulness ${cl(chroma - 25)}–${cl(chroma + 25)}%. Turn on "Show mask" to check.`);
    }),
    wb: () => pvStartPick(s => {
      const { u, v } = rgb2yuv(s.r / 255, s.g / 255, s.b / 255), k = 0.0012;
      const dTemp = (u - v) / k, dTint = -(u + v) / k, cl = x => Math.round(Math.max(-100, Math.min(100, x)) * 10) / 10;
      const t0 = s.isB ? Number(n.params.temp ?? 0) : 0, g0 = s.isB ? Number(n.params.tint ?? 0) : 0;
      n.params.temp = cl(t0 + dTemp); n.params.tint = cl(g0 + dTint);
      done(`White balance set: temperature ${n.params.temp}, tint ${n.params.tint}.` + (Math.abs(dTemp) > 100 || Math.abs(dTint) > 100 ? " (the slider limit was reached)" : ""));
    }),
  };
  return el("div", { class: "pickrow" }, sw, ...spec.pickers.map(pk => el("button", { class: "small", title: pk.title || "", onclick: () => acts[pk.id] && acts[pk.id]() }, "⌖ " + pk.label)));
}

/* Save menus: one button with a dropdown (A / B / Both). Closing on an outside click uses one shared listener. */
document.addEventListener("click", e => document.querySelectorAll(".dd.open.sv").forEach(d => { if (!d.contains(e.target)) d.classList.remove("open"); }));
document.addEventListener("keydown", e => { if (e.key === "Escape") document.querySelectorAll(".dd.open.sv").forEach(d => d.classList.remove("open")); });
function saveMenu(label, title, run, frames, A, B) {
  const root = el("div", { class: "dd sv", title });
  const btn = el("button", { class: "small ddbtn", "aria-haspopup": "menu" }, label);
  btn.insertAdjacentHTML("beforeend", '<svg class="chev" viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg>');
  btn.onclick = e => { e.stopPropagation(); document.querySelectorAll(".dd.open.sv").forEach(d => { if (d !== root) d.classList.remove("open"); }); root.classList.toggle("open"); };
  const item = (txt, w, off) => el("button", { disabled: !!off, onclick: () => { root.classList.remove("open"); run(w); } }, txt);
  const noA = !frames && !(A && A.video), noB = !frames && !(B && B.video);
  root.append(btn, el("div", { class: "ddmenu", role: "menu" }, item("A", "A", noA), item("B", "B", noB), item("Both (A and B)", "both", noA || noB)));
  return root;
}
async function pvSaveSides(w, fn) { if (w === "both") { await fn("A"); await new Promise(r => setTimeout(r, 400)); await fn("B"); } else await fn(w); }
function pvSaveClip(which) {
  if (!pvCur) return toast("Render a preview first.", "warn");
  const d = pvCur[which], ent = pvEntry(pvB); if (!d || !d.video || !ent) return toast("Side " + which + " is not a clip.", "warn");
  const isSrc = which === "A" && pvA === "src";
  const stem = (isSrc ? "source" : ("result_" + String(d.label).split(" · ")[0]).replace(/[^\w.\-]+/g, "_")).slice(0, 80);
  const fn = `${stem}_frames${ent.frame}-${ent.frame + (d.frames || 1) - 1}.mp4`;
  const a = el("a", { href: d.video + "?dl=" + encodeURIComponent(fn), download: fn });
  document.body.append(a); a.click(); a.remove();
  toast(`Saving ${fn}.`, "ok", { ms: 5000 });
}
/* ------------------------------------------------------------------ save the frame on screen as PNG */
async function pvSave(which) {
  if (!pvCur) return toast("Render a preview first.", "warn");
  const d = pvCur[which], ent = pvEntry(pvB); if (!d || !ent) return;
  const isSrc = which === "A" && pvA === "src";
  const stem = (isSrc ? "source" : ("result_" + String(d.label).split(" · ")[0]).replace(/[^\w.\-]+/g, "_")).slice(0, 80);
  const src = d.video || d.img, vEl = pvVid ? [...document.querySelectorAll("#pvBox video")].find(v => (v.getAttribute("src") || "").startsWith(d.video || "\0")) : null;
  let blob, frame = ent.frame;
  try {
    if (vEl && vEl.videoWidth) {                       // the clip is playing: save the frame on screen
      frame = ent.frame + Math.max(0, Math.floor(vEl.currentTime * (d.fps || 24) + 1e-6));
      const cv = document.createElement("canvas"); cv.width = vEl.videoWidth; cv.height = vEl.videoHeight;
      cv.getContext("2d").drawImage(vEl, 0, 0); blob = await new Promise(r => cv.toBlob(r, "image/png"));
    } else {                                           // a still (or the first frame of a clip): the PNG the server rendered
      blob = await (await fetch(d.img + "?t=" + Date.now())).blob();
    }
  } catch (e) { return toast("Could not save the frame: " + e.message, "bad"); }
  const a = el("a", { href: URL.createObjectURL(blob), download: `${stem}_frame${frame}.png` });
  document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  toast(`Saved ${a.download} (${d.size || ""}).` + (vEl ? " Taken from the preview clip, so it is very slightly compressed; set Frames to 1 and render that frame for a lossless PNG." : ""), "ok", { ms: 7000 });
}
