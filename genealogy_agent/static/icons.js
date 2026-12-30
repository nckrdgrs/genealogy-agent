// Line icons, drawn on a 24 by 24 grid.
const PATHS = {
  vertical: "M9 3h6v5H9zM3 16h6v5H3zM15 16h6v5h-6zM12 8v4M6 16v-4h12v4", horizontal: "M3 9h5v6H3zM16 3h5v6h-5zM16 15h5v6h-5zM8 12h4M16 6h-4v12h4",
  fan: "M2 18a10 10 0 0 1 20 0zM8 18a4 4 0 0 1 8 0M12 14V8M9 15 5 11M15 15l4-4", home: "M3 11l9-8 9 8M6 9v11h12V9", find: "M10 4a6 6 0 1 0 0 12 6 6 0 0 0 0-12zM15 15l6 6",
  in: "M12 5v14M5 12h14", out: "M5 12h14", fit: "M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5", key: "M12 11v6M12 7.5v.5M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z",
  person: "M12 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM4 21c0-5 4-7 8-7s8 2 8 7", up: "M6 15l6-6 6 6", down: "M6 9l6 6 6-6", left: "M15 6l-6 6 6 6", right: "M9 6l6 6-6 6",
  artifacts: "M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6", cases: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM9.3 9.2a2.8 2.8 0 1 1 4 2.6c-.9.4-1.3 1-1.3 1.9M12 16.8v.2", conflicts: "M12 4 2.5 20h19zM12 10v4M12 17v.2",
  deductions: "M6 3.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5zM18 3.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5zM12 15.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5zM8.5 6h7M7.2 8.2l3.6 7.4M16.8 8.2l-3.6 7.4", leads: "M10 4a6 6 0 1 0 0 12 6 6 0 0 0 0-12zM15 15l6 6", log: "M3 12h4l3-8 4 16 3-8h4", trail: "M12 8v4l3 2M4 12a8 8 0 1 0 2.5-5.8L4 8.5M4 4v4.5h4.5",
  sources: "M4 4h5v16H4zM9 4h5v16H9zM15 5.2l3.6-1 3 14.6-3.6 1z", results: "M4 20V4M4 20h16M8 16v-4M12.5 16V8M17 16v-6", settings: "M4 7h8M18 7h2M15 4.5v5M4 17h2M12 17h8M9 14.5v5", menu: "M4 7h16M4 12h16M4 17h16",
};

export function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"), path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", `icon icon-${name}`);
  path.setAttribute("d", PATHS[name]);
  svg.append(path);
  return svg;
}
