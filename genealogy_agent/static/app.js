import { artifacts } from "./artifacts.js";
import { bring } from "./paste.js";
import { cases, oneCase, VERDICTS } from "./cases.js";
import { act, api, check, chooser, field, form, h, heading, KIN, line, linked, menu, meta, personFields, plural, strength, toast, values, when } from "./core.js";
import { icon } from "./icons.js";
import { agentStatus, log } from "./log.js";
import { leads, settings, sources, trail } from "./manage.js";
import { gist, questionsOf, waitingFor } from "./questions.js";
import { results } from "./results.js";
import { conflicts, deductions, estimate } from "./review.js";
import { drawTree } from "./tree.js";
import { thumb } from "./tree-person.js";

const app = document.getElementById("app");
// The menu: the family, what needs a decision, and the agent that does the research.
const NAV = [["", [["home", "Home"], ["tree", "Tree"], ["people", "People"], ["artifacts", "Artifacts"]]],
  ["Review", [["cases", "Cases"], ["conflicts", "Conflicts"], ["deductions", "Deductions"], ["leads", "Leads"]]],
  ["Agent", [["log", "Action log"], ["trail", "Research trail"], ["results", "Results"], ["sources", "Sources"], ["settings", "Settings"]]]];
const SCREENS = { home, tree, trees, case: oneCase, cases, conflicts, deductions, leads, log, artifacts, people, person, trail, results, sources, settings, start, bring };
const UNDER = { person: "people", case: "cases", trees: "tree", start: "tree", bring: "artifacts" }; // which menu entry lights up
let main, links, poll, picker, side, drawing = 0;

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
  const groups = NAV.map(([title, items]) => h("div", { class: "nav-group" }, title && h("h2", {}, title), items.map(([id, name]) =>
    links[id] = h("a", { href: "#/" + id }, icon(id === "tree" ? "vertical" : id === "people" ? "person" : id === "leads" ? "find" : id), h("span", {}, name)))));
  main = h("main", { id: "main", tabIndex: -1 });
  const toggle = h("button", { type: "button", class: "nav-toggle", "aria-expanded": "false", onclick: () => openMenu(!side.classList.contains("open")) }, icon("menu"), "Menu");
  side = h("div", { class: "side" }, h("div", { class: "side-top" }, h("a", { class: "brand", href: "#/home" }, h("img", { src: "icon.svg", alt: "", width: 24, height: 24 }), "Genealogy agent"), toggle),
    h("div", { class: "side-body" }, picker = h("div", { class: "picker" }), h("nav", { "aria-label": "Main" }, groups), agentStatus()));
  app.replaceChildren(h("a", { class: "skip", href: "#main", onclick: (e) => { e.preventDefault(); main.focus(); } }, "Skip to the page"), h("div", { class: "shell" }, side, main));
  pick();
  poll = setInterval(badges, 15000);
}

// On a small screen the menu is folded away until it is asked for.
function openMenu(open) {
  side?.classList.toggle("open", open);
  side?.querySelector(".nav-toggle").setAttribute("aria-expanded", String(open));
}

// The active tree is the one being researched. Choosing another here moves the research to it.
async function pick() {
  const all = await api("trees");
  picker.replaceChildren(all.length ? h("label", {}, "Active tree", h("select", {  onchange: async (e) => {
    try {
      await api("tree/" + e.target.value, { method: "PATCH", json: { active: true } });
      toast("The agent now works on this tree.");
      if (location.hash.startsWith("#/tree/")) go("tree"); else draw();
    } catch (error) { toast(error.message); }
    pick();
  } }, all.map((t) => h("option", { value: t.id, selected: Boolean(t.active) }, t.name)))) : "",
  h("a", { class: "small", href: all.length ? "#/trees" : "#/start" }, all.length ? "Manage trees" : "Start a tree"));
}

