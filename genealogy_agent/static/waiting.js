// The lists of what waits for a decision: in an order you choose, decided in place, several at once, or by person.
import { act, api, field, h, heading, plural, toast, undoing } from "./core.js";
import { level } from "./record.js";
import { aboutPerson, address, arrange, forget, LEVELS, load, SORTS, view } from "./run.js";

const redraw = () => window.dispatchEvent(new Event("redraw"));
const KIND = { cases: "Question", conflicts: "Conflict", deductions: "Relationship", leads: "To look up" };
const VERB = { cases: "Decide", conflicts: "Settle", deductions: "Decide", leads: "Look up" };
const MOST = 50; // rows shown before "Show more"

export async function send(items, accept) {
  const { done, failed } = await api("review", { method: "POST", json: { keys: items.map((x) => x.key), pages: [...new Set(items.map((x) => x.page))], accept } });
  if (!done.length) { redraw(); throw new Error(failed[0].why); }
  toast([items.length === 1 ? (accept ? "Approved." : "Rejected.") : `${done.length} approved.`, failed.length && `${plural(failed.length, "other")} could not be: ${failed[0].why}`].filter(Boolean).join(" "), undoing(...done));
  redraw();
}

// Only what the agent is sure of, with nothing against it, can be decided without opening it.
export const buttons = (x, set) => x.quick ? [act("Approve", () => send([x], true), { "aria-label": `Approve: ${x.title}` }), act("Reject", () => send([x], false), { class: "danger", "aria-label": `Reject: ${x.title}` })]
  : h("a", { class: "button", href: address(set, x.key), "aria-label": `${VERB[x.page]}: ${x.title}` }, VERB[x.page]);

export const switcher = (people) => h("div", { class: "row toggle", role: "group", "aria-label": "Show as" }, [["", "List"], ["/people", "By person"]].map(([end, name]) => h("a", { class: "button", href: `#/todo${end}`, "aria-current": (end !== "") === people ? "true" : null }, name)));

// The order, the filter, and the way into going through them one by one.
function bar(items, set, change, people = false) {
  const v = view(), count = (l) => items.filter((x) => x.level === l).length;
  const levels = items.some((x) => x.level);
  return h("div", { class: "review-bar" }, items.length ? h("a", { class: "button main", href: address(set) }, "Review one at a time") : null,
    field("Order", "sort", { value: v.sort, options: SORTS, onchange: (e) => change({ sort: e.target.value }) }),
    levels ? field("Show", "show", { value: v.show, options: [["all", `Everything (${items.length})`], ...Object.entries(LEVELS).map(([id, [name]]) => [id, `${id === "disagrees" ? "Only what disagrees" : `${name} only`} (${count(id)})`])], onchange: (e) => change({ show: e.target.value }) }) : null,
    people ? switcher(true) : null);
}

// Draws a list again when its order or filter changes, without asking for it again.
function changing(draw) {
  const box = h("div", {});
  const change = (what) => { if (what) view(what); box.replaceChildren(...[draw(change)].flat(Infinity).filter(Boolean)); };
  change();
  return box;
}

