import { artifacts } from "./artifacts.js";
import { bring } from "./paste.js";
import { cases, oneCase } from "./cases.js";
import { act, api, check, chooser, field, form, h, heading, linked, listing, menu, personFields, plural, toast, values, when } from "./core.js";
import { deck } from "./deck.js";
import { icon } from "./icons.js";
import { agentStatus, log } from "./log.js";
import { logs } from "./logs.js";
import { leads, settings, trail } from "./manage.js";
import { twins } from "./person-more.js";
import { person } from "./person.js";
import { report } from "./report.js";
import { results } from "./results.js";
import { conflicts, deductions } from "./review.js";
import { address, arrange, load } from "./run.js";
import { sources } from "./sources.js";
import { todo, underway } from "./todo.js";
import { drawTree } from "./tree.js";

const app = document.getElementById("app");
// The menu across the top. Review and Agent hold several pages, which show as a second row while one of them is open.
const NAV = [["home", "Home"], ["todo", "Review"], ["tree", "Tree"], ["people", "People"], ["artifacts", "Records"], ["log", "Agent"], ["settings", "Settings"]];
const PAGES = { todo: [["todo", "For you"], ["cases", "Questions"], ["conflicts", "Conflicts"], ["deductions", "Relationships"], ["leads", "To look up"], ["underway", "With the agent"]],
  log: [["log", "Activity"], ["trail", "History"], ["results", "Results"], ["sources", "Sources"], ["logs", "Logs"]] };
const SCREENS = { home, tree, trees, case: oneCase, cases, conflicts, deductions, leads, log, logs, artifacts, people, person, review: deck, trail, results, sources, settings, start, bring, report, todo, underway };
const UNDER = { person: "people", report: "tree", case: "cases", trees: "tree", start: "tree", bring: "artifacts" }; // which page a screen belongs to
let main, links, poll, picker, second, waiting = {}, drawing = 0;

function go(route) {
  if (location.hash === "#/" + route) draw(); else location.hash = "#/" + route;
}

async function boot() {
  clearInterval(poll);
  main = null;
  const state = await api("state");
  if (!state.has_login || !state.signed_in) return gate(state.has_login);
  shell();
  if (!state.tree) history.replaceState(null, "", "#/start");
  else if (!state.has_root) history.replaceState(null, "", `#/start/root/${state.tree.treeId}`);
  draw();
}

function gate(exists) {
  app.replaceChildren(h("div", { class: "gate" }, h("img", { src: "icon.svg", alt: "", width: 44, height: 44 }), h("h1", {}, exists ? "Genealogy agent" : "Set up your genealogy agent"),
    h("p", {}, exists ? "Sign in to continue." : "Choose a password. Anyone who can open this page will need it."),
    form({ class: "stack" }, async (el) => {
      await api(exists ? "login" : "setup", { method: "POST", json: values(el) });
      await boot();
    }, field("Password", "password", { type: "password", required: true, minLength: 8, autofocus: true,
      autocomplete: exists ? "current-password" : "new-password", hint: exists ? "" : "At least 8 characters." }),
    h("button", { type: "submit", class: "main" }, exists ? "Sign in" : "Create login"))));
}

function shell() {
  links = {};
  main = h("main", { id: "main", tabIndex: -1 });
  second = h("div", {});
  const bar = h("header", { class: "bar" }, h("div", { class: "bar-row" }, h("a", { class: "brand", href: "#/home" }, h("img", { src: "icon.svg", alt: "", width: 30, height: 30 }), "Genealogy agent"),
    h("nav", { class: "nav", "aria-label": "Main" }, NAV.map(([id, name]) => links[id] = h("a", { href: "#/" + id }, name))),
    h("div", { class: "bar-end" }, picker = h("div", { class: "picker" }), agentStatus(), h("a", { class: "button main", href: "#/artifacts/add" }, "Add a record"))), second);
  app.replaceChildren(h("a", { class: "skip", href: "#main", onclick: (e) => { e.preventDefault(); main.focus(); } }, "Skip to the page"), h("div", { class: "shell" }, bar, main));
  pick();
  poll = setInterval(badges, 15000);
}

