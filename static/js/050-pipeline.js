/* ------------------------------------------------------------------ pipeline: node chain (several models, filters anywhere) */
let selUid = null;
const dfltBackend = () => (S.backends.find(b => backendAvail(b)) || S.backends[0] || {}).id || "migx";
function newModelNode(base) {
  const d = (S.default_config && S.default_config.model) || {};
  return { type: "model", path: "", backend: base ? base.backend : dfltBackend(), backend_params: base ? JSON.parse(JSON.stringify(base.backend_params || {})) : {},
    tile: base ? base.tile : (d.tile ?? 512), overlap: base ? base.overlap : (d.overlap ?? 16), io_format: base ? base.io_format : (d.io_format || "RGBS"), enabled: true };
}
function ensureChain() {
  if (!Array.isArray(cfg.chain)) {            // older config / preset: pre + model + post
    cfg.chain = [...(cfg.pre || []).map(f => ({ ...f, type: "filter" })), { ...(cfg.model || newModelNode()), type: "model" }, ...(cfg.post || []).map(f => ({ ...f, type: "filter" }))];
  }
  cfg.pre = []; cfg.post = [];
  cfg.chain = cfg.chain.filter(n => n && (n.type === "model" || (n.type === "filter" && S.filters[n.id])));
  // node ids are saved with the config but the counter restarts on reload: make sure every node has its own id
  uid = Math.max(uid, ...cfg.chain.map(n => (n._uid || 0) + 1));
  const seenIds = new Set();
  cfg.chain.forEach(n => { if (!n._uid || seenIds.has(n._uid)) n._uid = uid++; seenIds.add(n._uid); });
  cfg.chain.forEach(n => { if (n.type === "model") { n.backend_params ??= {}; n.enabled ??= true; } else n.params ??= {}; });
  let n = cfg.chain.find(x => x._uid === selUid) || cfg.chain.find(x => x.type === "model") || cfg.chain[0] || null;
  selUid = n ? n._uid : null;
  const sm = n && n.type === "model" ? n : cfg.chain.find(x => x.type === "model");
  cfg.model = sm || newModelNode();      // alias of the model node being edited (the model panel binds to cfg.model)
}
const selNode = () => (cfg.chain || []).find(n => n._uid === selUid) || null;
function roleOf(i) {
  const idx = cfg.chain.map((n, k) => n.type === "model" ? k : -1).filter(k => k >= 0);
  if (cfg.chain[i].type === "model") return "model";
  if (!idx.length || i < idx[0]) return "pre";
  return i > idx[idx.length - 1] ? "post" : "mid";
}
const ROLE_TXT = { pre: "pre · source", mid: "between models", post: "post · output", model: "model" };
function titleOfFilter(it) { const spec = S.filters[it.id]; return (it.id === "custom" && ((it.params || {}).name || "").trim()) || spec.name; }
// Group the add-menu by what a filter is for. Derived from the id, so adding a filter never needs a second edit.
const FILTER_GROUPS = [
  [/^(trim|crop|autocrop|resize|resizefit)$/, "Source"],
  [/^(selur_gradfun3|selur_autodeblock|selur_deblockqed)$/, "Deband / deblock"],
  [/^(knlm|bm3d|bm3dvk2|mvdegrain|selur_mclean|selur_ezdenoise|selur_bm3d|selur_td2|temporalfix_model|temporalfix_classic)$/, "Denoise"],
  [/^(selur_(lsfmod|finesharp|detailsharpen|unsharp|awarp|psharpen|msharpen|hysteria|gaussblur|msmooth))$/, "Sharpen"],
  [/^(selur_(linedarken|toon|protoon))$/, "Animation / lines"],
  [/^(selur_(daa|daamod|ediaa|maa|nnedi3aa|aaf|santiag))$/, "Anti-alias"],
  [/^(selur_(despot|removespots|descratch|destripe|deflicker|removedirt|removedirtmc|dustdenoise|hqdering|mdering|finedehalo|dehaloalpha))$/, "Dirt / artifacts"],
  [/^(selur_(derainbow|chubbyrain|lutdecrawl|rainbowsmooth|fixchromableeding|autochromafix|chromashift)|fixchromableeding|chromashift|chromasnap|bifrost)$/, "Chroma"],
  [/^(selur_(smoothlevels|autowhite|autogain|rgbadjust|tweak|limitfilter)|colorgrade|colorselect|dotkill)$/, "Colour"],
  [/^(selur_grainfactory|cinegrain|grainsynth)$/, "Grain"],
  [/^(texture_transfer|detailblend|custom)$/, "Combine"],
  [/^selur_/, "Other (Selur)"],
];
function filterGroup(f) {
  const id = String(typeof f === "string" ? f : (f && f.id) || "");
  for (const [re, name] of FILTER_GROUPS) if (re.test(id)) return name;
  return "Filters";
}
function selectNode(u, tab = true) {
  selUid = u; const n = selNode();
  if (n && n.type === "model") { cfg.model = n; refreshModelPanel(); }
  renderStrip(); renderInspector();
  if (tab && n) showSide("node");
}
function refreshModelPanel() { bindAllValues(); renderModels(); renderBackends(); }
function renderChain() { renderStrip(); renderInspector(); }
function setupAdders() { renderStrip(); }

