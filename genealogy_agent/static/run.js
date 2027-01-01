// Going through what waits for a decision: the order, what comes next, and the keys on the keyboard.
import { api, h, toast, undoing } from "./core.js";

// The sets of decisions that can be gone through, by the name they have in an address.
const SETS = { all: ["", "", "#/todo", "For you"], cases: ["cases", "", "#/cases", "Questions"], conflicts: ["conflicts", "", "#/conflicts", "Conflicts"], deductions: ["deductions", "", "#/deductions", "Relationships"], leads: ["leads", "", "#/leads", "To look up"],
  "cases-all": ["cases", "trees=all", "#/cases/all", "Questions"], "conflicts-all": ["conflicts", "trees=all", "#/conflicts/all", "Conflicts"], "deductions-all": ["deductions", "about=everyone", "#/deductions/everyone", "Relationships"], "leads-all": ["leads", "trees=all", "#/leads/all", "To look up"] };
const PERSON = "person-"; // and the full ID of someone, for everything about them

export const setOf = (name) => name.startsWith(PERSON) ? ["", "", "#/todo/people", "the list"] : SETS[name] || SETS.all;
export const aboutPerson = (personId) => PERSON + personId;

export async function load(name) {
  const [page, more] = setOf(name);
  // Everything takes in what there is to look up, so that one run goes through all of it.
  const items = (await Promise.all((page ? [page] : ["", "leads"]).map((x) => api(`review?page=${x}&${more}`)))).flatMap((x) => x.items);
  return name.startsWith(PERSON) ? items.filter((x) => x.person.personId === name.slice(PERSON.length)) : items;
}

// The order and the filter, kept for the next visit -------------------------------------------

export const LEVELS = { strong: ["Strong", "good"], likely: ["Likely", ""], weak: ["Weak", "warn"], disagrees: ["Disagrees", "bad"] };
const RANK = Object.keys(LEVELS);
export const SORTS = [["easy", "Easiest first"], ["close", "Closest family first"], ["name", "By name"]];

export function view(change) {
  let held = {};
  try { held = JSON.parse(localStorage.getItem("review") || "{}"); } catch { /* starts afresh */ }
  const now = { sort: "easy", show: "all", ...held, ...change };
  if (change) localStorage.setItem("review", JSON.stringify(now));
  return now;
}

export function arrange(items, { sort, show } = view()) {
  const easy = (x) => (x.level ? RANK.indexOf(x.level) * 2 + (x.quick ? 0 : 1) : 0);
  const by = { easy: (a, b) => easy(a) - easy(b) || a.distance - b.distance, close: (a, b) => a.distance - b.distance || easy(a) - easy(b), name: (a, b) => a.person.name.localeCompare(b.person.name) || easy(a) - easy(b) };
  // Looking something up takes longest, so it comes after every decision.
  const last = (x) => x.page === "leads";
  return items.filter((x) => show === "all" || !x.level || x.level === show).sort((a, b) => last(a) - last(b) || (by[sort] || by.easy)(a, b));
}

// Where you are ---------------------------------------------------------------------------------

const run = { name: "", keys: [], skipped: new Set(), waiting: new Set(), left: "" };

export const forget = () => { run.name = ""; };
export const address = (name, key = "") => `#/review/${name}${key && "/" + key}`;

// Joins what waits now to the run that is under way, or starts a new one.
export function keepUp(name, items, key = "") {
  run.waiting = new Set(items.map((x) => x.key));
  run.left = "";
  if (run.name !== name || (key && run.waiting.has(key) && !run.keys.includes(key))) {
    let list = arrange(items);
    if (key && !list.some((x) => x.key === key)) list = arrange(items, { ...view(), show: "all" });
    Object.assign(run, { name, keys: list.map((x) => x.key), skipped: new Set() });
  } else {
    run.keys.push(...arrange(items).map((x) => x.key).filter((k) => !run.keys.includes(k)));
  }
  return run;
}

// The next one that waits and was not skipped, going round to the start after the last.
export function following(key = "") {
  const at = run.keys.indexOf(key);
  return [...run.keys.slice(at + 1), ...run.keys.slice(0, at + 1)].find((k) => k !== key && run.waiting.has(k) && !run.skipped.has(k));
}

// The one before it that still waits, whether or not it was skipped.
export const previous = (key) => run.keys.slice(0, Math.max(run.keys.indexOf(key), 0)).findLast((k) => run.waiting.has(k));

export const move = (key) => { location.hash = address(run.name, following(key) || "done"); };
export const skip = (key) => { run.skipped.add(key); move(key); };
export const again = () => { run.skipped.clear(); move(""); };

// The page with everything about a question. Deciding there goes on with the run it was opened from.
export const wholePage = (href, key, text) => h("a", { href, onclick: () => { run.left = href; run.leftKey = key; } }, text);

const redraw = () => window.dispatchEvent(new Event("redraw"));

// Says what was decided, with a way to take it back that leads to where it was decided. `made` is the server's answer, or a function that takes it back.
export function told(message, made) {
  const undo = typeof made === "function" ? made : undoing(made), here = location.hash;
  toast(message, undo && (async () => { await undo(); location.hash = here; }));
}

// For the pages that show a whole question: says what was decided, then goes on with the run or draws the page again.
export function settled(message, made) {
  told(message, made);
  if (run.left && run.left === location.hash) move(run.leftKey); else redraw();
}

// Keys ------------------------------------------------------------------------------------------

// A key presses the button that shows it, and only while that button can be seen.
document.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey || e.repeat || e.defaultPrevented) return;
  if (e.target.closest?.("input:not([type=checkbox]), textarea, select") || document.querySelector("dialog[open]")) return;
  const button = [...document.querySelectorAll("main [data-key], #toast.show [data-key]")].find((x) => x.dataset.key.split(" ").includes(e.key.toLowerCase()) && !x.disabled && !x.closest("[inert]") && x.checkVisibility());
  if (!button) return;
  e.preventDefault();
  button.click();
});