// The page that a screen belongs to, which is what the menu marks as open.
function page() {
  const [name, set = ""] = location.hash.replace(/^#\/?/, "").split("/"), screen = SCREENS[name] ? name : "home";
  if (screen === "review") return PAGES.todo.find(([id]) => id === set.replace("-all", ""))?.[0] || "todo";
  return UNDER[screen] || screen;
}

// The second row: the pages of the section that is open, each with what waits there. Answers with the section.
function secondRow(here) {
  const [section, pages] = Object.entries(PAGES).find(([, list]) => list.some(([id]) => id === here)) || [];
  second.replaceChildren(...pages ? [h("nav", { class: "second", "aria-label": NAV.find(([id]) => id === section)[1] }, pages.map(([id, name]) =>
    h("a", { href: "#/" + id, "aria-current": id === here ? "page" : null, class: id === "underway" ? "apart" : "" }, section === "todo" && id in waiting ? `${name} (${waiting[id]})` : name)))] : []);
  // On a narrow screen the row scrolls sideways, so the open page is brought into sight.
  const row = second.firstChild, open = row?.querySelector("[aria-current]");
  if (open) row.scrollLeft = open.offsetLeft - 40;
  return section || here;
}

// The active tree is the one being researched. Choosing another here moves the research to it.
async function pick() {
  const all = await api("trees");
  picker.replaceChildren(all.length ? h("select", { "aria-label": "Active tree", title: "The tree being researched", onchange: async (e) => {
    if (e.target.value === "manage") { go("trees"); return pick(); }
    try {
      await api("tree/" + e.target.value, { method: "PATCH", json: { active: true } });
      toast("The agent now works on this tree.");
      if (location.hash.startsWith("#/tree/")) go("tree"); else draw();
    } catch (error) { toast(error.message); }
    pick();
  } }, all.map((t) => h("option", { value: t.treeId, selected: Boolean(t.active) }, t.name)), h("option", { value: "manage" }, "Manage trees…")) : h("a", { href: "#/start" }, "Start a tree"));
}

async function badges(data) {
  if (document.hidden) return;
  let info = data;
  try { info ||= await api("counts"); } catch { return; }
  if (!links) return;
  const w = info.waiting;
  waiting = { cases: w.claims + w.doubts + w.answers, conflicts: w.conflicts, deductions: w.deductions, leads: w.requests + w.leads };
  waiting.todo = Object.values(waiting).reduce((a, b) => a + b, 0) - w.twice;
  for (const [id, n] of [["todo", waiting.todo], ["artifacts", w.readings + w.failed]]) {
    links[id].querySelector(".count")?.remove();
    if (n) links[id].append(h("span", { class: "count", "aria-label": `${n} waiting` }, String(n)));
  }
  // Left alone while the keyboard is on it, because drawing it again would take the focus away.
  if (second.firstChild && !second.contains(document.activeElement)) secondRow(page());
}

async function draw() {
  if (!main) return;
  const mine = ++drawing;
  const [name, ...rest] = location.hash.replace(/^#\/?/, "").split("/");
  const screen = SCREENS[name] ? name : "home";
  const section = secondRow(page());
  for (const [id, a] of Object.entries(links)) if (id === section) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  let content;
  try {
    content = await SCREENS[screen](...rest.map(decodeURIComponent));
  } catch (error) {
    if (error.status === 401) return;
    content = [h("h1", {}, "This did not load"), h("p", { class: "error" }, error.message), act("Try again", draw)];
  }
  if (mine !== drawing) return; // the user has moved on
  main.className = screen === "tree" ? "wide-main" : "";
  main.replaceChildren(...[content].flat(Infinity).filter(Boolean));
  document.title = `${main.querySelector("h1")?.textContent || "Genealogy agent"} · Genealogy agent`;
  badges();
}

// Home -----------------------------------------------------------------------------------

// One small chart of everyone looked for: the starting person at the foot, and twice as many places in each row above.
function pedigree(chart) {
  const rows = [];
  for (const x of chart) (rows[Math.floor(Math.log2(x.number))] ||= []).push(x);
  return h("div", { class: "pedigree", role: "group", "aria-label": "Ancestors by generation" }, rows.reverse().map((row) => h("div", { class: "pedigree-row" }, row.map((x) => {
    const role = x.number === 1 ? "" : x.number % 2 ? "Mother" : "Father";
    const look = x.number === 1 ? "root" : x.state === "missing" ? "missing" : x.claimed ? "claim" : x.state === "settled" ? "justified" : "unproven";
    const says = [x.name || `${role} not known yet`, { claim: "suggested", unproven: "still looking for proof" }[look]].filter(Boolean).join(", ");
    const href = x.personId ? `#/person/${x.personId}` : x.childId ? `#/case/${x.childId}` : null;
    const text = row.length <= 4 && x.name ? h("span", {}, x.number === 1 ? x.name : x.name.split(" ")[0]) : null;
    return href ? h("a", { class: `place ${look}`, href, title: says, "aria-label": says }, text) : h("span", { class: `place ${look}` });
  }))));
}

// The four kinds of decision, one box each, with the first that waits as an example.
async function boxes(w) {
  const [items, lookups] = await Promise.all([load("all"), w.requests || w.leads ? api("leads?trees=active") : []]);
  const first = (page) => arrange(items, { sort: "easy", show: "all" }).find((x) => x.page === page)?.title;
  const look = lookups.find((p) => p.prepared || p.open);
  const box = (sign, title, n, about, example) => h("section", { class: "box" }, h("header", {}, icon(sign), h("h3", {}, title), h("span", { class: "box-count" }, String(n))),
    h("div", { class: "box-body" }, h("p", { class: "soft" }, about), h("p", { class: n ? "box-example" : "soft box-example" }, n ? example : "Nothing is waiting."), h("a", { class: "button", href: "#/" + sign, "aria-label": `Open ${title}` }, "Open")));
  return [
    box("cases", "Questions", w.claims + w.doubts + w.answers, "The agent found an answer and needs your yes or no.", first("cases")),
    box("conflicts", "Conflicts", w.conflicts, "Two sources disagree. Choose the one that is right.", first("conflicts") || "Records name different parents."),
    box("deductions", "Relationships", w.deductions, "Worked out from people already in your tree. Check that each is right.", first("deductions")),
    box("leads", "To look up", w.requests + w.leads, "Records on sites the agent cannot search. Look them up yourself.", look && `${plural(look.prepared + look.open, "record")} for ${look.name || "someone without a name"}`),
  ];
}

async function home() {
  let info = await api("home"), known = "", told = "";
  const top = h("div", {}), notes = h("div", { class: "notes" }), decide = h("div", { class: "boxes" }), also = h("div", { class: "also" }), latest = h("section", { class: "block" }), foot = h("div", { class: "columns" });
  const show = async (d) => {
    const w = d.waiting, mark = JSON.stringify([w, d.tree?.id]);
    // Drawn again only when something has changed, so that nothing moves under the pointer.
    if (told !== JSON.stringify(d)) {
      told = JSON.stringify(d);
      top.replaceChildren(heading(d.tree?.name || "Your family", { about: d.total ? h("p", {}, `${d.total - d.slots.missing} of ${d.total} ancestors found so far.`) : null, actions: h("a", { class: "button", href: "#/tree" }, "Open the tree") }));
      notes.replaceChildren(...d.alarms.length ? [h("div", { class: "note" }, d.alarms.map((text) => h("p", {}, linked(text))), act("Try failed work again now", async () => { await api("agent/retry", { method: "POST" }); toast("Everything that was set aside will be tried again."); }))] : [], ...d.warnings.concat(d.blockers.filter((x) => !d.alarms.some((a) => a.includes(x)))).map((text) => h("p", { class: "note" }, linked(text))));
      also.replaceChildren(...[
        w.readings && h("a", { href: "#/artifacts/check" }, `Check what the agent read in ${plural(w.readings, "record")}`),
        w.failed && h("a", { href: "#/artifacts/failed" }, `${plural(w.failed, "record")} could not be read`),
        d.queue && h("a", { href: "#/artifacts/waiting" }, `${plural(d.queue, "record")} waiting to be read`),
      ].filter(Boolean));
      latest.replaceChildren(h("div", { class: "row between" }, h("h2", {}, "What the agent did"), h("a", { href: "#/trail" }, "See all of it")),
        d.recent.length ? h("div", { class: "listing scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ["When", "What", "Person"].map((t) => h("th", { scope: "col" }, t)))), h("tbody", {}, d.recent.slice(0, 6).map((e) =>
          h("tr", {}, h("td", { class: "soft keep" }, when(e.at)), h("td", {}, e.message), h("td", {}, e.person ? h("a", { href: `#/person/${e.personId}` }, e.person) : null))))))
          : h("p", { class: "soft" }, "Research starts within a few seconds of choosing a starting person."));
      foot.replaceChildren(d.chart.length ? h("section", {}, h("h2", {}, "Ancestors so far"), pedigree(d.chart),
        h("p", { class: "soft small gap" }, `Of ${d.total} places, ${d.slots.settled} known, ${d.slots.open} still to be settled and ${d.slots.missing} unknown.`)) : "",
      h("section", {}, h("h2", {}, "Last 7 days"), h("dl", { class: "tally" }, [["Searches", d.week.searches], ["Records found", d.week.records], ["Records read", d.week.readings], ["Wrong matches turned away", d.week.ruled_out],
        ["Answers given", d.week.rulings], ["Approved by you", d.week.approved]].map(([name, n]) => h("div", {}, h("dt", {}, name), h("dd", {}, n)))),
      d.digest ? h("p", { class: "gap" }, d.digest.proven_count ? `Last week the parents of ${plural(d.digest.proven_count, "person", "people")} became well supported. ` : "", h("a", { href: "#/results" }, "Read the weekly summary")) : null,
      h("p", { class: "soft small gap" }, `Hosted models this month: $${d.spent.toFixed(2)}` + (d.limit ? ` of $${d.limit.toFixed(2)}` : ", no limit set"))));
    }
    // The examples take more working out, so they are asked for again only when the counts have changed.
    if (mark !== known) {
      const made = await boxes(w);
      known = mark;
      decide.replaceChildren(...made);
    }
  };
  await show(info);
  const asked = h("div", {});
  question(asked).catch((error) => toast(error.message));
  const body = h("div", {}, h("section", { class: "block" }, h("div", { class: "row between home-waiting" }, h("h2", {}, "Waiting for you"), h("a", { class: "button main", href: address("all") }, "Review one at a time")), decide, also), asked, latest, foot);
  const refresh = setInterval(async () => {
    if (!body.isConnected) return clearInterval(refresh);
    if (document.hidden || body.contains(document.activeElement)) return;
    try { info = await api("home"); await show(info); badges(info); } catch { /* the next try may work */ }
  }, 5000);
  return [top, notes, body];
}

