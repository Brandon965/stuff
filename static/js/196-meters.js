/* ------------------------------------------------------------------ system meters
   CPU / GPU / VRAM use, shown in the toolbar next to "Add to queue". The server samples the OS and the GPU driver
   (see sysmon.py) and this just paints the numbers: the signed percentage it reports, coloured warmer as it climbs.
   A value the machine cannot report (no GPU tool and no OS counters, for example) greys that meter out with "–". */
const METERS = { timer: 0, busy: false };

function metPaint(id, v, d) {
  const box = $("#" + id);
  if (!box) return;
  const has = v != null && isFinite(v) && !(d && d.cpu === false); // cpu:false = this OS has no CPU counter at all
  box.classList.toggle("off", !has);
  box.classList.toggle("warm", has && v >= 70 && v < 90);
  box.classList.toggle("hot", has && v >= 90);
  box.querySelector(".mv").textContent = has ? d.pct : "–";
  box.querySelector(".mbar>i").style.width = has
    ? Math.max(0, Math.min(100, v)) + "%"
    : "0";
}

function metTitle(d) {
  const say = (k, name) => (typeof d[k] === "number" ? d[k] + "%" : name);
  const vram =
    typeof d.vram === "number"
      ? d.vram +
        "%" +
        (d.vram_total_mb
          ? ` (${fmtB(d.vram_used_mb * 1048576)} of ${fmtB(d.vram_total_mb * 1048576)})`
          : "")
      : d.vram_used_mb
        ? `${fmtB(d.vram_used_mb * 1048576)} used`
        : "not reported by this machine";
  return [
    `CPU${d.cores ? ` (${d.cores} cores)` : ""}: ${say("cpu", "not reported")}`,
    `GPU${d.gpu_name ? ` (${d.gpu_name})` : ""}: ${say("gpu", "not reported")}`,
    `VRAM: ${vram}`,
    "",
    "Updates about once a second while this window is visible.",
  ].join("\n");
}

async function metRefresh() {
  if (METERS.busy) return;
  METERS.busy = true;
  let d = null;
  try {
    d = await api("/api/meter");
  } catch {}
  METERS.busy = false;
  if (d && typeof d === "object") {
    if (d.ok === false) {
      // the server has no sampler: leave the strip as it is
      METERS.timer = setTimeout(metRefresh, 10000);
      return;
    }
    // the server sends the signed, already rounded text ("+0%", "+42%") the way a task monitor shows it
    const pct = (k) =>
      d.pre && d.pre[k] != null ? d.pre[k] : Math.round(d[k] || 0) + "%";
    metPaint("mCpu", d.cpu, { pct: pct("cpu"), cpu: d.cpu !== null });
    metPaint("mGpu", d.gpu, { pct: pct("gpu") });
    metPaint("mVram", d.vram, { pct: pct("vram") });
    const m = $("#meters");
    if (m) m.title = metTitle(d);
    METERS.first = false;
  }
  // a window in the background does not need updates; a hidden window re-reads at once when shown again
  METERS.timer = setTimeout(metRefresh, document.hidden ? 5000 : 1000);
}

function metInit() {
  if (typeof api !== "function") {
    // helpers not defined yet (only on a partially loaded page)
    window.addEventListener("load", metInit, { once: true });
    return;
  }
  metRefresh();
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      clearTimeout(METERS.timer);
      metRefresh();
    }
  });
}
if (document.readyState === "loading")
  document.addEventListener("DOMContentLoaded", metInit);
else metInit();
