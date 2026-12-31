// The fan: up to seven generations of ancestors in a half circle.
import { generation, kinship, maiden, shown } from "./tree-graph.js";

const RINGS = [0, 92, 172, 252, 332, 452, 572, 692]; // how far out each generation starts
const NS = "http://www.w3.org/2000/svg";
const el = (tag, attrs, ...children) => {
  const one = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) one.setAttribute(k, v);
  one.append(...children);
  return one;
};
const point = (r, a) => `${(-Math.cos(a) * r).toFixed(1)} ${(-Math.sin(a) * r).toFixed(1)}`;
const cut = (text, room) => text.length > room ? text.slice(0, Math.max(1, room - 1)).trimEnd() + "…" : text;

export const FAN = { x: -RINGS[7], y: -RINGS[7], w: 2 * RINGS[7], h: RINGS[7] + 20 };

export function fan(g, chosen, choose, add) {
  const svg = el("svg", { viewBox: `${FAN.x} ${FAN.y} ${FAN.w} ${FAN.h}`, class: "fan", role: "group", "aria-label": "Ancestors in a fan" });
  Object.assign(svg.style, { left: `${FAN.x}px`, top: `${FAN.y}px`, width: `${FAN.w}px`, height: `${FAN.h}px` });
  const nodes = new Map();
  for (let n = 1; n < 128; n++) {
    const { id, link } = g.slot(n), up = generation(n), person = g.people.get(id);
    const from = Math.PI * (n - 2 ** up) / 2 ** up, to = from + Math.PI / 2 ** up, middle = (from + to) / 2;
    const [inner, outer] = [RINGS[up], RINGS[up + 1]];
    const d = n === 1 ? `M${point(outer, 0)} A${outer} ${outer} 0 0 1 ${point(outer, Math.PI)} Z`
      : `M${point(inner, from)} L${point(outer, from)} A${outer} ${outer} 0 0 1 ${point(outer, to)} L${point(inner, to)} A${inner} ${inner} 0 0 0 ${point(inner, from)} Z`;
    const child = n > 1 && g.people.get(g.slot(Math.floor(n / 2)).id);
    const look = !person ? "missing" : n === 1 ? "root" : person.suggestion ? "hint" : link.status === "provisional" ? "claim" : link.settled ? "justified" : "";
    const wedge = el("g", { class: `wedge ${look} ${chosen === n ? "chosen" : ""}` }, el("path", { d }));
    if (person || (child && !child.suggestion)) {
      const does = person ? () => choose(n) : () => add(child.id, n % 2 ? "mother" : "father");
      const label = person ? [shown(person), maiden(person), person.life, kinship(n), person.suggestion && "found in a record, not in the tree"].filter(Boolean).join(", ") : `Add the ${n % 2 ? "mother" : "father"} of ${child.name}`;
      wedge.setAttribute("tabindex", "0");
      wedge.setAttribute("role", "button");
      wedge.setAttribute("aria-label", label);
      wedge.append(el("title", {}, label));
      wedge.addEventListener("click", does);
      wedge.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); does(); } });
      wedge.append(...words(person, n, up, middle, (inner + outer) / 2, outer - inner));
    }
    nodes.set(n, wedge);
    svg.append(wedge);
  }
  if (nodes.has(chosen)) svg.append(el("path", { d: nodes.get(chosen).firstChild.getAttribute("d"), class: "ring" })); // on top of its neighbors
  return { svg, nodes };
}

// Names follow the curve on the inner rings and point outwards on the narrow outer ones.
function words(person, n, up, middle, r, depth) {
  const lines = person ? [shown(person), ...[maiden(person), person.life].filter(Boolean)] : [up < 5 ? (n % 2 ? "+ Mother" : "+ Father") : "+"];
  if (n === 1) return lines.map((t, i) => el("text", { x: 0, y: -40 + 19 * (i - (lines.length > 2)), class: i ? "life" : "" }, cut(t, 22)));
  const outward = up > 3, degrees = middle * 180 / Math.PI;
  const turn = outward ? (degrees > 90 ? degrees - 180 : degrees) : degrees - 90;
  const room = Math.floor(outward ? (depth - 12) / 6.6 : (Math.PI / 2 ** up) * r * 0.86 / 7.2);
  const size = up === 6 ? 10 : up === 5 ? 11 : 13;
  const split = !outward && person && lines[0].length > room ? halves(lines[0]) : [lines[0]];
  const all = [...split.map((t) => [t, ""]), ...(up < 6 ? lines.slice(1).map((t) => [t, "life"]) : [])];
  return all.map(([t, look], i) => el("text", { transform: `translate(${point(r, middle)}) rotate(${turn.toFixed(2)})`, y: (i - (all.length - 1) / 2) * (size + 3) + size * 0.35, class: look, "font-size": size }, cut(t, room)));
}

function halves(name) {
  const at = name.lastIndexOf(" ");
  return at > 0 ? [name.slice(0, at), name.slice(at + 1)] : [name];
}