// The one question for the family that would help the research most.
async function question(box) {
  const show = ({ question: q }) => {
    if (!q) return box.replaceChildren();
    const send = async (json) => { await api("person/" + q.personId, { method: "PATCH", json }); toast("Saved. The research goes on with it."); show(await api("ask")); };
    const skip = act("I don’t know", async () => show(await api("ask/skip", { method: "POST", json: { key: q.key } })));
    const typed = (...fields) => form({ class: "stack" }, async (el) => {
      const given = Object.fromEntries(Object.entries(values(el)).filter(([, x]) => x));
      if (!Object.keys(given).length) throw new Error("Fill in what you know, or choose “I don’t know”.");
      await send(given);
    }, h("div", { class: "fields" }, fields), h("div", { class: "row" }, h("button", { type: "submit" }, "Save"), skip));
    box.replaceChildren(h("section", { class: "sheet" }, h("h2", {}, q.text), h("p", { class: "soft" }, q.why, " ", h("a", { href: `#/case/${q.personId}` }, "See the question")),
      q.kind === "died" ? [typed(field("Date of death, if you know it", "death_date", { placeholder: "about 1950" })),
        h("div", { class: "row gap" }, act("Yes, but I don’t know when", () => send({ living: "no" })), act("No, still living", () => send({ living: "yes" })))]
        : q.kind === "maiden" ? typed(field("Maiden name", "surname"))
          : typed(field("Born", "birth_date", { placeholder: "about 1870" }), field("Birthplace", "birth_place", { placeholder: "County, state or country" }))));
  };
  show(await api("ask"));
}

