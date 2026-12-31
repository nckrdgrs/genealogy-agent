// The family tree: a canvas to drag and zoom, a toolbar down its left side, and a panel for whoever is selected.
import { api, h, plural } from "./core.js";
import { icon } from "./icons.js";
import { face } from "./person-more.js";
import { FAN, fan } from "./tree-fan.js";
import { branches, graph, H, horizontal, kinship, maiden, shown, vertical, W } from "./tree-graph.js";
import { adding, editing, finding, profile } from "./tree-person.js";
import { listing, offer, place, switchedOn } from "./tree-suggest.js";

const LAYOUTS = [["vertical", "Vertical", "Everyone, with ancestors above and descendants below"], ["horizontal", "Horizontal", "Ancestors only, from left to right"], ["fan", "Fan", "Seven generations of ancestors"]];
const STATE = { unresolved: "Stuck for now", waiting: "Waiting for you", searching: "Being researched", review: "Parents suggested" };
const opened = new Map(); // branches opened or closed by hand, kept while the app is open
const kept = { key: "", at: null, select: null, list: false }; // so a change to the family leaves the tree where it was

export async function drawTree(tid, personId = "") {
  const from = personId ? `?person_id=${personId}` : "";
  const [data, suggested] = await Promise.all([api(`tree/${tid}${from}`), api(`tree/${tid}/suggestions${from}`)]);
  for (const p of data.people) if (!p.life && p.estimate) p.life = `est. b. ${p.estimate}`; // worked out from their family, not a fact
  const count = data.people.length;
  if (switchedOn()) place(data, suggested);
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
    if (p.suggestion) return hint(p, key, tie);
    const claim = link ? link.status === "provisional" : p.status === "provisional";
    const look = id === g.data.base ? "root" : claim ? "claim" : link?.settled ? "justified" : "";
    const says = [shown(p), maiden(p), p.life, claim && "suggested, waiting for you", link && !claim && !link.settled && "still looking for proof", tie].filter(Boolean).join(", ");
    return h("div", { class: `node ${look} ${typeof key === "string" ? "relative" : ""} ${chosen === id ? "chosen" : ""}` },
      h("button", { type: "button", class: "node-main", title: says, "aria-label": says, onclick: () => choose(id) }, face(p.photo),
        h("span", { class: "node-words" }, h("span", { class: "node-name" }, shown(p)), maiden(p) && h("span", { class: "node-maiden" }, maiden(p)), h("span", { class: "node-life" }, [p.life, claim ? "Suggested" : tie].filter(Boolean).join(", ")))));
  }

  // Someone a record names who is not in the tree. Opening the card is how they are added.
  function hint(p, key, tie) {
    const says = [p.name, p.life, "found in a record, not in the tree", tie || (typeof key === "number" && kinship(key))].filter(Boolean).join(", ");
    return h("div", { class: `node hint ${chosen === p.id ? "chosen" : ""}` }, h("button", { type: "button", class: "node-main", title: says, "aria-label": says, onclick: () => choose(p.id) }, h("span", { class: "face" }, icon("in")),
      h("span", { class: "node-words" }, h("span", { class: "node-name" }, p.name), h("span", { class: "node-life" }, [p.life, tie].filter(Boolean).join(", ")), h("span", { class: "node-life node-ask" }, "Add to the tree?"))));
  }

  // A place for someone not known yet. The agent may already be on it, so the case is one step away.
  function gap(key) {
    const one = typeof key === "number", child = g.people.get(g.slot(one ? Math.floor(key / 2) : Number(key.slice(1))).id);
    const roles = one ? [key % 2 ? "mother" : "father"] : ["father", "mother"];
    return h("div", { class: "node missing" }, h("div", { class: "node-adds" }, roles.map((r) =>
      h("button", { type: "button", "aria-label": `Add the ${r} of ${child.name}`, onclick: () => choose(child.id, "add", r) }, `${one ? "+ Add" : "+"} ${r}`))),
    h("a", { class: "node-case", href: `#/case/${child.personId}`, "aria-label": `Question about the parents of ${child.name}` }, STATE[child.research] || "See the question"));
  }

  function fold(f) {
    const way = f.right ? (f.open ? "left" : "right") : f.up ? (f.open ? "down" : "up") : f.open ? "up" : "down";
    const label = `${f.open ? "Hide" : "Show"} ${f.what}`;
    const attrs = { class: "node-fold", title: label, "aria-label": label, style: { left: `${f.x}px`, top: `${f.y}px` } };
    if (f.go) return h("a", { ...attrs, href: `#/tree/${tid}/${g.people.get(f.go).personId}` }, icon(way));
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
  // On a narrow screen the toolbar lies along the bottom instead of down the left side. style.css has the same width.
  const narrow = () => window.matchMedia("(max-width: 860px)").matches;
  const left = () => narrow() ? 8 : 66, foot = () => narrow() ? 72 : 0; // what the toolbar takes up
  function fit(least = 0.1) {
    const from = left() + 4, w = view.clientWidth - from - 6, tall = view.clientHeight - 70 - foot(); // clear of the toolbar and the title
    if (w <= 0) return;
    const b = drawn.box, k = Math.max(Math.min(w / b.w, tall / b.h, 1), least);
    const x = b.w * k <= w ? from + (w - b.w * k) / 2 - b.x * k : layout === "horizontal" ? from + 20 : from + w / 2 - (layout === "fan" ? 0 : W / 2) * k;
    const below = b.y + b.h > H + 60; // room for children
    const y = b.h * k <= tall ? 64 + (tall - b.h * k) / 2 - b.y * k : layout === "horizontal" ? 64 + tall / 2 - H / 2 * k : view.clientHeight - foot() - (H + (below ? 200 : 50)) * k;
    move(x, y, k);
  }
  const begin = () => fit(narrow() ? 0.55 : 0.75); // readable at first, with the rest a drag away
  // Bring someone fully into view, moving the tree no further than needed.
  function reveal(el, middle) {
    if (!el) return;
    const a = el.getBoundingClientRect(), b = view.getBoundingClientRect();
    const right = panel.classList.contains("hide") || panel.offsetWidth > b.width * 0.6 ? b.right : panel.getBoundingClientRect().left;
    const bottom = !panel.classList.contains("hide") && panel.offsetWidth > b.width * 0.6 ? panel.getBoundingClientRect().top : b.bottom - foot();
    const inside = a.left >= b.left + left() && a.right <= right - 12 && a.top >= b.top + 60 && a.bottom <= bottom - 12;
    if (inside) return;
    if (middle) return move(at.x + (b.left + left() + right) / 2 - (a.left + a.right) / 2, at.y + (b.top + bottom) / 2 - (a.top + a.bottom) / 2, at.k);
    move(at.x + Math.max(0, b.left + left() - a.left) - Math.max(0, a.right - right + 12), at.y + Math.max(0, b.top + 60 - a.top) - Math.max(0, a.bottom - bottom + 12), at.k);
  }

  const close = () => { chosen = null; panel.classList.add("hide"); paint(); };
  const fill = (parts) => { panel.replaceChildren(...parts.flat().filter(Boolean)); panel.classList.remove("hide"); panel.scrollTop = 0; };
  // Suggestions: the list behind the person icon, and one of them opened from there or from its card.
  const redraw = (more) => { Object.assign(kept, more); window.dispatchEvent(new Event("redraw")); };
  const about = { list: suggested, close, open: offering, all: () => { chosen = null; paint(); fill(listing(about)); },
    drawAll: (on) => { localStorage.setItem("tree-suggestions", on ? "on" : "off"); redraw({ list: true }); },
    added: () => redraw({ list: suggested.length > 1 }),
    turnDown: async (s) => { await api(`tree/${tid}/suggestions/${s.id}/dismiss${from}`, { method: "POST" }); redraw({ list: suggested.length > 1 }); } };
  function offering(s) {
    chosen = -s.id;
    paint();
    fill(offer(about, s));
    reveal(nodes.get(keyOf(chosen)));
  }
  async function choose(id, mode = "profile", extra) {
    if (g.people.get(id)?.suggestion) return offering(g.people.get(id).suggestion);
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
  function show(id, who = g.people.get(id).personId) {
    if (!keyOf(id)) {
      kept.select = id;
      location.hash = `#/tree/${tid}/${who}`;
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
    if (personId && g.data.base !== g.data.root?.id) location.hash = `#/tree/${tid}`;
    else { begin(); reveal(nodes.get(1), true); }
  };
  const waiting = suggested.length ? `${plural(suggested.length, "person", "people")} found in records, not in the tree` : "People found in records";
  const people = tool("person", waiting, about.all);
  if (suggested.length) people.append(h("span", { class: "count", "aria-hidden": "true" }, suggested.length > 99 ? "99+" : String(suggested.length)));
  const tools = h("div", { class: "tree-tools", role: "toolbar", "aria-label": "Tree tools" }, views,
    tool("home", `Go to the starting person${g.data.root ? `, ${g.data.root.name}` : ""}`, home),
    tool("find", "Find a person in this tree", () => { chosen = null; paint(); fill(finding({ g, show, close })); panel.querySelector("input").focus(); }),
    people, h("hr", {}), tool("in", "Zoom in", () => zoom(1.25)), tool("out", "Zoom out", () => zoom(1 / 1.25)), tool("fit", "Fit the whole tree", () => fit()), h("hr", {}),
    menu(["key", "What the colors mean"], h("div", { class: "key" }, [["justified", "Known"], ...(g.data.links.some((l) => !l.settled && l.status !== "provisional") ? [["", "Still looking for proof"]] : []), ["claim", "Suggested, waiting for you"], ...(g.people.size > count ? [["hint", "Found in a record, not in the tree"]] : []), ["missing", "Unknown"], ["relative", "Other relatives"]]
      .map(([c, t]) => h("span", {}, h("i", { class: c }), t)))));

  paint();
  const key = `${tid}/${personId}/${layout}`, back = kept.key === key && kept.at, select = kept.select, list = kept.list, was = kept.size;
  Object.assign(kept, { key, select: null, list: false });
  let size = null; // as the tree was last placed in it
  new ResizeObserver(() => {
    const now = { w: view.clientWidth, h: view.clientHeight, narrow: narrow() }, before = size;
    if (!now.w) return;
    kept.size = size = now;
    if (before) { // a phone that was turned starts afresh, and in a window made a little smaller the middle stays there
      if (before.narrow !== now.narrow || Math.abs(now.w - before.w) > before.w / 4 || Math.abs(now.h - before.h) > before.h / 4) { begin(); reveal(nodes.get(keyOf(chosen) || 1)); }
      else move(at.x + (now.w - before.w) / 2, at.y + (now.h - before.h) / 2, at.k);
      return;
    }
    if (back && was?.w === now.w && was.h === now.h) move(back.x, back.y, back.k); else { begin(); reveal(nodes.get(1)); }
    if (select && keyOf(select)) choose(select); else if (list) about.all();
  }).observe(view);
  const base = g.people.get(g.data.base), away = g.data.root && g.data.root.id !== g.data.base;
  return h("div", { class: "tree-stage" }, view,
    h("div", { class: "tree-title" }, h("h1", {}, g.data.tree.name), h("p", { class: "soft small" }, `${plural(count, "person", "people")}. ${away ? "Viewing the tree of" : "Starting from"} ${base.name}. `,
      away && h("a", { href: `#/tree/${tid}` }, `Back to ${g.data.root.name}`))), tools, panel);
}
