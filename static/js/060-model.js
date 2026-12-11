/* ------------------------------------------------------------------ model + backend */
function renderModels() {
  const opts = [{ value: "", label: S.models.length ? "— select a model —" : "— no .onnx models found (see Settings / Upload) —" },
    ...[...S.models].sort((a, b) => ((b.meta || {}).favorite ? 1 : 0) - ((a.meta || {}).favorite ? 1 : 0)).map(m => ({ value: m.path, label: `${(m.meta || {}).favorite ? "★ " : ""}${m.rel}  (${m.size_mb} MB${(m.meta && m.meta.scale) || m.scale_hint ? ", ~" + ((m.meta && m.meta.scale) || m.scale_hint) + "x" : ""})` }))];
  fillSelect($("#modelSel"), opts, cfg.model.path);
  if (cfg.model.path && !S.models.some(m => m.path === cfg.model.path)) {
    // model path from a saved preset that isn't in the scanned folders: keep it selectable
    $("#modelSel").append(el("option", { value: cfg.model.path }, cfg.model.path));
    $("#modelSel").value = cfg.model.path;
  }
  updateModelNote();
  renderPvModels();
  renderModelFly();
}
function updateModelNote() {
  const m = S.models.find(x => x.path === cfg.model.path);
  let t = m ? (m.scale_hint ? `Looks like a ${m.scale_hint}x model (guessed from the file name).` : "") :
    "Put .onnx models (e.g. ESRGAN / Compact / SPAN / AnimeJaNai exports) in the models folder, or upload one.";
  const bad = m && cfg.model.backend === "ncnn" && (m.ncnn_unsupported || []).length;
  if (bad) t += ` The NCNN backend cannot convert this model (it uses ${m.ncnn_unsupported.join(", ")} ops, typical of dynamic-shape transformer exports). Use DirectML instead.`;
  $("#modelNote").className = "note" + (bad ? " warn" : "");
  $("#modelNote").textContent = t;
  updateModelInfo();
}
function renderBackends() {
  const sel = $("#backendSel");
  fillSelect(sel, S.backends.map(b => { const av = backendAvail(b); return { value: b.id, label: b.name + (av === true ? "  ✓" : av === false ? "  ✗" : "") }; }), cfg.model.backend);
  // Settings > Backend: the choice applies to every model node in the pipeline
  sel.onchange = () => { (cfg.chain || []).forEach(n => { if (n.type === "model") n.backend = sel.value; }); cfg.model.backend = sel.value; renderBackends(); renderStrip(); changed(); };
  sel.title = (S.backends.find(x => x.id === sel.value) || {}).desc || "";
  const b = S.backends.find(x => x.id === cfg.model.backend) || S.backends[0];
  const av = backendAvail(b);
  $("#backendDesc").className = "note" + (av === false ? " warn" : "");
  $("#backendDesc").textContent = b.desc + (av === false ? `  — not detected: ${backendWhy(b)}.` : "");
  updateModelNote();
  const box = $("#backendParams"); box.replaceChildren();
  cfg.model.backend_params ??= {};
  const bp = cfg.model.backend_params[b.id] ??= {};
  b.params.filter(p => !p.hidden).forEach(p => box.append(paramField(p, bp[p.key] ?? p.default, v => { bp[p.key] = v; changed(); })));
  updateTileNote();
  renderModelFly();
}
function updateModelInfo() {
  const el_ = $("#modelInfo"), m = S.models.find(x => x.path === cfg.model.path), i = m && m.info;
  if (!m || !i || !Object.keys(i).length) { el_.textContent = ""; el_.className = "note"; return; }
  const part = [], names = { fp32: "fp32 (float32)", fp16: "fp16 (half)", bf16: "bf16 (bfloat16)", int8: "int8 (quantized)" };
  if (i.weights) part.push("Weights: " + (names[i.weights] || i.weights));
  if (i.dtype_in) part.push("I/O: " + (i.dtype_in === i.dtype_out || !i.dtype_out ? i.dtype_in : `${i.dtype_in} in, ${i.dtype_out} out`));
  part.push(i.unshuffle ? `Pixel-unshuffle ×${i.unshuffle} inside the model (${i.in_ch || 3} → ${(i.in_ch || 3) * i.unshuffle * i.unshuffle} channels)` : "No pixel-unshuffle");
  if (i.in_ch && i.in_ch > 3 && i.in_ch % 3 === 0) part.push(`video model (${i.in_ch / 3} frames)`);
  else if (i.in_ch && i.in_ch !== 3) part.push(`${i.in_ch}-channel input`);
  let txt = part.join("  ·  "), bad = false;
  // build_script() picks the clip precision from the model's input type, so these are information, not problems
  if (i.dtype_in === "fp16" && cfg.model.io_format !== "RGBH") txt += ". fp16 input: the script feeds it half-float RGB (RGBH) automatically.";
  else if (i.dtype_in === "fp32" && cfg.model.io_format === "RGBH") txt += ". fp32 input: the script feeds single-float RGB (RGBS) unless the backend's FP16 option is on.";
  el_.className = "note" + (bad ? " warn" : "");
  el_.textContent = txt;
}
function updateTileNote() {
  updateModelInfo();
  const b = S.backends.find(x => x.id === cfg.model.backend);
  const n = $("#tileNote");
  if (b?.needs_tile && !(cfg.model.tile > 0)) { n.className = "note warn"; n.textContent = "This backend compiles for one fixed input shape. Full-frame input means a big compile and lots of VRAM on 8 GB; use a tile (e.g. 256–512)."; }
  else if (cfg.model.tile > 0 && cfg.model.overlap * 2 >= cfg.model.tile) { n.className = "note warn"; n.textContent = "Overlap is too large for this tile size."; }
  else { n.className = "note"; n.textContent = cfg.model.tile > 0 ? "Smaller tiles use less VRAM but cost speed (more overlap work). Each new tile size triggers a fresh model compile." : ""; }
}
/* Models fly-out (header > Models): the same model pick plus the .pth -> ONNX converter */
function renderModelFly() {
  const sel = $("#modelSelFly"); if (!sel) return;
  fillSelect(sel, [{ value: "", label: "— no model (filters only) —" },
    ...S.models.map(m => ({ value: m.path, label: `${m.rel}  (${m.size_mb} MB` + (((m.meta && m.meta.scale) || m.scale_hint) ? `, ~${(m.meta && m.meta.scale) || m.scale_hint}x` : "") + ")" }))], cfg.model.path);
  if (cfg.model.path && !S.models.some(m => m.path === cfg.model.path)) sel.append(el("option", { value: cfg.model.path }, cfg.model.path));
  const note = $("#modelNoteFly"); if (note) { note.textContent = cfg.model.path ? "" : "Pick a model here, or convert a .pth checkpoint to ONNX."; note.style.display = note.textContent ? "" : "none"; }
  const desc = $("#modelFlyDesc"); if (desc) desc.textContent = (S.backends.find(x => x.id === cfg.model.backend) || {}).name || "";
}
