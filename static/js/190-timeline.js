/* ------------------------------------------------------------------ source timeline (hover thumbnails, click to pick the frame) */
const tl = { path: "", info: null, err: "", busy: false };
const tlBar = $("#tlBar"), tlPop = $("#tlPop"), tlImg = $("#tlImg");
const tlFmt = s => { s = Math.max(0, s); const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, x = s % 60; return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + x.toFixed(h || m ? 2 : 3).padStart(h || m ? 5 : 4, "0"); };
const tlFrames = () => (tl.info ? tl.info.frames : 0);
const tlX = f => (tlFrames() > 1 ? Math.min(1, Math.max(0, f / (tlFrames() - 1))) * 100 : 0);
function tlFrameAt(clientX) {
  const r = tlBar.getBoundingClientRect(), x = Math.min(1, Math.max(0, (clientX - r.left) / r.width));
  return Math.round(x * (tlFrames() - 1));
}
const tlTick = t => { t = Math.round(t); const hh = Math.floor(t / 3600), mm = Math.floor(t / 60) % 60, ss = t % 60; return (hh ? hh + ":" + String(mm).padStart(2, "0") : mm) + ":" + String(ss).padStart(2, "0"); };
function tlDraw() {
  tlBar.replaceChildren(); tlBar.classList.toggle("off", !tl.info);
  const still = !!(tl.info && tl.info.image);                 // a picture: one frame, so a frame range makes no sense
  $("#pvCount").disabled = still; if (still) $("#pvCount").value = 1;
  if (!tl.info) { tlBar.append(el("div", { class: "msg" }, tl.busy ? "Reading the video …" : (tl.err || "Add an input video or image to get a timeline."))); $("#tlTime").textContent = ""; return; }
  const dur = tl.info.duration, steps = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600];
  const w = tlBar.clientWidth || 600, want = Math.max(2, Math.floor(w / 90));
  const step = steps.find(s => dur / s <= want) || 3600;
  for (let t = 0; t <= dur; t += step) tlBar.append(el("div", { class: "tick", style: `left:${(t / dur) * 100}%` }, tlTick(t)));
  for (const e of pvHist) tlBar.append(el("div", { class: "dot", style: `left:${tlX(e.frame)}%`, title: "Previewed: frame " + e.frame }));
  tlBar.append(el("div", { class: "hov", id: "tlHov" }), el("div", { class: "head", id: "tlHead", style: `left:${tlX(Number($("#pvFrame").value) || 0)}%` }));
  tlTime();
}
function tlTime() {
  if (!tl.info) return;
  const f = Number($("#pvFrame").value) || 0, head = $("#tlHead");
  if (head) head.style.left = tlX(f) + "%";
  if (tl.info.image) { $("#tlTime").textContent = `still image${tl.info.width ? " · " + tl.info.width + "×" + tl.info.height : ""}`; return; }
  $("#tlTime").textContent = `frame ${f} · ${tlFmt(f / tl.info.fps)} / ${tlFmt(tl.info.duration)} · ${tl.info.fps.toFixed(3).replace(/\.?0+$/, "")} fps · ${tl.info.frames} frames`;
}
async function tlLoad() {
  const p = inputsList()[0] || "";
  if (p === tl.path) return;
  tl.path = p; tl.info = null; tl.err = ""; tl.busy = !!p; tlDraw();
  if (!p) return;
  try { const info = await api("/api/vinfo?path=" + encodeURIComponent(p)); if (tl.path === p) tl.info = info; }
  catch (e) { if (tl.path === p) tl.err = "Timeline unavailable: " + e.message; }
  if (tl.path === p) { tl.busy = false; tlDraw(); }
}
function tlSetFrame(f, showSource) {
  f = Math.max(0, Math.min(tlFrames() ? tlFrames() - 1 : f, f));
  $("#pvFrame").value = f; changed(); tlTime();
  if (showSource && tl.info) pvShowSource(f);        // a click on the timeline also shows that frame in the preview
}
let tlTimer = 0, tlDown = false, tlSeq = 0;
function tlHover(e) {
  if (!tl.info) return;
  const f = tlFrameAt(e.clientX), hov = $("#tlHov");
  if (hov) { hov.style.display = "block"; hov.style.left = tlX(f) + "%"; }
  if (tlDown) tlSetFrame(f);
  // pop-up: place above the bar, clamped into the window
  const t = f / tl.info.fps, w = Math.min(360, Math.max(200, Math.round(tlBar.clientWidth / 3)));
  tlPop.style.display = "block";
  $("#tlCap").textContent = `frame ${f} · ${tlFmt(t)}`;
  const pw = tlPop.offsetWidth, ph = tlPop.offsetHeight, r = tlBar.getBoundingClientRect();
  tlPop.style.left = Math.min(window.innerWidth - pw - 8, Math.max(8, e.clientX - pw / 2)) + "px";
  tlPop.style.top = Math.max(8, r.top - ph - 10) + "px";
  clearTimeout(tlTimer);
  tlTimer = setTimeout(() => {                               // only fetch once the pointer settles; keep the old picture meanwhile
    const seq = ++tlSeq, im = new Image();
    im.onload = () => { if (seq === tlSeq) { tlImg.src = im.src; tlImg.style.opacity = 1; tlPop.style.top = Math.max(8, r.top - tlPop.offsetHeight - 10) + "px"; } };
    im.onerror = () => { if (seq === tlSeq) { tlImg.removeAttribute("src"); $("#tlCap").textContent += " · no thumbnail"; } };
    tlImg.style.opacity = .55;
    im.src = `/api/thumb?path=${encodeURIComponent(tl.path)}&t=${t.toFixed(3)}&w=${w}`;
  }, 110);
}
tlBar.addEventListener("pointermove", tlHover);
tlBar.addEventListener("pointerdown", e => { if (!tl.info) return; tlDown = true; tlBar.setPointerCapture(e.pointerId); tlSetFrame(tlFrameAt(e.clientX), true); });
const tlUp = () => { tlDown = false; };
tlBar.addEventListener("pointerup", tlUp); tlBar.addEventListener("pointercancel", tlUp);
tlBar.addEventListener("pointerleave", () => { if (tlDown) return; tlPop.style.display = "none"; clearTimeout(tlTimer); tlSeq++; const hov = $("#tlHov"); if (hov) hov.style.display = "none"; });
$("#tlPrev").onclick = () => tlSetFrame((Number($("#pvFrame").value) || 0) - 1);
$("#tlNext").onclick = () => tlSetFrame((Number($("#pvFrame").value) || 0) + 1);
$("#pvFrame").addEventListener("input", tlTime);
$("#inputs").addEventListener("input", () => { clearTimeout(tlLoad.t); tlLoad.t = setTimeout(tlLoad, 500); });
new ResizeObserver(() => tlDraw()).observe(tlBar);
tlDraw(); tlLoad();
