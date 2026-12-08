/* ------------------------------------------------------------------ persistence */
function persist() {
  clearTimeout(saveT);
  saveT = setTimeout(() => {
    try { localStorage.setItem("vsu.cfg", JSON.stringify({ cfg, inputs: $("#inputs").value, frame: $("#pvFrame").value, count: $("#pvCount").value })); } catch {}
  }, 300);
  clearTimeout(scriptT);
  scriptT = setTimeout(refreshScript, 350);
}
function changed() { persist(); try { tlLoad(); } catch (e) { /* timeline not initialised yet */ } try { renderStrip(); } catch (e) { /* not ready */ } try { estSoon(); } catch (e) { /* not ready */ } }

async function refreshScript() {
  try {
    const first = inputsList()[0];
    const r = await api("/api/script", { method: "POST", body: { config: cfg, input: first } });
    $("#script").textContent = r.script;
  } catch (e) { $("#script").textContent = "# " + e.message; }
}
