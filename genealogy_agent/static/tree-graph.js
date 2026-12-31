// The family as a graph, and where everyone goes on the page. Nothing here touches the screen.
import { KIN } from "./core.js";

export const W = 212, H = 82, GAP = 28, RISE = 156; // a card, the space between two, and one generation
const MANY = 300; // with more people than this, only the nearest are open at first
const SAME = new Set(["sibling_of", "half_sibling_of"]);
const RISES = { step_parent_of: 1, adoptive_parent_of: 1, foster_parent_of: 1, other_parent_of: 1, adopted_child_of: -1, foster_child_of: -1, other_child_of: -1, aunt_uncle_of: 1, grandparent_of: 2, step_child_of: -1, niece_nephew_of: -1, grandchild_of: -2 }; // generations above the other person
const BACK = { step_parent_of: "step_child_of", adoptive_parent_of: "adopted_child_of", foster_parent_of: "foster_child_of", other_parent_of: "other_child_of", aunt_uncle_of: "niece_nephew_of", grandparent_of: "grandchild_of" };

// A woman is shown under her married name, with the maiden name below it when both are known.
export const shown = (p) => p.married || p.name;
export const maiden = (p) => p.married ? `née ${p.surname}` : "";
export const generation = (n) => Math.floor(Math.log2(n) + 1e-9);

export function graph(data) {
  const people = new Map(data.people.map((p) => [p.id, p]));
  const order = new Map(data.people.map((p, i) => [p.id, i])); // eldest first
  const parents = new Map(), children = new Map(), partners = new Map(), kin = new Map();
  const add = (map, key, value) => map.set(key, [...(map.get(key) || []), value]);
  for (const l of data.links) {
    parents.set(l.b, { ...parents.get(l.b), [l.role]: l });
    add(children, l.a, l.b);
  }
  for (const c of data.couples) { add(partners, c.a, c.b); add(partners, c.b, c.a); }
  for (const k of data.kin) { add(kin, k.b, { other: k.a, type: k.type }); add(kin, k.a, { other: k.b, type: BACK[k.type] || k.type }); }
  const slots = new Map([[1, { id: data.base }]]);
  // 1 is the person looked up from, 2n the father of n and 2n + 1 the mother.
  const slot = (n) => {
    if (!slots.has(n)) {
      const link = parents.get(slot(Math.floor(n / 2)).id)?.[n % 2 ? "mother" : "father"];
      slots.set(n, { id: link?.a, link });
    }
    return slots.get(n);
  };
  const g = { data, people, parents, slot, big: people.size > MANY,
    childrenOf: (id) => children.get(id) || [], partnersOf: (id) => partners.get(id) || [], kinOf: (id) => kin.get(id) || [],
    byAge: (ids) => [...new Set(ids)].sort((a, b) => order.get(a) - order.get(b)) };
  // Brothers and sisters of n through the parents drawn above, and through what was recorded by hand.
  g.siblingsOf = (id) => {
    const same = g.kinOf(id).filter((k) => SAME.has(k.type)).map((k) => k.other);
    const both = Object.values(parents.get(id) || {}).flatMap((l) => g.childrenOf(l.a));
    return { same, all: g.byAge([...both, ...same]).filter((x) => x !== id) };
  };
  return g;
}

// Which branches are open. What the user opened or closed wins over what is open at first.
export function branches(g, chosen) {
  const depth = g.big ? 3 : g.data.generations;
  return {
    up: (n) => chosen.get("up" + g.slot(n).id) ?? generation(n) < depth,
    side: (n) => chosen.get("side" + g.slot(n).id) ?? (!g.big || n === 1),
    down: (id) => chosen.get("down" + id) ?? (!g.big || id === g.data.base),
  };
}

// Missing parents get a place while the line is within the generations being researched.
const asks = (g, n) => generation(n) < g.data.generations;
const lookOf = (links) => links.some((l) => l.status === "suggested") ? "hint" : links.some((l) => l.status === "provisional") ? "claim" : links.every((l) => l.settled) ? "justified" : "";

