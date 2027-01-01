// The first page under Review: everything that needs you, by what you have to do, with what the agent is doing beside it. And the page for what is with the agent.
import { rehear, standings } from "./cases.js";
import { act, api, everyTree, h, heading, linked, listing, meta, plural, toast } from "./core.js";
import { level } from "./record.js";
import { address, arrange, forget, load } from "./run.js";
import { buttons, grouped, send, switcher } from "./waiting.js";

const redraw = () => window.dispatchEvent(new Event("redraw"));
const FEW = 5; // rows of each kind shown at first
const shown = new Map(); // how many rows of a kind were asked for, kept while you decide

// What you have to do, the quickest first. Each thing that waits is in exactly one of these.
const KINDS = [
  ["quick", "to approve", "Approve or reject", "The agent is sure of these, and nothing speaks against them.", (x) => x.quick],
  ["closer", "to decide", "Look and decide", "The agent found something but is not sure. Open it to see the record.", (x) => !x.quick && ["cases", "deductions"].includes(x.page)],
  ["conflicts", "to settle", "Settle what disagrees", "These cannot all be true. Choose the one that is right.", (x) => x.page === "conflicts"],
  ["leads", "to look up", "Look up yourself", "The agent cannot search these sites, or may not copy them.", (x) => x.page === "leads"],
];

export async function todo(which = "") {
  if (which === "people") return grouped();
  const [items, { waiting: w }, agent] = await Promise.all([load("all"), api("counts"), api("underway")]);
  forget();
  const groups = KINDS.map(([id, short, title, about, has]) => ({ id, short, title, about, list: arrange(items.filter(has), { sort: "easy", show: "all" }) })).filter((g) => g.list.length);
  const sections = new Map(groups.map((g) => [g.id, h("section", { class: "todo-group", tabIndex: -1 })]));
  for (const g of groups) fill(sections.get(g.id), g);
  const jump = (g) => h("button", { type: "button", class: "link", onclick: () => { const to = sections.get(g.id); to.scrollIntoView({ block: "start" }); to.focus({ preventScroll: true }); } }, `${g.list.length} ${g.short}`);
  const later = [w.readings && h("a", { href: "#/artifacts/check" }, `Check what the agent read in ${plural(w.readings, "record")}`), w.failed && h("a", { href: "#/artifacts/failed" }, `See why ${plural(w.failed, "record")} could not be read`)].filter(Boolean);
  const news = h("div", { role: "status" }), held = h("div", {}), side = h("aside", { class: "panel agent-side" });
  const body = h("div", { class: "todo" }, h("div", {}, held, news, [...sections.values()],
    items.length ? null : h("p", { class: "nothing" }, "You are up to date. The agent adds things here when it needs you."),
    later.length ? h("section", { class: "todo-later" }, h("h2", {}, "When you have time"), h("ul", {}, later.map((x) => h("li", {}, x)))) : null), side);
  const tell = (a) => { held.replaceChildren(...[holdup(a)].filter(Boolean)); side.replaceChildren(...beside(a)); };
  tell(agent);
  watch(body, JSON.stringify(w), JSON.stringify(agent), tell, () => news.replaceChildren(h("p", { class: "note row between" }, "What needs you has changed.", act("Show it", redraw))));
  return [h("header", { class: "top" }, h("div", { class: "top-row" }, h("h1", {}, items.length ? `${plural(items.length, "thing needs", "things need")} you` : "Nothing needs you"),
    items.length ? h("div", { class: "row" }, switcher(false), h("a", { class: "button main", href: address("all") }, "Start with the first")) : null),
  groups.length > 1 ? h("div", { class: "row todo-jump" }, groups.map(jump)) : null), body];
}

// One kind of thing to do: a few rows, and the rest when asked for.
function fill(box, g) {
  const n = Math.min(shown.get(g.id) || FEW, g.list.length), list = g.list.slice(0, n), set = g.id === "leads" ? "leads" : "all";
  const more = () => { shown.set(g.id, n + (n === FEW ? 20 : 50)); fill(box, g); box.focus({ preventScroll: true }); };
  // Only what can be seen is approved, never the ones still folded away.
  const all = g.id === "quick" && n > 1 ? act(`Approve ${n === 2 ? "both" : `these ${n}`}`, () => send(list, true), { busy: "Approving…" }) : null;
  box.replaceChildren(h("header", { class: "row between" }, h("div", {}, h("h2", {}, g.title, " ", h("span", { class: "soft" }, g.list.length)), h("p", { class: "soft small" }, g.about)), all || ""),
    h("ul", { class: "todo-list" }, list.map((x) => h("li", {}, h("div", { class: "todo-what" }, h("a", { class: "todo-title", href: address(set, x.key) }, x.title),
      x.summary && h("div", { class: `soft small ${g.id === "quick" ? "" : "todo-says"}` }, x.summary),
      ["quick", "conflicts"].includes(g.id) ? null : h("div", { class: "small" }, x.page === "leads" ? h("span", { class: "soft" }, meta([x.person.name && `For ${x.person.name}`, x.source_name])) : level(x))),
    h("div", { class: "row nowrap end" }, buttons(x, set))))),
    n < g.list.length ? h("button", { type: "button", class: "link", onclick: more }, `Show ${Math.min(n === FEW ? 20 : 50, g.list.length - n)} more of ${g.list.length}`) : "");
}

