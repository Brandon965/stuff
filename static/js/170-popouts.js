/* ------------------------------------------------------------------ sidebar pop-outs */
(() => {
  const root = document.documentElement;
  const tabs = [...document.querySelectorAll("#rail .tab")], flies = [...document.querySelectorAll(".fly")];
  const rail = $("#rail");
  let open = null, pinned = null, overRail = false, overFly = null, timer = 0;
  try { pinned = localStorage.getItem("vsu.pinned") || null; if (!document.getElementById("fly-" + pinned)) pinned = null; } catch (e) { pinned = null; }
  const textFocus = f => f && f.matches && f.matches("input:not([type=checkbox]):not([type=radio]):not([type=button]),textarea,select");
  function render() {
    for (const f of flies) {
      const id = f.dataset.fly, shown = id === open || id === pinned;
      f.classList.toggle("open", shown);
      f.classList.toggle("top", id === open && id !== pinned);
      f.classList.toggle("pinned", id === pinned);
    }
    for (const t of tabs) { const id = t.dataset.fly; t.classList.toggle("on", id === open || id === pinned); t.classList.toggle("pin", id === pinned); }
    for (const b of document.querySelectorAll(".pinbtn")) b.classList.toggle("on", b.dataset.pin === pinned);
    document.body.classList.toggle("pinned", !!pinned);
  }
  function show(id) { clearTimeout(timer); open = id; render(); }
  function scheduleClose() {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (!open || open === pinned) return;
      const f = document.getElementById("fly-" + open);
      if (overRail || overFly === open) return;
      if (f.contains(document.activeElement) && textFocus(document.activeElement)) return;   // still typing / choosing in it
      open = null; render();
    }, 220);
  }
  function setPinned(id) {
    pinned = pinned === id ? null : id;
    if (pinned) open = null;
    try { pinned ? localStorage.setItem("vsu.pinned", pinned) : localStorage.removeItem("vsu.pinned"); } catch (e) {}
    render();
  }
  for (const t of tabs) {
    t.addEventListener("mouseenter", () => { overRail = true; show(t.dataset.fly); });
    t.addEventListener("focus", () => show(t.dataset.fly));
    t.addEventListener("click", () => show(t.dataset.fly));
  }
  rail.addEventListener("mouseenter", () => { overRail = true; });
  rail.addEventListener("mouseleave", () => { overRail = false; scheduleClose(); });
  for (const f of flies) {
    f.addEventListener("mouseenter", () => { overFly = f.dataset.fly; clearTimeout(timer); });
    f.addEventListener("mouseleave", () => { overFly = null; scheduleClose(); });
    f.addEventListener("focusout", () => setTimeout(scheduleClose, 0));
  }
  for (const b of document.querySelectorAll(".pinbtn")) b.addEventListener("click", () => setPinned(b.dataset.pin));
  document.addEventListener("pointerdown", e => {            // clicking anywhere else = unfocus: close the pop-out
    if (open && open !== pinned && !e.target.closest("#rail,.fly")) { open = null; render(); }
  });
  document.addEventListener("keydown", e => { if (e.key === "Escape" && open && open !== pinned) { open = null; render(); } });
  // the rail/flyouts start under the header, whatever height it wraps to
  const hh = () => root.style.setProperty("--hh", $("#top").offsetHeight + "px");
  hh(); new ResizeObserver(hh).observe($("#top")); window.addEventListener("resize", hh);
  window.openFly = show;
  render();
  renderCompare();
  window.addEventListener("load", () => cvPoll(true));      // not setTimeout 0: the next script file may not have loaded yet
})();