let dragFrom = -1;
function moveNode(from, to) {
  if (from < 0 || from === to) return;
  const [it] = cfg.chain.splice(from, 1);
  if (from < to) to--;
  cfg.chain.splice(Math.max(0, Math.min(cfg.chain.length, to)), 0, it);
  renderStrip(); changed();
}
function renderStrip() {
  const box = $("#chainStrip"); if (!box || !cfg || !cfg.chain) return;
  const keep = box.scrollLeft; box.replaceChildren();
  const input = inputsList()[0] || "";
  const dropT = (node, to, cls) => {
    node.addEventListener("dragover", e => { if (dragFrom < 0) return; e.preventDefault(); node.classList.add(cls); });
    node.addEventListener("dragleave", () => node.classList.remove(cls));
    node.addEventListener("drop", e => { e.preventDefault(); node.classList.remove(cls); const f = dragFrom; dragFrom = -1; moveNode(f, to); });
  };
  const link = at => {
    const l = el("div", { class: "clink" }, el("button", { title: "Insert a filter or model here", onclick: e => openAddMenu(at, e.currentTarget) }, "+"));
    dropT(l, at, "over"); return l;
  };
  box.append(el("div", { class: "cnode end", onclick: () => window.openFly && window.openFly("input"), title: "Source: click to change the input file" },
    el("div", { class: "k" }, "Source"), el("div", { class: "n" }, input ? input.split(/[\\/]/).pop() : "no file"),
    el("div", { class: "s" }, tl.info ? `${tl.info.width || "?"}×${tl.info.height || "?"} · ${tl.info.fps.toFixed(2).replace(/\.?0+$/, "")} fps` : "")));
  let mi = 0;
  cfg.chain.forEach((n, i) => {
    box.append(link(i));
    const role = roleOf(i), on = n.enabled !== false;
    let name, sub, warn = null;
    if (n.type === "model") {
      mi++; const stem = n.path ? n.path.split(/[\\/]/).pop().replace(/\.onnx$/i, "") : "";
      const b = S.backends.find(x => x.id === n.backend);
      name = stem || "(choose a model)"; sub = `${b ? b.name : n.backend} · ${Number(n.tile) ? "tile " + n.tile : "full frame"}`;
      if (b && backendAvail(b) === false) warn = "backend not detected";
    } else {
      const spec = S.filters[n.id]; name = titleOfFilter(n);
      sub = Object.entries(n.params || {}).filter(([k, v]) => typeof v !== "string" || v.length < 18).slice(0, 2).map(([k, v]) => `${k} ${v}`).join(" · ");
      warn = filterWarn(spec);
    }
    const node = el("div", { class: `cnode ${role}` + (selUid === n._uid ? " sel" : "") + (on ? "" : " off"), draggable: "true", title: name + (warn ? " — " + warn : ""),
      onclick: () => selectNode(n._uid) },
      el("div", { class: "k" }, n.type === "model" ? "Model" + (cfg.chain.filter(x => x.type === "model").length > 1 ? " " + mi : "") : ROLE_TXT[role], warn ? el("i", { class: "warnb", title: warn }, "⚠") : null),
      el("div", { class: "n" }, name), el("div", { class: "s" }, sub || " "),
      el("div", { class: "ctl" },
        (() => { const c = el("input", { type: "checkbox", title: "Enabled" }); c.checked = on; c.onclick = e => e.stopPropagation(); c.onchange = () => { n.enabled = c.checked; renderStrip(); renderInspector(); changed(); }; return c; })(),
        el("button", { class: "small", title: "Move left", onclick: e => { e.stopPropagation(); moveNode(i, i - 1); } }, "‹"),
        el("button", { class: "small", title: "Move right", onclick: e => { e.stopPropagation(); moveNode(i, i + 2); } }, "›"),
        el("button", { class: "small danger", title: "Remove", onclick: e => { e.stopPropagation(); removeNode(i); } }, "✕")));
    node.addEventListener("dragstart", e => { dragFrom = i; e.dataTransfer.effectAllowed = "move"; try { e.dataTransfer.setData("text/plain", String(i)); } catch {} });
    node.addEventListener("dragend", () => { dragFrom = -1; document.querySelectorAll(".over").forEach(x => x.classList.remove("over")); });
    dropT(node, i, "over");
    box.append(node);
  });
  box.append(link(cfg.chain.length));
  const c = S.codecs.find(x => x.id === cfg.encode.codec) || {};
  box.append(el("div", { class: "cnode end", onclick: () => window.openFly && window.openFly("output"), title: "Output: click to change size and encoding" },
    el("div", { class: "k" }, "Output"), el("div", { class: "n" }, `${c.name || cfg.encode.codec}`), el("div", { class: "s" }, `${cfg.encode.container} · ${cfg.output.bits}-bit`)));
  box.scrollLeft = keep;
}
function removeNode(i) {
  const [gone] = cfg.chain.splice(i, 1);
  if (gone._uid === selUid) { const n = cfg.chain[Math.min(i, cfg.chain.length - 1)] || null; selUid = n ? n._uid : null; }
  ensureChain(); refreshModelPanel(); renderStrip(); renderInspector(); changed();
}
function addNode(at, kind, id) {
  let node;
  if (kind === "model") node = newModelNode(selNode() && selNode().type === "model" ? selNode() : cfg.chain.find(x => x.type === "model"));
  else node = { type: "filter", id, enabled: true, params: defaultParams(S.filters[id]) };
  node._uid = uid++;
  cfg.chain.splice(Math.max(0, Math.min(cfg.chain.length, at)), 0, node);
  selUid = node._uid; ensureChain(); selectNode(node._uid); changed();
}
function openAddMenu(at, anchor) {
  const m = $("#addMenu"), q = $("#addQ"), list = $("#addList");
  const items = [{ kind: "model", label: "Upscale model", sub: "another ONNX model", cls: "modelit" },
    ...Object.entries(S.filters).sort((a, b) => a[1].name.localeCompare(b[1].name)).map(([id, f]) => ({ kind: "filter", id, label: f.name + (f.custom ? " (custom)" : ""), sub: filterWarn(f) ? "not installed" : "", grp: filterGroup(id) }))];
  let shown = [], hl = 0;
  const draw = () => {
    const t = q.value.trim().toLowerCase();
    shown = items.filter(x => !t || x.label.toLowerCase().includes(t) || (x.id || "").includes(t) || (x.grp || "").toLowerCase().includes(t))
      .sort((x, y) => (x.grp || "") === (y.grp || "") ? 0 : (x.grp || "") < (y.grp || "") ? -1 : 1); hl = Math.min(hl, Math.max(0, shown.length - 1));
    const rows = [];
    shown.forEach((x, k) => {
      const head = x.grp && (k === 0 || shown[k - 1].grp !== x.grp);
      if (head) rows.push(el("div", { class: "grph" }, x.grp));
      rows.push(el("div", { class: "it " + (x.cls || "") + (k === hl ? " hl" : ""), onclick: () => pick(x) },
        el("span", { class: "lbl" }, x.label), x.sub ? el("small", {}, x.sub) : null));
    });
    list.replaceChildren(...rows);
  };
  const pick = x => { close(); addNode(at, x.kind, x.id); };
  const close = () => { m.classList.remove("on"); document.removeEventListener("pointerdown", away, true); q.onkeydown = null; };
  const away = e => { if (!e.target.closest("#addMenu")) close(); };
  q.value = ""; hl = 0; draw(); m.classList.add("on");
  const r = anchor.getBoundingClientRect();
  m.style.left = Math.max(8, Math.min(window.innerWidth - 300, r.left - 130)) + "px";
  m.style.top = Math.max(8, r.top - m.offsetHeight - 8) + "px";
  q.oninput = () => { hl = 0; draw(); };
  q.onkeydown = e => {
    if (e.key === "Escape") close();
    else if (e.key === "ArrowDown") { hl = Math.min(shown.length - 1, hl + 1); draw(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { hl = Math.max(0, hl - 1); draw(); e.preventDefault(); }
    else if (e.key === "Enter" && shown[hl]) pick(shown[hl]);
  };
  setTimeout(() => { document.addEventListener("pointerdown", away, true); q.focus(); }, 0);
}
function renderInspector() {
  const n = selNode(), head = $("#inspHead"), fb = $("#inspFilter"), mb = $("#inspModel");
  head.replaceChildren(); fb.replaceChildren();
  if (!n) { mb.style.display = "none"; head.append(el("div", { class: "empty" }, "Select a node in the pipeline, or add one with +.")); return; }
  const en = el("input", { type: "checkbox", title: "Enabled" }); en.checked = n.enabled !== false;
  en.onchange = () => { n.enabled = en.checked; renderStrip(); changed(); };
  const i = cfg.chain.indexOf(n), role = roleOf(i);
  if (n.type === "model") {
    mb.style.display = "";
    const k = cfg.chain.filter(x => x.type === "model").indexOf(n) + 1, tot = cfg.chain.filter(x => x.type === "model").length;
    head.append(en, el("h3", {}, "Upscale model" + (tot > 1 ? " " + k + " of " + tot : "")), el("span", { class: "dim small" }, "runs on RGB"));
    return;
  }
  mb.style.display = "none";
  const spec = S.filters[n.id], warn = filterWarn(spec);
  const nameEl = el("h3", {}, titleOfFilter(n));
  head.append(en, nameEl, el("span", { class: "dim small" }, ROLE_TXT[role]),
    warn ? el("span", { class: "badge", title: warn, style: "cursor:pointer", onclick: () => { openSettings(); showTab("pl"); } }, "missing") : null);
  fb.append(spec.desc ? el("p", { class: "note", style: "margin:0 0 10px" }, spec.desc) : null,
    role === "mid" ? el("p", { class: "note warn", style: "margin:0 0 10px" }, "This filter sits between two models, so it receives the first model's RGB float output; use filters that accept RGB.") : null,
    (spec.pickers || []).length ? pickRow(n, spec) : null,
    el("div", { class: "grid", style: "grid-template-columns:1fr" }, spec.params.filter(p => paramShown(p, n.params, spec)).map(p => paramField(p, n.params[p.key] ?? p.default, v => {
      n.params[p.key] = v; if (p.key === "name") nameEl.textContent = titleOfFilter(n); changed();
      if (spec.params.some(q => q.show && p.key in q.show)) renderInspector();      // a controlling option changed: show / hide the params that depend on it
    }))));
  for (const c of [...head.childNodes, ...fb.childNodes]) if (c.nodeType === 3 && c.textContent === "null") c.remove();   // append(null) writes the text "null"
  if (n.id === "custom") fb.append(customSaveRow(n));
}
// Save a Custom-code node as a reusable named filter (refuses to save without a name).
function customSaveRow(n) {
  const lab = el("span", { class: "dim small" }, "Save this code as a reusable filter");
  const btn = el("button", { class: "small", onclick: async () => {
    const name = ((selNode() && selNode().params || {}).name || "").trim();
    if (!name) { toast("Give this custom filter a name (Name field above) before saving it.", "warn", { ms: 6000 }); const inp = document.querySelector("#inspFilter input[type=text]"); if (inp) inp.focus(); return; }
    const code = (selNode() && selNode().params || {}).src || "";
    if (!String(code).trim()) { toast("This custom filter has no code to save.", "warn"); return; }
    btn.disabled = true;
    try {
      const r = await api("/api/custom-filters", { method: "POST", body: { name, code } });
      S.filters = r.filters;                       // newly saved filter is now available in the list
      toast(`Saved as filter \"${name}\" - it is now in the filter list.`, "ok", { ms: 6000 });
    } catch (e) { toast(e.message, "bad"); }
    finally { btn.disabled = false; }
  } }, "Save as filter…");
  return el("div", { class: "row", style: "margin-top:10px;gap:8px" }, lab, el("span", { class: "grow" }), btn);
}
// A param with `show` ({other_key: [values] | {gt:n} | {ne:[values]}}) is only displayed while every condition holds.
function paramShown(p, vals, spec) {
  if (!p.show) return true;
  return Object.entries(p.show).every(([k, cond]) => {
    const cur = vals[k] ?? ((spec.params.find(q => q.key === k) || {}).default);
    if (Array.isArray(cond)) return cond.map(String).includes(String(cur));
    if (cond.gt !== undefined) return Number(cur) > cond.gt;
    if (cond.ne) return !cond.ne.map(String).includes(String(cur));
    return true;
  });
}
function showSide(t) {
  document.body.classList.remove("noside");
  for (const b of document.querySelectorAll(".sidetabs [data-s]")) b.classList.toggle("on", b.dataset.s === t);
  $("#sideQueue").style.display = t === "queue" ? "" : "none"; $("#sideNode").style.display = t === "node" ? "" : "none";
}

// Pipeline strip: the mouse wheel scrolls it sideways (hold Shift or use a trackpad for the normal behaviour), and the
// selected node is kept in view.
(() => {
  const strip = document.getElementById("chainStrip"); if (!strip) return;
  strip.addEventListener("wheel", e => {
    if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY) || strip.scrollWidth <= strip.clientWidth) return;
    e.preventDefault(); strip.scrollBy({ left: e.deltaY * 1.2, behavior: "auto" });
  }, { passive: false });
  new MutationObserver(() => {
    const sel = strip.querySelector(".sel, .on, [aria-selected='true']");
    if (sel) sel.scrollIntoView({ block: "nearest", inline: "nearest" });
  }).observe(strip, { childList: true, subtree: true });
})();
