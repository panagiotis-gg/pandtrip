// A question in the style of an iPhone alert, instead of the browser's box with the site's
// address on it. Resolves true for the action, false for Cancel. With single, only one button.
window.appAsk = (question, { ok = "", danger = true, single = false } = {}) =>
  new Promise((resolve) => {
    const template = document.getElementById("app-ask-template");
    if (!template || typeof HTMLDialogElement === "undefined") {
      if (single) window.alert(question);
      resolve(single || window.confirm(question));
      return;
    }
    const dialog = template.content.firstElementChild.cloneNode(true);
    const yes = dialog.querySelector("[data-ask-yes]");
    const no = dialog.querySelector("[data-ask-no]");
    dialog.querySelector(".app-ask-text").textContent = question;
    if (ok) yes.textContent = ok;
    yes.classList.toggle("is-danger", danger && !single);
    if (single) no.remove();
    let answered = false;
    const finish = (answer) => {
      if (answered) return;
      answered = true;
      dialog.close();
      dialog.remove();
      resolve(answer);
    };
    yes.addEventListener("click", () => finish(true));
    no.addEventListener("click", () => finish(false));
    dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      finish(single);
    });
    document.body.append(dialog);
    dialog.showModal();
  });

window.appTell = (message) => window.appAsk(message, { single: true, danger: false });

// The button that was pressed names the action in the question, as iPhone alerts do.
window.appActionName = (button) => {
  const name = button ? (button.getAttribute("aria-label") || button.textContent).trim() : "";
  return name.length > 1 && name.length <= 24 ? name : "";
};

// Sends a form again once the question is answered, past the handlers that asked it.
window.appSubmitAsked = (form, submitter) => {
  form.dataset.asked = "1";
  if (submitter && submitter.form === form) form.requestSubmit(submitter);
  else form.requestSubmit();
  delete form.dataset.asked;
};

// Forms that undo something ask first: <form data-confirm="Remove … from the plan?">. Runs before
// the other submit handlers, so a "no" sends nothing and leaves the buttons as they were.
document.addEventListener(
  "submit",
  (event) => {
    const form = event.target;
    const question = form.dataset.confirm;
    if (!question || form.dataset.asked) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    const submitter = event.submitter;
    window.appAsk(question, { ok: window.appActionName(submitter) }).then((yes) => {
      if (yes) window.appSubmitAsked(form, submitter);
    });
  },
  true,
);

// Ticks that save without leaving the page, such as the packing list: <form data-quiet> with a
// hidden "packed" value to flip. Without a connection, or if anything goes wrong, the form is sent
// the ordinary way.
document.addEventListener(
  "submit",
  (event) => {
    const form = event.target;
    if (!form.matches("form[data-quiet]")) return;
    event.preventDefault();
    const button = form.querySelector("button");
    const field = form.querySelector('input[name="packed"]');
    const on = field.value === "1";
    const row = form.closest("li");
    const show = (packed) => {
      button.classList.toggle("is-on", packed);
      button.setAttribute("aria-pressed", String(packed));
      row?.classList.toggle("is-packed", packed);
      field.value = packed ? "0" : "1";
      const counter = document.querySelector("[data-packed-count]");
      if (counter) {
        const packedCount = document.querySelectorAll(".app-pack-row.is-packed").length;
        counter.textContent = counter.dataset.template
          .replace("__P__", packedCount)
          .replace("__C__", counter.dataset.count);
      }
    };
    // Read what to send before the tick flips the hidden value for next time.
    const body = new FormData(form, button);
    show(on);
    window.appHaptic?.();
    fetch(form.action, { method: "POST", body, headers: { "X-Quiet": "1" }, credentials: "same-origin" })
      .then((response) => {
        if (!response.ok) throw new Error(String(response.status));
      })
      .catch(() => {
        show(!on);
        HTMLFormElement.prototype.submit.call(form);
      });
  },
  true,
);

// Stops a double tap on a slow connection from saving the same thing twice. Waits a tick, because
// the browser skips disabled buttons when it collects the values to send.
document.addEventListener("submit", (event) => {
  if (event.defaultPrevented) return;
  const buttons = event.target.querySelectorAll('button[type="submit"]');
  setTimeout(() => buttons.forEach((button) => (button.disabled = true)));
});

// Coming back with the browser's back button can restore a page with its buttons still disabled.
window.addEventListener("pageshow", () => {
  document.querySelectorAll('button[type="submit"]').forEach((button) => (button.disabled = false));
});

// Good news leaves by itself. Problems stay until they're tapped away, so they can be read.
const TOAST_SECONDS = 4;

function dismissToast(toast) {
  toast.classList.add("is-leaving");
  setTimeout(() => toast.remove(), 250);
}

document.querySelectorAll(".app-toasts .alert").forEach((toast) => {
  if (toast.classList.contains("alert-danger")) {
    toast.addEventListener("click", () => dismissToast(toast));
  } else {
    setTimeout(() => dismissToast(toast), TOAST_SECONDS * 1000);
  }
});

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js");
}

// Choices that apply at once, such as how to get to the next stop. The form's own button stays
// for when scripts are off.
document.addEventListener("change", (event) => {
  const form = event.target.closest("form[data-autosubmit]");
  if (form) form.requestSubmit();
});

// The panda shows while the next page or a tapped action is on its way. It waits a moment first,
// so quick answers don't flash it, and leaves when the page is back (also from the back button).
const appLoader = (() => {
  const LOADER_DELAY_MS = 300;
  let timer = null;
  const show = (stillWanted = () => true) => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (stillWanted()) document.documentElement.classList.add("is-loading");
    }, LOADER_DELAY_MS);
  };
  const hide = () => {
    clearTimeout(timer);
    document.documentElement.classList.remove("is-loading");
  };
  return { show, hide };
})();
window.appLoader = appLoader;
window.addEventListener("pageshow", appLoader.hide);

document.addEventListener("click", (event) => {
  const link = event.target.closest("a[href]");
  if (!link || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  if (link.target || link.hasAttribute("download") || link.hasAttribute("data-sheet-open")) return;
  const url = new URL(link.href, window.location.href);
  if (url.origin !== window.location.origin) return;
  // A link to a part of the same page doesn't load anything.
  if (url.pathname === window.location.pathname && url.search === window.location.search && url.hash) return;
  appLoader.show(() => !event.defaultPrevented);
});

document.addEventListener("submit", (event) => {
  const form = event.target;
  if (form.target) return;
  appLoader.show(() => !event.defaultPrevented);
});

// Actions that update part of the page (htmx) and were started by a tap.
document.body.addEventListener("htmx:beforeRequest", (event) => {
  const kind = event.detail.requestConfig?.triggeringEvent?.type;
  if (kind === "click" || kind === "submit") appLoader.show();
});
document.body.addEventListener("htmx:afterRequest", appLoader.hide);

// Share a link with the phone's share sheet, or copy it where there is none.
document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-share-url]");
  if (!button) return;
  const url = button.dataset.shareUrl;
  if (navigator.share) {
    try {
      await navigator.share({ title: button.dataset.shareTitle || document.title, url });
      return;
    } catch (error) {
      if (error.name === "AbortError") return;
    }
  }
  try {
    await navigator.clipboard.writeText(url);
  } catch {
    // No clipboard either: select the link so it can be copied by hand.
    document.getElementById("invite-link")?.select();
    return;
  }
  const label = button.textContent;
  button.textContent = button.dataset.copied;
  setTimeout(() => (button.textContent = label), 2000);
});