// Starting out ---------------------------------------------------------------------------

async function start(step, tid) {
  if (step === "root") return chooseRoot(tid);
  const state = await api("state");
  const done = (tree) => { toast(`Research on this tree has started.`); pick(); go(state.has_model ? "tree/" + tree.treeId : "settings"); };
  const name = () => field("Name of the tree", "name", { placeholder: "Hawthorne family", hint: "Left empty, it is named after the starting person." });
  const known = h("div", {});
  const create = async (json) => done(await api("trees", { method: "POST", json }));
  return [heading(state.tree ? "Start another tree" : "Who should the research start with?"),
    h("div", { class: "steps" },
      h("p", {}, "The agent works upwards from the starting person, one set of parents at a time. People and records are shared by all your trees, so nothing already gathered is gathered twice."),
      state.tree && h("p", { class: "note" }, "The new tree becomes the active one, so the research moves to it. You can switch back at any time."),
      h("section", { class: "sheet" }, h("h2", {}, "Enter a person"), form({ class: "stack" }, async (el) => {
        const { name: label, ...person } = values(el);
        const alike = await api("people/alike?" + new URLSearchParams({ given: person.given, surname: person.surname, birth_date: person.birth_date }));
        if (!alike.length) return create({ name: label, person });
        known.replaceChildren(h("div", { class: "note" }, h("p", {}, "Someone like this is already here. Is it the same person?"),
          alike.map((p) => act(`Yes, ${p.name} ${p.life}`, () => create({ name: label, person_id: p.id }))), " ",
          act("No, add someone new", () => create({ name: label, person }))));
      }, name(), personFields(), known, h("button", { type: "submit", class: "main" }, "Start here"))),
      state.people ? h("section", { class: "sheet" }, h("h2", {}, "Start with someone already here"), chooser((p) => create({ person_id: p.id }))) : null,
      h("section", { class: "sheet" }, h("h2", {}, "Import a family file"),
        h("p", { class: "soft" }, "Export a GEDCOM (.ged) file from Ancestry, FamilySearch, MyHeritage or your family tree program. " +
          "What it says is taken as known. The agent looks for what is missing. To bring photos along, put the file and the photos in one zip."),
        form({ class: "stack" }, async (el) => {
          const data = new FormData();
          data.append("file", el.elements.file.files[0]);
          const result = await api("trees/import", { method: "POST", form: data });
          pick();
          main.replaceChildren(...(await chooseRoot(result.treeId, result)).filter(Boolean));
        }, h("label", {}, "Family file", h("div", {}, h("input", { type: "file", name: "file", accept: ".ged,.gedcom,.zip", required: true }))),
        h("button", { type: "submit" }, "Import"))),
      h("section", { class: "sheet" }, h("h2", {}, "Try it with the Kennedy family"),
        h("p", { class: "soft" }, "Loads John F. Kennedy and his parents. The agent then looks for his grandparents."),
        act("Load the sample", async () => done(await api("trees/sample", { method: "POST" })))))];
}

