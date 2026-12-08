/* ------------------------------------------------------------------ presets */
function renderPresets() {
  const names = Object.keys(S.presets).sort();
  fillSelect($("#presetSel"), names.length ? names : ["(none saved)"]);
}
function cleanCfg() { return JSON.parse(JSON.stringify(cfg, (k, v) => k.startsWith("_") ? undefined : v)); }
function mergeDeep(base, over) {
  const out = JSON.parse(JSON.stringify(base));
  for (const [k, v] of Object.entries(over || {})) out[k] = (v && typeof v === "object" && !Array.isArray(v) && typeof out[k] === "object") ? mergeDeep(out[k], v) : v;
  return out;
}
