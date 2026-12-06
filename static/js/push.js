// Switching on the morning summary: ask the phone for permission and a push subscription, store it
// on the server, then let the form switch the summary on. iPhones allow this only once the app is
// on the Home Screen, so anything missing is explained instead of failing quietly.
(() => {
  "use strict";

  const form = document.querySelector("form[data-push-enable]");
  if (!form) return;
  const message = document.getElementById("push-message");

  const csrfToken = () => {
    const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  };

  const keyBytes = (base64) => {
    const padded = (base64 + "===".slice((base64.length + 3) % 4)).replace(/-/g, "+").replace(/_/g, "/");
    return Uint8Array.from(atob(padded), (char) => char.charCodeAt(0));
  };

  const explain = (text) => {
    message.textContent = text;
    message.hidden = false;
  };

  form.addEventListener("submit", async (event) => {
    if (form.dataset.subscribed) return;
    event.preventDefault();
    if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
      explain(form.dataset.unsupported);
      return;
    }
    if ((await Notification.requestPermission()) !== "granted") {
      explain(form.dataset.denied);
      return;
    }
    try {
      const registration = await navigator.serviceWorker.ready;
      const subscription =
        (await registration.pushManager.getSubscription()) ||
        (await registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: keyBytes(form.dataset.pushEnable),
        }));
      const response = await fetch(form.dataset.subscribeUrl, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
        body: JSON.stringify(subscription.toJSON()),
      });
      if (!response.ok) throw new Error(`subscribe ${response.status}`);
    } catch (error) {
      explain(form.dataset.failed);
      return;
    }
    form.dataset.subscribed = "1";
    form.submit();
  });
})();