function chooseRoot(tid, result) {
  return [heading("Choose the starting person"),
    result && h("p", {}, `${plural(result.people, "person", "people")} imported.` + (result.reused ? ` ${result.reused} of them were already here, so they were linked rather than added again.` : "") + (result.photos ? ` ${plural(result.photos, "photo")} came along.` : "")),
    result?.warnings.length ? h("details", { class: "block" }, h("summary", {}, "What to know about this file"),
      h("ul", {}, result.warnings.map((w) => h("li", {}, w)))) : null,
    h("section", { class: "sheet" }, chooser(async (p) => {
      await api("tree/" + tid, { method: "PATCH", json: { root_id: p.id } });
      go("tree/" + tid);
    }, result?.first))];
}

// Trees ----------------------------------------------------------------------------------

async function tree(tid, personId) {
  if (!tid) {
    const state = await api("state");
    if (!state.tree) return start();
    if (!state.has_root) return chooseRoot(state.tree.treeId);
    tid = state.tree.treeId;
  }
  return drawTree(tid, personId);
}

async function trees() {
  const all = await api("trees");
  const change = async (t, json) => { await api("tree/" + t.treeId, { method: "PATCH", json }); pick(); draw(); };
  return [heading("Trees", { actions: h("a", { class: "button main", href: "#/start" }, "Start a tree"),
    about: h("p", {}, "The agent researches the active tree. The others keep everything they have and wait.") }),
    all.map((t) => h("section", { class: "sheet" },
      h("div", { class: "row between" }, h("h2", {}, h("a", { href: "#/tree/" + t.treeId }, t.name)), t.active ? h("span", { class: "tag good" }, "Active") : act("Make active", () => change(t, { active: true }))),
      h("p", { class: "soft" }, t.root ? `Starts with ${t.root}. ${plural(t.people, "person", "people")}. ${t.slots.settled} ancestors known, ${t.slots.open} still to be settled, ${t.slots.missing} unknown.` : "No starting person yet."),
      h("div", { class: "row" }, h("a", { class: "button", href: t.root ? "#/tree/" + t.treeId : `#/start/root/${t.treeId}` }, t.root ? "View" : "Choose the starting person"),
        menu("More", t.root && h("a", { class: "button", href: `#/start/root/${t.treeId}` }, "Change the starting person"), act("Rename", async () => { const name = prompt("Name of the tree", t.name); if (name?.trim()) await change(t, { name }); }),
        act("Delete", async () => {
          if (!confirm(`Delete ${t.name}? Its people and records stay under People and Records.`)) return;
          await api("tree/" + t.treeId, { method: "DELETE" });
          pick();
          draw();
        }, { class: "danger" }))),
      t.root && h("details", { class: "gap" }, h("summary", {}, "Export or print"), exportForm(t.treeId)))),
    all.length ? null : h("p", { class: "soft" }, "No trees yet.")];
}

