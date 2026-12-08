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
})();
