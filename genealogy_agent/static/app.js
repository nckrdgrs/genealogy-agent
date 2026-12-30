import { artifacts } from "./artifacts.js";
import { bring } from "./paste.js";
import { asks, cases, oneCase } from "./cases.js";
import { act, api, check, chooser, field, form, h, heading, KIN, linked, listing, menu, meta, personFields, plural, strength, toast, values, when } from "./core.js";
import { icon } from "./icons.js";
import { agentStatus, log } from "./log.js";
import { leads, settings, sources, trail } from "./manage.js";
import { questionsOf, waitingFor } from "./questions.js";
import { results } from "./results.js";
import { conflicts, deductions, estimate } from "./review.js";
import { drawTree } from "./tree.js";
import { thumb } from "./tree-person.js";

const app = document.getElementById("app");
// The menu across the top. Review and Agent hold several pages, which show as a second row while one of them is open.
const NAV = [["home", "Home"], ["cases", "Review"], ["tree", "Tree"], ["people", "People"], ["artifacts", "Records"], ["log", "Agent"], ["settings", "Settings"]];
const PAGES = { cases: [["cases", "Questions"], ["conflicts", "Conflicts"], ["deductions", "Relationships"], ["leads", "To look up"]],
  log: [["log", "Activity"], ["trail", "History"], ["results", "Results"], ["sources", "Sources"]] };
const SCREENS = { home, tree, trees, case: oneCase, cases, conflicts, deductions, leads, log, artifacts, people, person, trail, results, sources, settings, start, bring };
const UNDER = { person: "people", case: "cases", trees: "tree", start: "tree", bring: "artifacts" }; // which page a screen belongs to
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
  else if (!state.has_root) history.replaceState(null, "", `#/start/root/${state.tree.id}`);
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
  const name = location.hash.replace(/^#\/?/, "").split("/")[0], screen = SCREENS[name] ? name : "home";
  return UNDER[screen] || screen;
}

// The second row: the pages of the section that is open, each with what waits there. Answers with the section.
function secondRow(here) {
  const [section, pages] = Object.entries(PAGES).find(([, list]) => list.some(([id]) => id === here)) || [];
  second.replaceChildren(...pages ? [h("nav", { class: "second", "aria-label": NAV.find(([id]) => id === section)[1] }, pages.map(([id, name]) =>
    h("a", { href: "#/" + id, "aria-current": id === here ? "page" : null }, section === "cases" && id in waiting ? `${name} (${waiting[id]})` : name)))] : []);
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
  } }, all.map((t) => h("option", { value: t.id, selected: Boolean(t.active) }, t.name)), h("option", { value: "manage" }, "Manage trees…")) : h("a", { href: "#/start" }, "Start a tree"));
}

async function badges(data) {
  if (document.hidden) return;
  let info = data;
  try { info ||= await api("home"); } catch { return; }
  if (!links) return;
  const w = info.waiting;
  waiting = { cases: w.claims + w.doubts + w.answers, conflicts: w.conflicts, deductions: w.deductions, leads: w.requests + w.leads };
  for (const [id, n] of [["cases", Object.values(waiting).reduce((a, b) => a + b, 0)], ["artifacts", w.readings + w.failed]]) {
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
    const look = x.number === 1 ? "root" : x.state === "missing" ? "missing" : x.claimed ? "claim" : x.state === "proven" ? "justified" : "unproven";
    const says = [x.name || `${role} not known yet`, { claim: "suggested", justified: "well supported", unproven: "not proven yet" }[look]].filter(Boolean).join(", ");
    const href = x.personId ? `#/person/${x.personId}` : x.child_id ? `#/case/${x.child_id}` : null;
    const text = row.length <= 4 && x.name ? h("span", {}, x.number === 1 ? x.name : x.name.split(" ")[0]) : null;
    return href ? h("a", { class: `place ${look}`, href, title: says, "aria-label": says }, text) : h("span", { class: `place ${look}` });
  }))));
}

