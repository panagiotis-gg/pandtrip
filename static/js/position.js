// Fills a place's position from where the phone is now, for when you're standing at it.
(() => {
  "use strict";

  const form = document.querySelector("[data-position-form]");
  if (!form || !("geolocation" in navigator)) return;
  const button = form.querySelector("[data-use-location]");
  const status = form.querySelector("[data-location-status]");
  const field = form.querySelector("[name=coordinates]");
  if (!button || !field) return;
  button.hidden = false;

  const fill = (position) => {
    const { latitude, longitude } = position.coords;
    field.value = `${latitude.toFixed(6)}, ${longitude.toFixed(6)}`;
    status.textContent = "";
    button.disabled = false;
    field.focus();
  };

  const fail = (error) => {
    button.disabled = false;
    status.textContent =
      error && error.code === error.PERMISSION_DENIED ? button.dataset.denied : button.dataset.failed;
  };

  button.addEventListener("click", () => {
    button.disabled = true;
    status.textContent = button.dataset.finding;
    // A precise fix first; indoors that can fail, so fall back to a rough one.
    navigator.geolocation.getCurrentPosition(
      fill,
      (error) => {
        if (error.code === error.PERMISSION_DENIED) return fail(error);
        navigator.geolocation.getCurrentPosition(fill, fail, {
          enableHighAccuracy: false,
          timeout: 15000,
          maximumAge: 600000,
        });
      },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 0 },
    );
  });
})();
