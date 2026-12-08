// Touches that make the app feel like an iPhone one: a navigation bar that takes the title once the
// large one scrolls away, a light tap of the phone's vibration for gestures, pull to refresh in the
// app from the Home Screen, and pages that slide in and out the way they do on iPhone.
(() => {
  "use strict";

  const DIRECTION_KEY = "app-nav-direction";
  const onMap = document.body.classList.contains("app-map-page");

  // Safari gives a tap of the Taptic Engine when a switch is flipped through its label; other
  // phones have vibrate.
  window.appHaptic = () => {
    if (navigator.vibrate) {
      navigator.vibrate(8);
      return;
    }
    const label = document.createElement("label");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.setAttribute("switch", "");
    label.append(input);
    label.style.display = "none";
    label.addEventListener("click", (event) => event.stopPropagation());
    document.body.append(label);
    label.click();
    label.remove();
  };

  document.addEventListener("change", (event) => {
    if (event.target.matches('[role="switch"], .app-segmented input')) window.appHaptic();
  });

  // Which way the next page should slide: deeper, back, or a plain fade.
  const setDirection = (direction) => {
    try {
      sessionStorage.setItem(DIRECTION_KEY, direction);
    } catch {
      // Private browsing without storage: pages fade.
    }
  };
  window.appSetDirection = setDirection;

  document.addEventListener(
    "click",
    (event) => {
      const link = event.target.closest("a[href]");
      if (!link || link.target) return;
      if (link.closest(".app-tabs")) setDirection("fade");
      else if (link.closest(".app-back")) setDirection("back");
      else setDirection("forward");
    },
    true,
  );
  document.addEventListener("submit", () => setDirection("fade"), true);

  window.addEventListener("pageswap", (event) => {
    if (!event.viewTransition) return;
    let direction = null;
    try {
      direction = sessionStorage.getItem(DIRECTION_KEY);
    } catch {
      direction = null;
    }
    if (event.activation?.navigationType === "traverse") direction = "back";
    if (direction === "forward" || direction === "back") event.viewTransition.types?.add(direction);
  });

  // The large title hands over to a small one in a bar at the top as it scrolls away.
  const title = !onMap && document.querySelector(".app-main h1");
  if (title && "IntersectionObserver" in window) {
    const bar = document.createElement("div");
    bar.className = "app-navbar";
    bar.setAttribute("aria-hidden", "true");
    const start = document.createElement("div");
    const back = document.querySelector(".app-main .app-back");
    if (back) {
      const copy = back.cloneNode(true);
      copy.tabIndex = -1;
      start.append(copy);
    }
    const name = document.createElement("div");
    name.className = "app-navbar-title";
    name.textContent = title.textContent.trim();
    bar.append(start, name, document.createElement("div"));
    document.body.append(bar);
    new IntersectionObserver(
      ([entry]) => bar.classList.toggle("is-shown", !entry.isIntersecting && entry.boundingClientRect.top < 0),
      { rootMargin: "-48px 0px 0px 0px" },
    ).observe(title);
  }

  // Pull down at the top of a page to load it again. Safari has its own in the browser, so this is
  // only for the app opened from the Home Screen.
  function pullToRefresh() {
    const PULL = 90;
    const spinner = document.createElement("div");
    spinner.className = "app-ptr";
    spinner.setAttribute("aria-hidden", "true");
    document.body.append(spinner);
    let startY = null;
    let armed = false;
    const reset = () => {
      startY = null;
      armed = false;
      spinner.style.transition = "opacity 0.2s, transform 0.3s";
      spinner.style.opacity = "0";
      spinner.style.transform = "";
    };
    document.addEventListener(
      "touchstart",
      (event) => {
        if (window.scrollY > 0 || event.touches.length !== 1) return;
        if (document.body.classList.contains("has-sheet") || document.querySelector("dialog[open]")) return;
        if (event.target.closest(".leaflet-container, .app-swipe.is-swipeable, input, textarea, select")) return;
        startY = event.touches[0].clientY;
        armed = false;
      },
      { passive: true },
    );
    document.addEventListener(
      "touchmove",
      (event) => {
        if (startY === null) return;
        const dy = event.touches[0].clientY - startY;
        if (dy <= 0 || window.scrollY > 0) {
          if (dy < 0) reset();
          return;
        }
        const progress = Math.min(dy / PULL, 1);
        spinner.style.transition = "none";
        spinner.style.opacity = String(progress);
        spinner.style.transform = `translateY(${Math.min(dy / 2, 56)}px) rotate(${progress * 300}deg)`;
        if (progress === 1 && !armed) {
          armed = true;
          window.appHaptic();
        } else if (progress < 1) {
          armed = false;
        }
      },
      { passive: true },
    );
    document.addEventListener("touchend", () => {
      if (startY === null) return;
      if (armed) {
        startY = null;
        spinner.classList.add("is-refreshing");
        spinner.style.transform = "translateY(40px)";
        setDirection("fade");
        window.location.reload();
        return;
      }
      reset();
    });
    document.addEventListener("touchcancel", reset);
  }

  const standalone = navigator.standalone === true || window.matchMedia("(display-mode: standalone)").matches;
  if (standalone && !onMap) pullToRefresh();
  window.appIos = { pullToRefresh };

  // Action menus, as iPhone context menus: hold a row, or tap its ⋯ button. A menu is either
  // a list of actions passed by a script, or the contents of a <details class="app-more"> (or a
  // hidden .app-menu-source) on the page, which move into the menu while it's open and back after,
  // so their forms and links work as they are. Without scripts the details open in place.
  const menu = (() => {
    let open = null;

    function close() {
      if (!open) return;
      const { layer, backdrop, restore, row, opener } = open;
      open = null;
      restore();
      row?.classList.remove("is-menu-row");
      layer.classList.add("is-closing");
      backdrop.classList.add("is-closing");
      setTimeout(() => {
        layer.remove();
        backdrop.remove();
      }, 180);
      opener?.focus?.({ preventScroll: true });
    }

    // Next to the row: below it if there's room, otherwise above, lined up with the button. When
    // neither has room, it takes the larger side and scrolls inside.
    function place(panel, anchor, row) {
      const rect = (row || anchor).getBoundingClientRect();
      const across = anchor.getBoundingClientRect();
      const margin = 12;
      const tabs = 70;
      const width = panel.offsetWidth;
      const below = window.innerHeight - tabs - rect.bottom - 8;
      const above = rect.top - 8 - margin;
      let height = panel.offsetHeight;
      const downwards = height <= below || (height > above && below >= above);
      const room = downwards ? below : above;
      if (height > room) {
        height = Math.max(150, room);
        panel.style.maxHeight = `${height}px`;
      }
      let top = downwards ? rect.bottom + 8 : rect.top - 8 - height;
      top = Math.max(margin, Math.min(top, window.innerHeight - height - margin));
      const left = Math.min(Math.max(margin, across.right - width), window.innerWidth - width - margin);
      panel.style.top = `${top}px`;
      panel.style.left = `${left}px`;
      panel.style.transformOrigin = downwards ? "top right" : "bottom right";
    }

    function show(anchor, { title = "", items = null, source = null, row = null, opener = null } = {}) {
      close();
      const layer = document.createElement("div");
      layer.className = "app-menu-layer";
      const panel = document.createElement("div");
      panel.className = "app-menu";
      panel.setAttribute("role", "menu");
      if (title) {
        const head = document.createElement("p");
        head.className = "app-menu-title";
        head.textContent = title;
        panel.append(head);
      }
      let restore = () => {};
      if (items) {
        for (const item of items) {
          if (!item) continue;
          const node = document.createElement(item.href ? "a" : "button");
          node.className = `app-menu-item${item.danger ? " is-danger" : ""}`;
          node.setAttribute("role", "menuitem");
          node.textContent = item.label;
          if (item.href) {
            node.href = item.href;
            if (item.external) {
              node.target = "_blank";
              node.rel = "noopener";
            }
          } else {
            node.type = "button";
          }
          node.addEventListener("click", () => {
            close();
            item.onClick?.();
          });
          panel.append(node);
        }
      } else if (source) {
        const body = source.matches("details") ? source.querySelector(":scope > :not(summary)") : source;
        const home = document.createComment("menu");
        if (source.matches(".app-menu-source")) {
          const moved = [...source.childNodes];
          panel.append(...moved);
          restore = () => source.append(...moved);
        } else if (body) {
          body.replaceWith(home);
          panel.append(body);
          restore = () => home.replaceWith(body);
        }
        panel.querySelectorAll("a, button").forEach((node) => node.setAttribute("role", "menuitem"));
      }
      const backdrop = document.createElement("div");
      backdrop.className = "app-menu-backdrop";
      layer.append(panel);
      layer.addEventListener("click", (event) => {
        if (event.target === layer) close();
      });
      // A tap on an action closes the menu once the action has started.
      panel.addEventListener("click", (event) => {
        if (event.target.closest("a, button")) setTimeout(close, 0);
      });
      document.body.append(backdrop, layer);
      row?.classList.add("is-menu-row");
      place(panel, anchor, row);
      open = { layer, backdrop, restore, row, opener };
      window.appHaptic();
      panel.tabIndex = -1;
      panel.focus({ preventScroll: true });
    }

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") close();
    });
    window.addEventListener("pagehide", close);
    window.addEventListener("scroll", close, { passive: true });

    const menuSource = (row) =>
      row.querySelector(":scope details.app-more, :scope .app-menu-source") ||
      document.querySelector(row.dataset.menu || "null");
    const titleOf = (row) => row.dataset.menuTitle || row.querySelector(".app-row-title")?.textContent.trim() || "";

    // The details' own summary opens the menu instead of the details.
    document.addEventListener("click", (event) => {
      const summary = event.target.closest("details.app-more > summary");
      if (!summary) return;
      event.preventDefault();
      const details = summary.parentElement;
      const row = details.closest("[data-menu-row]") || details.parentElement;
      show(summary, { title: titleOf(row), source: details, row, opener: summary });
    });

    // Holding a row for half a second opens its menu, unless the finger moves (a swipe or scroll).
    const HOLD_MS = 450;
    let hold = null;
    let held = false;
    document.addEventListener("pointerdown", (event) => {
      held = false;
      const row = event.target.closest("[data-menu-row]");
      if (!row || event.button !== 0 || event.target.closest("input, textarea, select")) return;
      if (row.closest(".is-selecting")) return;
      hold = {
        x: event.clientX,
        y: event.clientY,
        timer: setTimeout(() => {
          hold = null;
          held = true;
          if (row.dataset.menuOpen) row.dispatchEvent(new CustomEvent("app-menu"));
          else {
            const source = menuSource(row);
            if (source) show(row, { title: titleOf(row), source, row });
          }
        }, HOLD_MS),
      };
    });
    const cancelHold = () => {
      if (hold) clearTimeout(hold.timer);
      hold = null;
    };
    document.addEventListener("pointermove", (event) => {
      if (hold && Math.hypot(event.clientX - hold.x, event.clientY - hold.y) > 8) cancelHold();
    });
    document.addEventListener("pointerup", cancelHold);
    document.addEventListener("pointercancel", cancelHold);
    // The tap that ends a hold doesn't also open the row.
    document.addEventListener(
      "click",
      (event) => {
        if (!held) return;
        held = false;
        if (event.target.closest(".app-menu")) return;
        event.preventDefault();
        event.stopPropagation();
      },
      true,
    );
    // A right click, or Android's long press, opens the same menu.
    document.addEventListener("contextmenu", (event) => {
      const row = event.target.closest("[data-menu-row]");
      if (!row || event.target.closest("input, textarea")) return;
      event.preventDefault();
      if (held) return;
      cancelHold();
      if (row.dataset.menuOpen) row.dispatchEvent(new CustomEvent("app-menu"));
      else {
        const source = menuSource(row);
        if (source) show(row, { title: titleOf(row), source, row });
      }
    });

    return { show, close };
  })();
  window.appMenu = menu;

  // Search waits behind a button; tapping it shows the field ready to type. An empty field
  // tucks away again when left.
  document.querySelectorAll("[data-search-open]").forEach((button) => {
    const input = document.getElementById(button.getAttribute("aria-controls"));
    const bar = input?.closest(".app-searchbar");
    if (!bar) return;
    button.addEventListener("click", () => {
      bar.classList.remove("is-tucked");
      input.focus();
    });
    input.addEventListener("blur", () => {
      if (!input.value) bar.classList.add("is-tucked");
    });
  });

  // Tips shown once, then not again on this phone.
  document.querySelectorAll("[data-hint-once]").forEach((hint) => {
    const key = `app-hint-${hint.dataset.hintOnce}`;
    try {
      if (localStorage.getItem(key)) hint.hidden = true;
      else localStorage.setItem(key, "1");
    } catch {
      // Without storage the tip stays.
    }
  });

  // Notes that can be closed for good on this phone, such as the offline maps reminder.
  document.querySelectorAll("[data-dismiss-key]").forEach((box) => {
    const key = `app-dismissed-${box.dataset.dismissKey}`;
    try {
      if (localStorage.getItem(key)) box.hidden = true;
    } catch {
      return;
    }
    box.querySelector("[data-dismiss]")?.addEventListener("click", () => {
      box.hidden = true;
      try {
        localStorage.setItem(key, "1");
      } catch {
        // Closed for now only.
      }
    });
  });

  // Rows of chips that scroll sideways fade at an edge that has more behind it.
  const fadeChips = (row) => {
    const more = row.scrollWidth - row.clientWidth;
    row.classList.toggle("has-more-end", more > 2 && row.scrollLeft < more - 2);
    row.classList.toggle("has-more-start", row.scrollLeft > 2);
  };
  let fadePending = false;
  const fadeAllChips = () => {
    if (fadePending) return;
    fadePending = true;
    requestAnimationFrame(() => {
      fadePending = false;
      document.querySelectorAll(".app-chips").forEach(fadeChips);
    });
  };
  document.addEventListener(
    "scroll",
    (event) => {
      if (event.target instanceof Element && event.target.matches(".app-chips")) fadeChips(event.target);
    },
    true,
  );
  window.addEventListener("resize", fadeAllChips);
  new MutationObserver(fadeAllChips).observe(document.body, { childList: true, subtree: true });
  fadeAllChips();

  // Banners can be swiped back up, as notifications are.
  document.querySelectorAll(".app-toasts .alert").forEach((toast) => {
    let startY = null;
    toast.addEventListener("pointerdown", (event) => {
      startY = event.clientY;
    });
    toast.addEventListener("pointermove", (event) => {
      if (startY === null) return;
      const dy = Math.min(0, event.clientY - startY);
      toast.style.transition = "none";
      toast.style.transform = `translateY(${dy}px)`;
    });
    const end = (event) => {
      if (startY === null) return;
      const dy = event.clientY - startY;
      startY = null;
      toast.style.transition = "";
      toast.style.transform = "";
      if (dy < -30) {
        toast.classList.add("is-leaving");
        setTimeout(() => toast.remove(), 300);
      }
    };
    toast.addEventListener("pointerup", end);
    toast.addEventListener("pointercancel", end);
  });

  // Switches kept on this phone only, such as the weather: on means the setting isn't stored.
  document.querySelectorAll("input[data-phone-setting]").forEach((input) => {
    const key = input.dataset.phoneSetting;
    try {
      input.checked = localStorage.getItem(key) !== "1";
    } catch {
      return;
    }
    input.addEventListener("change", () => {
      try {
        if (input.checked) localStorage.removeItem(key);
        else localStorage.setItem(key, "1");
      } catch {
        // A blocked store keeps the default.
      }
      window.appHaptic?.();
    });
  });
})();
