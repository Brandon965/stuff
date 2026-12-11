/* ------------------------------------------------------------------ model library (tags, notes, favourites, last used) */
const LIB = { q: "", tag: "", sort: "name", fav: false, picked: new Set() };
const relTime = t => { if (!t) return "never"; const d = (Date.now() / 1000 - t); return d < 90 ? "just now" : d < 5400 ? Math.round(d / 60) + " min ago" : d < 129600 ? Math.round(d / 3600) + " h ago" : Math.round(d / 86400) + " d ago"; };
const libScale = m => (m.meta && m.meta.scale) || m.scale_hint || null;
async function libSave(m, patch) {
  try { m.meta = await api("/api/models/meta", { method: "POST", body: { path: m.path, ...patch } }); } catch (e) { toast(e.message, "bad"); }
}
function libRows() {
  const q = LIB.q.trim().toLowerCase();
  let rows = S.models.filter(m => (!LIB.fav || (m.meta || {}).favorite) && (!LIB.tag || ((m.meta || {}).tags || []).includes(LIB.tag)) &&
    (!q || (m.rel + " " + ((m.meta || {}).tags || []).join(" ") + " " + ((m.meta || {}).notes || "")).toLowerCase().includes(q)));
  const key = { name: m => m.rel.toLowerCase(), used: m => -((m.meta || {}).last_used || 0), size: m => -m.size_mb, scale: m => libScale(m) || 99, uses: m => -((m.meta || {}).uses || 0) }[LIB.sort];
  rows.sort((a, b) => (((b.meta || {}).favorite ? 1 : 0) - ((a.meta || {}).favorite ? 1 : 0)) || (key(a) > key(b) ? 1 : key(a) < key(b) ? -1 : 0));
  return rows;
}
function libRender() {
  const tags = [...new Set(S.models.flatMap(m => (m.meta || {}).tags || []))].sort();
  const tb = $("#libTags"); tb.replaceChildren(el("button", { class: "small" + (!LIB.tag ? " primary" : ""), onclick: () => { LIB.tag = ""; libRender(); } }, "All"),
    ...tags.map(t => el("button", { class: "small" + (LIB.tag === t ? " primary" : ""), onclick: () => { LIB.tag = LIB.tag === t ? "" : t; libRender(); } }, t)));
  const rows = libRows(), body = $("#libBody"); body.replaceChildren();
  $("#libCount").textContent = `${rows.length} of ${S.models.length} models` + (LIB.picked.size ? ` · ${LIB.picked.size} selected` : "");
  $("#libPreview").disabled = LIB.picked.size === 0;
  if (!rows.length) body.append(el("tr", {}, el("td", { colspan: 9, class: "dim", style: "padding:20px;text-align:center" }, S.models.length ? "No models match." : "No .onnx models found. Add a models folder in Settings, or upload / convert one.")));
  for (const m of rows) {
    const meta = m.meta || {}, info = m.info || {}, using = cfg.model && cfg.model.path === m.path;
    const star = el("button", { class: "star" + (meta.favorite ? " on" : ""), title: "Favourite (listed first)", onclick: async () => { await libSave(m, { favorite: !meta.favorite }); renderModels(); libRender(); } }, meta.favorite ? "★" : "☆");
    const tagIn = el("input", { type: "text", placeholder: "tags, comma separated", value: (meta.tags || []).join(", "), spellcheck: "false" });
    tagIn.onchange = async () => { await libSave(m, { tags: tagIn.value.split(",") }); libRender(); };
    const note = el("input", { type: "text", placeholder: "notes (what it is good for…)", value: meta.notes || "", spellcheck: "false" });
    note.onchange = () => libSave(m, { notes: note.value });
    const sc = el("input", { type: "number", min: 1, max: 8, value: libScale(m) || "", style: "width:52px", title: m.scale_hint && !(meta.scale) ? "Guessed from the file name; type to override" : "Scale factor" });
    sc.onchange = () => libSave(m, { scale: sc.value || "" }).then(libRender);
    const pick = el("input", { type: "checkbox", title: "Select for a side-by-side preview" }); pick.checked = LIB.picked.has(m.path);
    pick.onchange = () => { pick.checked ? LIB.picked.add(m.path) : LIB.picked.delete(m.path); libRender(); };
    const prec = [info.weights, info.unshuffle ? "unshuffle ×" + info.unshuffle : ""].filter(Boolean).join(" · ") || "–";
    body.append(el("tr", { class: using ? "using" : "" }, el("td", {}, pick), el("td", {}, star),
      el("td", { class: "nm", title: m.path }, m.rel), el("td", {}, sc), el("td", { class: "dim small" }, prec), el("td", { class: "dim small", style: "text-align:right" }, m.size_mb + " MB"),
      el("td", {}, tagIn), el("td", {}, note),
      el("td", { class: "dim small", style: "white-space:nowrap" }, relTime(meta.last_used) + (meta.uses ? ` · ${meta.uses}×` : "")),
      el("td", {}, el("button", { class: "small" + (using ? "" : " primary"), disabled: using, onclick: () => { libUse(m); } }, using ? "In use" : "Use"))));
  }
}
function libUse(m) {
  let n = selNode();
  if (!n || n.type !== "model") n = cfg.chain.find(x => x.type === "model");
  if (!n) { addNode(cfg.chain.length, "model"); n = selNode(); }
  n.path = m.path; selectNode(n._uid, false); changed(); libRender(); renderModels();
  toast(`Using ${m.rel}`, "ok", { ms: 2500 });
}
function libOpen() { cvStatusLib = true; if ($("#cvStatus")) $("#cvStatus").style.display = "none"; cvPoll(true); $("#libModal").classList.add("on"); libRender(); }
$("#btnLib").onclick = libOpen;
$("#libClose").onclick = () => $("#libModal").classList.remove("on");
$("#libQ").oninput = e => { LIB.q = e.target.value; libRender(); };
$("#libSort").onchange = e => { LIB.sort = e.target.value; libRender(); };
$("#libFav").onchange = e => { LIB.fav = e.target.checked; libRender(); };
$("#libRescan").onclick = async () => { try { S.models = await api("/api/models"); renderModels(); libRender(); } catch (e) { toast(e.message, "bad"); } };
$("#libPreview").onclick = () => { const paths = [...LIB.picked]; $("#libModal").classList.remove("on"); startPreview(paths); };