async function badges(data) {
  if (document.hidden) return;
  let info = data;
  try { info ||= await api("home"); } catch { return; }
  if (!links) return;
  for (const [id, n] of [["cases", info.waiting.claims + info.waiting.doubts + info.waiting.answers], ["conflicts", info.waiting.conflicts], ["deductions", info.waiting.deductions], ["artifacts", info.waiting.readings + info.waiting.failed],
    ["leads", info.waiting.requests]]) {
    links[id].querySelector(".count")?.remove();
    if (n) links[id].append(h("span", { class: "count", "aria-label": `${n} waiting` }, String(n)));
  }
}

async function draw() {
  if (!main) return;
  const mine = ++drawing;
  const [name, ...rest] = location.hash.replace(/^#\/?/, "").split("/");
  const screen = SCREENS[name] ? name : "home";
  for (const [id, a] of Object.entries(links)) {
    if (id === (UNDER[screen] || screen)) {
      a.setAttribute("aria-current", "page");
    } else a.removeAttribute("aria-current");
  }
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
    const says = [x.name || `${role} not known yet`, { claim: "claimed", justified: "justified", unproven: "not yet justified" }[look]].filter(Boolean).join(", ");
    const href = x.personId ? `#/person/${x.personId}` : x.child_id ? `#/case/${x.child_id}` : null;
    const text = row.length <= 4 && x.name ? h("span", {}, x.number === 1 ? x.name : x.name.split(" ")[0]) : null;
    return href ? h("a", { class: `place ${look}`, href, title: says, "aria-label": says }, text) : h("span", { class: `place ${look}` });
  }))));
}

const SHOWN = 3; // of each kind on the home page; the rest are one step away

// What needs a decision, as the questions themselves rather than as counts.
async function docket(w) {
  const [claims, answers, disputes, conclusions] = await Promise.all([w.claims || w.doubts ? api("cases?trees=active") : [], w.answers ? api("questions?trees=active") : [], w.conflicts ? api("conflicts?trees=active") : { conflicts: [] },
    w.deductions ? api(`deductions?about=start&limit=${SHOWN}`) : { waiting: [] }]);
  const item = (href, question, about, verb) => h("li", { class: "line docket-item" }, h("div", { class: "line-main" }, h("a", { class: "line-title question", href }, question), about && h("div", { class: "soft small" }, about)),
    h("span", { class: "button", "aria-hidden": "true" }, verb));
  const group = (title, href, total, items) => items.length ? h("section", {}, h("div", { class: "row between" }, h("h2", {}, title), total > items.length && h("a", { class: "small", href }, `See all ${total}`)),
    h("ul", { class: "list docket" }, items)) : null;
  const tasks = [
    w.readings && ["#/artifacts/check", plural(w.readings, "deposition") + " to check", "Compare what the model read with the image.", "Check"],
    w.requests && ["#/leads", plural(w.requests, "prepared search", "prepared searches") + " to run", "On sites that do not let programs search them.", "Open"],
    w.leads && ["#/leads", plural(w.leads, "lead") + " to open", "The agent found these but may not copy them.", "Open"],
    w.failed && ["#/artifacts/failed", plural(w.failed, "artifact") + " could not be deposed", "Try again, or type in what it says.", "See why"],
  ].filter(Boolean);
  return [
    group("Cases", "#/cases", w.claims + w.doubts, claims.filter((c) => c.pending || c.doubted).slice(0, SHOWN).map((c) => item(`#/case/${c.person_id}`, c.claim.includes(" and ") ? `Were ${c.claim} the parents of ${c.name}?` : `Was ${c.claim} a parent of ${c.name}?`,
      c.doubted ? "You approved this, and new evidence speaks against it" : c.ruling ? `The judge’s ruling: ${VERDICTS[c.ruling][0].toLowerCase()}` : "The judge has not ruled yet", "Decide"))),
    group("Answers found", "#/cases", w.answers, waitingFor(answers).slice(0, SHOWN).map((q) => item(`#/case/${q.person_id}/${q.kind}`, q.title, gist(q), "Decide"))),
    group("Conflicts", "#/conflicts", w.conflicts, disputes.conflicts.slice(0, SHOWN).map((c) => item("#/conflicts", c.title, c.detail, "Settle"))),
    group("Deductions", "#/deductions", w.deductions, conclusions.waiting.slice(0, SHOWN).map((x) => item("#/deductions", `${x.text}.`, "Follows from the tree. Accept or reject it.", "Confirm"))),
    group("Records and searches", "", 0, tasks.map((t) => item(...t))),
  ];
}

