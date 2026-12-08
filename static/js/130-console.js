/* ------------------------------------------------------------------ console (all logs in one place) + dock */
const CON = { rows: [], last: 0, filter: "all", timer: null };
const CON_SRC = { all: "All", upscale: "Upscaling", convert: "Converter", install: "Install" };
function conRender() {
  const o = $("#conOut"), stick = $("#conStick").checked, pad = { upscale: "upscale", convert: "convert", install: "install " };
  o.textContent = CON.rows.filter(r => CON.filter === "all" || r.src === CON.filter)
    .map(r => new Date(r.t * 1000).toTimeString().slice(0, 8) + " [" + (pad[r.src] || r.src) + "] " + r.msg).join("\n");
  if (stick) o.scrollTop = o.scrollHeight;
}
async function conPoll() {
  try {
    const r = await api("/api/console?since=" + CON.last);
    if (r.last < CON.last) { CON.rows = []; CON.last = 0; return conPoll(); }
    if (r.lines.length) { CON.rows.push(...r.lines); CON.rows = CON.rows.slice(-6000); CON.last = r.last; conRender(); }
  } catch {}
}
function conFilters() {
  const h = $("#conFilters"); h.innerHTML = "";
  for (const k of Object.keys(CON_SRC)) h.append(el("button", { class: "small" + (CON.filter === k ? " primary" : ""), onclick: () => { CON.filter = k; conFilters(); conRender(); } }, CON_SRC[k]));
}
let dockTab = "console";
function dockOpen(t) {
  dockTab = t || dockTab; document.body.classList.remove("dockmin");
  for (const b of document.querySelectorAll(".docktabs [data-d]")) b.classList.toggle("on", b.dataset.d === dockTab);
  for (const d of document.querySelectorAll(".dpane")) d.style.display = d.dataset.d === dockTab ? "" : "none";
  $("#conTools").style.display = dockTab === "console" ? "" : "none";
  clearInterval(CON.timer); CON.timer = null;
  if (dockTab === "console") { conPoll(); CON.timer = setInterval(conPoll, 1000); }
  try { localStorage.setItem("vsu.dock", dockTab); localStorage.removeItem("vsu.dockmin"); } catch {}
}
for (const b of document.querySelectorAll(".docktabs [data-d]")) b.onclick = () => dockOpen(b.dataset.d);
$("#dockToggle").onclick = () => { const m = document.body.classList.toggle("dockmin"); $("#dockToggle").textContent = m ? "▴" : "▾"; try { m ? localStorage.setItem("vsu.dockmin", "1") : localStorage.removeItem("vsu.dockmin"); } catch {} };
$("#btnConsole").onclick = () => dockOpen("console");
ddInit($("#conMenu"));
$("#conCopy").onclick = () => { try { navigator.clipboard.writeText($("#conOut").textContent); toast("Console copied.", "ok", { ms: 2000 }); } catch {} };
$("#conClear").onclick = async () => { await api("/api/console/clear", { method: "POST" }); CON.rows = []; CON.last = 0; conRender(); };
for (const b of document.querySelectorAll(".sidetabs [data-s]")) b.onclick = () => showSide(b.dataset.s);
$("#sideHide").onclick = () => { document.body.classList.add("noside"); try { localStorage.setItem("vsu.noside", "1"); } catch {} };
$("#sideShow").onclick = () => { document.body.classList.remove("noside"); try { localStorage.removeItem("vsu.noside"); } catch {} };
try { if (localStorage.getItem("vsu.noside")) document.body.classList.add("noside"); } catch {}
conFilters();
{ let t = "console", m = false; try { t = localStorage.getItem("vsu.dock") || "console"; m = !!localStorage.getItem("vsu.dockmin"); } catch {} dockOpen(t); if (m) { document.body.classList.add("dockmin"); $("#dockToggle").textContent = "▴"; } }

// drag the top edge of the dock to resize it (remembered)
{
  const grip = $("#dockGrip"), app = $("#app");
  try { const h = Number(localStorage.getItem("vsu.dockh")); if (h >= 120) document.documentElement.style.setProperty("--dockh", h + "px"); } catch {}
  grip.addEventListener("pointerdown", e => {
    if (document.body.classList.contains("dockmin")) return;
    grip.setPointerCapture(e.pointerId); grip.classList.add("on");
    const move = ev => { const r = app.getBoundingClientRect(); const h = Math.max(120, Math.min(r.height - 260, r.bottom - ev.clientY)); document.documentElement.style.setProperty("--dockh", h + "px"); };
    const up = () => { grip.classList.remove("on"); grip.removeEventListener("pointermove", move); grip.removeEventListener("pointerup", up); try { localStorage.setItem("vsu.dockh", parseInt(getComputedStyle(document.documentElement).getPropertyValue("--dockh"))); } catch {} };
    grip.addEventListener("pointermove", move); grip.addEventListener("pointerup", up);
  });
}
