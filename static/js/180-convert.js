/* ------------------------------------------------------------------ .pth -> .onnx conversion */
let cvTimer = 0;
let cvStatusLib = false;     // conversion status is shown in the Model library, not in the inspector
function cvShow(r) {
  const st = $("#cvStatus"), lg = $("#cvLog"), busy = r.state === "running" || r.state === "cancelling";
  $("#modelConvert").disabled = busy; $("#cvCancel").style.display = busy ? "" : "none";
  const idle = r.state === "idle" || (cvStatusLib && !busy);   // a finished conversion is a toast, not a line to keep
  st.style.display = idle ? "none" : ""; lg.style.display = idle || !(r.log || []).length ? "none" : "";
  st.className = "note" + (r.state === "failed" ? " warn" : "");
  st.textContent = busy ? `Converting ${r.name} … (the first run can take a minute while PyTorch loads)` :
    r.state === "done" ? `Converted ${r.name}: ${r.result.arch}, ${r.result.scale}x, ${r.result.size_mb} MB. Added to the list.` :
    r.state === "failed" ? `Conversion failed: ${r.error}` : "";
  lg.textContent = (r.log || []).join("\n"); lg.scrollTop = lg.scrollHeight;
}
async function cvPoll(init) {
  clearTimeout(cvTimer);
  let r; try { r = await api("/api/convert/status"); } catch (e) { return; }
  cvShow(r);
  if (init && r.state !== "running") { (cvPoll.seen ??= new Set()).add(r.state === "done" ? r.result.path : "f" + r.name + r.error); return; }   // after a reload: just show, don't re-select or toast
  if (r.state === "running" || r.state === "cancelling") { cvTimer = setTimeout(cvPoll, 1000); return; }
  if (r.state === "done" && !cvPoll.seen?.has(r.result.path)) {
    (cvPoll.seen ??= new Set()).add(r.result.path);
    S.models = r.models;
    const base = r.result.path.split(/[\\/]/).pop().toLowerCase();
    const m = S.models.find(x => x.path.toLowerCase().endsWith(base));
    if (m) cfg.model.path = m.path;
    renderModels(); changed(); libRender();               // the Model library (Models) lists the new file
    toast(`Converted ${r.name} to ONNX (${r.result.arch}, ${r.result.scale}x).`);
  } else if (r.state === "failed" && !cvPoll.seen?.has("f" + r.name + r.error)) {
    (cvPoll.seen ??= new Set()).add("f" + r.name + r.error);
    toast(`Conversion failed: ${r.error}`, true);
  }
}
$("#modelConvert").onclick = () => $("#cvFile").click();
$("#cvFile").onchange = async () => {
  const f = $("#cvFile").files[0]; if (!f) return;
  const fd = new FormData(); fd.append("file", f);
  fd.append("fixed", $("#cvFixed").checked ? "1" : ""); fd.append("size", $("#cvSize").value); fd.append("opset", $("#cvOpset").value);
  $("#cvFile").value = "";
  cvShow({ state: "running", name: f.name, log: [] });
  try { await api("/api/convert/start", { method: "POST", body: fd }); cvPoll(); }
  catch (e) { cvShow({ state: "failed", name: f.name, error: e.message, log: [] }); toast(e.message, true); }
};
$("#cvCancel").onclick = async () => { await api("/api/convert/cancel", { method: "POST" }); cvPoll(); };
