/* ------------------------------------------------------------------ package search (PyPI / extra index) */
let pkgSeq = 0, pkgItems = [], pkgNext = null, pkgLoaded = false;
async function pkgSearch(append = false, retry = false) {
  const seq = ++pkgSeq, st = $("#plState");
  const params = new URLSearchParams({ q: $("#plQ").value.trim(), all: $("#plAll").checked ? "1" : "0", index: $("#plIndex").value.trim(), offset: append ? String(pkgNext || 0) : "0" });
  if (retry) params.set("retry", "1");
  if (!append) { pkgItems = []; pkgNext = null; }
  st.textContent = "Searching…";
  let r;
  try { r = await api("/api/pkg/search?" + params); } catch (e) { st.textContent = "Search failed: " + e.message; return; }
  if (seq !== pkgSeq) return;                                   // a newer search started
  if (r.state === "building") { st.textContent = "Downloading the package name list from the index (about 10 MB, once a day)…"; setTimeout(() => { if (seq === pkgSeq) pkgSearch(append); }, 1500); return; }
  if (r.state === "error") { st.innerHTML = ""; st.append("Could not load the package list: " + r.error + " ", el("button", { class: "small", onclick: () => pkgSearch(false, true) }, "Retry")); return; }
  pkgLoaded = true;
  pkgItems = pkgItems.concat(r.results); pkgNext = r.next;
  const q = $("#plQ").value.trim();
  st.textContent = pkgItems.length ? `${pkgItems.length} shown · ${r.total} package name${r.total === 1 ? "" : "s"} match${q ? "" : " (all vapoursynth-* packages)"}.` + (r.errors && r.errors.length ? " Index problem: " + r.errors.join("; ") : "") :
    (q ? "Nothing found. Name search only: try part of the plugin's name (for example the filter's own name rather than what it does)." : "Nothing to show.");
  renderPkgResults();
}
function renderPkgResults() {
  const box = $("#plResults"); box.replaceChildren();
  const st = S.install || {}, installedNames = new Set((st.custom || []).map(x => x.package.toLowerCase().replace(/[-_.]+/g, "-")));
  pkgItems.forEach(it => {
    const ok = it.windows, key = it.name.toLowerCase().replace(/[-_.]+/g, "-");
    const flag = ok ? (it.pure ? "pure Python" : "Windows wheel") : (it.sdist_only ? "source only" : "no Windows wheel");
    const btn = el("button", { class: "small", title: ok ? "pip install " + it.name : "No prebuilt Windows wheel, so it cannot be installed here" }, installedNames.has(key) ? "Update" : "Install");
    btn.disabled = !ok || st.running || !st.supported;
    btn.onclick = async () => {
      try { await api("/api/install/pip", { method: "POST", body: { package: it.name, index: it.source === "index" ? $("#plIndex").value.trim() : "" } }); } catch (e) { return toast(e.message, "bad"); }
      pollSetup();
    };
    box.append(el("div", { class: "comp" },
      el("div", { class: "meta" },
        el("div", {}, el("a", { href: it.url, target: "_blank", rel: "noopener", style: "color:inherit" }, it.name), el("span", { class: "dim small" }, "  " + (it.version || ""))),
        el("div", { class: "d" }, it.summary || (it.source === "index" ? "From the extra index" : "")),
        it.requires_python ? el("div", { class: "d" }, "Python " + it.requires_python) : null),
      el("span", { class: "stat " + (ok ? "ok" : "bad") }, flag), btn));
  });
  $("#plMore").style.display = pkgNext != null ? "" : "none";
}
$("#plSearch").onclick = () => pkgSearch();
$("#plQ").addEventListener("keydown", e => { if (e.key === "Enter") pkgSearch(); });
$("#plAll").onchange = () => pkgSearch();
$("#plMore").onclick = () => pkgSearch(true);
