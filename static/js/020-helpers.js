/* ------------------------------------------------------------------ helpers */
function envHas(plugin) { return S.env && S.env.ok ? (S.env.plugins || []).includes(plugin) : null; }
function filterWarn(spec) {
  if (!S.env || !S.env.ok) return null;
  if (spec.plugin && !envHas(spec.plugin)) return `plugin "${spec.plugin}" not found`;
  for (const req of spec.plugins || []) if (!req.split("|").some(n => envHas(n))) return `plugin "${req.split("|").join('" or "')}" not found`;
  if (spec.pymod && !(S.env.pymods || {})[spec.pymod]) return `python module "${spec.pymod}" not found`;
  return null;
}
function backendAvail(b) {
  if (!S.env || !S.env.ok) return null;
  return envHas(b.plugin) && (S.env.backends || []).includes(b.cls);
}
function backendWhy(b) {   // which half of the check failed, plus the loader's own error if there is one
  const e = S.env || {}, why = [];
  if (!envHas(b.plugin)) {
    const errs = Object.entries(e.plugin_errors || {}).filter(([n]) => n.toLowerCase().includes(b.plugin));
    why.push(`the "${b.plugin}" plugin is not loaded in VapourSynth` + (errs.length ? ": " + errs.map(([n, m]) => `${n} failed to load (${m})`).join("; ")
      : (e.plugin_files && e.plugin_files.length ? " (no load error was reported; DLLs in plugin folder: " + e.plugin_files.join(", ") + ")" : "")));
  }
  if (!(e.backends || []).includes(b.cls)) why.push(e.vsmlrt_error ? `vsmlrt.py could not be imported: ${e.vsmlrt_error}` : `the installed vsmlrt.py has no Backend.${b.cls}` + (e.vsmlrt_path ? ` (${e.vsmlrt_path})` : ""));
  return why.join(" — and ");
}
const fmtT = s => { s = Math.max(0, Math.round(s)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60); return (h ? h + "h " : "") + (h || m ? m + "m " : "") + (s % 60) + "s"; };