// The four kinds of decision, one box each, with the first that waits as an example.
async function boxes(w) {
  const [claims, answers, disputes, conclusions, lookups] = await Promise.all([w.claims || w.doubts ? api("cases?trees=active") : [], w.answers ? api("questions?trees=active") : [], w.conflicts ? api("conflicts?trees=active") : { conflicts: [] },
    w.deductions ? api("deductions?about=start&limit=1") : { waiting: [] }, w.requests || w.leads ? api("leads?trees=active") : []]);
  const parents = claims.find((c) => c.pending || c.doubted), look = lookups.find((p) => p.prepared || p.open);
  const box = (sign, title, n, about, example) => h("section", { class: "box" }, h("header", {}, icon(sign), h("h3", {}, title), h("span", { class: "box-count" }, String(n))),
    h("div", { class: "box-body" }, h("p", { class: "soft" }, about), h("p", { class: n ? "box-example" : "soft box-example" }, n ? example : "Nothing is waiting."), h("a", { class: "button", href: "#/" + sign, "aria-label": `Open ${title}` }, "Open")));
  return [
    box("cases", "Questions", w.claims + w.doubts + w.answers, "The agent found an answer and needs your yes or no.", parents ? asks(parents) : waitingFor(answers)[0]?.title),
    box("conflicts", "Conflicts", w.conflicts, "Two sources disagree. Choose the one that is right.", disputes.conflicts[0]?.title),
    box("deductions", "Relationships", w.deductions, "Worked out from people already in your tree. Check that each is right.", conclusions.waiting[0] && `${conclusions.waiting[0].text}.`),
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
        h("p", { class: "soft small gap" }, `Of ${d.total} places, ${d.slots.proven} well supported, ${d.slots.unproven} not proven yet and ${d.slots.missing} unknown.`)) : "",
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
  const body = h("div", {}, h("section", { class: "block" }, h("h2", {}, "Waiting for you"), decide, also), asked, latest, foot);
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
    const send = async (json) => { await api("person/" + q.person_id, { method: "PATCH", json }); toast("Saved. The research goes on with it."); show(await api("ask")); };
    const skip = act("I don’t know", async () => show(await api("ask/skip", { method: "POST", json: { key: q.key } })));
    const typed = (...fields) => form({ class: "stack" }, async (el) => {
      const given = Object.fromEntries(Object.entries(values(el)).filter(([, x]) => x));
      if (!Object.keys(given).length) throw new Error("Fill in what you know, or choose “I don’t know”.");
      await send(given);
    }, h("div", { class: "fields" }, fields), h("div", { class: "row" }, h("button", { type: "submit" }, "Save"), skip));
    box.replaceChildren(h("section", { class: "sheet" }, h("h2", {}, q.text), h("p", { class: "soft" }, q.why, " ", h("a", { href: `#/case/${q.person_id}` }, "See the question")),
      q.kind === "died" ? [typed(field("Date of death, if you know it", "death_date", { placeholder: "about 1950" })),
        h("div", { class: "row gap" }, act("Yes, but I don’t know when", () => send({ living: "no" })), act("No, still living", () => send({ living: "yes" })))]
        : q.kind === "maiden" ? typed(field("Maiden name", "surname"))
          : typed(field("Born", "birth_date", { placeholder: "about 1870" }), field("Birthplace", "birth_place", { placeholder: "County, state or country" }))));
  };
  show(await api("ask"));
}

// Starting out ---------------------------------------------------------------------------

async function start(step, tid) {
  if (step === "root") return chooseRoot(Number(tid));
  const state = await api("state");
  const done = (tree) => { toast(`Research on this tree has started.`); pick(); go(state.has_model ? "tree/" + tree.id : "settings"); };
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
          "Everything in it starts out as not proven yet."),
        form({ class: "stack" }, async (el) => {
          const data = new FormData();
          data.append("file", el.elements.file.files[0]);
          const result = await api("trees/import", { method: "POST", form: data });
          pick();
          main.replaceChildren(...(await chooseRoot(result.id, result)).filter(Boolean));
        }, h("label", {}, "Family file", h("div", {}, h("input", { type: "file", name: "file", accept: ".ged,.gedcom", required: true }))),
        h("button", { type: "submit" }, "Import"))),
      h("section", { class: "sheet" }, h("h2", {}, "Try it with the Kennedy family"),
        h("p", { class: "soft" }, "Loads John F. Kennedy and his parents. The agent then looks for his grandparents."),
        act("Load the sample", async () => done(await api("trees/sample", { method: "POST" })))))];
}

