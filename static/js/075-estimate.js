/* ------------------------------------------------------------------ estimate: output size + free disk space for the current pipeline
   Run time is not guessed from history any more: the Benchmark tab measures it exactly in about a minute. */
const EST = { data: null, timer: null, seq: 0 };
const fmtB = (n) => {
  for (const u of ["B", "KB", "MB", "GB", "TB"]) {
    if (n < 1024 || u === "TB")
      return (
        (u === "B" || u === "KB"
          ? Math.round(n)
          : n.toFixed(n < 10 * 1024 ** 3 ? 1 : 0)) +
        " " +
        u
      );
    n /= 1024;
  }
};
function estSoon() {
  clearTimeout(EST.timer);
  EST.timer = setTimeout(estRun, 700);
}
async function estRun() {
  const box = $("#estimate");
  if (!box) return;
  const inputs = inputsList();
  if (!inputs.length) {
    EST.data = null;
    box.textContent = "";
    return;
  }
  const my = ++EST.seq,
    last = pvHist[pvHist.length - 1];
  try {
    const d = await api("/api/estimate", {
      method: "POST",
      body: {
        config: cleanCfg(),
        inputs,
        out_size: last ? last.size : null,
        out_for: last ? last.srcSize : null,
      },
    });
    if (my !== EST.seq) return;
    EST.data = d;
    estRender();
  } catch {
    box.textContent = "";
  }
}
function estRender() {
  const box = $("#estimate"),
    d = EST.data;
  box.replaceChildren();
  box.className = "est";
  if (!d || !d.rows.length || d.rows.every((r) => r.error)) return;
  const parts = [];
  parts.push(
    el(
      "span",
      {
        title: d.out_guess
          ? "Rough: assumes the output is the same size as the input. Render a preview to use the real output size."
          : "Rough size from the output resolution and the encoder / quality settings",
      },
      "≈ " + fmtB(d.bytes),
    ),
  );
  if (d.free != null)
    parts.push(
      el(
        "span",
        { class: d.low_space ? "est-bad" : "dim", title: d.folder },
        (d.low_space ? "⚠ only " : "") + fmtB(d.free) + " free",
      ),
    );
  parts.push(
    el(
      "a",
      {
        href: "#",
        class: "est-link",
        title:
          "The Benchmark tab measures this pipeline's real speed (about a minute)",
        onclick: (e) => {
          e.preventDefault();
          dockOpen("bench");
        },
      },
      "run a speed check for the time",
    ),
  );
  parts.forEach((p, i) => {
    if (i) box.append(" · ");
    box.append(p);
  });
}