export async function waitingList(set, none) {
  const items = await load(set), ticked = new Set();
  let most = MOST;
  forget();
  return changing((change) => {
    const shown = arrange([...items]), sure = shown.filter((x) => x.quick);
    if (!items.length) return [bar(items, set, change), h("p", { class: "nothing" }, none)];
    const boxes = [], approve = act("", () => send(sure.filter((x) => ticked.has(x.key)), true), { class: "main" });
    const all = h("input", { type: "checkbox", onchange: () => { for (const x of sure) if (all.checked) ticked.add(x.key); else ticked.delete(x.key); told(); } });
    const told = () => {
      const n = sure.filter((x) => ticked.has(x.key)).length;
      approve.textContent = n ? `Approve ${n} selected` : "Approve selected";
      approve.disabled = !n;
      all.checked = n === sure.length;
      all.indeterminate = n > 0 && n < sure.length;
      for (const [x, el] of boxes) el.checked = ticked.has(x.key);
    };
    const tick = (x) => {
      const el = h("input", { type: "checkbox", "aria-label": `Select: ${x.title}`, onchange: () => { if (el.checked) ticked.add(x.key); else ticked.delete(x.key); told(); } });
      boxes.push([x, el]);
      return h("label", { class: "tick" }, el);
    };
    const rows = shown.slice(0, most).map((x) => h("tr", {}, sure.length ? h("td", { class: "tick-cell" }, x.quick ? tick(x) : null) : null,
      h("td", {}, h("a", { class: "row-title", href: address(set, x.key) }, x.title), h("div", { class: "soft small row-says" }, x.summary)),
      h("td", { class: "who-cell" }, h("div", {}, x.person.name), x.person.life && h("div", { class: "soft small" }, x.person.life)), h("td", { class: "sure-cell" }, level(x)),
      h("td", { class: "row-do" }, h("div", { class: "row nowrap end" }, buttons(x, set)))));
    if (sure.length) told();
    return [bar(items, set, change),
      sure.length ? h("div", { class: "row bulk" }, h("label", { class: "check" }, all, h("span", {}, sure.length === 1 ? "Select the one the agent is sure of" : `Select all ${sure.length} the agent is sure of`)), approve) : null,
      shown.length ? h("div", { class: "listing scroll waits" }, h("table", { "aria-label": "Waiting for you" }, h("thead", {}, h("tr", {}, sure.length ? h("th", {}, h("span", { class: "unseen" }, "Select")) : null, ["To decide", "Person", "How sure"].map((t) => h("th", { scope: "col" }, t)), h("th", {}, h("span", { class: "unseen" }, "Decide")))), h("tbody", {}, rows)))
        : h("p", { class: "nothing" }, "None of these. Choose “Everything” to see the rest."),
      shown.length > most ? h("p", { class: "gap" }, `Showing ${most} of ${shown.length}. `, h("button", { type: "button", class: "link", onclick: () => { most += 100; change(); } }, "Show more")) : null];
  });
}

// One card for each person, with everything that waits about them.
export async function grouped() {
  const items = await load("all");
  forget();
  const cards = changing((change) => {
    const people = new Map();
    for (const x of arrange([...items])) people.set(x.person.personId, [...(people.get(x.person.personId) || []), x]);
    const row = (x, set) => h("li", { class: "person-item" }, h("div", { class: "person-item-main" }, h("span", { class: "soft small" }, KIND[x.page]), h("a", { class: "name", href: address(set, x.key) }, x.title), h("div", { class: "soft small" }, x.summary)), level(x) || h("span", { class: "soft small" }, x.source_name), h("div", { class: "row nowrap end" }, buttons(x, set)));
    const card = ([id, list]) => {
      const p = list[0].person, set = aboutPerson(id), kinds = Object.keys(KIND).map((k) => [k === "leads" ? "search" : KIND[k].toLowerCase(), list.filter((x) => x.page === k).length]).filter(([, n]) => n);
      return h("section", { class: "person-card" }, h("header", { class: "row between" }, h("div", {}, h("h2", {}, h("a", { href: `#/person/${id}` }, p.name)), h("div", { class: "soft small" }, [p.life, kinds.map(([k, n]) => k === "search" ? `${n} to look up` : plural(n, k)).join(", ")].filter(Boolean).join(" · "))),
        list.length > 1 ? h("a", { class: "button", href: address(set) }, `Review these ${list.length}`) : null), h("ul", { class: "list" }, list.map((x) => row(x, set))));
    };
    return [bar(items, "all", change, true), people.size ? [...people].map(card) : h("p", { class: "nothing" }, items.length ? "None of these. Choose “Everything” to see the rest." : "Nothing is waiting for you.")];
  });
  return [heading("For you, by person", { about: h("p", {}, "Everything that needs you, under the person it is about.") }), cards];
}

// For To look up, which is already by person: the order, and one search at a time.
export const lookupBar = (set, n, change) => h("div", { class: "review-bar" }, n ? h("a", { class: "button main", href: address(set) }, "One search at a time") : null,
  field("Order", "sort", { value: view().sort, options: [["easy", "Most to do first"], ...SORTS.slice(1)], onchange: (e) => { view({ sort: e.target.value }); change(); } }));
