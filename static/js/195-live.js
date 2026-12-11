/* ------------------------------------------------------------------ live preview: the newest frames of a running job */
const LIVE = { hidden: new Set(), busy: false, n: 0, shown: null };
function liveEnabled() { try { return localStorage.getItem("vsu_live") !== "0"; } catch { return true; } }
(function () {
  const c = $("#sLive"); if (!c) return;
  c.checked = liveEnabled();
  c.onchange = () => { try { localStorage.setItem("vsu_live", c.checked ? "1" : "0"); } catch {} };
})();
function liveToggle(id) { if (LIVE.hidden.has(id)) LIVE.hidden.delete(id); else LIVE.hidden.add(id); liveRefresh(true); renderJobs(); }
$("#liveX").onclick = () => { if (LIVE.shown) LIVE.hidden.add(LIVE.shown); liveRefresh(true); renderJobs(); };
function liveTarget() {                     // a running preview range or render shows itself; Hide / the Live button turn one job off
  const run = jobs.filter(j => j.status === "running" && j.live && !LIVE.hidden.has(j.id));
  return run.find(j => j.kind === "preview") || run.find(j => j.kind === "encode") || null;
}
function liveRefresh(force) {
  const v = $("#liveView"), j = liveTarget();
  if (!j) { v.style.display = "none"; LIVE.shown = null; return; }
  const box = $("#pvBox"), par = box.parentElement;
  if (getComputedStyle(par).position === "static") par.style.position = "relative";
  Object.assign(v.style, { display: "", left: box.offsetLeft + "px", top: box.offsetTop + "px", width: box.offsetWidth + "px", height: box.offsetHeight + "px" });
  LIVE.shown = j.id;
  const p = j.progress || {}, what = j.kind === "preview" ? (j.result && j.result.live_tag === "src" ? "source" : "result") : "render";
  $("#liveTxt").textContent = [what, p.total ? `frame ${p.frame}/${p.total}` : "", p.fps ? p.fps.toFixed(2) + " fps" : "", j.eta ? "ETA " + fmtT(j.eta) : ""].filter(Boolean).join(" · ");
  if (LIVE.busy && !force) return;
  LIVE.busy = true;
  const im = new Image();
  im.onload = () => { $("#liveImg").src = im.src; LIVE.busy = false; };
  im.onerror = () => { LIVE.busy = false; };            // nothing yet / half-written: keep the picture that is showing
  im.src = `/api/jobs/${j.id}/live?n=${++LIVE.n}`;
}
setInterval(liveRefresh, 300);
window.addEventListener("resize", () => liveRefresh(true));
