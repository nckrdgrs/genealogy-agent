import { artifacts } from "./artifacts.js";
import { bring } from "./paste.js";
import { cases, oneCase, STATES } from "./cases.js";
import { act, api, check, chooser, field, form, h, KIN, personFields, plural, strength, toast, values, when } from "./core.js";
import { log, logBar } from "./log.js";
import { leads, settings, sources, trail } from "./manage.js";
import { conflicts, deductions, estimate } from "./review.js";
import { drawTree } from "./tree.js";
import { thumb } from "./tree-person.js";

const app = document.getElementById("app");
const NAV = [["home", "Home"], ["tree", "Tree"], ["cases", "Cases"], ["conflicts", "Conflicts"], ["deductions", "Deductions"], ["leads", "Leads"], ["log", "Action log"], ["artifacts", "Artifacts"], ["people", "People"],
  ["trail", "Research trail"], ["sources", "Sources"], ["settings", "Settings"]];
const SCREENS = { home, tree, trees, case: oneCase, cases, conflicts, deductions, leads, log, artifacts, people, person, trail, sources, settings, start, bring };
const UNDER = { person: "people", case: "cases", trees: "tree", start: "tree", bring: "artifacts" }; // which menu entry lights up
let main, links, poll, picker, bar, drawing = 0;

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
  app.replaceChildren(h("div", { class: "gate card" }, h("h1", {}, "Genealogy agent"),
    h("p", {}, exists ? "Sign in to continue." : "Choose a password. Anyone who can open this page will need it."),
    form({ class: "stack" }, async (el) => {
      await api(exists ? "login" : "setup", { method: "POST", json: values(el) });
      await boot();
    }, field("Password", "password", { type: "password", required: true, minLength: 8, autofocus: true,
      autocomplete: exists ? "current-password" : "new-password", hint: exists ? "" : "At least 8 characters." }),
    h("button", { type: "submit", class: "main" }, exists ? "Sign in" : "Create login"))));
}

function shell() {
  links = Object.fromEntries(NAV.map(([id, name]) => [id, h("a", { href: "#/" + id }, name)]));
  main = h("main", { id: "main", tabIndex: -1 });
  app.replaceChildren(h("div", { class: "shell" },
    h("div", { class: "side" }, h("nav", { "aria-label": "Main" }, h("div", { class: "brand" }, "Genealogy agent"),
      picker = h("div", { class: "picker" }), Object.values(links))), main, bar = logBar()));
  pick();
  poll = setInterval(badges, 15000);
}

// The active tree is the one being researched. Choosing another here moves the research to it.
async function pick() {
  const all = await api("trees");
  picker.replaceChildren(all.length ? h("label", {}, "Active tree", h("select", { onchange: async (e) => {
    try {
      await api("tree/" + e.target.value, { method: "PATCH", json: { active: true } });
      toast("The agent now works on this tree.");
      if (location.hash.startsWith("#/tree/")) go("tree"); else draw();
    } catch (error) { toast(error.message); }
    pick();
  } }, all.map((t) => h("option", { value: t.id, selected: Boolean(t.active) }, t.name)))) : "",
  h("a", { class: "small", href: "#/trees" }, all.length ? "Manage trees" : "Start a tree"));
}

