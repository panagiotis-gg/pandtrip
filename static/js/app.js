// Forms that undo something ask first: <form data-confirm="Remove … from the plan?">. Runs before
// the other submit handlers, so a "no" sends nothing and leaves the buttons as they were.
document.addEventListener(
  "submit",
  (event) => {
    const question = event.target.dataset.confirm;
    if (question && !window.confirm(question)) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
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
