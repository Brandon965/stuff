/* ------------------------------------------------------------------ component setup */
let setupChecked = null, setupTimer = null, setupWasRunning = false;
const fmtMB = n => (n / 1048576).toFixed(n > 1e8 ? 0 : 1) + " MB";
async function openSetup() {
  try { S.install = await api("/api/install/status"); } catch { return; }
  setupChecked = new Set(shownComps().filter(c => !c.present && c.available !== false).map(c => c.id));
  renderSetup();
  if (S.install.running) pollSetup();
}
const compTab = c => c.tab || "setup";
const HIDDEN_COMPS = new Set(["migx_wheel"]);      // still in the installer, just not offered in the UI
const shownComps = () => S.install.components.filter(c => !HIDDEN_COMPS.has(c.id));
function renderCompList(list, comps, st) {
  list.replaceChildren();
  comps.forEach(c => {
    const na = c.available === false;      // not installable on this OS (e.g. a Linux-only wheel)
    const cb = el("input", { type: "checkbox" }); cb.checked = !na && setupChecked.has(c.id); cb.disabled = na || st.running || !st.supported;
    cb.onchange = () => { cb.checked ? setupChecked.add(c.id) : setupChecked.delete(c.id); };
    const res = st.results[c.id];
    const label = na && !c.installed ? "not available" : res ? (res === "ok" ? "installed just now" : res.startsWith("failed") ? "failed" : res) :
      c.installed ? "installed" + (c.version ? " · " + c.version : "") : c.present ? "found (not from this UI)" : "missing";
    const cls = na && !c.installed ? "" : res ? (res === "ok" ? "ok" : "bad") : c.present ? "ok" : "bad";
    const busy = st.running && (st.current === c.id);
    list.append(el("label", { class: "comp", title: c.desc || "" }, cb,
      el("div", { class: "meta" }, el("div", {}, c.name), el("div", { class: "d" }, c.desc), na ? el("div", { class: "d" }, "Not available here: " + c.unavailable + ".") : null,
        res && res.startsWith("failed") ? el("div", { class: "note bad", style: "margin:2px 0 0" }, res.slice(8)) : null),
      el("span", { class: "stat " + (busy ? "" : cls) }, busy ? "installing…" : label)));
  });
}
function renderProgress(st, ids) {
  const run = st.running, p = st.progress || {}, bar = $("#" + ids.bar);
  bar.style.display = run ? "" : "none";
  bar.firstChild.style.width = p.total ? Math.min(100, p.done / p.total * 100) + "%" : (run ? "100%" : "0");
  $("#" + ids.prog).textContent = run ? (p.label || "working…") + (p.total ? ` — ${fmtMB(p.done)} / ${fmtMB(p.total)}` : "") : "";
  const L = $("#" + ids.log); L.style.display = st.log.length ? "" : "none";
  const stick = L.scrollTop + L.clientHeight >= L.scrollHeight - 30;
  L.textContent = st.log.join("\n"); if (stick) L.scrollTop = L.scrollHeight;
}
function renderSetup() {
  const st = S.install; if (!st) return;
  const intro = $("#setupIntro"), plIntro = $("#plIntro");
  const core = st.components.filter(c => !HIDDEN_COMPS.has(c.id) && compTab(c) !== "plugins"), plug = st.components.filter(c => compTab(c) === "plugins");
  if (!st.supported) {
    intro.textContent = "Automatic setup is only available on Windows. Install VapourSynth, ffmpeg and vs-mlrt yourself and set the paths below.";
    plIntro.textContent = "Automatic setup is only available on Windows. Install plugins into your own VapourSynth yourself.";
    $("#setupMissing").disabled = $("#setupSel").disabled = $("#plMissing").disabled = $("#plSel").disabled = true;
  } else {
    intro.textContent = "Downloads go to " + st.tools_dir + " and nothing is installed system-wide. Plugins are installed into the portable VapourSynth it sets up.";
    plIntro.textContent = "Filter plugins installed with pip into the portable VapourSynth's Python. Needs VapourSynth from the Settings tab first (it is added automatically if missing).";
  }
  intro.style.display = st.supported ? "none" : "";
  $("#setupBox h3").title = intro.textContent;
  renderCompList($("#setupList"), core, st);
  renderCompList($("#pluginList"), plug, st);
  const run = st.running;
  $("#setupMissing").disabled = run || !st.supported || core.every(c => c.present || c.available === false);
  $("#setupSel").disabled = run || !st.supported;
  $("#plMissing").disabled = run || !st.supported || plug.every(c => c.present || c.available === false);
  $("#plSel").disabled = run || !st.supported;
  $("#setupCancel").style.display = run ? "" : "none";
  $("#plCancel").style.display = run ? "" : "none";
  renderProgress(st, { bar: "setupBar", prog: "setupProg", log: "setupLog" });
  renderProgress(st, { bar: "plBar", prog: "plProg", log: "plLog" });
  if (typeof renderPkgResults === "function") renderPkgResults();
  const cu = $("#plCustom"); cu.replaceChildren();
  (st.custom || []).forEach(x => cu.append(el("div", { class: "small dim" }, `${x.package} — installed${x.version ? " · " + x.version : ""} (${x.time})`)));
  Object.entries(st.results || {}).filter(([k]) => k.startsWith("pip:")).forEach(([k, v]) =>
    cu.append(el("div", { class: "note " + (v === "ok" ? "" : "bad") }, `${k.slice(4)}: ${v === "ok" ? "installed just now" : v.replace(/^failed: /, "failed: ")}`)));
}
async function startSetup(ids) {
  if (!ids.length) return toast("Nothing selected.", "warn");
  try { await api("/api/install", { method: "POST", body: { components: ids } }); } catch (e) { return toast(e.message, "bad"); }
  pollSetup();
}
async function pollSetup() {
  clearTimeout(setupTimer);
  try { S.install = await api("/api/install/status"); } catch { setupTimer = setTimeout(pollSetup, 2000); return; }
  renderSetup();
  if (S.install.running) { setupWasRunning = true; setupTimer = setTimeout(pollSetup, 700); }
  else if (setupWasRunning) {
    setupWasRunning = false;
    await applyEnv({ env: S.install.env });           // the server already re-probed after installing
    setupChecked = new Set(shownComps().filter(c => !c.present && c.available !== false).map(c => c.id));
    renderSetup();
  }
}
const idsFor = plug => shownComps().filter(c => (compTab(c) === "plugins") === plug).map(c => c.id);
$("#setupMissing").onclick = () => startSetup(shownComps().filter(c => compTab(c) !== "plugins" && !c.present && c.available !== false).map(c => c.id));
$("#setupSel").onclick = () => startSetup(idsFor(false).filter(id => setupChecked.has(id)));
$("#setupCancel").onclick = () => api("/api/install/cancel", { method: "POST" });
$("#plMissing").onclick = () => startSetup(shownComps().filter(c => compTab(c) === "plugins" && !c.present && c.available !== false).map(c => c.id));
$("#plSel").onclick = () => startSetup(idsFor(true).filter(id => setupChecked.has(id)));
$("#plCancel").onclick = () => api("/api/install/cancel", { method: "POST" });
