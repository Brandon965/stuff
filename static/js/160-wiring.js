/* ------------------------------------------------------------------ wiring */
$("#modelSel").onchange = () => { cfg.model.path = $("#modelSel").value; updateModelNote(); changed(); };
$("#modelRefresh").onclick = async () => { S.models = await api("/api/models"); renderModels(); };
$("#modelUpload").onclick = () => $("#modelFile").click();
$("#modelFile").onchange = async () => {
  const f = $("#modelFile").files[0]; if (!f) return;
  const fd = new FormData(); fd.append("file", f);
  try { const r = await api("/api/models/upload", { method: "POST", body: fd }); S.models = r.models; cfg.model.path = r.saved; renderModels(); changed(); } catch (e) { toast(e.message, "bad"); }
  $("#modelFile").value = "";
};
$("#modelSelFly").onchange = () => { cfg.model.path = $("#modelSelFly").value; renderModels(); changed(); };
$("#modelRefreshFly").onclick = async () => { S.models = await api("/api/models"); renderModels(); libRender(); };
$("#modelUploadFly").onclick = () => $("#modelFile").click();
$("#modelConvertFly").onclick = () => $("#modelConvert").click();
$("#flyLib").onclick = () => libOpen();
$("#btnStart").onclick = async () => {
  const ids = await submit("encode");
  if (ids) {
    selJob = ids[0]; poll_now(); showSide("queue");
    const d = EST.data;      // heads-up when the estimate says the output will not fit (the job is still queued)
    if (d && d.low_space) toast(`This may not fit: about ${fmtB(d.bytes)} needed, ${fmtB(d.free)} free in ${d.folder}.`, "warn", { ms: 0 });
  }
};
$("#btnPreview").onclick = () => { startPreview(); $("#btnPreview").blur(); };      // blur: Space / arrow keys then control the player
$("#btnPvMulti").onclick = () => { $("#btnPvMulti").blur(); if (!pvPick.size) return toast("Tick at least one model first.", "warn"); startPreview([...pvPick]); };
$("#btnBench").onclick = async () => { const ids = await submit("bench", { frames: Number($("#bnFrames").value || 120), stages: $("#bnStages").checked }); if (ids) { selJob = ids[0]; poll_now(); } };
$("#btnPvCancel").onclick = () => cancelAll("preview");
$("#btnBnCancel").onclick = () => cancelAll("bench");
$("#btnStopAll").onclick = () => { if (confirm("Stop everything that is running or queued?")) cancelAll(); };
$("#btnClear").onclick = async () => { await api("/api/jobs/clear", { method: "POST" }); poll_now(); };
$("#btnCopy").onclick = () => navigator.clipboard.writeText($("#script").textContent);
ddInit($("#presetMenu"));
$("#presetSel").onchange = () => $("#presetLoad").click();      // picking a preset loads it
$("#presetSave").onclick = async () => {
  const name = prompt("Preset name"); if (!name) return;
  S.presets = await api("/api/presets/" + encodeURIComponent(name), { method: "POST", body: cleanCfg() }); renderPresets(); $("#presetSel").value = name;
};
$("#presetLoad").onclick = () => {
  const p = S.presets[$("#presetSel").value]; if (!p) return;
  cfg = mergeDeep(S.default_config, p); cfg.pre = p.pre || []; cfg.post = p.post || []; if (p.chain) cfg.chain = JSON.parse(JSON.stringify(p.chain)); else delete cfg.chain;
  selUid = null; loadConfigIntoUI(); changed();
};
$("#presetDel").onclick = async () => { const n = $("#presetSel").value; if (!S.presets[n] || !confirm("Delete preset " + n + "?")) return; S.presets = await api("/api/presets/" + encodeURIComponent(n), { method: "DELETE" }); renderPresets(); };

let _wasInstalling = false;
setInterval(async () => {
  try {
    const st = await api("/api/install/status");
    if (st.running) { _wasInstalling = true; return; }
    if (_wasInstalling) { _wasInstalling = false; S.install = st; toast(st.error ? "Install stopped: " + st.error : "Component install finished.", st.error ? "bad" : "ok", { ms: st.error ? 0 : 6000 }); await applyEnv({ env: st.env }); if ($("#setupMissing")) renderSetup(); }
  } catch {}
}, 2000);

async function init() {
  S = await api("/api/state");
  applyAccent((S.settings && S.settings.accent_color) || ACCENT_DEFAULT);
  let saved = null; try { saved = JSON.parse(localStorage.getItem("vsu.cfg") || "null"); } catch {}
  cfg = mergeDeep(S.default_config, saved?.cfg || {});
  cfg.pre = saved?.cfg?.pre || []; cfg.post = saved?.cfg?.post || []; if (saved?.cfg?.chain) cfg.chain = JSON.parse(JSON.stringify(saved.cfg.chain)); else delete cfg.chain;
  if (saved?.inputs) $("#inputs").value = String(saved.inputs).split("\n").map(x => x.trim()).filter(Boolean)[0] || "";   // older saves held one path per line
  if (saved?.frame) $("#pvFrame").value = saved.frame;
  if (saved?.count) $("#pvCount").value = saved.count;
  // Prefer the first backend that is actually detected if none was ever chosen
  if (!saved) { const first = S.backends.find(b => backendAvail(b)); if (first) cfg.model.backend = first.id; }
  ensureChain();
  setupAdders(); bindAll(); renderChips(); renderPresets(); loadConfigIntoUI();
  refreshScript(); esStart(); poll(); tlLoad();   // esStart streams job updates; poll() only runs if the stream is unavailable
  if (typeof vixInit === "function") vixInit();      // index the input once (a file already indexed comes back done)
}
// Start once every module has loaded (the later files define things init() uses).
window.addEventListener("load", init);

$("#btnQPause").onclick = qPauseToggle;
