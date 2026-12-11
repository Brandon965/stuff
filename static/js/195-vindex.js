/* ------------------------------------------------------------------ video indexing
   The source filter has to read a video through once before the first frame can be shown (BestSource does, and prints
   "index progress N%"). That pass runs in the background on the server as soon as a file is picked, and the bar under
   the Input panel follows it: start one on input, poll while queued/running, show the last state for this file. */
const VIX = { path: "", files: [], timer: 0, started: new Map() };
const vixActive = (s) => s && (s.status === "queued" || s.status === "running");
// the input box holds whatever the user picked (C:/x/y.mp4) while the server reports the resolved path (C:\x\y.mp4)
const vixNorm = (p) => String(p || "").trim().replace(/^"|"$/g, "").replace(/\\/g, "/").toLowerCase();
const vixFind = (path) => VIX.files.find((f) => vixNorm(f.path) === vixNorm(path));
const vixFmtB = (n) => {
  for (const u of ["B", "KB", "MB", "GB", "TB"]) {
    if (n < 1024 || u === "TB")
      return (
        (u === "B" || u === "KB"
          ? Math.round(n)
          : n.toFixed(n < 10 * 1024 ** 3 ? 1 : 0)) +
        " " +
        u
      );
    n /= 1024;
  }
};

function vixShowLocal(msg) {
  const box = $("#vindexBox");
  if (!box) return;
  box.className = "vindex on";
  box.dataset.status = "";
  box.querySelector(".vistate").textContent = "index";
  box.querySelector(".viname").textContent = "";
  box.querySelector(".vipct").textContent = "";
  box.querySelector(".bar").firstChild.style.width = "0";
  box.querySelector(".vimsg").textContent = msg;
  const b = box.querySelector(".viact");
  b.style.display = "none";
}

async function vixStart(path) {
  if (!path) return;
  try {
    const r = await api("/api/vindex", { method: "POST", body: { path } });
    vixApply(r.file);
  } catch (e) {
    vixShowLocal("Could not start indexing: " + e.message);
  }
}

async function vixRefresh() {
  clearTimeout(VIX.timer);
  VIX.polling = true;
  let d;
  try {
    d = await api("/api/vindex");
  } catch {
    VIX.polling = false;
    VIX.timer = setTimeout(vixRefresh, 3000);
    return;
  } // a busy 4K pass can make the server slow: try again shortly
  VIX.polling = false;
  VIX.files = d.files || [];
  const mine = vixFind(VIX.path);
  if (mine) vixApply(mine);
  else if (
    VIX.path &&
    $("#vindexBox") &&
    !$("#vindexBox").classList.contains("on")
  )
    vixShowLocal("Index: not started yet.");
  // keep polling while ANY pass is in flight, or while this file's newest state is still queued/running
  if (VIX.files.some(vixActive) || (mine && vixActive(mine))) {
    VIX.timer = setTimeout(vixRefresh, 1000);
    clearTimeout(VIX.tick);
    VIX.tick = setTimeout(vixGuard, 2500);
  }
}

function vixApply(s) {
  const box = $("#vindexBox");
  if (!box || !s) return;
  const st = s.status || "queued";
  if (st === "running" && !VIX.started.has(s.path)) VIX.started.set(s.path, Date.now());
  box.className = "vindex on " + st;
  box.dataset.status = st;
  const pct = typeof s.percent === "number" ? s.percent : null;
  box.querySelector(".vistate").textContent =
    st === "running" ? "indexing" : st;
  box.querySelector(".viname").textContent = s.name || "";
  box.querySelector(".viname").title = s.path || "";
  const pctEl = box.querySelector(".vipct");
  pctEl.textContent =
    st === "done"
      ? s.cached
        ? "ready"
        : "100%"
      : pct != null
        ? pct + "%"
        : st === "running"
          ? "…"
          : "";
  const fill = box.querySelector(".bar").firstChild;
  fill.style.width =
    st === "done"
      ? "100%"
      : pct != null
        ? Math.max(2, pct) + "%"
        : st === "queued" || st === "running"
          ? "100%"
          : "0";
  if (st === "queued" || st === "running")
    fill.style.opacity = pct == null ? ".55" : "1";
  else fill.style.opacity = "";

  let meta = s.message || "";
  if (st === "queued" && s.position) meta = `waiting to index (${s.position} in line)`;
  if (st === "running" && pct == null)
    meta = "reading the video (a cached index skips this)";
  if (st === "running" && s.started && pct != null) {
    const t = Date.now() - (VIX.started.get(s.path) || Date.now());
    // percent is logged about once a second; an ETA from the start time is good enough for a long 4K pass
    if (t > 6000 && pct > 1)
      meta += ` · about ${fmtT(((t / 1000) * (100 - pct)) / pct)} left`;
  }
  if (st === "done" && !s.cached && s.seconds) meta += ` in ${fmtT(s.seconds)}`;
  if (s.size) meta += ` · ${vixFmtB(s.size)} file`;
  if (st === "failed") box.querySelector(".vimsg").title = meta;
  else box.querySelector(".vimsg").removeAttribute("title");
  box.querySelector(".vimsg").textContent = meta;

  const btn = box.querySelector(".viact");
  btn.onclick = null;
  if (vixActive(s)) {
    btn.textContent = "Cancel";
    btn.style.display = "";
    btn.onclick = () => vixCancel(s.path);
  } else if (st === "failed" || st === "cancelled") {
    btn.textContent = "Retry";
    btn.style.display = "";
    btn.onclick = () => vixStart(s.path);
  } else btn.style.display = "none";
}

async function vixCancel(path) {
  try {
    await api("/api/vindex/cancel", { method: "POST", body: { path } });
  } catch {}
  vixRefresh();
}

function vixSetInput(path) {
  clearTimeout(VIX.timer);
  VIX.path = path || "";
  VIX.started.clear();
  if (!VIX.path) {
    const box = $("#vindexBox");
    if (box) box.classList.remove("on", "queued", "run", "done", "failed", "cancelled");
    return false;
  }
  vixStart(VIX.path);
  VIX.timer = setTimeout(vixRefresh, 350);
  VIX.tick = setTimeout(vixGuard, 1500);      // a missed HTTP reply must never leave the bar stuck
  return true;
}

// watchdog: if no poll arrived since the last one was scheduled, ask again (a dropped request / a stale state)
function vixGuard() {
  clearTimeout(VIX.tick);
  if (!VIX.path) return;
  const st = $("#vindexBox").dataset.status || "";
  if (st === "queued" || st === "running" || !st) {
    if (!VIX.polling) vixRefresh();
    VIX.tick = setTimeout(vixGuard, 1500);
  }
}

// owner of the bar: a file being SELECTED in the input (typed, Browse, the file browser). Indexing happens here and
// only here - previews, encodes, benchmarks and moving around the timeline never start a pass.
$("#inputs").addEventListener("input", () => {
  clearTimeout(vixSetInput.t);
  vixSetInput.t = setTimeout(() => vixSetInput(inputsList()[0] || ""), 700);
});

function vixInit() {
  // called once the app has restored the saved input; the server starts one pass per file, and a file it already
  // indexed comes back immediately as done without being read through again
  const p = inputsList()[0];
  VIX.path = p || "";
  if (!p) return;
  vixStart(p);
  VIX.timer = setTimeout(vixRefresh, 400);
}