async function badges(data) {
  if (document.hidden) return;
  let info = data;
  try { info ||= await api("home"); } catch { return; }
  if (!links) return;
  for (const [id, n] of [["cases", info.waiting.claims], ["conflicts", info.waiting.conflicts], ["deductions", info.waiting.deductions], ["artifacts", info.waiting.readings + info.waiting.failed],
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
      a.scrollIntoView({ block: "nearest", inline: "nearest" });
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
  bar.classList.toggle("hide", screen === "log");
  main.className = screen === "tree" ? "wide-main" : "";
  main.replaceChildren(...[content].flat(Infinity).filter(Boolean));
  document.title = `${main.querySelector("h1")?.textContent || "Genealogy agent"} · Genealogy agent`;
  badges();
}

// Home -----------------------------------------------------------------------------------

async function home() {
  const info = await api("home");
  const live = h("div", {});
  const show = (d) => {
    const w = d.waiting;
    const todo = [
      w.claims && ["#/cases", plural(w.claims, "claim") + " to decide", "Uphold or overrule the judge"],
      w.conflicts && ["#/conflicts", plural(w.conflicts, "conflict") + " to settle", "Entries in the tree that cannot all be true"],
      w.deductions && ["#/deductions", plural(w.deductions, "deduction") + " to confirm", "What must be true if the tree is right"],
      w.readings && ["#/artifacts/check", plural(w.readings, "deposition") + " to check", "Compare each with its image"],
      w.requests && ["#/leads", plural(w.requests, "prepared search", "prepared searches"), "Only you can open these"],
      w.leads && ["#/leads", plural(w.leads, "lead"), "Might be worth opening"],
      w.failed && ["#/artifacts/failed", plural(w.failed, "artifact") + " could not be deposed", "Try again or type in what it says"],
    ].filter(Boolean);
    live.replaceChildren(
      ...d.warnings.concat(d.blockers).map((text) => h("p", { class: "note" }, text)),
      h("div", { class: "card" }, h("div", { class: "row between" },
        h("div", {}, h("h2", {}, d.paused ? "Paused" : "Working now"), h("p", {}, d.activity.text,
          d.activity.person && !d.activity.text.includes(d.activity.person) ? ` (${d.activity.person})` : ""),
          h("a", { href: "#/log" }, "Watch it work in the action log")),
        act(d.paused ? "Resume" : "Pause", async () => {
          await api("agent", { method: "POST", json: { paused: !d.paused } });
          show(await api("home"));
        }, { class: d.paused ? "main" : "" })),
      d.queue ? h("p", { class: "soft" }, `${plural(d.queue, "artifact")} waiting to be deposed.`) : null),
      h("div", { class: "columns" },
        h("section", { class: "card" }, h("h2", {}, "Ancestors"),
          h("div", { class: "bar", role: "img", "aria-label": `${d.slots.proven} justified, ${d.slots.unproven} not yet justified, ${d.slots.missing} unknown` },
            ["proven", "unproven"].map((k) => h("span", { class: k, style: { width: `${100 * d.slots[k] / (d.total || 1)}%` } }))),
          h("p", {}, `${d.slots.proven} justified, ${d.slots.unproven} not yet justified and ${d.slots.missing} unknown, of ${d.total}. `,
            h("a", { href: "#/tree" }, "Open the tree"))),
        h("section", { class: "card" }, h("h2", {}, "Waiting for you"),
          todo.length ? h("ul", { class: "list" }, todo.map(([href, what, why]) =>
            h("li", {}, h("a", { href }, what), h("div", { class: "soft small" }, why))))
            : h("p", { class: "soft" }, "Nothing right now.")),
        h("section", { class: "card" }, h("h2", {}, "Last 7 days"),
          h("p", {}, `${plural(d.week.searches, "search", "searches")}, ${plural(d.week.records, "artifact")} discovered, ` +
            `${d.week.readings} deposed, ${plural(d.week.ruled_out, "wrong match", "wrong matches")} ruled out, ` +
            `${plural(d.week.rulings, "ruling")} and ${plural(d.week.approved, "claim")} approved by you.`),
          h("p", { class: "soft small" }, `Hosted models this month: $${d.spent.toFixed(2)}` +
            (d.limit ? ` of $${d.limit.toFixed(2)}` : ", no limit set")))),
      h("section", { class: "card gap" }, h("h2", {}, "Cases under investigation"),
        d.lines.length ? h("ul", { class: "list" }, d.lines.map((x) => {
          const [text, tone] = STATES[x.state] || [x.state, ""];
          return h("li", {}, h("div", { class: "row between" }, h("span", {}, "Parents of ",
            h("a", { href: `#/case/${x.person_id}` }, x.name)), h("span", { class: `tag ${tone}` }, text)),
          x.reason && h("div", { class: "soft small" }, x.reason));
        })) : h("p", { class: "soft" }, "Research starts within a few seconds of choosing a starting person.")),
      h("section", { class: "card" }, h("h2", {}, "Latest"),
        h("ul", { class: "list" }, d.recent.map((e) => h("li", {}, e.message, h("div", { class: "soft small" }, when(e.at))))),
        h("a", { href: "#/trail" }, "Open the research trail")));
  };
  show(info);
  const refresh = setInterval(async () => {
    if (!live.isConnected) return clearInterval(refresh);
    if (document.hidden || live.contains(document.activeElement)) return;
    try { const d = await api("home"); show(d); badges(d); } catch { /* the next try may work */ }
  }, 5000);
  return [h("div", { class: "row between" }, h("h1", {}, "Home"), info.tree && h("p", { class: "soft" }, `Working on ${info.tree.name}`)), live];
}

// Starting out ---------------------------------------------------------------------------

async function start(step, tid) {
  if (step === "root") return chooseRoot(Number(tid));
  const state = await api("state");
  const done = (tree) => { toast(`Research on this tree has started.`); pick(); go(state.has_model ? "tree/" + tree.id : "settings"); };
  const name = () => field("Name of the tree", "name", { placeholder: "Hawthorne family", hint: "Left empty, it is named after the starting person." });
  const known = h("div", {});
  const create = async (json) => done(await api("trees", { method: "POST", json }));
  return [h("h1", {}, state.tree ? "Start another tree" : "Who should the research start with?"),
    h("div", { class: "steps" },
      h("p", {}, "The agent works upwards from the starting person, one set of parents at a time. People and artifacts are shared by all your trees, so nothing already gathered is gathered twice."),
      state.tree && h("p", { class: "note" }, "The new tree becomes the active one, so the research moves to it. You can switch back at any time."),
      h("section", { class: "card" }, h("h2", {}, "Enter a person"), form({ class: "stack" }, async (el) => {
        const { name: label, ...person } = values(el);
        const alike = await api("people/alike?" + new URLSearchParams({ given: person.given, surname: person.surname, birth_date: person.birth_date }));
        if (!alike.length) return create({ name: label, person });
        known.replaceChildren(h("div", { class: "note" }, h("p", {}, "Someone like this is already here. Is it the same person?"),
          alike.map((p) => act(`Yes, ${p.name} ${p.life}`, () => create({ name: label, person_id: p.id }))), " ",
          act("No, add someone new", () => create({ name: label, person }))));
      }, name(), personFields(), known, h("button", { type: "submit", class: "main" }, "Start here"))),
      state.people ? h("section", { class: "card" }, h("h2", {}, "Start with someone already here"), chooser((p) => create({ person_id: p.id }))) : null,
      h("section", { class: "card" }, h("h2", {}, "Import a family file"),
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
      h("section", { class: "card" }, h("h2", {}, "Try it with the Kennedy family"),
        h("p", { class: "soft" }, "Loads John F. Kennedy and his parents. The agent then looks for his grandparents."),
        act("Load the sample", async () => done(await api("trees/sample", { method: "POST" })))))];
}

function chooseRoot(tid, result) {
  return [h("h1", {}, "Choose the starting person"),
    result && h("p", {}, `${plural(result.people, "person", "people")} imported.` + (result.reused ? ` ${result.reused} of them were already here, so they were linked rather than added again.` : "")),
    result?.warnings.length ? h("details", { class: "card" }, h("summary", {}, "Some parts of the file were left out"),
      h("ul", {}, result.warnings.map((w) => h("li", {}, w)))) : null,
    h("section", { class: "card" }, chooser(async (p) => {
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
  return [h("div", { class: "row between" }, h("h1", {}, "Trees"), h("a", { class: "button main", href: "#/start" }, "Start a tree")),
    h("p", {}, "The active tree is the one the agent researches. The others keep everything they have and wait. People and artifacts are shared by all of them."),
    all.map((t) => h("section", { class: `card ${t.active ? "active-tree" : ""}` },
      h("div", { class: "row between" }, h("h2", {}, h("a", { href: "#/tree/" + t.id }, t.name)), t.active ? h("span", { class: "tag good" }, "Active") : act("Make active", () => change(t, { active: true }))),
      h("p", { class: "soft" }, t.root ? `Starts with ${t.root}. ${plural(t.people, "person", "people")}. ${t.slots.proven} ancestors justified, ${t.slots.unproven} not yet, ${t.slots.missing} unknown.` : "No starting person yet."),
      h("div", { class: "row" }, h("a", { class: "button", href: t.root ? "#/tree/" + t.id : `#/start/root/${t.id}` }, t.root ? "View" : "Choose the starting person"),
        t.root && h("a", { class: "button", href: `#/start/root/${t.id}` }, "Change the starting person"),
        act("Rename", async () => { const name = prompt("Name of the tree", t.name); if (name?.trim()) await change(t, { name }); }),
        act("Delete", async () => {
          if (!confirm(`Delete ${t.name}? Its people and artifacts stay under People and Artifacts.`)) return;
          await api("tree/" + t.id, { method: "DELETE" });
          pick();
          draw();
        }, { class: "danger" })),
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
  const list = h("ul", { class: "list card" });
  const search = async (q) => {
    const found = await api("people?q=" + encodeURIComponent(q));
    list.replaceChildren(...found.people.map((p) => h("li", { class: "row between" }, h("div", {}, h("a", { href: `#/person/${p.personId}`, class: "name" }, p.name), " ", h("span", { class: "soft" }, p.life),
      h("div", { class: "soft small" }, [p.trees.join(", ") || "In no tree", plural(p.artifacts, "artifact")].join(" · "))),
      p.status === "provisional" && h("span", { class: "tag warn" }, "Claimed"))));
    if (!found.people.length) list.replaceChildren(h("li", { class: "soft" }, q ? "No one by that name." : "No one yet."));
    else if (found.people.length < found.total && !q) list.append(h("li", { class: "soft" }, `Showing ${found.people.length} of ${found.total}. Search to find others.`));
  };
  await search("");
  return [h("h1", {}, "People"), h("p", {}, "Everyone gathered so far, for every tree. A new tree that reaches someone here picks up what is already known about them."),
    h("div", { class: "card" }, field("Search by name", "q", { type: "search", oninput: (e) => search(e.target.value).catch((x) => toast(x.message)) })), list];
}

const FACTS = ["birth", "baptism", "death", "burial", "residence", "occupation", "immigration", "naturalization", "military", "probate"];

async function person(key) {
  const p = await api("person/" + encodeURIComponent(key));
  const id = p.id;
  // A link from before personIds were used in addresses still opens, and the address is put right.
  if (key !== p.personId && location.hash === "#/person/" + key) history.replaceState(null, "", "#/person/" + p.personId);
  const cap = (s) => s[0].toUpperCase() + s.slice(1);
  const parentRow = (role) => {
    const k = p.parents.find((x) => x.role === role);
    if (k) {
      return h("li", { class: "row between" }, h("span", {}, h("span", { class: "soft" }, cap(role) + ": "),
        h("a", { href: `#/person/${k.personId}` }, k.name), " ", k.status === "provisional" && h("span", { class: "tag warn" }, "Claimed"), " ",
        strength(k.strength) || h("span", { class: "tag" }, "Not yet justified")),
      k.status === "provisional" ? h("a", { href: `#/case/${id}` }, "Open the case") : act("Remove link", async () => {
        if (!confirm(`Remove ${k.name} as the ${role}? You can undo this in the research trail.`)) return;
        await api("link/" + k.id, { method: "DELETE" });
        draw();
      }, { class: "link" }));
    }
    return h("li", {}, h("details", {}, h("summary", {}, `Add the ${role} yourself`),
      form({ class: "stack gap" }, async (el) => {
        await api(`person/${id}/parent`, { method: "POST", json: { ...values(el), role } });
        draw();
      }, personFields({}, "parent"), h("button", { type: "submit" }, `Add ${role}`))));
  };
  return [h("p", {}, h("a", { href: "#/people" }, "All people")),
    h("h1", {}, p.name), h("p", { class: "soft" }, [p.life, p.is_root && "Starting person",
      p.off_limits ? "May be living, so not searched for online" : p.maybe_living && "May be living. You allowed research"].filter(Boolean).join(" · ")),
    h("p", { class: "soft small" }, "personId ", h("code", {}, p.personId)),
    h("div", { class: "row" }, h("a", { class: "button main", href: `#/case/${id}` }, p.claims ? `Case, ${plural(p.claims, "claim")}` : "Case"),
      h("a", { class: "button", href: `#/leads/person/${id}` }, "Leads"),
      h("a", { class: "button", href: `#/artifacts/paste/person/${id}` }, "Paste a link or record"),
      p.trees.map((t) => h("a", { class: "button", href: `#/tree/${t.id}/${id}` }, `See in ${t.name}`)),
      act("Start a tree from here", async () => { const t = await api("trees", { method: "POST", json: { person_id: p.id } }); pick(); go("tree/" + t.id); }),
      act("Delete", async () => {
        if (!confirm(`Delete ${p.name} from every tree? You can undo this in the research trail.`)) return;
        await api("person/" + id, { method: "DELETE" });
        go("people");
      }, { class: "danger" })),
    p.maybe_living && h("section", { class: "card gap" }, h("h2", {}, "Research on someone who may be living"),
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
    p.research?.reason && h("p", { class: "note gap" }, p.research.reason),
    h("section", { class: "card gap" }, h("h2", {}, "Artifacts"), p.artifacts.length ? h("div", { class: "thumbs" }, p.artifacts.map(thumb)) : h("p", { class: "soft" }, "None linked yet. Open an artifact to link it to this person.")),
    h("div", { class: "columns" },
      h("section", { class: "card" }, h("h2", {}, "Family"), h("ul", { class: "list" }, parentRow("father"), parentRow("mother"),
        p.spouses.map((s) => h("li", {}, h("span", { class: "soft" }, "Married: "), h("a", { href: `#/person/${s.personId}` }, s.name),
          (s.date || s.place) && h("span", { class: "soft" }, " " + [s.date, s.place].filter(Boolean).join(", ")))),
        p.children.map((c) => h("li", {}, h("span", { class: "soft" }, "Child: "), h("a", { href: `#/person/${c.personId}` }, c.name))),
        p.relatives.map((r) => h("li", { class: "row between" }, h("span", {}, h("span", { class: "soft" }, KIN[r.type] + ": "), h("a", { href: `#/person/${r.personId}` }, r.name), r.deduced && h("span", { class: "soft small" }, " by deduction")),
          r.kin_id && act("Remove", async () => {
            if (!confirm(`Remove this relationship with ${r.name}? You can undo this in the research trail.`)) return;
            await api("kin/" + r.kin_id, { method: "DELETE" });
            draw();
          }, { class: "link", "aria-label": `Remove the relationship with ${r.name}` }))))),
      h("section", { class: "card" }, h("h2", {}, "Details"), form({ class: "stack" }, async (el) => {
        await api("person/" + id, { method: "PATCH", json: values(el) });
        toast("Saved.");
        draw();
      }, h("div", { class: "fields" }, field("First and middle names", "given", { value: p.given }), field("Surname at birth", "surname", { value: p.surname }),
        field("Sex", "sex", { value: p.sex, options: [["", "Not given"], ["M", "Male"], ["F", "Female"]] }),
        field("Living", "living", { value: p.living, options: [["unknown", "Not sure"], ["yes", "Yes"], ["no", "No, has died"]] }),
        field("Notes", "notes", { type: "textarea", wide: true, value: p.notes })),
      h("button", { type: "submit" }, "Save")),
      p.names.length ? h("p", { class: "soft gap" }, "Also: " + p.names.map((n) => `${n.given} ${n.surname} (${n.kind})`).join("; ")) : null)),
    p.estimates.length ? h("section", { class: "card gap" }, h("h2", {}, "Estimated dates"), h("p", { class: "soft" }, "Worked out from their family. An estimate is not a fact and is never used as evidence."), p.estimates.map(estimate)) : null,
    h("section", { class: "card gap" }, h("h2", {}, "Facts and where they come from"),
      p.facts.length ? h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ["Fact", "Date", "Place or detail", "Source", ""].map((t) => h("th", {}, t)))),
        h("tbody", {}, p.facts.map((f) => h("tr", {}, h("td", {}, cap(f.type), " ", f.status === "provisional" && h("span", { class: "tag warn" }, "Claimed"), f.set_aside ? h("span", { class: "tag" }, "Set aside") : null),
          h("td", {}, f.date), h("td", {}, [f.value, f.place].filter(Boolean).join(", ")),
          h("td", {}, f.artifact_id ? h("a", { href: `#/artifacts/item/${f.artifact_id}` }, f.source || "Artifact") : f.source || "No source given",
            f.quote && h("div", { class: "soft small" }, `“${f.quote}”`)),
          h("td", {}, h("div", { class: "row" }, f.set_aside ? act("Use again", async () => { await api("fact/" + f.id, { method: "PATCH", json: { set_aside: false } }); draw(); }, { class: "link", "aria-label": `Use this ${f.type} again` }) : null, act("Remove", async () => { await api("fact/" + f.id, { method: "DELETE" }); draw(); }, { class: "link", "aria-label": `Remove ${f.type}` })))))))) : h("p", { class: "soft" }, "None yet."),
      h("details", { class: "gap" }, h("summary", {}, "Add a fact"), form({ class: "stack gap" }, async (el) => {
        await api(`person/${id}/facts`, { method: "POST", json: values(el) });
        draw();
      }, h("div", { class: "fields" }, field("Fact", "type", { options: FACTS.map((t) => [t, cap(t)]) }), field("Date", "date"), field("Place", "place"),
        field("Detail", "value"), field("Source", "source", { wide: true })), h("button", { type: "submit" }, "Add fact"))))];
}

window.addEventListener("hashchange", () => { draw(); window.scrollTo(0, 0); });
window.addEventListener("signed-out", () => { if (main) boot(); });
window.addEventListener("redraw", draw);
boot().catch((error) => app.replaceChildren(h("div", { class: "gate card" }, h("p", { class: "error" }, error.message),
  act("Try again", () => location.reload()))));
