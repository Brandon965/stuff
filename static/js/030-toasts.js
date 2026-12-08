/* ------------------------------------------------------------------ toasts (replace the banner and alert()) */
function toast(msg, kind, o = {}) {
  kind = kind === true ? "bad" : (kind || "info");
  const box = $("#toasts"); if (!box) return;
  if (o.key) box.querySelectorAll(`[data-k="${o.key}"]`).forEach(x => x.remove());
  const t = el("div", { class: "tst " + kind, "data-k": o.key || null },
    el("div", { class: "m" }, msg, o.action ? el("div", { class: "act" }, el("button", { class: "small", onclick: () => { t.remove(); o.action.fn(); } }, o.action.label)) : null),
    el("button", { class: "x", title: "Dismiss", onclick: () => t.remove() }, "×"));
  box.append(t);
  while (box.children.length > 5) box.firstChild.remove();
  const ms = o.ms ?? (kind === "bad" ? 14000 : 7000);
  if (ms) setTimeout(() => t.remove(), ms);
}
const untoast = key => document.querySelectorAll(`#toasts [data-k="${key}"]`).forEach(x => x.remove());
function envToasts() {
  const errs = (S.env && S.env.errors) || [];
  if (errs.length) toast(errs.join("  "), "warn", { ms: 0, key: "env", action: S.install && S.install.supported ? { label: "Set up missing components…", fn: openSettings } : null });
  else untoast("env");
}
