// Touch gestures shared by the screens. Each one only shortcuts a button or link that is already
// on the page, so everything still works by tapping, with a keyboard, or with a screen reader.
//
//   .app-swipe[data-swipe-right|left="#form-id"]   swipe a row to submit that form
//   [data-swipe-prev|next="url"]                     swipe sideways to go to that page
//   [data-sheet-open="id"], [data-sheet-close]        open and close a bottom sheet
(() => {
  "use strict";

  const THRESHOLD = 80;
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Follows one finger; decides early whether the gesture is sideways or a scroll.
  function track(target, { onMove, onEnd, canStart = () => true }) {
    let start = null;
    let sideways = null;
    target.addEventListener("pointerdown", (event) => {
      if (event.pointerType === "mouse" && event.button !== 0) return;
      if (!canStart(event)) return;
      start = { x: event.clientX, y: event.clientY, id: event.pointerId };
      sideways = null;
    });
    target.addEventListener("pointermove", (event) => {
      if (!start || event.pointerId !== start.id) return;
      const dx = event.clientX - start.x;
      const dy = event.clientY - start.y;
      if (sideways === null && Math.hypot(dx, dy) > 8) {
        sideways = Math.abs(dx) > Math.abs(dy) * 1.3;
        if (sideways) target.setPointerCapture?.(event.pointerId);
      }
      if (sideways) onMove(dx, event);
    });
    const finish = (event) => {
      if (!start || event.pointerId !== start.id) return;
      const dx = event.clientX - start.x;
      const wasSideways = sideways;
      start = null;
      sideways = null;
      if (wasSideways) onEnd(event.type === "pointercancel" ? 0 : dx);
    };
    target.addEventListener("pointerup", finish);
    target.addEventListener("pointercancel", finish);
    // Dragging a link or picture would otherwise start the browser's own drag and cancel ours.
    target.addEventListener("dragstart", (event) => event.preventDefault());
  }

  // A tap right after a swipe would open the link the finger lifted on.
  let swallowClick = false;
  document.addEventListener(
    "click",
    (event) => {
      if (swallowClick) {
        event.preventDefault();
        event.stopPropagation();
        swallowClick = false;
      }
    },
    true,
  );

  function submit(selector) {
    const form = selector && document.querySelector(selector);
    if (!form) return false;
    if (form.tagName === "A") {
      window.appLoader?.show();
      window.location.assign(form.href);
      return true;
    }
    if (form.requestSubmit) form.requestSubmit();
    else form.submit();
    return true;
  }

  // Rows drawn by a script (the Today screen) pass handlers instead of form selectors.
  function bindSwipe(row, handlers = {}) {
    const right = handlers.right || row.dataset.swipeRight;
    const left = handlers.left || row.dataset.swipeLeft;
    if (!right && !left) return;
    const front = row.querySelector(".app-swipe-front");
    if (!front) return;
    row.classList.add("is-swipeable");
    track(front, {
      // Rows rest while several are being chosen on the list.
      canStart: (event) => !row.closest(".is-selecting") && !event.target.closest("select, input, textarea, summary"),
      onMove: (dx) => {
        const allowed = (dx > 0 && right) || (dx < 0 && left) ? dx : dx / 4;
        front.style.transition = "none";
        front.style.transform = `translateX(${Math.max(-160, Math.min(160, allowed))}px)`;
        row.classList.toggle("is-right", dx > 0);
        row.classList.toggle("is-left", dx < 0);
        const armed = Math.abs(dx) > THRESHOLD;
        if (armed !== row.classList.contains("is-armed")) window.appHaptic?.();
        row.classList.toggle("is-armed", armed);
      },
      onEnd: (dx) => {
        swallowClick = Math.abs(dx) > 8;
        front.style.transition = reduceMotion ? "none" : "";
        const chosen = dx > THRESHOLD ? right : dx < -THRESHOLD ? left : null;
        if (typeof chosen === "function") {
          front.style.transform = "";
          row.classList.remove("is-armed");
          chosen();
          return;
        }
        if (chosen) window.appSetDirection?.("fade");
        if (chosen && submit(chosen)) {
          front.style.transform = `translateX(${dx > 0 ? 110 : -110}%)`;
          return;
        }
        front.style.transform = "";
        row.classList.remove("is-armed");
      },
    });
  }
  document.querySelectorAll(".app-swipe").forEach((row) => bindSwipe(row));
  window.appGestures = { bindSwipe, track };

  document.querySelectorAll("[data-swipe-prev], [data-swipe-next]").forEach((pager) => {
    const prev = pager.dataset.swipePrev;
    const next = pager.dataset.swipeNext;
    track(pager, {
      // Rows that swipe on their own keep their gesture.
      canStart: (event) => !event.target.closest(".app-swipe.is-swipeable, select, input, textarea, .leaflet-container"),
      onMove: (dx) => {
        if ((dx > 0 && !prev) || (dx < 0 && !next)) dx /= 4;
        pager.style.transition = "none";
        pager.style.transform = `translateX(${dx * 0.6}px)`;
        pager.style.opacity = String(1 - Math.min(Math.abs(dx) / 600, 0.4));
      },
      onEnd: (dx) => {
        swallowClick = Math.abs(dx) > 8;
        pager.style.transition = "";
        const target = dx > THRESHOLD * 1.2 ? prev : dx < -THRESHOLD * 1.2 ? next : null;
        if (target) {
          pager.style.transform = `translateX(${dx > 0 ? 40 : -40}%)`;
          pager.style.opacity = "0";
          window.appSetDirection?.(dx > 0 ? "back" : "forward");
          window.appLoader?.show();
          window.location.assign(target);
          return;
        }
        pager.style.transform = "";
        pager.style.opacity = "";
      },
    });
  });

  // Bottom sheets. Without scripts they open as the link's #target, which CSS shows.
  let opener = null;
  function openSheet(sheet, trigger) {
    opener = trigger;
    sheet.classList.remove("is-closed");
    sheet.classList.add("is-open");
    document.body.classList.add("has-sheet");
    const first = sheet.querySelector(".app-sheet-panel a, .app-sheet-panel button, .app-sheet-panel input");
    first?.focus({ preventScroll: true });
  }
  function closeSheets() {
    // Also one opened by the page's #address (a link from another page): dropping the address
    // with replaceState doesn't make the browser forget it was the target, so mark it closed.
    document.querySelectorAll(".app-sheet.is-open, .app-sheet:target").forEach((sheet) => {
      sheet.classList.remove("is-open");
      sheet.classList.add("is-closed");
    });
    document.body.classList.remove("has-sheet");
    if (window.location.hash && document.querySelector(`.app-sheet${CSS.escape(window.location.hash)}`)) {
      history.replaceState(null, "", window.location.pathname + window.location.search);
    }
    opener?.focus({ preventScroll: true });
    opener = null;
  }
  document.addEventListener("click", (event) => {
    const trigger = event.target.closest("[data-sheet-open]");
    if (trigger) {
      const sheet = document.getElementById(trigger.dataset.sheetOpen);
      if (sheet) {
        event.preventDefault();
        openSheet(sheet, trigger);
      }
      return;
    }
    const closer = event.target.closest("[data-sheet-close]");
    if (closer) {
      const href = closer.getAttribute("href");
      closeSheets();
      if (!href || href === "#") event.preventDefault();
    }
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && document.querySelector(".app-sheet.is-open, .app-sheet:target:not(.is-closed)")) closeSheets();
  });
  // Arriving with a sheet's #address open (such as Today's + button): treat it as opened here.
  const targeted = window.location.hash && document.querySelector(`.app-sheet${CSS.escape(window.location.hash)}`);
  if (targeted) openSheet(targeted, null);
  // Drag a sheet's grip down to close it.
  document.querySelectorAll(".app-sheet-panel").forEach((panel) => {
    let startY = null;
    panel.addEventListener("pointerdown", (event) => {
      if (event.target.closest(".app-sheet-grip") || event.clientY - panel.getBoundingClientRect().top < 32) startY = event.clientY;
    });
    panel.addEventListener("pointermove", (event) => {
      if (startY === null) return;
      const dy = Math.max(0, event.clientY - startY);
      panel.style.transition = "none";
      panel.style.transform = `translateY(${dy}px)`;
    });
    const end = (event) => {
      if (startY === null) return;
      const dy = event.clientY - startY;
      startY = null;
      panel.style.transition = "";
      panel.style.transform = "";
      if (dy > 90) closeSheets();
    };
    panel.addEventListener("pointerup", end);
    panel.addEventListener("pointercancel", end);
  });
})();