// Boxes are placed by the middle of their top edge. The person looked up from is always at 0, 0.
const box = (key, level) => ({ boxes: [{ key, x: 0, level }], left: new Map([[level, -W / 2]]), right: new Map([[level, W / 2]]) });
const none = () => ({ boxes: [], left: new Map(), right: new Map() });
function merge(a, b) {
  a.boxes.push(...b.boxes);
  for (const [level, x] of b.left) a.left.set(level, Math.min(x, a.left.get(level) ?? Infinity));
  for (const [level, x] of b.right) a.right.set(level, Math.max(x, a.right.get(level) ?? -Infinity));
  return a;
}
const copy = (b) => merge(none(), { ...b, boxes: b.boxes.map((o) => ({ ...o })) });
function shift(b, dx) {
  for (const one of b.boxes) one.x += dx;
  for (const side of [b.left, b.right]) for (const [level, x] of side) side.set(level, x + dx);
  return b;
}
// How far b must move, to the right (1) or the left (-1), to clear a on every level they share.
function clear(a, b, side) {
  const [near, far] = side > 0 ? [a.right, b.left] : [a.left, b.right];
  return side * Math.max(-Infinity, ...[...far].map(([level, x]) => near.has(level) ? side * (near.get(level) - x) + GAP : -Infinity));
}