function exportForm(tid) {
  const link = h("a", { class: "button" }, "Export");
  const box = h("div", { class: "stack gap" });
  const update = () => {
    const v = Object.fromEntries([...box.querySelectorAll("input")].map((i) => [i.name, i.checked]));
    link.href = `/api/export?provisional=${v.provisional}&living=${v.living}&tree_id=${tid}`;
  };
  box.append(h("p", { class: "soft" }, "Saves a GEDCOM file that other family tree programs open."),
    check("Include people you have not approved yet", "provisional", false, update),
    check("Include details of people who may be living", "living", false, update), h("div", { class: "row" }, link, h("a", { class: "button", href: `#/report/${tid}` }, "Family report")),
    h("p", { class: "soft small" }, "The family report is a page with every ancestor, their photo and numbered sources, to print or save as a PDF."));
  update();
  return box;
}

// People ---------------------------------------------------------------------------------

async function people() {
  const list = h("div", {});
  const search = async (q) => {
    const found = await api("people?q=" + encodeURIComponent(q));
    if (!found.people.length) return list.replaceChildren(h("p", { class: "soft" }, q ? "No one by that name." : "No one yet."));
    list.replaceChildren(listing(["Name", "Tree", "Records"], found.people.map((p) => ({ href: `#/person/${p.personId}`, title: p.name || "No name", about: p.life || "Dates unknown",
      cells: [[p.trees.join(", ") || h("span", { class: "soft" }, "In no tree"), p.status === "provisional" && h("div", {}, h("span", { class: "tag warn" }, "Suggested"))], p.artifacts] })), { label: "People" }),
    found.people.length < found.total && !q ? h("p", { class: "soft gap" }, `Showing ${found.people.length} of ${found.total}. Search to find others.`) : "");
  };
  const [same] = await Promise.all([twins(), search("")]);
  return [heading("People", { about: h("p", {}, "Everyone gathered so far, for every tree.") }), same,
    h("div", { class: "find" }, field("Search by name", "q", { type: "search", oninput: (e) => search(e.target.value).catch((x) => toast(x.message)) })), list];
}

window.addEventListener("hashchange", () => { draw(); window.scrollTo(0, 0); });
window.addEventListener("signed-out", () => { if (main) boot(); });
window.addEventListener("redraw", draw);
window.addEventListener("trees-changed", pick);
boot().catch((error) => app.replaceChildren(h("div", { class: "gate" }, h("p", { class: "error" }, error.message),
  act("Try again", () => location.reload()))));
