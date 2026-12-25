// The family tree: ancestors rise from the starting person. Drag to move, scroll to zoom, select anyone for details.
import { act, api, h, plural, strength } from "./core.js";

const W = 200, H = 78, GAP = 18, RISE = 140;
const folded = new Set(); // people whose ancestors are hidden, kept while the app is open

export async function drawTree(tid, personId) {
  const data = await api(`tree/${tid}${personId ? `?person_id=${personId}` : ""}`);
  const slots = new Map(data.slots.map((s) => [s.number, s]));
  const canvas = h("div", { class: "tree-canvas" });
  const view = h("div", { class: "tree-view", role: "group", "aria-label": "Family tree. Use the arrow keys to move between people." }, canvas);
  const panel = h("aside", { class: "tree-panel hide", "aria-label": "Selected person" });
  const nodes = new Map();
  let at = { x: 0, y: 0, k: 1 }, chosen = 0;

  // Two unknown parents share one box, so an open line takes no more room than it needs.
  const above = (n) => {
    const s = slots.get(n);
    if (!s?.person_id || folded.has(s.person_id)) return [];
    const pair = [2 * n, 2 * n + 1].filter((m) => slots.has(m));
    return pair.length && pair.every((m) => !slots.get(m).person_id) ? [-n] : pair;
  };
  const hasParents = (n) => [2 * n, 2 * n + 1].some((m) => slots.get(m)?.person_id);

  function layout() {
    const place = new Map(), lines = [];
    const width = (n) => Math.max(W + GAP, above(n).reduce((sum, m) => sum + (m < 0 ? W + GAP : width(m)), 0));
    const put = (n, left, level) => {
      const w = n < 0 ? W + GAP : width(n);
      const ups = n < 0 ? [] : above(n);
      const total = ups.reduce((sum, m) => sum + (m < 0 ? W + GAP : width(m)), 0);
      let x = left + (w - total) / 2;
      const centres = ups.map((m) => {
        const own = m < 0 ? W + GAP : width(m);
        const centre = put(m, x, level + 1);
        x += own;
        return centre;
      });
      const centre = centres.length ? (centres[0] + centres.at(-1)) / 2 : left + w / 2;
      place.set(n, { x: centre - W / 2, y: -level * RISE });
      ups.forEach((m, i) => lines.push({ from: centre, to: centres[i], y: -level * RISE, slot: m < 0 ? null : slots.get(m), n: m }));
      return centre;
    };
    put(1, 0, 0);
    return { place, lines };
  }

  function paint() {
    if (!slots.size) return;
    const focused = [...nodes].find(([, el]) => el.contains(document.activeElement))?.[0];
    const { place, lines } = layout();
    const xs = [...place.values()].map((p) => p.x), ys = [...place.values()].map((p) => p.y);
    const box = { x: Math.min(...xs) - 20, y: Math.min(...ys) - 20 };
    box.w = Math.max(...xs) + W + 20 - box.x;
    box.h = Math.max(...ys) + H + 20 - box.y;
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `${box.x} ${box.y} ${box.w} ${box.h}`);
    Object.assign(svg.style, { left: `${box.x}px`, top: `${box.y}px`, width: `${box.w}px`, height: `${box.h}px` });
    svg.setAttribute("aria-hidden", "true");
    const onPath = new Set();
    for (let n = Math.abs(chosen); n >= 1; n = Math.floor(n / 2)) onPath.add(n);
    for (const l of lines) {
      const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      const top = l.y - RISE + H, mid = (top + l.y) / 2;
      path.setAttribute("d", `M${l.from} ${l.y} V${mid} H${l.to} V${top}`);
      const s = l.slot;
      path.setAttribute("class", [!s?.person_id ? "missing" : s.link_status === "provisional" ? "claim" : s.state === "proven" ? "justified" : "", onPath.has(l.n) ? "path" : ""].join(" ").trim());
      svg.append(path);
    }
    nodes.clear();
    canvas.replaceChildren(svg, ...[...place].map(([n, p]) => {
      const el = n < 0 ? gap(-n) : node(n);
      Object.assign(el.style, { left: `${p.x}px`, top: `${p.y}px` });
      nodes.set(n, el);
      return el;
    }));
    paint.box = box;
    if (focused !== undefined) nodes.get(focused)?.querySelector("button")?.focus({ preventScroll: true });
  }

  function node(n) {
    const s = slots.get(n);
    if (!s.person_id) return gap(Math.floor(n / 2), s);
    const claim = s.link_status === "provisional";
    const look = n === 1 ? "root" : claim ? "claim" : s.state === "proven" ? "justified" : "";
    const words = n === 1 ? "" : claim ? "Claimed" : s.state === "proven" ? "Justified" : "Not yet justified";
    return h("div", { class: `node ${look} ${chosen === n ? "chosen" : ""}` },
      h("button", { type: "button", class: "node-main", title: s.name, onclick: () => choose(n) },
        h("span", { class: "node-name" }, s.name), h("span", { class: "node-life" }, [s.life, words].filter(Boolean).join(" · "))),
      hasParents(n) && h("button", {
        type: "button", class: "node-fold", "aria-expanded": String(!folded.has(s.person_id)),
        "aria-label": `${folded.has(s.person_id) ? "Show" : "Hide"} the ancestors of ${s.name}`,
        onclick: () => {
          const before = nodes.get(n).getBoundingClientRect();
          if (!folded.delete(s.person_id)) folded.add(s.person_id);
          paint();
          const after = nodes.get(n).getBoundingClientRect(); // keep the person under the pointer
          move(at.x + before.x - after.x, at.y + before.y - after.y, at.k);
        },
      }, folded.has(s.person_id) ? "+" : "–"));
  }

  function gap(childNumber, one) {
    const child = slots.get(childNumber);
    const research = (one || slots.get(2 * childNumber))?.research;
    const what = one ? (one.role === "father" ? "Father unknown" : "Mother unknown") : "Parents unknown";
    return h("div", { class: "node missing" }, h("button", {
      type: "button", class: "node-main", onclick: () => { location.hash = `#/case/${child.person_id}`; },
      "aria-label": `${what} for ${child.name}. Open the case`,
    }, h("span", { class: "node-name" }, what), h("span", { class: "node-life" },
      { unresolved: "Cold case", waiting: "Waiting for you", searching: "Under investigation", review: "Claim to rule on" }[research] || "Open the case")));
  }

  function move(x, y, k) {
    at = { x, y, k };
    canvas.style.transform = `translate(${x}px, ${y}px) scale(${k})`;
  }
  function zoom(factor, px = view.clientWidth / 2, py = view.clientHeight / 2) {
    const k = Math.min(2, Math.max(0.2, at.k * factor));
    move(px - (px - at.x) * (k / at.k), py - (py - at.y) * (k / at.k), k);
  }
  function fit() {
    const b = paint.box;
    if (!b || !view.clientWidth) return;
    const whole = Math.min(view.clientWidth / b.w, view.clientHeight / b.h, 1.1);
    const k = Math.max(whole, 0.5); // stay readable; the rest is a drag away
    const root = layout().place.get(1);
    const x = b.w * k <= view.clientWidth ? (view.clientWidth - b.w * k) / 2 - b.x * k : view.clientWidth / 2 - (root.x + W / 2) * k;
    const y = b.h * k <= view.clientHeight ? (view.clientHeight - b.h * k) / 2 - b.y * k : view.clientHeight - (H + 24) * k;
    move(x, y, k);
  }

  // Bring someone fully into view, moving the tree no further than needed.
  function reveal(el) {
    const a = el.getBoundingClientRect(), b = view.getBoundingClientRect();
    const dx = Math.max(0, b.left + 12 - a.left) - Math.max(0, a.right - b.right + 12);
    const dy = Math.max(0, b.top + 12 - a.top) - Math.max(0, a.bottom - b.bottom + 12);
    if (dx || dy) move(at.x + dx, at.y + dy, at.k);
  }

  async function choose(n) {
    chosen = n;
    paint();
    const s = slots.get(n);
    const p = await api("person/" + s.person_id);
    if (chosen !== n) return;
    panel.classList.remove("hide");
    panel.replaceChildren(
      h("div", { class: "row between" }, h("h2", {}, p.name), h("button", { type: "button", class: "link", onclick: () => { chosen = 0; panel.classList.add("hide"); paint(); } }, "Close")),
      h("p", { class: "soft" }, p.life || "Dates unknown"),
      n > 1 ? h("p", {}, strength(s.strength) || h("span", { class: "tag" }, "Not yet justified"), " ", s.link_status === "provisional" && h("span", { class: "tag warn" }, "Waiting for you")) : "",
      p.facts.length ? h("ul", { class: "list small" }, p.facts.slice(0, 5).map((f) => h("li", {}, h("strong", {}, f.type[0].toUpperCase() + f.type.slice(1) + " "), [f.date, f.value, f.place].filter(Boolean).join(", ")))) : "",
      p.artifacts.length ? h("div", { class: "thumbs" }, p.artifacts.slice(0, 6).map((a) => thumb(a))) : h("p", { class: "soft small" }, "No artifacts yet."),
      h("div", { class: "stack-row" },
        h("a", { class: "button main", href: `#/person/${p.personId}` }, "Open"),
        h("a", { class: "button", href: `#/case/${s.link_status === "provisional" ? s.child_id : p.id}` }, s.link_status === "provisional" ? "Rule on the claim" : "Case"),
        n > 1 && h("a", { class: "button", href: `#/tree/${tid}/${p.id}` }, "Look up from here")));
    reveal(nodes.get(n)); // the panel may have covered them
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
  view.addEventListener("wheel", (e) => {
    e.preventDefault();
    const box = view.getBoundingClientRect();
    zoom(Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0015)), e.clientX - box.x, e.clientY - box.y);
  }, { passive: false });
  view.addEventListener("keydown", (e) => {
    const n = [...nodes].find(([, el]) => el.contains(document.activeElement))?.[0];
    if (n === undefined) return;
    const size = Math.abs(n);
    const next = { ArrowUp: [2 * n, -n, 2 * n + 1], ArrowDown: [n < 0 ? size : Math.floor(n / 2)], ArrowLeft: [n - 1], ArrowRight: [n + 1] }[e.key]?.find((m) => nodes.has(m) && m !== 0);
    if (next === undefined) return;
    e.preventDefault();
    const el = nodes.get(next);
    el.querySelector("button").focus({ preventScroll: true });
    reveal(el);
  });

  paint();
  new ResizeObserver((_, watcher) => { if (view.clientWidth) { fit(); watcher.disconnect(); } }).observe(view);
  const known = data.slots.filter((s) => s.person_id).length - 1;
  return [h("div", { class: "row between" }, h("div", {}, h("h1", {}, data.tree.name),
    h("p", { class: "soft" }, data.base ? `${personId ? "Looking up from" : "Starting from"} ${data.base.name}. ${plural(known, "ancestor")} found. ` : "", personId ? h("a", { href: `#/tree/${tid}` }, "Back to the starting person") : "")),
  h("div", { class: "row" }, act("Zoom out", () => zoom(1 / 1.25)), act("Zoom in", () => zoom(1.25)), act("Fit", fit))),
  h("div", { class: "key" }, [["justified", "Justified"], ["", "Not yet justified"], ["claim", "Claimed, waiting for you"], ["missing", "Unknown"]].map(([c, t]) => h("span", {}, h("i", { class: c }), t))),
  h("div", { class: "tree-stage" }, view, panel)];
}

export function thumb(a) {
  return h("a", { class: "thumb", href: `#/artifacts/item/${a.id}`, title: a.title },
    a.mime === "text/plain" ? h("span", { class: "thumb-text" }, "Text") : h("img", { src: `/api/artifact/${a.id}/thumbnail`, alt: "", loading: "lazy" }),
    h("span", { class: "thumb-title" }, a.title));
}
