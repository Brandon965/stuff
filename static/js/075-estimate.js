/* ------------------------------------------------------------------ estimate: run time + disk space for the current pipeline */
const EST = { data: null, timer: null, seq: 0 };
const fmtB = n => { for (const u of ["B", "KB", "MB", "GB", "TB"]) { if (n < 1024 || u === "TB") return (u === "B" || u === "KB" ? Math.round(n) : n.toFixed(n < 10 * 1024 ** 3 ? 1 : 0)) + " " + u; n /= 1024; } };
function estSoon() { clearTimeout(EST.timer); EST.timer = setTimeout(estRun, 700); }
async function estRun() {
  const box = $("#estimate"); if (!box) return;
  const inputs = inputsList();
  if (!inputs.length) { EST.data = null; box.textContent = ""; return; }
  const my = ++EST.seq, last = pvHist[pvHist.length - 1];
  try {
    const d = await api("/api/estimate", { method: "POST", body: { config: cleanCfg(), inputs, out_size: last ? last.size : null, out_for: last ? last.srcSize : null } });
    if (my !== EST.seq) return;
    EST.data = d; estRender();
  } catch { box.textContent = ""; }
}
function estRender() {
  const box = $("#estimate"), d = EST.data; box.replaceChildren(); box.className = "est";
  if (!d || !d.rows.length || d.rows.every(r => r.error)) return;
  const tilde = d.out_guess ? "≈ " : "≈ ";
  const parts = [];
  if (d.seconds != null) parts.push(el("span", { title: "From the speed measured last time this pipeline ran on this input size" + (d.rows[0].speed_source ? " (" + (d.rows[0].speed_source === "encode" ? "a finished encode" : "a speed check") + ", " + d.rows[0].fps.toFixed(2) + " fps)" : "") }, tilde + fmtT(d.seconds)));
  else parts.push(el("a", { href: "#", class: "est-link", title: "No speed is known for this pipeline and input size yet", onclick: e => { e.preventDefault(); dockOpen("bench"); } }, "time: run a speed check"));
  parts.push(el("span", { title: d.out_guess ? "Rough: assumes the output is the same size as the input. Render a preview to use the real output size." : "Rough size from the output resolution and the encoder / quality settings" }, tilde + fmtB(d.bytes)));
  if (d.free != null) parts.push(el("span", { class: d.low_space ? "est-bad" : "dim", title: d.folder }, (d.low_space ? "⚠ only " : "") + fmtB(d.free) + " free"));
  parts.forEach((p, i) => { if (i) box.append(" · "); box.append(p); });
}
