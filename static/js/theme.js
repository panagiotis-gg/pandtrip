// Follows the phone's light or dark setting. Loaded without defer, so the page never flashes white.
const darkMode = window.matchMedia("(prefers-color-scheme: dark)");

function applyTheme() {
  document.documentElement.dataset.bsTheme = darkMode.matches ? "dark" : "light";
}

applyTheme();
darkMode.addEventListener("change", applyTheme);

// Lets the page hide buttons that only matter when scripts are off.
document.documentElement.classList.add("js");
