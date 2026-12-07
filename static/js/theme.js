// The app is always light, whatever the phone's own setting. Loaded without defer, so the theme is
// set before anything is drawn.
document.documentElement.dataset.bsTheme = "light";

// Lets the page hide buttons that only matter when scripts are off.
document.documentElement.classList.add("js");
