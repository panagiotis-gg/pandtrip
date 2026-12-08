// Choosing several places on the list to remove them at once. "Select" turns rows into tick boxes:
// a tap ticks instead of opening the place, and swiping rests until "Cancel".
(() => {
  "use strict";

  const list = document.getElementById("place-list");
  const bar = document.getElementById("remove-many");
  const start = document.querySelector("[data-select-start]");
  if (!list || !bar || !start) return;
  const count = bar.querySelector(".app-select-count");
  const all = bar.querySelector("[data-select-all]");
  const remove = bar.querySelector("[data-select-remove]");
  const boxes = () => [...list.querySelectorAll(".app-select-box")];
  // The page's texts hold {count} where the number goes.
  const fill = (template, values) => template.replace(/\{(\w+)\}/g, (_match, name) => (name in values ? values[name] : ""));

  start.hidden = false;

  function refresh() {
    const chosen = boxes().filter((box) => box.checked).length;
    count.textContent = chosen === 1 ? bar.dataset.countOne : fill(bar.dataset.countLabel, { count: chosen });
    remove.disabled = chosen === 0;
    const every = chosen === boxes().length;
    all.textContent = every ? all.dataset.none : all.dataset.all;
    for (const box of boxes()) box.closest("li").classList.toggle("is-chosen", box.checked);
  }

  function setSelecting(on) {
    document.body.classList.toggle("is-selecting", on);
    list.classList.toggle("is-selecting", on);
    bar.hidden = !on;
    start.hidden = on;
    for (const box of boxes()) {
      box.tabIndex = on ? 0 : -1;
      if (!on) box.checked = false;
    }
    refresh();
  }

  start.addEventListener("click", () => setSelecting(true));
  bar.querySelector("[data-select-cancel]").addEventListener("click", () => setSelecting(false));
  all.addEventListener("click", () => {
    const every = boxes().every((box) => box.checked);
    for (const box of boxes()) box.checked = !every;
    refresh();
  });
  list.addEventListener("change", refresh);

  // While choosing, a tap anywhere on a row ticks it instead of opening the place.
  list.addEventListener(
    "click",
    (event) => {
      if (!list.classList.contains("is-selecting")) return;
      const row = event.target.closest("li");
      if (!row || event.target.classList.contains("app-select-box")) return;
      event.preventDefault();
      event.stopPropagation();
      const box = row.querySelector(".app-select-box");
      box.checked = !box.checked;
      refresh();
    },
    true,
  );

  bar.addEventListener(
    "submit",
    (event) => {
      if (bar.dataset.asked) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      const chosen = boxes().filter((box) => box.checked).length;
      if (!chosen) return;
      const question = chosen === 1 ? bar.dataset.confirmOne : fill(bar.dataset.confirmMany, { count: chosen });
      const submitter = event.submitter;
      window.appAsk(question, { ok: window.appActionName(submitter) }).then((yes) => {
        if (yes) window.appSubmitAsked(bar, submitter);
      });
    },
    true,
  );

  // Coming back with the back button: start fresh.
  window.addEventListener("pageshow", () => setSelecting(false));
})();
