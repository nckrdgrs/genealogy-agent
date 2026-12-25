// The family tree: a canvas to drag and zoom, a toolbar down its left side, and a panel for whoever is selected.
import { api, h, plural } from "./core.js";
import { FAN, fan } from "./tree-fan.js";
import { branches, graph, H, horizontal, kinship, maiden, shown, vertical, W } from "./tree-graph.js";
import { adding, editing, finding, profile } from "./tree-person.js";

const LAYOUTS = [["vertical", "Vertical", "Everyone, with ancestors above and descendants below"], ["horizontal", "Horizontal", "Ancestors only, from left to right"], ["fan", "Fan", "Seven generations of ancestors"]];
const ICONS = {
  vertical: "M9 3h6v5H9zM3 16h6v5H3zM15 16h6v5h-6zM12 8v4M6 16v-4h12v4", horizontal: "M3 9h5v6H3zM16 3h5v6h-5zM16 15h5v6h-5zM8 12h4M16 6h-4v12h4",
  fan: "M2 18a10 10 0 0 1 20 0zM8 18a4 4 0 0 1 8 0M12 14V8M9 15 5 11M15 15l4-4", home: "M3 11l9-8 9 8M6 9v11h12V9", find: "M10 4a6 6 0 1 0 0 12 6 6 0 0 0 0-12zM15 15l6 6",
  in: "M12 5v14M5 12h14", out: "M5 12h14", fit: "M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5", key: "M12 11v6M12 7.5v.5M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z",
  person: "M12 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM4 21c0-5 4-7 8-7s8 2 8 7", up: "M6 15l6-6 6 6", down: "M6 9l6 6 6-6", left: "M15 6l-6 6 6 6", right: "M9 6l6 6-6 6",
};
const STATE = { unresolved: "Cold case", waiting: "Waiting for you", searching: "Under investigation", review: "Claim to rule on" };
const opened = new Map(); // branches opened or closed by hand, kept while the app is open
const kept = { key: "", at: null, select: null }; // so a change to the family leaves the tree where it was

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"), path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "icon");
  path.setAttribute("d", ICONS[name]);
  svg.append(path);
  return svg;
}

