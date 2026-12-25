// Runs before the page is drawn, so a light screen never flashes dark.
document.documentElement.dataset.theme = localStorage.getItem("theme") === "light" ? "light" : "dark";
