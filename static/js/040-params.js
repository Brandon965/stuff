/* ------------------------------------------------------------------ param inputs */
function paramInput(p, val, onChange) {
  if (p.type === "bool") { const i = el("input", { type: "checkbox" }); i.checked = !!val; i.onchange = () => onChange(i.checked); return i; }
  if (p.type === "file") {
    const i = el("input", { type: "text", spellcheck: "false", placeholder: "Path to the reference video…", style: "flex:1;min-width:0" });
    i.value = val ?? ""; i.oninput = () => onChange(i.value);
    const b = el("button", { class: "small", type: "button", title: "Browse for a video file", onclick: async e => {
      const btn = e.currentTarget; btn.disabled = true;
      try {
        const first = String(i.value || inputsList()[0] || "");
        const r = await api("/api/pick", { method: "POST", body: { initial: first ? first.replace(/[\\/][^\\/]*$/, "") : "" } });
        if (r.error) { toast(r.error, "bad"); return; }
        const p = (r.paths || [])[0];
        if (p) { i.value = p; onChange(p); }
      } catch (err) { toast(err.message, "bad"); } finally { btn.disabled = false; }
    } }, "Browse…");
    return el("div", { style: "display:flex;gap:6px;align-items:center" }, i, b);
  }
  if (p.type === "select") { const s = el("select"); fillSelect(s, p.options, val); s.onchange = () => onChange(s.value); return s; }
  if (p.type === "code") { const t = el("textarea", { rows: 6, spellcheck: "false" }); t.value = val ?? ""; t.oninput = () => onChange(t.value); return t; }
  if (p.type === "int" || p.type === "float") {
    const i = el("input", { type: "number", step: p.step ?? (p.type === "int" ? 1 : 0.1) });
    if (p.min != null) i.min = p.min; if (p.max != null) i.max = p.max;
    i.value = val; i.oninput = () => { if (i.value !== "") onChange(p.type === "int" ? parseInt(i.value, 10) : parseFloat(i.value)); };
    return i;
  }
  const i = el("input", { type: "text" }); i.value = val ?? ""; i.oninput = () => onChange(i.value); return i;
}
function paramField(p, val, onChange) {
  const inp = paramInput(p, val, onChange);
  if (p.type === "bool") return el("div", { class: "field check" }, inp, el("label", {}, p.label));
  return el("div", { class: "field", style: p.type === "code" ? "grid-column:1/-1" : null }, el("label", {}, p.label), inp);
}

/* ------------------------------------------------------------------ filter chains */
function defaultParams(spec) { const o = {}; spec.params.forEach(p => o[p.key] = p.default); return o; }
