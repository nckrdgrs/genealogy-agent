// The family tree: ancestors rise from the starting person. Relatives sit beside them. Drag to move, scroll to zoom, select anyone for details.
import { act, api, check, h, KIN, plural, strength } from "./core.js";

const W = 200, H = 78, GAP = 18, RISE = 140;
const folded = new Set(); // people whose ancestors are hidden, kept while the app is open
const SAME = new Set(["sibling_of", "half_sibling_of"]);
const RISES = { step_parent_of: 1, aunt_uncle_of: 1, grandparent_of: 2, step_child_of: -1, niece_nephew_of: -1, grandchild_of: -2 }; // generations above the other person
const BACK = { step_parent_of: "step_child_of", aunt_uncle_of: "niece_nephew_of", grandparent_of: "grandchild_of" };
const MANY = 300; // with more relatives than this, only ancestors are drawn at first
let wanted = null; // whether to draw relatives, once the user has said

export async function drawTree(tid, personId) {
  const data = await api(`tree/${tid}${personId ? `?person_id=${personId}` : ""}`);
  const slots = new Map(data.slots.map((s) => [s.number, s]));
  const canvas = h("div", { class: "tree-canvas" });
  const view = h("div", { class: "tree-view", role: "group", "aria-label": "Family tree. Use the arrow keys to move between people." }, canvas);
  const panel = h("aside", { class: "tree-panel hide", "aria-label": "Selected person" });
  const nodes = new Map();
  let at = { x: 0, y: 0, k: 1 }, chosen = 0, showing = wanted ?? data.relatives.length <= MANY;

  // Two unknown parents share one box, so an open line takes no more room than it needs.
  const above = (n) => {
    const s = slots.get(n);
    if (!s?.person_id || folded.has(s.person_id)) return [];
    const pair = [2 * n, 2 * n + 1].filter((m) => slots.has(m));
    return pair.length && pair.every((m) => !slots.get(m).person_id) ? [-n] : pair;
  };
  const hasParents = (n) => [2 * n, 2 * n + 1].some((m) => slots.get(m)?.person_id);

  // Everyone around the ancestors: brothers and sisters, their families, and relatives recorded by hand.
  const relatives = new Map(data.relatives.map((r) => [r.person_id, r]));
  const lists = (rows, from, to) => rows.reduce((m, r) => m.set(r[from], [...(m.get(r[from]) || []), r[to]]), new Map());
  const childrenOf = lists(data.links, "a", "b"), parentsOf = lists(data.links, "b", "a");
  const partnersOf = lists([...data.couples, ...data.couples.map((c) => ({ a: c.b, b: c.a }))], "a", "b");
  const kinOf = new Map(); // for each person, what others are to them
  for (const k of data.kin) {
    for (const [who, other, type] of [[k.b, k.a, k.type], [k.a, k.b, BACK[k.type] || k.type]]) kinOf.set(who, [...(kinOf.get(who) || []), { other, type }]);
  }
  const order = new Map(data.relatives.map((r, i) => [r.person_id, i])); // eldest first
  const of = (map, id) => map.get(id) || [];

  // A block is a group of boxes with its left and right edge on each level, so blocks can sit close without touching.
  function layout() {
    const seen = new Set(data.slots.map((s) => s.person_id)), ties = [];
    const block = () => ({ boxes: [], left: new Map(), right: new Map() });
    const merge = (a, b) => {
      a.boxes.push(...b.boxes);
      for (const [level, x] of b.left) a.left.set(level, Math.min(x, a.left.get(level) ?? Infinity));
      for (const [level, x] of b.right) a.right.set(level, Math.max(x, a.right.get(level) ?? -Infinity));
    };
    const box = (key, level) => ({ boxes: [{ key, x: 0, level }], left: new Map([[level, -W / 2]]), right: new Map([[level, W / 2]]) });
    const shift = (b, dx) => {
      for (const one of b.boxes) one.x += dx;
      for (const side of [b.left, b.right]) for (const [level, x] of side) side.set(level, x + dx);
      return b;
    };
    // How far b must move, to the right (1) or the left (-1), to clear a on every level they share.
    const clear = (a, b, side) => {
      const [near, far] = side > 0 ? [a.right, b.left] : [a.left, b.right];
      return side * Math.max(...[...far].map(([level, x]) => near.has(level) ? side * (near.get(level) - x) + GAP : -Infinity));
    };
    // Put b beside a, also clear of the column under the person at `from`, where their own line comes down.
    const beside = (a, b, side, from) => {
      const inner = side > 0 ? Math.min(...b.left.values()) : Math.max(...b.right.values());
      const column = side * (from + side * (W / 2 + GAP) - inner);
      merge(a, shift(b, side * Math.max(side * clear(a, b, side), column)));
    };
    const take = (ids) => [...new Set(ids)].filter((id) => relatives.has(id) && !seen.has(id)).sort((a, b) => order.get(a) - order.get(b))
      .map((id) => { seen.add(id); return id; });

    const partners = (b, id, level, side) => {
      let last = b.boxes[0].x;
      for (const other of take(of(partnersOf, id))) {
        const one = box("p" + other, level);
        beside(b, one, side, last);
        last = one.boxes[0].x;
      }
      return (b.boxes[0].x + last) / 2;
    };
    const children = (b, id, level, middle) => {
      const kids = take(of(childrenOf, id));
      const row = block(), centres = [];
      for (const kid of kids) {
        const one = family(kid, level - 1);
        if (centres.length) shift(one, clear(row, one, 1));
        centres.push(one.boxes[0]);
        merge(row, one);
      }
      if (kids.length) merge(b, shift(row, middle - (centres[0].x + centres.at(-1).x) / 2));
    };
    const waiting = []; // people whose recorded relatives are placed last, at the edges, so they never split a family
    const loose = (b) => {
      for (const { id, level, side } of waiting) { // grows as relatives bring relatives of their own
        for (const { other, type } of of(kinOf, id)) {
          if (!take([other]).length) continue;
          beside(b, family(other, level + (RISES[type] || 0), side), side, b.boxes[0].x);
          ties.push({ from: id, to: other, type });
        }
      }
      return b;
    };
    // A relative with their partners and everyone below them.
    function family(id, level, side = 1) {
      const b = box("p" + id, level);
      children(b, id, level, partners(b, id, level, 1));
      waiting.push({ id, level, side });
      return b;
    }
    // An ancestor, with brothers and sisters on the outer side and parents above.
    function ancestor(n, level) {
      const b = box(n, level), side = n % 2 ? 1 : -1, id = slots.get(n)?.person_id;
      if (!id) return b;
      if (showing) {
        const middle = partners(b, id, level, side);
        if (n === 1) children(b, id, level, middle);
        const same = of(kinOf, id).filter((k) => SAME.has(k.type)).map((k) => k.other);
        for (const other of take([...of(parentsOf, id).flatMap((p) => of(childrenOf, p)), ...same])) {
          if (same.includes(other)) ties.push({ from: id, to: other, type: "sibling_of" });
          beside(b, family(other, level, side), side, 0);
        }
      }
      const ups = above(n);
      if (ups.length === 1) merge(b, box(ups[0], level + 1));
      else if (ups.length) {
        const [father, mother] = ups.map((m) => ancestor(m, level + 1));
        shift(father, Math.min(-(W + GAP) / 2, clear(b, father, -1)));
        shift(mother, Math.max((W + GAP) / 2, clear(b, mother, 1)));
        const apart = Math.max(0, clear(father, mother, 1));
        merge(b, shift(father, -apart / 2));
        merge(b, shift(mother, apart / 2));
      }
      if (showing) waiting.push({ id, level, side });
      return b;
    }

    const place = new Map(loose(ancestor(1, 0)).boxes.map((o) => [o.key, { x: o.x - W / 2, y: -o.level * RISE }]));
    const nameOf = (id) => relatives.get(id)?.name || data.slots.find((s) => s.person_id === id)?.name;
    const words = new Map(ties.filter((t) => !SAME.has(t.type)).map((t) => [t.to, `${KIN[t.type]} of ${nameOf(t.from)}`]));
    return { place, lines: join(place, ties), ties: words };
  }

  function join(place, ties) {
    const lines = [];
    const at = new Map(); // where each person is
    for (const [key] of place) {
      const id = typeof key === "string" ? Number(key.slice(1)) : slots.get(key)?.person_id;
      if (id && !at.has(id)) at.set(id, place.get(key));
    }
    const mid = (p) => p.x + W / 2;
    const up = (child, parent) => {
      const bend = child.y - (RISE - H) / 2;
      return `M${mid(child)} ${child.y} V${bend} H${mid(parent)} V${parent.y + H}`;
    };
    for (const [n, p] of place) {
      if (typeof n === "string") continue;
      for (const m of above(n)) {
        const s = m < 0 ? null : slots.get(m);
        lines.push({ d: up(p, place.get(m)), n: m, look: !s?.person_id ? "missing" : s.link_status === "provisional" ? "claim" : s.state === "proven" ? "justified" : "" });
      }
    }
    const beside = (id) => relatives.has(id);
    for (const k of data.links) if (beside(k.b) && at.has(k.a) && at.has(k.b)) lines.push({ d: up(at.get(k.b), at.get(k.a)), look: k.status === "provisional" ? "claim" : "" });
    for (const c of data.couples) {
      const a = at.get(c.a), b = at.get(c.b);
      if (a && b && (beside(c.a) || beside(c.b))) lines.push({ d: `M${mid(a)} ${a.y + H / 2} L${mid(b)} ${b.y + H / 2}`, look: "" });
    }
    for (const t of ties) {
      const a = at.get(t.from), b = at.get(t.to);
      if (!a || !b) continue;
      if (t.type === "sibling_of" && of(parentsOf, t.from).some((p) => of(parentsOf, t.to).includes(p) && at.has(p))) continue; // joined through a parent
      const look = SAME.has(t.type) ? "" : "loose";
      lines.push({ look, d: a.y === b.y ? `M${mid(a)} ${a.y} V${a.y - (RISE - H) / 2} H${mid(b)} V${b.y}` : a.y > b.y ? up(a, b) : up(b, a) });
    }
    return lines;
  }

  function paint() {
    if (!slots.size) return;
    const focused = [...nodes].find(([, el]) => el.contains(document.activeElement))?.[0];
    const { place, lines, ties } = layout();
    paint.ties = ties;
    paint.place = place;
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
      path.setAttribute("d", l.d);
      path.setAttribute("class", `${l.look} ${onPath.has(l.n) ? "path" : ""}`.trim());
      svg.append(path);
    }
    nodes.clear();
    canvas.replaceChildren(svg, ...[...place].map(([n, p]) => {
      const el = typeof n === "string" ? relative(n) : n < 0 ? gap(-n) : node(n);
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

  function relative(key) {
    const r = relatives.get(Number(key.slice(1)));
    const tie = paint.ties.get(r.person_id);
    return h("div", { class: `node relative ${r.status === "provisional" ? "claim" : ""} ${chosen === key ? "chosen" : ""}` },
      h("button", { type: "button", class: "node-main", title: tie ? `${r.name}. ${tie}` : r.name, onclick: () => choose(key) },
        h("span", { class: "node-name" }, r.name), h("span", { class: "node-life" }, [r.life, tie].filter(Boolean).join(" · "))));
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
    const root = paint.place.get(1);
    const x = b.w * k <= view.clientWidth ? (view.clientWidth - b.w * k) / 2 - b.x * k : view.clientWidth / 2 - (root.x + W / 2) * k;
    const y = b.h * k <= view.clientHeight ? (view.clientHeight - b.h * k) / 2 - b.y * k : b.y + b.h > H + 20 ? view.clientHeight * 0.6 - H * k : view.clientHeight - (H + 24) * k; // room for children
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
    const s = slots.get(n) || relatives.get(Number(n.slice(1)));
    const p = await api("person/" + s.person_id);
    if (chosen !== n) return;
    panel.classList.remove("hide");
    panel.replaceChildren(
      h("div", { class: "row between" }, h("h2", {}, p.name), h("button", { type: "button", class: "link", onclick: () => { chosen = 0; panel.classList.add("hide"); paint(); } }, "Close")),
      h("p", { class: "soft" }, p.life || "Dates unknown"),
      typeof n === "string" ? paint.ties.has(s.person_id) && h("p", {}, paint.ties.get(s.person_id)) : n > 1 ? h("p", {}, strength(s.strength) || h("span", { class: "tag" }, "Not yet justified"), " ", s.link_status === "provisional" && h("span", { class: "tag warn" }, "Waiting for you")) : "",
      p.facts.length ? h("ul", { class: "list small" }, p.facts.slice(0, 5).map((f) => h("li", {}, h("strong", {}, f.type[0].toUpperCase() + f.type.slice(1) + " "), [f.date, f.value, f.place].filter(Boolean).join(", ")))) : "",
      p.artifacts.length ? h("div", { class: "thumbs" }, p.artifacts.slice(0, 6).map((a) => thumb(a))) : h("p", { class: "soft small" }, "No artifacts yet."),
      h("div", { class: "stack-row" },
        h("a", { class: "button main", href: `#/person/${p.personId}` }, "Open"),
        h("a", { class: "button", href: `#/case/${s.link_status === "provisional" ? s.child_id : p.id}` }, s.link_status === "provisional" ? "Rule on the claim" : "Case"),
        n !== 1 && h("a", { class: "button", href: `#/tree/${tid}/${p.id}` }, "Look up from here")));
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
    const way = { ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0] }[e.key];
    if (!way) return;
    const from = paint.place.get(n);
    const next = [...paint.place].filter(([, p]) => way[0] ? p.y === from.y && (p.x - from.x) * way[0] > 0 : (p.y - from.y) * way[1] > 0)
      .sort(([, p], [, q]) => Math.abs(p.y - from.y) - Math.abs(q.y - from.y) || Math.abs(p.x - from.x) - Math.abs(q.x - from.x))[0]?.[0];
    if (next === undefined) return;
    e.preventDefault();
    const el = nodes.get(next);
    el.querySelector("button").focus({ preventScroll: true });
    reveal(el);
  });

  const toggle = data.relatives.length ? check(`Show ${plural(data.relatives.length, "other relative")}`, "relatives", showing, (e) => {
    showing = wanted = e.target.checked;
    if (typeof chosen === "string") { chosen = 0; panel.classList.add("hide"); }
    paint();
    fit();
  }) : null;
  paint();
  new ResizeObserver((_, watcher) => { if (view.clientWidth) { fit(); watcher.disconnect(); } }).observe(view);
  const known = data.slots.filter((s) => s.person_id).length - 1;
  return [h("div", { class: "row between" }, h("div", {}, h("h1", {}, data.tree.name),
    h("p", { class: "soft" }, data.base ? `${personId ? "Looking up from" : "Starting from"} ${data.base.name}. ${plural(known, "ancestor")} found. ` : "", personId ? h("a", { href: `#/tree/${tid}` }, "Back to the starting person") : "")),
  h("div", { class: "row" }, act("Zoom out", () => zoom(1 / 1.25)), act("Zoom in", () => zoom(1.25)), act("Fit", fit))), toggle,
  h("div", { class: "key" }, [["justified", "Justified"], ["", "Not yet justified"], ["claim", "Claimed, waiting for you"], ["missing", "Unknown"], ["relative", "Other relatives"]].map(([c, t]) => h("span", {}, h("i", { class: c }), t))),
  h("div", { class: "tree-stage" }, view, panel)];
}

export function thumb(a) {
  return h("a", { class: "thumb", href: `#/artifacts/item/${a.id}`, title: a.title },
    a.mime === "text/plain" ? h("span", { class: "thumb-text" }, "Text") : h("img", { src: `/api/artifact/${a.id}/thumbnail`, alt: "", loading: "lazy" }),
    h("span", { class: "thumb-title" }, a.title));
}