// Ancestors above, descendants below, and brothers and sisters on the outer side of each ancestor.
export function vertical(g, open) {
  const seen = new Set(), folds = [], ties = [], waiting = [];
  const mark = (n) => {
    const { id } = g.slot(n);
    if (!id) return;
    seen.add(id);
    if (open.up(n)) { mark(2 * n); mark(2 * n + 1); }
  };
  mark(1);
  const take = (ids) => g.byAge(ids).filter((id) => g.people.has(id) && !seen.has(id)).map((id) => { seen.add(id); return id; });
  // Put b beside a, also clear of the column under the person at `from`, where their own line comes down.
  const beside = (a, b, side, from) => {
    const inner = side > 0 ? Math.min(...b.left.values()) : Math.max(...b.right.values());
    const column = side * (from + side * (W / 2 + GAP) - inner);
    merge(a, shift(b, side * Math.max(side * clear(a, b, side), column)));
  };
  const partners = (b, id, level, side) => {
    let last = b.boxes[0].x;
    for (const other of take(g.partnersOf(id))) {
      const one = box("p" + other, level);
      beside(b, one, side, last);
      last = one.boxes[0].x;
      waiting.push({ id: other, level, side });
    }
    return (b.boxes[0].x + last) / 2;
  };
  const children = (b, id, level, middle) => {
    if (!open.down(id)) return;
    const other = (kid) => Object.values(g.parents.get(kid) || {}).find((l) => l.a !== id)?.a;
    const families = g.partnersOf(id), row = none(), centres = [];
    const kids = take(g.childrenOf(id)).sort((a, b) => families.indexOf(other(a)) - families.indexOf(other(b))); // each partner's together
    for (const kid of kids) {
      const one = family(kid, level - 1);
      if (centres.length) shift(one, clear(row, one, 1));
      centres.push(one.boxes[0]);
      merge(row, one);
    }
    if (kids.length) merge(b, shift(row, middle - (centres[0].x + centres.at(-1).x) / 2));
  };
  // A relative with their partners and everyone below them.
  function family(id, level, side = 1) {
    const b = box("p" + id, level);
    children(b, id, level, partners(b, id, level, 1));
    waiting.push({ id, level, side });
    return b;
  }
  // An ancestor and their partners (b), their brothers and sisters on the outer side (wing), and all above them (above).
  function ancestor(n, level) {
    const b = box(n, level), side = n % 2 ? 1 : -1, { id } = g.slot(n);
    if (!id) return { b };
    const middle = partners(b, id, level, side);
    if (n === 1) children(b, id, level, middle);
    const all = copy(b), wing = none();
    if (open.side(n)) {
      const siblings = g.siblingsOf(id);
      for (const other of take(siblings.all)) {
        if (siblings.same.includes(other)) ties.push({ from: id, to: other, type: "sibling_of" });
        const one = family(other, level, side);
        beside(all, one, side, 0);
        merge(wing, copy(one));
      }
    }
    if (!g.big || n === 1) waiting.push({ id, level, side, ancestor: true });
    return { b, wing, above: raise(all, n, level) };
  }
  // The parents of n and all above them, around everyone already beside and below n. A couple stands together over its
  // child. Their brothers and sisters slide outwards, as far as the cousins below them need, and so do the
  // grandparents. Only cousins who hang down between the two of a couple make it part.
  function raise(below, n, level) {
    if (!open.up(n)) return null;
    if (![2 * n, 2 * n + 1].some((m) => g.slot(m).id)) return asks(g, n) && !g.people.get(g.slot(n).id).beyond ? { core: box("m" + n, level + 1), wings: { "-1": [], 1: [] } } : null;
    const halves = [-1, 1].map((side) => {
      const { b, wing, above } = ancestor(side < 0 ? 2 * n : 2 * n + 1, level + 1);
      const top = above && [above.core, ...above.wings[-side]].reduce(merge, none());
      const stuck = top && Math.min(...top.left.keys()) <= level + 1; // someone up there has family beside b
      return { side, b, fixed: stuck ? merge(copy(b), top) : b, top: stuck ? null : top, outer: [wing, ...(above?.wings[side] || [])].filter((w) => w?.boxes.length) };
    });
    const slide = (half, dx) => { for (const part of new Set([half.fixed, half.top, ...half.outer])) if (part) shift(part, dx); };
    const [pa, ma] = halves, step = (W + GAP) / 2;
    slide(pa, Math.min(-step, clear(below, pa.fixed, -1)));
    slide(ma, Math.max(step, clear(below, ma.fixed, 1)));
    const apart = Math.max(0, clear(pa.fixed, ma.fixed, 1));
    slide(pa, -apart / 2);
    slide(ma, apart / 2);
    if (pa.top) shift(pa.top, Math.min(0, clear(ma.fixed, pa.top, -1)));
    if (ma.top) shift(ma.top, Math.max(0, clear(pa.fixed, ma.top, 1)));
    if (pa.top && ma.top) {
      const more = Math.max(0, clear(pa.top, ma.top, 1));
      shift(pa.top, -more / 2);
      shift(ma.top, more / 2);
    }
    const core = [pa.fixed, pa.top, ma.fixed, ma.top].filter(Boolean).reduce(merge, none());
    const all = merge(copy(below), copy(core));
    for (const { side, outer } of halves) {
      for (const wing of outer) {
        const dx = clear(all, wing, side);
        merge(all, copy(shift(wing, side > 0 ? Math.max(0, dx) : Math.min(0, dx))));
      }
    }
    return { core, wings: { "-1": pa.outer, 1: ma.outer } };
  }

  const { b, wing, above } = ancestor(1, 0);
  for (const part of [wing, above?.core, ...(above ? [...above.wings[-1], ...above.wings[1]] : [])]) if (part) merge(b, part);
  for (const { id, level, side, ancestor: direct } of waiting) { // relatives recorded by hand go to the edges, and may bring their own
    for (const { other, type } of g.kinOf(id)) {
      if ((direct && SAME.has(type)) || !take([other]).length) continue; // an ancestor's brothers and sisters are placed or folded already
      beside(b, family(other, level + (RISES[type] || 0), side), side, b.boxes[0].x);
      ties.push({ from: id, to: other, type });
    }
  }
  const place = new Map(b.boxes.map((o) => [o.key, { x: o.x - W / 2, y: -o.level * RISE }]));
  return { place, ...join(g, open, place, ties, folds) };
}

