/* ------------------------------------------------------------------ settings + env */
/* signature accent colour: the theme colours are derived from one hex value */
const ACCENT_DEFAULT = "#0d66d0";
const SWATCHES = ["#0d66d0", "#7c3aed", "#0e9ba8", "#22a06b", "#e68600", "#e0435f", "#26a8e8", "#8f8f8f"];
function mixHex(a, b, t) {
  const h = s => [1, 3, 5].map(i => parseInt(s.slice(i, i + 2), 16));
  const A = h(a), B = h(b);
  return "#" + A.map((v, i) => Math.round(v + (B[i] - v) * t).toString(16).padStart(2, "0")).join("");
}
function lum(hex) {          // 0 = black, 1 = white — decides whether text on the accent is white or black
  const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255).map(c => c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
const normHex = h => /^#?[0-9a-fA-F]{6}$/.test(String(h || "").trim()) ? "#" + String(h).trim().replace(/^#/, "").toLowerCase() : null;
function applyAccent(hex) {
  const h = normHex(hex) || ACCENT_DEFAULT, rs = document.documentElement.style;
  rs.setProperty("--accent", h);
  rs.setProperty("--accent-d", mixHex(h, "#000000", 0.22));
  rs.setProperty("--accent-hi", mixHex(h, "#ffffff", 0.2));
  rs.setProperty("--accent-fg", lum(h) > 0.45 ? "#111" : "#fff");
  // selection highlight (text in inputs, native dropdowns)
  let selStyle = document.getElementById("accentSel");
  if (!selStyle) { selStyle = el("style", { id: "accentSel" }); document.head.append(selStyle); }
  selStyle.textContent = `::selection{background:${h};color:${lum(h) > 0.45 ? "#111" : "#fff"}}`;
  document.querySelectorAll("#sAccentRow .accent-dot").forEach(b => b.classList.toggle("on", b.dataset.hex === h));
  if ($("#sAccentPrev")) $("#sAccentPrev").style.background = h;
  if ($("#sAccentPick") && $("#sAccentPick").value !== h) $("#sAccentPick").value = h;
  if ($("#sAccentHex") && document.activeElement !== $("#sAccentHex")) $("#sAccentHex").value = h;
}
function renderAccentRow() {
  const row = $("#sAccentRow"); if (!row) return;
  row.replaceChildren(...SWATCHES.map(h => el("button", { class: "accent-dot", type: "button", title: h, "data-hex": h, style: `--sw:${h}`, onclick: () => applyAccent(h) })));
}
function renderChips() { envToasts(); }
function renderProbe() {
  const e = S.env || {}, box = $("#sProbe"); box.replaceChildren();
  const rows = [["vspipe", e.vspipe || "not found"], ["ffmpeg", e.ffmpeg || "not found"], ["vsmlrt.py", e.vsmlrt_path || (e.vsmlrt_error || "not importable")],
    ["vsmlrt backends", (e.backends || []).join(", ") || "none"],
    ["Plugin folder", (e.plugin_dir || "–") + (e.plugin_files && e.plugin_files.length ? "  (" + e.plugin_files.join(", ") + ")" : "")],
    ["Plugin load errors", Object.entries(e.plugin_errors || {}).map(([n, m]) => n + ": " + m).join("\n") || "none"],
    ["Plugins", (e.plugins || []).join(", ") || "–"]];
  box.append(el("table", {}, el("tbody", {}, rows.map(r => el("tr", {}, el("th", { style: "white-space:nowrap" }, r[0]), el("td", { style: "word-break:break-all;white-space:pre-wrap" }, r[1]))))));
  (e.errors || []).forEach(x => box.append(el("p", { class: "note bad" }, x)));
}
function showTab(t) {
  $("#paneSet").style.display = t === "pl" ? "none" : "";
  $("#panePl").style.display = t === "pl" ? "" : "none";
  $("#setModal .foot").style.display = t === "pl" ? "none" : "";
  if (t === "pl" && !pkgLoaded) pkgSearch();
  $("#tabSet").classList.toggle("on", t !== "pl"); $("#tabPl").classList.toggle("on", t === "pl");
}
$("#tabSet").onclick = () => showTab("set"); $("#tabPl").onclick = () => showTab("pl");
function openSettings() {
  const s = S.settings;
  $("#sVspipe").value = s.vspipe; $("#sFfmpeg").value = s.ffmpeg; $("#sModels").value = s.models_dirs.join("\n");
  $("#sPath").value = s.extra_path; $("#sEnv").value = s.extra_env; $("#sSuffix").value = s.output_suffix; $("#sCompare").value = s.compare_mode || "slider";
  $("#sWarm").value = s.warm_minutes ?? 10; warmStatus();
  renderAccentRow(); applyAccent(s.accent_color || ACCENT_DEFAULT); renderBackends();
  renderProbe(); $("#setModal").classList.add("on");
  openSetup();
}
$("#btnSettings").onclick = () => { openSettings(); showTab("set"); };
$("#setClose").onclick = () => $("#setModal").classList.remove("on");
async function applyEnv(r) { S.settings = r.settings ?? S.settings; if (S.settings && S.settings.accent_color) applyAccent(S.settings.accent_color); S.env = r.env ?? r; if (r.models) S.models = r.models; renderChips(); renderProbe(); renderModels(); renderBackends(); setupAdders(); renderChain("pre"); renderChain("post"); renderCompare(); }
$("#sSave").onclick = async () => {
  const body = { vspipe: $("#sVspipe").value.trim(), ffmpeg: $("#sFfmpeg").value.trim(), models_dirs: $("#sModels").value, extra_path: $("#sPath").value, extra_env: $("#sEnv").value, output_suffix: $("#sSuffix").value, warm_minutes: Math.max(0, Number($("#sWarm").value) || 0), compare_mode: $("#sCompare").value, accent_color: normHex($("#sAccentHex").value) || ACCENT_DEFAULT };
  $("#sProbe").textContent = "Detecting…"; await applyEnv(await api("/api/settings", { method: "POST", body })); setPvMode(S.settings.compare_mode || "slider");
};
$("#sAccentPick").oninput = e => { const h = normHex(e.target.value) || ACCENT_DEFAULT; $("#sAccentHex").value = h; applyAccent(h); };
$("#sAccentHex").oninput = e => { const h = normHex(e.target.value); if (h) applyAccent(h); };
$("#sAccentHex").onchange = e => { const h = normHex(e.target.value); $("#sAccentHex").value = h || S.settings.accent_color || ACCENT_DEFAULT; applyAccent(h); };
$("#sAccentReset").onclick = () => { $("#sAccentHex").value = ACCENT_DEFAULT; applyAccent(ACCENT_DEFAULT); };
$("#sProbeBtn").onclick = async () => { $("#sProbe").textContent = "Detecting…"; await applyEnv({ env: await api("/api/probe", { method: "POST" }) }); };

$("#sExport").onclick = () => { location.href = "/api/export"; };
$("#sDiag").onclick = () => { location.href = "/api/diagnostics"; toast("Building the diagnostics zip…", "info", { ms: 3000 }); };
$("#sImport").onclick = () => $("#sImportFile").click();
$("#sImportFile").onchange = async e => {
  const f = e.target.files[0]; e.target.value = ""; if (!f) return;
  try {
    const r = await fetch("/api/import", { method: "POST", body: await f.text() }), d = await r.json();
    if (!r.ok) throw new Error(d.error || "import failed");
    toast("Imported: " + d.imported.join(", ") + ". Reloading…", "ok", { ms: 2500 }); setTimeout(() => location.reload(), 1200);
  } catch (err) { toast(err.message, "bad"); }
};

async function warmStatus() {
  const t = $("#sWarmState"); if (!t) return;
  try {
    const w = await api("/api/warm");
    t.textContent = w.alive ? (w.busy ? "working now" : "model loaded") : (w.failed ? "could not start: previews run the normal way (" + w.failed.slice(0, 160) + ")" : "not loaded");
  } catch { t.textContent = ""; }
}
$("#sWarmStop").onclick = async () => { try { await api("/api/warm/stop", { method: "POST", body: {} }); } catch {} warmStatus(); };