function chooseRoot(tid, result) {
  return [heading("Choose the starting person"),
    result && h("p", {}, `${plural(result.people, "person", "people")} imported.` + (result.reused ? ` ${result.reused} of them were already here, so they were linked rather than added again.` : "")),
    result?.warnings.length ? h("details", { class: "block" }, h("summary", {}, "Some parts of the file were left out"),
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
    if (!state.has_root) return chooseRoot(state.tree.id);
    tid = state.tree.id;
  }
  return drawTree(Number(tid), Number(personId) || 0);
}

async function trees() {
  const all = await api("trees");
  const change = async (t, json) => { await api("tree/" + t.id, { method: "PATCH", json }); pick(); draw(); };
  return [heading("Trees", { actions: h("a", { class: "button main", href: "#/start" }, "Start a tree"),
    about: h("p", {}, "The agent researches the active tree. The others keep everything they have and wait.") }),
    all.map((t) => h("section", { class: "sheet" },
      h("div", { class: "row between" }, h("h2", {}, h("a", { href: "#/tree/" + t.id }, t.name)), t.active ? h("span", { class: "tag good" }, "Active") : act("Make active", () => change(t, { active: true }))),
      h("p", { class: "soft" }, t.root ? `Starts with ${t.root}. ${plural(t.people, "person", "people")}. ${t.slots.proven} ancestors well supported, ${t.slots.unproven} not proven yet, ${t.slots.missing} unknown.` : "No starting person yet."),
      h("div", { class: "row" }, h("a", { class: "button", href: t.root ? "#/tree/" + t.id : `#/start/root/${t.id}` }, t.root ? "View" : "Choose the starting person"),
        menu("More", t.root && h("a", { class: "button", href: `#/start/root/${t.id}` }, "Change the starting person"), act("Rename", async () => { const name = prompt("Name of the tree", t.name); if (name?.trim()) await change(t, { name }); }),
        act("Delete", async () => {
          if (!confirm(`Delete ${t.name}? Its people and records stay under People and Records.`)) return;
          await api("tree/" + t.id, { method: "DELETE" });
          pick();
          draw();
        }, { class: "danger" }))),
      t.root && h("details", { class: "gap" }, h("summary", {}, "Export"), exportForm(t.id)))),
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
    check("Include details of people who may be living", "living", false, update), link);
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
  await search("");
  return [heading("People", { about: h("p", {}, "Everyone gathered so far, for every tree.") }),
    h("div", { class: "find" }, field("Search by name", "q", { type: "search", oninput: (e) => search(e.target.value).catch((x) => toast(x.message)) })), list];
}

const FACTS = ["birth", "baptism", "death", "burial", "residence", "occupation", "immigration", "naturalization", "military", "probate"];

async function person(key) {
  const p = await api("person/" + encodeURIComponent(key));
  const id = p.id, asked = await questionsOf(id);
  // A link from before personIds were used in addresses still opens, and the address is put right.
  if (key !== p.personId && location.hash === "#/person/" + key) history.replaceState(null, "", "#/person/" + p.personId);
  const cap = (s) => s[0].toUpperCase() + s.slice(1);
  const parentRow = (role) => {
    const k = p.parents.find((x) => x.role === role);
    if (k) {
      return h("li", { class: "row between" }, h("span", {}, h("span", { class: "soft small block" }, cap(role)), h("a", { href: `#/person/${k.personId}` }, k.name),
        h("span", { class: "block" }, k.status === "provisional" ? h("span", { class: "tag warn" }, "Suggested") : strength(k.strength) || h("span", { class: "tag" }, "Not proven yet"))),
      k.status === "provisional" ? h("a", { href: `#/case/${id}` }, "Review") : act("Remove", async () => {
        if (!confirm(`Remove ${k.name} as the ${role}? You can undo this in History.`)) return;
        await api("link/" + k.id, { method: "DELETE" });
        draw();
      }, { class: "link quiet", "aria-label": `Remove the link to ${k.name}` }));
    }
    return h("li", {}, h("details", {}, h("summary", {}, `Add the ${role} yourself`),
      form({ class: "stack gap" }, async (el) => {
        await api(`person/${id}/parent`, { method: "POST", json: { ...values(el), role } });
        draw();
      }, personFields({}, "parent"), h("button", { type: "submit" }, `Add ${role}`))));
  };
  const details = h("details", {}, h("summary", {}, "Edit details"), form({ class: "stack gap" }, async (el) => {
    await api("person/" + id, { method: "PATCH", json: values(el) });
    toast("Saved.");
    draw();
  }, h("div", { class: "fields" }, field("First and middle names", "given", { value: p.given }), field("Surname at birth", "surname", { value: p.surname }),
    field("Sex", "sex", { value: p.sex, options: [["", "Not given"], ["M", "Male"], ["F", "Female"]] }),
    field("Living", "living", { value: p.living, options: [["unknown", "Not sure"], ["yes", "Yes"], ["no", "No, has died"]] }),
    field("Notes", "notes", { type: "textarea", wide: true, value: p.notes })),
  h("button", { type: "submit" }, "Save")));
  const relation = (what, who, extra, remove) => h("li", { class: "row between" }, h("span", {}, h("span", { class: "soft small block" }, what), h("a", { href: `#/person/${who.personId}` }, who.name), extra), remove);
  return [heading(p.name, { back: ["#/people", "People"], about: meta([p.life, p.is_root && "Starting person",
    p.off_limits ? "May be living, so not searched for online" : p.maybe_living && "May be living. You allowed research"], { class: "soft" }),
  actions: [h("a", { class: "button main", href: `#/case/${id}` }, p.claims ? "Review the suggested parents" : "Questions about them"),
    p.trees.length ? h("a", { class: "button", href: `#/tree/${p.trees[0].id}/${id}` }, "See in the tree") : null,
    menu("More", h("a", { class: "button", href: `#/leads/person/${id}` }, "To look up"), h("a", { class: "button", href: `#/artifacts/paste/person/${id}` }, "Paste a link or record"),
      p.trees.slice(1).map((t) => h("a", { class: "button", href: `#/tree/${t.id}/${id}` }, `See in ${t.name}`)),
      act("Start a tree from here", async () => { const t = await api("trees", { method: "POST", json: { person_id: p.id } }); pick(); go("tree/" + t.id); }),
      act("Delete", async () => {
        if (!confirm(`Delete ${p.name} from every tree? You can undo this in History.`)) return;
        await api("person/" + id, { method: "DELETE" });
        go("people");
      }, { class: "danger" }))] }),
  p.maybe_living && h("section", { class: "sheet" }, h("h2", {}, "Research on someone who may be living"),
    h("p", {}, p.off_limits ? "This person is not known to have died, so the agent leaves them out of every search."
      : p.living === "yes" ? "You allowed this. The agent searches for them in the sources that can hold a record of someone living. Graves, death records, obituaries and wills are left out."
        : "You allowed this. The agent searches for them as it does for someone who has died, graves and death records included, because you have not said whether they are living."),
    !p.off_limits && p.living === "unknown" && h("div", { class: "row gap" }, act("They are living", async () => {
      await api("person/" + id, { method: "PATCH", json: { living: "yes" } });
      toast("Saved. Graves and death records are left out from now on.");
      draw();
    })),
    h("p", { class: "soft small" }, "Their name, years and places go to those sources. What is found is kept from hosted models unless you change that in Settings, so it waits for a local model."),
    check("Research this person anyway", "research_living", !p.off_limits, async (e) => {
      const on = e.target.checked;
      try {
        await api("person/" + id, { method: "PATCH", json: { research_living: on } });
        toast(on ? "The agent may now research this person." : "Searches for this person have stopped.");
      } catch (error) { toast(error.message); }
      draw();
    })),
  p.research?.reason && h("p", { class: "note" }, p.research.reason),
  h("div", { class: "with-side" }, h("div", { class: "stack-wide" },
    h("section", {}, h("h2", {}, "Facts"),
      p.facts.length ? h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ["Fact", "Date", "Place or detail", "Source", ""].map((t) => h("th", {}, t)))),
        h("tbody", {}, p.facts.map((f) => h("tr", { class: f.set_aside ? "set-aside" : "" }, h("td", {}, h("strong", {}, cap(f.type)), " ", f.status === "provisional" && h("span", { class: "tag warn" }, "Suggested"), f.set_aside ? h("span", { class: "tag" }, "Set aside") : null),
          h("td", {}, f.date), h("td", {}, [f.value, f.place].filter(Boolean).join(", ")),
          h("td", {}, f.artifact_id ? h("a", { href: `#/artifacts/item/${f.artifact_id}` }, f.source || "Record") : f.source || h("span", { class: "soft" }, "No source given"),
            f.quote && h("div", { class: "soft small" }, `“${f.quote}”`)),
          h("td", {}, h("div", { class: "row end" }, f.set_aside ? act("Use again", async () => { await api("fact/" + f.id, { method: "PATCH", json: { set_aside: false } }); draw(); }, { class: "link", "aria-label": `Use this ${f.type} again` }) : null, act("Remove", async () => { await api("fact/" + f.id, { method: "DELETE" }); draw(); }, { class: "link quiet", "aria-label": `Remove ${f.type}` })))))))) : h("p", { class: "soft" }, "None yet."),
      h("details", { class: "gap" }, h("summary", {}, "Add a fact"), form({ class: "stack gap" }, async (el) => {
        await api(`person/${id}/facts`, { method: "POST", json: values(el) });
        draw();
      }, h("div", { class: "fields" }, field("Fact", "type", { options: FACTS.map((t) => [t, cap(t)]) }), field("Date", "date"), field("Place", "place"),
        field("Detail", "value"), field("Source", "source", { wide: true })), h("button", { type: "submit" }, "Add fact")))),
    asked,
    p.estimates.length ? h("section", {}, h("h2", {}, "Estimated dates"), h("p", { class: "soft" }, "Worked out from their family. An estimate is not a fact and is never used as evidence."), p.estimates.map(estimate)) : null,
    h("section", {}, h("h2", {}, "Records"), p.artifacts.length ? h("div", { class: "thumbs" }, p.artifacts.map(thumb)) : h("p", { class: "soft" }, "None linked yet. Open a record to link it to this person.")),
    h("section", {}, h("h2", {}, "Details"), p.names.length ? h("p", {}, "Also: " + p.names.map((n) => `${n.given} ${n.surname} (${n.kind})`).join("; ")) : null, p.notes && h("p", { class: "words-plain" }, p.notes), details,
      h("p", { class: "soft small gap" }, "Person ID ", h("code", {}, p.personId)))),
  h("aside", {}, h("h2", {}, "Family"), h("ul", { class: "list" }, parentRow("father"), parentRow("mother"),
    p.spouses.map((s) => relation("Married" + ([s.date, s.place].some(Boolean) ? " " + [s.date, s.place].filter(Boolean).join(", ") : ""), s)),
    p.children.map((c) => relation("Child", c)),
    p.relatives.map((r) => relation(KIN[r.type] + (r.deduced ? ", worked out from the tree" : ""), r, null, r.kin_id && act("Remove", async () => {
      if (!confirm(`Remove this relationship with ${r.name}? You can undo this in History.`)) return;
      await api("kin/" + r.kin_id, { method: "DELETE" });
      draw();
    }, { class: "link quiet", "aria-label": `Remove the relationship with ${r.name}` }))))))];
}

window.addEventListener("hashchange", () => { draw(); window.scrollTo(0, 0); });
window.addEventListener("signed-out", () => { if (main) boot(); });
window.addEventListener("redraw", draw);
boot().catch((error) => app.replaceChildren(h("div", { class: "gate" }, h("p", { class: "error" }, error.message),
  act("Try again", () => location.reload()))));