// Keeps the agent's side up to date. The list itself never moves under the pointer: a note says that there is something new.
function watch(body, counted, known, tell, changed) {
  let seen = false;
  const timer = setInterval(async () => {
    if (body.isConnected) seen = true; else return seen ? clearInterval(timer) : undefined;
    if (document.hidden) return;
    try {
      const [{ waiting }, agent] = await Promise.all([api("counts"), api("underway")]);
      if (JSON.stringify(waiting) !== counted) { counted = JSON.stringify(waiting); changed(); }
      if (JSON.stringify(agent) !== known && !document.activeElement?.closest(".agent-side, .todo-held")) { known = JSON.stringify(agent); tell(agent); }
    } catch { /* the next try may work */ }
  }, 8000);
}

const resume = async () => {
  await api("agent", { method: "POST", json: { paused: false } });
  window.dispatchEvent(new Event("agent-changed"));
  toast("The agent goes on.");
  redraw();
};

// What keeps the agent from going on until you do something.
const holdup = (a) => a.paused ? h("div", { class: "note row between todo-held" }, h("span", {}, "You paused the agent. Nothing is researched until it goes on."), act("Resume the agent", resume))
  : a.blockers.length ? h("div", { class: "note todo-held" }, h("strong", {}, "The agent is held up"), a.blockers.map((x) => h("p", {}, linked(x)))) : null;

const working = (a) => h("p", { class: "agent-now", "data-state": a.paused ? "paused" : a.blockers.length ? "stuck" : "working" }, a.paused ? "Paused" : a.activity);

const waits = (a) => [["Searches to make", a.searches], ["Pages to open", a.pages], ["Records to read", a.unread]];

const beside = (a) => [h("section", {}, h("h2", {}, "With the agent"), working(a),
  h("dl", { class: "tally" }, waits(a).map(([name, n]) => h("div", {}, h("dt", {}, name), h("dd", {}, n))))),
h("section", {}, h("p", { class: "soft small" }, "It does these by itself."), h("a", { href: "#/underway" }, "See who it is researching"))];

// With the agent -----------------------------------------------------------------------------

export async function underway(which = "active") {
  const all = which === "all", trees = "?trees=" + (all ? "all" : "active");
  const [a, { stuck, open }, appeals] = await Promise.all([api("underway"), standings(which), api("appeals" + trees)]);
  const part = (title, about, body) => h("section", { class: "block" }, h("h2", {}, title), h("p", { class: "soft" }, about), body);
  return [heading("With the agent", { about: h("p", {}, "What the agent does by itself. What it needs from you is under ", h("a", { href: "#/todo" }, "For you"), ".") }),
    holdup(a),
    h("section", { class: "sheet agent-work" }, h("div", { class: "row between" }, h("h2", {}, "Now"), h("a", { href: "#/log" }, "See each step")), working(a),
      h("p", { class: "soft small" }, meta(waits(a).map(([name, n]) => `${name}: ${n}`)))),
    stuck.length ? part(`Stuck without your help (${stuck.length})`, "The agent has searched everything it can for these people’s parents. A record from you gets it going again.", listing(["Person", "Why"], stuck, { label: "Stuck without your help" })) : null,
    open.length ? part(`Being researched (${open.length})`, "Nothing for you to do here.", listing(["Person", "Looking for", "How it stands"], open, { label: "Being researched" })) : null,
    a.jobs.length ? part(`Next searches (${a.searches})`, a.held || "Soonest first.", h("ul", { class: "list boxed" }, a.jobs.map((x) => h("li", {}, h("div", {}, x.label), h("div", { class: "soft small" }, meta([x.source, h("a", { href: `#/person/${x.personId}` }, x.person), x.resting_until && "Waiting for the site"])))))) : null,
    !stuck.length && !open.length && !a.jobs.length ? h("p", { class: "nothing" }, "The agent has nothing in hand. Add a record or a person to give it something to go on.") : null,
    rehear(appeals, trees),
    everyTree("underway", all)];
}
