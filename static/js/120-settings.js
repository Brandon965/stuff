/* ------------------------------------------------------------------ settings + env */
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
  renderProbe(); $("#setModal").classList.add("on");
  openSetup();
}
$("#btnSettings").onclick = () => { openSettings(); showTab("set"); };
$("#setClose").onclick = () => $("#setModal").classList.remove("on");
async function applyEnv(r) { S.settings = r.settings ?? S.settings; S.env = r.env ?? r; if (r.models) S.models = r.models; renderChips(); renderProbe(); renderModels(); renderBackends(); setupAdders(); renderChain("pre"); renderChain("post"); renderCompare(); }
$("#sSave").onclick = async () => {
  const body = { vspipe: $("#sVspipe").value.trim(), ffmpeg: $("#sFfmpeg").value.trim(), models_dirs: $("#sModels").value, extra_path: $("#sPath").value, extra_env: $("#sEnv").value, output_suffix: $("#sSuffix").value, compare_mode: $("#sCompare").value };
  $("#sProbe").textContent = "Detecting…"; await applyEnv(await api("/api/settings", { method: "POST", body })); setPvMode(S.settings.compare_mode || "slider");
};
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
