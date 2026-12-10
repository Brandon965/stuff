/* ------------------------------------------------------------------ file browser */
const fsSel = new Set();
async function fsLoad(path) {
  try {
    const r = await api("/api/fs?path=" + encodeURIComponent(path || ""));
    $("#fsPath").value = r.path || "";
    const list = $("#fsList"); list.replaceChildren();
    if (r.parent !== null && r.parent !== undefined) list.append(el("div", { class: "fsitem", onclick: () => fsLoad(r.parent) }, "↩ ..", ""));
    r.entries.forEach(e => {
      if (e.dir) list.append(el("div", { class: "fsitem", onclick: () => fsLoad(e.path) }, "📁 " + e.name));
      else {
        const cb = el("input", { type: "radio", name: "fsfile" }); cb.checked = fsSel.has(e.path);
        cb.onchange = () => { fsSel.clear(); fsSel.add(e.path); $("#fsCount").textContent = e.name; };
        list.append(el("label", { class: "fsitem", ondblclick: () => { fsSel.clear(); fsSel.add(e.path); $("#fsAdd").click(); } }, cb, e.name, el("span", { class: "sz" }, e.size_mb + " MB")));
      }
    });
    if (!r.entries.length) list.append(el("div", { class: "empty" }, "No video or image files here."));
  } catch (e) { $("#fsList").textContent = e.message; }
}
function addInputs(paths) { if (!paths.length) return; $("#inputs").value = paths[0]; changed(); }      // replaces the current input
function openFsModal() { fsSel.clear(); $("#fsCount").textContent = ""; $("#fsModal").classList.add("on"); const first = inputsList()[0]; fsLoad(first ? first.replace(/[\\/][^\\/]*$/, "") : ""); }
$("#btnBrowse").onclick = async () => {
  // Use the operating system's own file dialog; fall back to the built-in browser if it can't open (e.g. no tkinter).
  const btn = $("#btnBrowse"); btn.disabled = true;
  try {
    const first = inputsList()[0];
    const r = await api("/api/pick", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ initial: first ? first.replace(/[\\/][^\\/]*$/, "") : "" }) });
    if (r.error) openFsModal(); else addInputs(r.paths || []);
  } catch (e) { openFsModal(); }
  finally { btn.disabled = false; }
};
$("#fsClose").onclick = () => $("#fsModal").classList.remove("on");
$("#fsGo").onclick = () => fsLoad($("#fsPath").value);
$("#fsPath").onkeydown = e => { if (e.key === "Enter") fsLoad($("#fsPath").value); };
$("#fsAdd").onclick = () => { addInputs([...fsSel]); $("#fsModal").classList.remove("on"); };
