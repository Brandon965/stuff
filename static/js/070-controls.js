/* ------------------------------------------------------------------ simple bound controls */
function bind(id, get, set, evt = "input") {
  const e = $(id); e.value = get();
  e.addEventListener(evt, () => { set(e); updateTileNote(); changed(); });
}
const num = e => e.value === "" ? 0 : Number(e.value);
function bindAll() {
  fillSelect($("#srcPlugin"), S.sources.map(s => ({ value: s.id, label: s.name })));
  fillSelect($("#srcMatrix"), S.matrices.map(s => ({ value: s.id, label: s.name })));
  fillSelect($("#rsKernel"), ["Spline36", "Lanczos", "Bicubic", "Spline16", "Spline64", "Bilinear", "Point"]);
  fillSelect($("#codec"), S.codecs.map(c => ({ value: c.id, label: c.name })));
  bind("#srcPlugin", () => cfg.source.plugin, e => cfg.source.plugin = e.value, "change");
  bind("#srcMatrix", () => cfg.source.matrix, e => cfg.source.matrix = e.value, "change");
  bind("#threads", () => cfg.threads, e => cfg.threads = num(e));
  bind("#cacheMb", () => cfg.cache_mb || 0, e => cfg.cache_mb = num(e));
  bind("#tile", () => cfg.model.tile, e => cfg.model.tile = num(e));
  bind("#overlap", () => cfg.model.overlap, e => cfg.model.overlap = num(e));
  bind("#ioFmt", () => cfg.model.io_format, e => cfg.model.io_format = e.value, "change");
  bind("#rsMode", () => cfg.output.resize_mode, e => { cfg.output.resize_mode = e.value; syncOutput(); }, "change");
  bind("#rsHeight", () => cfg.output.height, e => cfg.output.height = num(e));
  bind("#rsScale", () => cfg.output.scale, e => cfg.output.scale = num(e));
  bind("#rsKernel", () => cfg.output.kernel, e => cfg.output.kernel = e.value, "change");
  bind("#container", () => cfg.encode.container, e => cfg.encode.container = e.value, "change");
  bind("#codec", () => cfg.encode.codec, e => { cfg.encode.codec = e.value; const c = S.codecs.find(x => x.id === e.value); cfg.encode.quality = c.q_default; cfg.encode.preset = c.preset_default; syncCodec(); }, "change");
  bind("#quality", () => cfg.encode.quality, e => cfg.encode.quality = num(e));
  bind("#preset", () => cfg.encode.preset, e => cfg.encode.preset = e.value, "change");
  bind("#bits", () => cfg.output.bits, e => cfg.output.bits = Number(e.value), "change");
  bind("#audio", () => cfg.encode.audio, e => cfg.encode.audio = e.value, "change");
  bind("#abr", () => cfg.encode.audio_bitrate, e => cfg.encode.audio_bitrate = num(e));
  bind("#subs", () => cfg.encode.subs, e => cfg.encode.subs = e.value, "change");
  bind("#extra", () => cfg.encode.extra, e => cfg.encode.extra = e.value);
  $("#outDir").value = S.settings.output_dir || "";
  $("#outDir").onchange = async () => { await api("/api/settings", { method: "POST", body: { output_dir: $("#outDir").value } }); S.settings.output_dir = $("#outDir").value; };
  $("#inputs").addEventListener("input", changed);
  $("#pvFrame").addEventListener("input", changed);
  $("#pvCount").addEventListener("input", changed);
  syncOutput(); syncCodec();
}
function syncOutput() {
  $("#fHeight").style.display = cfg.output.resize_mode === "height" ? "" : "none";
  $("#fScale").style.display = cfg.output.resize_mode === "scale" ? "" : "none";
}
function syncCodec() {
  const c = S.codecs.find(x => x.id === cfg.encode.codec) || S.codecs[0];
  $("#qLabel").textContent = c.q_label;
  $("#quality").min = c.q_min; $("#quality").max = c.q_max; $("#quality").value = cfg.encode.quality;
  $("#quality").disabled = !!c.lossless;
  const conts = c.containers || ["mkv", "mp4"];
  fillSelect($("#container"), conts, conts.includes(cfg.encode.container) ? cfg.encode.container : conts[0]);
  cfg.encode.container = $("#container").value;
  const note = $("#codecNote"); note.textContent = c.note || ""; note.style.display = c.note ? "" : "none";
  fillSelect($("#preset"), c.presets, c.presets.includes(cfg.encode.preset) ? cfg.encode.preset : c.preset_default);
  cfg.encode.preset = $("#preset").value;
  fillSelect($("#bits"), c.bits.map(b => ({ value: String(b), label: b + "-bit" })), String(c.bits.includes(cfg.output.bits) ? cfg.output.bits : c.bits[c.bits.length - 1]));
  cfg.output.bits = Number($("#bits").value);
}
function loadConfigIntoUI() {
  ensureChain();
  bindAllValues();
  renderChain("pre"); renderChain("post"); renderModels(); renderBackends(); syncOutput(); syncCodec();
}
function bindAllValues() {
  const set = (id, v) => { $(id).value = v; };
  set("#srcPlugin", cfg.source.plugin); set("#srcMatrix", cfg.source.matrix); set("#threads", cfg.threads); set("#cacheMb", cfg.cache_mb || 0);
  set("#tile", cfg.model.tile); set("#overlap", cfg.model.overlap); set("#ioFmt", cfg.model.io_format);
  set("#rsMode", cfg.output.resize_mode); set("#rsHeight", cfg.output.height); set("#rsScale", cfg.output.scale); set("#rsKernel", cfg.output.kernel);
  set("#container", cfg.encode.container); set("#codec", cfg.encode.codec); set("#quality", cfg.encode.quality);
  set("#audio", cfg.encode.audio); set("#abr", cfg.encode.audio_bitrate); set("#subs", cfg.encode.subs); set("#extra", cfg.encode.extra);
}