function join(g, open, place, ties, folds) {
  const lines = [], at = new Map(), wed = new Set(); // at: where each person is
  for (const pass of [(k) => typeof k === "number", (k) => typeof k === "string" && k[0] === "p"]) {
    for (const [key, p] of place) {
      if (!pass(key)) continue;
      const id = typeof key === "string" ? Number(key.slice(1)) : g.slot(key).id;
      if (id && !at.has(id)) at.set(id, p);
    }
  }
  const mid = (p) => p.x + W / 2, rows = new Map();
  for (const p of place.values()) rows.set(p.y, [...(rows.get(p.y) || []), p.x]);
  const between = (a, b) => rows.get(a.y).filter((x) => x > Math.min(a.x, b.x) && x < Math.max(a.x, b.x)).length;
  const wedding = (a, b, look, n) => {
    const [l, r] = a.x < b.x ? [a, b] : [b, a];
    lines.push({ d: `M${l.x + W} ${l.y + H / 2} H${r.x}`, look, n });
  };
  // One child's line, down from between the parents, or from each of them when others stand between.
  const down = (child, ps, look, lane, n) => {
    const bend = child.y - lane;
    if (ps.length === 2 && ps[0].y === ps[1].y && (!between(...ps) || n === undefined)) {
      const [p, q] = ps, facing = between(p, q) ? (q.x > p.x ? q.x - GAP / 2 : q.x + W + GAP / 2) : (mid(p) + mid(q)) / 2;
      lines.push({ d: `M${facing} ${p.y + H / 2} V${bend} H${mid(child)} V${child.y}`, look, n });
      return { x: facing, y: p.y + H };
    }
    for (const p of ps) lines.push({ d: `M${mid(p)} ${p.y + H} V${bend} H${mid(child)} V${child.y}`, look, n });
    return { x: mid(ps[0]), y: ps[0].y + H };
  };
  for (const [key, p] of place) {
    if (typeof key !== "number") continue;
    const { id } = g.slot(key);
    if (!id) continue;
    const person = g.people.get(id), pair = [2 * key, 2 * key + 1];
    if (place.has("m" + key)) down(p, [place.get("m" + key)], "missing", 24, key);
    else if (place.has(pair[0])) {
      const links = pair.map((m) => g.slot(m).link), ps = pair.map((m) => place.get(m));
      wed.add(pair.map((m) => g.slot(m).id).sort().join());
      if (!between(...ps)) wedding(...ps, links.every(Boolean) ? lookOf(links) : "missing");
      const from = down(p, ps, lookOf(links.filter(Boolean)), 24, key);
      const others = g.siblingsOf(id).all.filter((x) => !pair.some((m) => g.slot(m).id === x));
      if (others.length) folds.push({ x: from.x, y: from.y + 14, key: "side" + id, open: open.side(key), at: key, what: `the brothers and sisters of ${person.name}` });
    }
    if (g.parents.has(id) || (open.up(key) ? place.has("m" + key) : asks(g, key))) {
      if (!person.beyond || g.parents.has(id)) folds.push({ x: mid(p), y: p.y - 12, up: true, key: "up" + id, open: open.up(key), at: key, what: `the parents of ${person.name}` });
    }
  }
  for (const [id, p] of at) {
    const person = g.people.get(id), drawnAbove = [...place].some(([k, q]) => typeof k === "number" && q === p);
    const links = Object.values(g.parents.get(id) || {}).filter((l) => at.has(l.a));
    if (!drawnAbove && links.length) {
      links.sort((a, b) => a.role.localeCompare(b.role));
      const pair = [...place.keys()].find((k) => typeof k === "number" && k % 2 === 0 && place.get(k) === at.get(links[0].a) && links[1] && place.get(k + 1) === at.get(links[1].a));
      // The parent who has several partners comes first, so the line comes down beside the right partner.
      const ps = links.sort((a, b) => g.partnersOf(b.a).length - g.partnersOf(a.a).length).map((l) => at.get(l.a));
      const turn = links.length === 2 ? Math.max(0, g.partnersOf(links[0].a).indexOf(links[1].a)) : 0;
      down(p, ps, links.some((l) => l.status === "suggested") ? "hint" : links.some((l) => l.status === "provisional") ? "claim" : "", pair ? 24 : 34 + 7 * (turn % 2), pair ? null : undefined);
    }
    if (person.beyond && !person.suggestion && !(drawnAbove && g.parents.has(id))) folds.push({ x: mid(p), y: p.y - 12, up: true, go: id, what: `the family ${person.name} came from` });
    const own = !drawnAbove || id === g.data.base;
    if (own && g.childrenOf(id).length && (!open.down(id) || g.childrenOf(id).some((c) => at.get(c)?.y > p.y))) {
      const shownBy = g.partnersOf(id).find((o) => at.get(o)?.y === p.y && at.get(o).x < p.x && g.childrenOf(id).every((c) => g.childrenOf(o).includes(c)));
      if (!shownBy) folds.push({ x: mid(p), y: p.y + H + 12, key: "down" + id, open: open.down(id), at: id === g.data.base ? 1 : "p" + id, what: `the children of ${person.name}` });
    }
  }
  for (const c of g.data.couples) {
    const a = at.get(c.a), b = at.get(c.b);
    if (a && b && a.y === b.y && !wed.has([c.a, c.b].sort().join())) wedding(a, b, g.people.get(c.a).suggestion || g.people.get(c.b).suggestion ? "hint" : "");
  }
  const words = new Map();
  for (const t of ties) {
    const a = at.get(t.from), b = at.get(t.to);
    if (!SAME.has(t.type)) words.set(t.to, `${KIN[t.type]} of ${g.people.get(t.from).name}`);
    if (!a || !b) continue;
    const shared = Object.values(g.parents.get(t.from) || {}).some((l) => at.has(l.a) && g.childrenOf(l.a).includes(t.to));
    if (t.type === "sibling_of" && shared) continue; // joined through a parent
    const look = [t.from, t.to].some((x) => g.people.get(x).suggestion) ? "hint" : SAME.has(t.type) ? "" : "loose", [low, high] = a.y > b.y ? [a, b] : [b, a];
    lines.push({ look, d: a.y === b.y ? `M${mid(a)} ${a.y} V${a.y - 34} H${mid(b)} V${b.y}` : `M${mid(low)} ${low.y} V${low.y - 44} H${mid(high)} V${high.y + H}` });
  }
  return { lines, folds, ties: words };
}