async function home() {
  let info = await api("home"), known = "";
  const top = h("div", {}), notes = h("div", { class: "notes" }), waiting = h("div", { class: "stack-wide" }), aside = h("aside", { class: "home-side stack-wide" }), latest = h("section", {});
  const show = async (d) => {
    const w = d.waiting, total = Object.values(w).reduce((a, b) => a + b, 0);
    top.replaceChildren(heading(total ? `${plural(total, "thing is", "things are")} waiting for you` : "Nothing is waiting for you",
      { about: h("p", { class: "soft" }, d.tree?.name, d.queue ? `. ${plural(d.queue, "artifact")} waiting to be deposed.` : "") }));
    notes.replaceChildren(...d.alarms.length ? [h("div", { class: "note" }, d.alarms.map((text) => h("p", {}, linked(text))), act("Try failed work again now", async () => { await api("agent/retry", { method: "POST" }); toast("Everything that was set aside will be tried again."); }))] : [], ...d.warnings.concat(d.blockers.filter((x) => !d.alarms.some((a) => a.includes(x)))).map((text) => h("p", { class: "note" }, linked(text))));
    aside.replaceChildren(
      d.chart.length ? h("section", {}, h("div", { class: "row between" }, h("h2", {}, "Ancestors"), h("a", { class: "small", href: "#/tree" }, "Open the tree")), pedigree(d.chart),
        h("p", { class: "soft small gap" }, `Of ${d.total} places, ${d.slots.proven} justified, ${d.slots.unproven} not yet justified and ${d.slots.missing} unknown.`)) : "",
      h("section", {}, h("h2", {}, "Last 7 days"), h("dl", { class: "tally" }, [["Searches", d.week.searches], ["Artifacts discovered", d.week.records], ["Depositions", d.week.readings], ["Wrong matches ruled out", d.week.ruled_out],
        ["Rulings", d.week.rulings], ["Approved by you", d.week.approved]].map(([name, n]) => h("div", {}, h("dt", {}, name), h("dd", {}, n)))),
      d.digest ? h("p", { class: "gap" }, d.digest.proven_count ? `Last week the parents of ${plural(d.digest.proven_count, "person", "people")} were justified. ` : "Last week no parents were justified. ", h("a", { href: "#/results" }, "Read the weekly summary")) : null,
      h("p", { class: "soft small gap" }, `Hosted models this month: $${d.spent.toFixed(2)}` + (d.limit ? ` of $${d.limit.toFixed(2)}` : ", no limit set"))));
    latest.replaceChildren(h("div", { class: "row between" }, h("h2", {}, "Latest"), h("a", { class: "small", href: "#/trail" }, "Open the research trail")),
      d.recent.length ? h("ul", { class: "list" }, d.recent.slice(0, 5).map((e) => h("li", { class: "row between nowrap" }, h("span", {}, e.message), h("span", { class: "soft small keep" }, when(e.at)))))
        : h("p", { class: "soft" }, "Research starts within a few seconds of choosing a starting person."));
    // The questions take more working out, so they are asked for again only when something has changed.
    const mark = JSON.stringify([w, d.tree?.id, d.recent[0]?.at]);
    if (mark !== known) {
      const made = await docket(w);
      known = mark;
      waiting.replaceChildren(...made.filter(Boolean));
      if (!waiting.children.length) waiting.append(h("p", { class: "soft" }, "The agent carries on by itself. Claims, conflicts and searches it cannot settle alone appear here."));
    }
  };
  await show(info);
  const asked = h("div", {});
  question(asked).catch((error) => toast(error.message));
  const page = h("div", { class: "home" }, h("div", { class: "home-main stack-wide" }, asked, waiting, latest), aside);
  const refresh = setInterval(async () => {
    if (!page.isConnected) return clearInterval(refresh);
    if (document.hidden || page.contains(document.activeElement)) return;
    try { info = await api("home"); await show(info); badges(info); } catch { /* the next try may work */ }
  }, 5000);
  return [top, notes, page];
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
    box.replaceChildren(h("section", { class: "sheet" }, h("h2", {}, q.text), h("p", { class: "soft" }, q.why, " ", h("a", { href: `#/case/${q.person_id}` }, "Open the case")),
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
      h("p", {}, "The agent works upwards from the starting person, one set of parents at a time. People and artifacts are shared by all your trees, so nothing already gathered is gathered twice."),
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
          "Everything in it starts out not yet justified."),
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
      h("p", { class: "soft" }, t.root ? `Starts with ${t.root}. ${plural(t.people, "person", "people")}. ${t.slots.proven} ancestors justified, ${t.slots.unproven} not yet, ${t.slots.missing} unknown.` : "No starting person yet."),
      h("div", { class: "row" }, h("a", { class: "button", href: t.root ? "#/tree/" + t.id : `#/start/root/${t.id}` }, t.root ? "View" : "Choose the starting person"),
        menu("More", t.root && h("a", { class: "button", href: `#/start/root/${t.id}` }, "Change the starting person"), act("Rename", async () => { const name = prompt("Name of the tree", t.name); if (name?.trim()) await change(t, { name }); }),
        act("Delete", async () => {
          if (!confirm(`Delete ${t.name}? Its people and artifacts stay under People and Artifacts.`)) return;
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
  const list = h("ul", { class: "list" });
  const search = async (q) => {
    const found = await api("people?q=" + encodeURIComponent(q));
    list.replaceChildren(...found.people.map((p) => line(`#/person/${p.personId}`, p.name, meta([p.life, p.trees.join(", ") || "In no tree", plural(p.artifacts, "artifact")]),
      p.status === "provisional" && h("span", { class: "tag warn" }, "Claimed"))));
    if (!found.people.length) list.replaceChildren(h("li", { class: "soft" }, q ? "No one by that name." : "No one yet."));
    else if (found.people.length < found.total && !q) list.append(h("li", { class: "soft" }, `Showing ${found.people.length} of ${found.total}. Search to find others.`));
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
        h("span", { class: "block" }, k.status === "provisional" ? h("span", { class: "tag warn" }, "Claimed") : strength(k.strength) || h("span", { class: "tag" }, "Not yet justified"))),
      k.status === "provisional" ? h("a", { href: `#/case/${id}` }, "Open the case") : act("Remove", async () => {
        if (!confirm(`Remove ${k.name} as the ${role}? You can undo this in the research trail.`)) return;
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
  actions: [h("a", { class: "button main", href: `#/case/${id}` }, p.claims ? `Open the case, ${plural(p.claims, "claim")}` : "Open the case"),
    p.trees.length ? h("a", { class: "button", href: `#/tree/${p.trees[0].id}/${id}` }, "See in the tree") : null,
    menu("More", h("a", { class: "button", href: `#/leads/person/${id}` }, "Leads"), h("a", { class: "button", href: `#/artifacts/paste/person/${id}` }, "Paste a link or record"),
      p.trees.slice(1).map((t) => h("a", { class: "button", href: `#/tree/${t.id}/${id}` }, `See in ${t.name}`)),
      act("Start a tree from here", async () => { const t = await api("trees", { method: "POST", json: { person_id: p.id } }); pick(); go("tree/" + t.id); }),
      act("Delete", async () => {
        if (!confirm(`Delete ${p.name} from every tree? You can undo this in the research trail.`)) return;
        await api("person/" + id, { method: "DELETE" });
        go("people");
      }, { class: "danger" }))] }),
  p.maybe_living && h("section", { class: "sheet" }, h("h2", {}, "Research on someone who may be living"),
    h("p", {}, p.off_limits ? "This person is not known to have died, so the agent leaves them out of every search."
      : "You allowed this. The agent searches for them in every source that is on, as it does for someone who has died."),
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
        h("tbody", {}, p.facts.map((f) => h("tr", { class: f.set_aside ? "set-aside" : "" }, h("td", {}, h("strong", {}, cap(f.type)), " ", f.status === "provisional" && h("span", { class: "tag warn" }, "Claimed"), f.set_aside ? h("span", { class: "tag" }, "Set aside") : null),
          h("td", {}, f.date), h("td", {}, [f.value, f.place].filter(Boolean).join(", ")),
          h("td", {}, f.artifact_id ? h("a", { href: `#/artifacts/item/${f.artifact_id}` }, f.source || "Artifact") : f.source || h("span", { class: "soft" }, "No source given"),
            f.quote && h("div", { class: "soft small" }, `“${f.quote}”`)),
          h("td", {}, h("div", { class: "row end" }, f.set_aside ? act("Use again", async () => { await api("fact/" + f.id, { method: "PATCH", json: { set_aside: false } }); draw(); }, { class: "link", "aria-label": `Use this ${f.type} again` }) : null, act("Remove", async () => { await api("fact/" + f.id, { method: "DELETE" }); draw(); }, { class: "link quiet", "aria-label": `Remove ${f.type}` })))))))) : h("p", { class: "soft" }, "None yet."),
      h("details", { class: "gap" }, h("summary", {}, "Add a fact"), form({ class: "stack gap" }, async (el) => {
        await api(`person/${id}/facts`, { method: "POST", json: values(el) });
        draw();
      }, h("div", { class: "fields" }, field("Fact", "type", { options: FACTS.map((t) => [t, cap(t)]) }), field("Date", "date"), field("Place", "place"),
        field("Detail", "value"), field("Source", "source", { wide: true })), h("button", { type: "submit" }, "Add fact")))),
    asked,
    p.estimates.length ? h("section", {}, h("h2", {}, "Estimated dates"), h("p", { class: "soft" }, "Worked out from their family. An estimate is not a fact and is never used as evidence."), p.estimates.map(estimate)) : null,
    h("section", {}, h("h2", {}, "Artifacts"), p.artifacts.length ? h("div", { class: "thumbs" }, p.artifacts.map(thumb)) : h("p", { class: "soft" }, "None linked yet. Open an artifact to link it to this person.")),
    h("section", {}, h("h2", {}, "Details"), p.names.length ? h("p", {}, "Also: " + p.names.map((n) => `${n.given} ${n.surname} (${n.kind})`).join("; ")) : null, p.notes && h("p", { class: "words-plain" }, p.notes), details,
      h("p", { class: "soft small gap" }, "personId ", h("code", {}, p.personId)))),
  h("aside", {}, h("h2", {}, "Family"), h("ul", { class: "list" }, parentRow("father"), parentRow("mother"),
    p.spouses.map((s) => relation("Married" + ([s.date, s.place].some(Boolean) ? " " + [s.date, s.place].filter(Boolean).join(", ") : ""), s)),
    p.children.map((c) => relation("Child", c)),
    p.relatives.map((r) => relation(KIN[r.type] + (r.deduced ? ", by deduction" : ""), r, null, r.kin_id && act("Remove", async () => {
      if (!confirm(`Remove this relationship with ${r.name}? You can undo this in the research trail.`)) return;
      await api("kin/" + r.kin_id, { method: "DELETE" });
      draw();
    }, { class: "link quiet", "aria-label": `Remove the relationship with ${r.name}` }))))))];
}

window.addEventListener("hashchange", () => { openMenu(false); draw(); window.scrollTo(0, 0); });
window.addEventListener("signed-out", () => { if (main) boot(); });
window.addEventListener("redraw", draw);
boot().catch((error) => app.replaceChildren(h("div", { class: "gate" }, h("p", { class: "error" }, error.message),
  act("Try again", () => location.reload()))));