export async function drawTree(tid, personId) {
  const data = await api(`tree/${tid}${personId ? `?person_id=${personId}` : ""}`);
  for (const p of data.people) if (!p.life && p.estimate) p.life = `est. b. ${p.estimate}`; // worked out from their family, not a fact
  const g = graph(data);
  if (!g.data.base) return h("p", {}, "This tree has no starting person yet. ", h("a", { href: `#/start/root/${tid}` }, "Choose one"));
  const canvas = h("div", { class: "tree-canvas" });
  const view = h("div", { class: "tree-view", role: "group", "aria-label": "Family tree. Use the arrow keys to move between people." }, canvas);
  const panel = h("aside", { class: "tree-panel hide", "aria-label": "Details" });
  const nodes = new Map();
  let at = { x: 0, y: 0, k: 1 }, chosen = null, layout = localStorage.getItem("tree-layout");
  if (!LAYOUTS.some(([k]) => k === layout)) layout = "vertical";
  let drawn = null; // where everyone is now, and what surrounds them

  const idAt = (key) => typeof key === "string" ? Number(key.slice(1)) : g.slot(key).id;
  const keyOf = (id) => id && [...nodes.keys()].find((k) => (typeof k === "number" || k[0] === "p") && idAt(k) === id);

  function paint() {
    const focused = [...nodes].find(([, el]) => el.contains(document.activeElement))?.[0];
    const chosenKey = () => keyOf(chosen);
    nodes.clear();
    if (layout === "fan") {
      const key = Array.from({ length: 127 }, (_, i) => i + 1).find((n) => chosen && g.slot(n).id === chosen);
      const made = fan(g, key, (n) => choose(g.slot(n).id), (id, role) => choose(id, "add", role));
      for (const [n, el] of made.nodes) nodes.set(n, el);
      canvas.replaceChildren(made.svg);
      drawn = { place: null, box: FAN, ties: new Map() };
    } else {
      drawn = (layout === "vertical" ? vertical : horizontal)(g, branches(g, opened));
      const xs = [...drawn.place.values()].map((p) => p.x), ys = [...drawn.place.values()].map((p) => p.y);
      const box = { x: Math.min(...xs) - 30, y: Math.min(...ys) - 40 };
      box.w = Math.max(...xs) + W + 40 - box.x;
      box.h = Math.max(...ys) + H + 40 - box.y;
      drawn.box = box;
      const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"), g2 = document.createElementNS("http://www.w3.org/2000/svg", "g");
      svg.setAttribute("viewBox", `${box.x} ${box.y} ${box.w} ${box.h}`);
      svg.setAttribute("aria-hidden", "true");
      Object.assign(svg.style, { left: `${box.x}px`, top: `${box.y}px`, width: `${box.w}px`, height: `${box.h}px` });
      if (drawn.dy) g2.setAttribute("transform", `translate(0 ${drawn.dy})`);
      for (const [key, p] of drawn.place) {
        const el = typeof key === "number" && g.slot(key).id ? card(g.slot(key).id, key) : typeof key === "string" && key[0] === "p" ? card(Number(key.slice(1)), key) : gap(key);
        Object.assign(el.style, { left: `${p.x}px`, top: `${p.y}px` });
        nodes.set(key, el);
      }
      const onPath = new Set(), picked = chosenKey();
      for (let n = typeof picked === "number" ? picked : 0; n >= 1; n = Math.floor(n / 2)) onPath.add(layout === "vertical" ? Math.floor(n / 2) : n);
      for (const l of drawn.lines) {
        const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
        path.setAttribute("d", l.d);
        path.setAttribute("class", `${l.look} ${l.n && onPath.has(l.n) ? "path" : ""}`.trim());
        g2.append(path);
      }
      svg.append(g2);
      canvas.replaceChildren(svg, ...nodes.values(), ...drawn.folds.map(fold));
    }
    if (focused !== undefined) (nodes.get(focused)?.querySelector("button") || nodes.get(focused))?.focus({ preventScroll: true });
  }

  function card(id, key) {
    const p = g.people.get(id), link = typeof key === "number" ? g.slot(key).link : null, tie = drawn.ties.get(id);
    const claim = link ? link.status === "provisional" : p.status === "provisional";
    const look = id === g.data.base ? "root" : claim ? "claim" : link?.status === "confirmed" && link.strength === "proven" ? "justified" : "";
    const says = [shown(p), maiden(p), p.life, claim && "claimed, waiting for you", look === "justified" && "justified", tie].filter(Boolean).join(", ");
    return h("div", { class: `node ${look} ${typeof key === "string" ? "relative" : ""} ${chosen === id ? "chosen" : ""}` },
      h("button", { type: "button", class: "node-main", title: says, "aria-label": says, onclick: () => choose(id) }, h("span", { class: "face" }, icon("person")),
        h("span", { class: "node-words" }, h("span", { class: "node-name" }, shown(p)), maiden(p) && h("span", { class: "node-maiden" }, maiden(p)), h("span", { class: "node-life" }, [p.life, claim ? "Claimed" : tie].filter(Boolean).join(" · ")))));
  }

  // A place for someone not known yet. The agent may already be on it, so the case is one step away.
  function gap(key) {
    const one = typeof key === "number", child = g.people.get(g.slot(one ? Math.floor(key / 2) : Number(key.slice(1))).id);
    const roles = one ? [key % 2 ? "mother" : "father"] : ["father", "mother"];
    return h("div", { class: "node missing" }, h("div", { class: "node-adds" }, roles.map((r) =>
      h("button", { type: "button", "aria-label": `Add the ${r} of ${child.name}`, onclick: () => choose(child.id, "add", r) }, `${one ? "+ Add" : "+"} ${r}`))),
    h("a", { class: "node-case", href: `#/case/${child.id}`, "aria-label": `Case on the parents of ${child.name}` }, STATE[child.research] || "Open the case"));
  }

  function fold(f) {
    const way = f.right ? (f.open ? "left" : "right") : f.up ? (f.open ? "down" : "up") : f.open ? "up" : "down";
    const label = `${f.open ? "Hide" : "Show"} ${f.what}`;
    const attrs = { class: "node-fold", title: label, "aria-label": label, style: { left: `${f.x}px`, top: `${f.y}px` } };
    if (f.go) return h("a", { ...attrs, href: `#/tree/${tid}/${f.go}` }, icon(way));
    return h("button", { type: "button", ...attrs, "data-fold": f.key, "aria-expanded": String(f.open), onclick: () => {
      const before = drawn.place.get(f.at);
      opened.set(f.key, !f.open);
      paint();
      const after = drawn.place.get(f.at); // keep the person where they were
      if (before && after) move(at.x + (before.x - after.x) * at.k, at.y + (before.y - after.y) * at.k, at.k);
      canvas.querySelector(`[data-fold="${f.key}"]`)?.focus({ preventScroll: true });
    } }, icon(way));
  }

  function move(x, y, k) {
    at = { x, y, k };
    kept.at = at;
    canvas.style.transform = `translate(${x}px, ${y}px) scale(${k})`;
  }
  function zoom(factor, px = view.clientWidth / 2, py = view.clientHeight / 2) {
    const k = Math.min(2, Math.max(0.1, at.k * factor));
    move(px - (px - at.x) * (k / at.k), py - (py - at.y) * (k / at.k), k);
  }
  function fit(least = 0.1) {
    const b = drawn.box, w = view.clientWidth - 76, tall = view.clientHeight - 70; // clear of the toolbar and the title
    if (w <= 0) return;
    const k = Math.max(Math.min(w / b.w, tall / b.h, 1), least);
    const x = b.w * k <= w ? 70 + (w - b.w * k) / 2 - b.x * k : layout === "horizontal" ? 90 : 70 + w / 2 - (layout === "fan" ? 0 : W / 2) * k;
    const below = b.y + b.h > H + 60; // room for children
    const y = b.h * k <= tall ? 64 + (tall - b.h * k) / 2 - b.y * k : layout === "horizontal" ? 64 + tall / 2 - H / 2 * k : view.clientHeight - (H + (below ? 200 : 50)) * k;
    move(x, y, k);
  }
  const begin = () => fit(0.75); // readable at first, with the rest a drag away
  // Bring someone fully into view, moving the tree no further than needed.
  function reveal(el, middle) {
    if (!el) return;
    const a = el.getBoundingClientRect(), b = view.getBoundingClientRect();
    const right = panel.classList.contains("hide") || panel.offsetWidth > b.width * 0.6 ? b.right : panel.getBoundingClientRect().left;
    const bottom = !panel.classList.contains("hide") && panel.offsetWidth > b.width * 0.6 ? panel.getBoundingClientRect().top : b.bottom;
    const inside = a.left >= b.left + 66 && a.right <= right - 12 && a.top >= b.top + 60 && a.bottom <= bottom - 12;
    if (inside) return;
    if (middle) return move(at.x + (b.left + 66 + right) / 2 - (a.left + a.right) / 2, at.y + (b.top + bottom) / 2 - (a.top + a.bottom) / 2, at.k);
    move(at.x + Math.max(0, b.left + 66 - a.left) - Math.max(0, a.right - right + 12), at.y + Math.max(0, b.top + 60 - a.top) - Math.max(0, a.bottom - bottom + 12), at.k);
  }

  const close = () => { chosen = null; panel.classList.add("hide"); paint(); };
  const fill = (parts) => { panel.replaceChildren(...parts.flat().filter(Boolean)); panel.classList.remove("hide"); panel.scrollTop = 0; };
  async function choose(id, mode = "profile", extra) {
    chosen = id;
    paint();
    const key = keyOf(id);
    const ctx = { g, tid, person: g.people.get(id), link: typeof key === "number" ? g.slot(key).link : null, about: typeof key === "number" ? kinship(key) : drawn.ties.get(id), close,
      show, to: (what, more) => choose(id, what, more),
      done: (who) => { kept.select = who; window.dispatchEvent(new Event("redraw")); } };
    try {
      const parts = mode === "add" ? adding(ctx, extra) : mode === "edit" ? editing(ctx, extra) : await profile(ctx);
      if (chosen !== id) return;
      fill(parts);
    } catch (error) { fill([h("p", { class: "error" }, error.message)]); }
    if (mode !== "profile") panel.querySelector("input, select, .choices button")?.focus({ preventScroll: true });
    reveal(nodes.get(keyOf(id)));
  }
  // Someone named in the panel. If they are not on the page as it stands, the tree is drawn around them.
  function show(id) {
    if (!keyOf(id)) {
      kept.select = id;
      location.hash = `#/tree/${tid}/${id}`;
      return;
    }
    choose(id);
    reveal(nodes.get(keyOf(id)), true);
  }

  // Moving around -------------------------------------------------------------------------
  const fingers = new Map();
  let dragged = false;
  view.addEventListener("pointerdown", (e) => {
    if (e.button) return;
    if (!fingers.size) dragged = false;
    fingers.set(e.pointerId, { x: e.clientX, y: e.clientY, sx: e.clientX, sy: e.clientY });
  });
  view.addEventListener("pointermove", (e) => {
    const f = fingers.get(e.pointerId);
    if (!f) return;
    if (!e.buttons) { fingers.delete(e.pointerId); return; }
    if (!dragged && Math.hypot(e.clientX - f.sx, e.clientY - f.sy) < 5) return;
    if (!dragged) { dragged = true; view.setPointerCapture(e.pointerId); }
    const others = [...fingers].filter(([id]) => id !== e.pointerId).map(([, o]) => o);
    if (others.length) {
      const o = others[0], box = view.getBoundingClientRect();
      zoom(Math.hypot(e.clientX - o.x, e.clientY - o.y) / (Math.hypot(f.x - o.x, f.y - o.y) || 1), (e.clientX + o.x) / 2 - box.x, (e.clientY + o.y) / 2 - box.y);
    } else move(at.x + e.clientX - f.x, at.y + e.clientY - f.y, at.k);
    f.x = e.clientX;
    f.y = e.clientY;
  });
  for (const end of ["pointerup", "pointercancel"]) view.addEventListener(end, (e) => fingers.delete(e.pointerId));
  view.addEventListener("click", (e) => { if (dragged) { e.stopPropagation(); e.preventDefault(); dragged = false; } }, true);
  view.addEventListener("dragstart", (e) => e.preventDefault()); // links on the canvas move it like everything else
  view.addEventListener("wheel", (e) => {
    e.preventDefault();
    const box = view.getBoundingClientRect();
    zoom(Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0015)), e.clientX - box.x, e.clientY - box.y);
  }, { passive: false });
  view.addEventListener("keydown", (e) => {
    const n = [...nodes].find(([, el]) => el.contains(document.activeElement))?.[0];
    const way = { ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0] }[e.key];
    if (n === undefined || !way) return;
    let next;
    if (drawn.place) {
      const from = drawn.place.get(n), [along, across] = way[0] ? ["x", "y"] : ["y", "x"], sign = way[0] || way[1];
      const same = (layout === "vertical") === Boolean(way[0]); // stay in one generation
      next = [...drawn.place].filter(([, p]) => (p[along] - from[along]) * sign > 0 && (!same || p[across] === from[across]))
        .sort(([, p], [, q]) => Math.abs(p[along] - from[along]) - Math.abs(q[along] - from[along]) || Math.abs(p[across] - from[across]) - Math.abs(q[across] - from[across]))[0]?.[0];
    } else next = way[1] < 0 ? 2 * n : way[1] ? Math.floor(n / 2) : n + way[0];
    const el = nodes.get(next);
    if (!el) return;
    e.preventDefault();
    (el.querySelector("button") || el).focus({ preventScroll: true });
    reveal(el);
  });

  // The toolbar -----------------------------------------------------------------------------
  const tool = (name, label, onclick, attrs = {}) => h("button", { type: "button", class: "tool", title: label, "aria-label": label, onclick, ...attrs }, icon(name));
  const menu = (button, contents) => {
    const box = h("details", { class: "tool-menu" }, h("summary", { class: "tool", title: button[1], "aria-label": button[1] }, icon(button[0])), h("div", { class: "tool-list" }, contents));
    box.addEventListener("focusout", (e) => { if (!box.contains(e.relatedTarget)) box.open = false; });
    box.addEventListener("keydown", (e) => { if (e.key === "Escape") { box.open = false; box.firstChild.focus(); } });
    return box;
  };
  const views = menu([layout, "Layout"], LAYOUTS.map(([k, name, what]) => h("button", { type: "button", class: "pick", "aria-current": String(k === layout), onclick: () => {
    layout = k;
    localStorage.setItem("tree-layout", k);
    kept.key = `${tid}/${personId}/${layout}`;
    views.querySelector("summary").replaceChildren(icon(k));
    for (const b of views.querySelectorAll(".pick")) b.setAttribute("aria-current", String(b.dataset.layout === k));
    views.open = false;
    paint();
    begin();
    if (keyOf(chosen)) reveal(nodes.get(keyOf(chosen))); else if (chosen) close();
  }, "data-layout": k }, h("strong", {}, name), h("span", { class: "soft small" }, what))));
  const home = () => {
    if (personId && personId !== g.data.root?.id) location.hash = `#/tree/${tid}`;
    else { begin(); reveal(nodes.get(1), true); }
  };
  const tools = h("div", { class: "tree-tools", role: "toolbar", "aria-label": "Tree tools" }, views,
    tool("home", `Go to the starting person${g.data.root ? `, ${g.data.root.name}` : ""}`, home),
    tool("find", "Find a person in this tree", () => { chosen = null; paint(); fill(finding({ g, show, close })); panel.querySelector("input").focus(); }),
    h("hr", {}), tool("in", "Zoom in", () => zoom(1.25)), tool("out", "Zoom out", () => zoom(1 / 1.25)), tool("fit", "Fit the whole tree", () => fit()), h("hr", {}),
    menu(["key", "What the colors mean"], h("div", { class: "key" }, [["justified", "Justified"], ["", "Not yet justified"], ["claim", "Claimed, waiting for you"], ["missing", "Unknown"], ["relative", "Other relatives"]]
      .map(([c, t]) => h("span", {}, h("i", { class: c }), t)))));

  paint();
  const key = `${tid}/${personId}/${layout}`, back = kept.key === key && kept.at, select = kept.select;
  Object.assign(kept, { key, select: null });
  new ResizeObserver((_, watcher) => {
    if (!view.clientWidth) return;
    watcher.disconnect();
    if (back) move(back.x, back.y, back.k); else { begin(); reveal(nodes.get(1)); }
    if (select && keyOf(select)) choose(select);
  }).observe(view);
  const base = g.people.get(g.data.base), away = g.data.root && g.data.root.id !== g.data.base;
  return h("div", { class: "tree-stage" }, view,
    h("div", { class: "tree-title" }, h("h1", {}, g.data.tree.name), h("p", { class: "soft small" }, `${plural(g.people.size, "person", "people")}. ${away ? "Viewing the tree of" : "Starting from"} ${base.name}. `,
      away && h("a", { href: `#/tree/${tid}` }, `Back to ${g.data.root.name}`))), tools, panel);
}