// Ancestors only, from left to right.
export function horizontal(g, open) {
  const place = new Map(), lines = [], folds = [], STEP = W + 64;
  let next = 0;
  const put = (key, level, y) => { place.set(key, { x: level * STEP, y }); return y; };
  const leaf = () => { const y = next; next += H + 18; return y; };
  const line = (n, level, y, to, look) => lines.push({ n, look, d: `M${level * STEP + W} ${y + H / 2} H${level * STEP + W + 38} V${to + H / 2} H${(level + 1) * STEP}` });
  const walk = (n, level) => {
    const { id } = g.slot(n);
    if (!id) return put(n, level, leaf());
    const person = g.people.get(id), known = g.parents.has(id), ask = !known && !person.beyond && asks(g, n);
    let y;
    if (open.up(n) && known) {
      const [a, b] = [walk(2 * n, level + 1), walk(2 * n + 1, level + 1)];
      y = put(n, level, (a + b) / 2);
      for (const [m, to] of [[2 * n, a], [2 * n + 1, b]]) line(m, level, y, to, g.slot(m).link ? lookOf([g.slot(m).link]) : "missing");
    } else {
      y = put(n, level, leaf());
      if (open.up(n) && ask) line(n, level, y, put("m" + n, level + 1, y), "missing");
    }
    if (known || ask) folds.push({ x: level * STEP + W + 14, y: y + H / 2, right: true, key: "up" + id, open: open.up(n), at: n, what: `the parents of ${person.name}` });
    return y;
  };
  walk(1, 0);
  const root = { ...place.get(1) }; // keep the first person at 0, 0
  for (const p of place.values()) p.y -= root.y;
  for (const f of folds) f.y -= root.y;
  return { place, lines, folds, ties: new Map(), dy: -root.y };
}

// What an ancestor is to the person looked up from.
export function kinship(n) {
  const up = generation(n), word = n % 2 ? "mother" : "father";
  if (!up) return "";
  const said = up === 1 ? word : up === 2 ? "grand" + word : up === 3 ? "great-grand" + word : `${up - 2}× great-grand${word}`;
  return said[0].toUpperCase() + said.slice(1);
}
