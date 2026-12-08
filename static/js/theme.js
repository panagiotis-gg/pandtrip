// The app is always light, whatever the phone's own setting. Loaded without defer, so the theme is
// set before anything is drawn.
document.documentElement.dataset.bsTheme = "light";

// Lets the page hide buttons that only matter when scripts are off.
document.documentElement.classList.add("js");

// The new page slides in from the side it came from (set by ios.js on the page before). Here,
// because this script runs before the page is first drawn, when that slide is chosen.
window.addEventListener("pagereveal", (event) => {
  if (!event.viewTransition) return;
  let direction = null;
  try {
    direction = sessionStorage.getItem("app-nav-direction");
    sessionStorage.removeItem("app-nav-direction");
  } catch {
    direction = null;
  }
  if (window.navigation?.activation?.navigationType === "traverse") direction = "back";
  if (direction === "forward" || direction === "back") event.viewTransition.types?.add(direction);
});
