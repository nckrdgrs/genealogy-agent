import { act, api, check, field, form, h, plural, strength, toast, values, when } from "./core.js";
import { records, review } from "./review.js";
import { requests, settings, sources, trail } from "./manage.js";

const app = document.getElementById("app");
const NAV = [["home", "Home"], ["tree", "Tree"], ["review", "Review"], ["records", "Records"], ["trail", "Research trail"],
  ["requests", "Requests"], ["sources", "Sources"], ["settings", "Settings"]];
const SCREENS = { home, tree, person, review, records, trail, requests, sources, settings, start };
let main, links, poll, drawing = 0;

function go(route) {
  if (location.hash === "#/" + route) draw(); else location.hash = "#/" + route;
}

async function boot() {
  clearInterval(poll);
  main = null;
  const state = await api("state");
  if (!state.has_login || !state.signed_in) return gate(state.has_login);
  shell();
  if (!state.has_root) history.replaceState(null, "", "#/start");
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
      Object.values(links))), main));
  poll = setInterval(badges, 15000);
}

async function badges(data) {
  if (document.hidden) return;
  let info = data;
  try { info ||= await api("home"); } catch { return; }
  if (!links) return;
  for (const [id, n] of [["review", info.waiting.proposals], ["records", info.waiting.readings + info.waiting.failed],
    ["requests", info.waiting.requests]]) {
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
    if (id === (screen === "person" ? "tree" : screen)) {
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
  main.replaceChildren(...[content].flat(Infinity).filter(Boolean));
  document.title = `${main.querySelector("h1")?.textContent || "Genealogy agent"} · Genealogy agent`;
  badges();
}

// Home -----------------------------------------------------------------------------------

const STATES = { settled: ["Proven", "good"], review: ["Waiting for approval", "warn"], waiting: ["Waiting for you", "warn"],
  searching: ["Searching", ""], unresolved: ["Unresolved", "bad"] };

async function home() {
  const info = await api("home");
  const live = h("div", {});
  const show = (d) => {
    const w = d.waiting;
    const todo = [
      w.proposals && ["#/review", plural(w.proposals, "proposed parent link"), "Approve, correct or deny"],
      w.readings && ["#/records/check", plural(w.readings, "record reading"), "Compare each with its image"],
      w.requests && ["#/requests", plural(w.requests, "prepared search", "prepared searches"), "Only you can open these"],
      w.leads && ["#/requests", plural(w.leads, "catalog item"), "Might be worth opening"],
      w.failed && ["#/records/failed", plural(w.failed, "record") + " could not be read", "Read again or type in"],
    ].filter(Boolean);
    live.replaceChildren(
      ...d.warnings.concat(d.blockers).map((text) => h("p", { class: "note" }, text)),
      h("div", { class: "card" }, h("div", { class: "row between" },
        h("div", {}, h("h2", {}, d.paused ? "Paused" : "Working now"), h("p", {}, d.activity.text,
          d.activity.person && !d.activity.text.includes(d.activity.person) ? ` (${d.activity.person})` : "")),
        act(d.paused ? "Resume" : "Pause", async () => {
          await api("agent", { method: "POST", json: { paused: !d.paused } });
          show(await api("home"));
        }, { class: d.paused ? "main" : "" })),
      d.queue ? h("p", { class: "soft" }, `${plural(d.queue, "record")} waiting to be read.`) : null),
      h("div", { class: "columns" },
        h("section", { class: "card" }, h("h2", {}, "Ancestors"),
          h("div", { class: "bar", role: "img", "aria-label": `${d.slots.proven} proven, ${d.slots.unproven} unproven, ${d.slots.missing} missing` },
            ["proven", "unproven"].map((k) => h("span", { class: k, style: { width: `${100 * d.slots[k] / (d.total || 1)}%` } }))),
          h("p", {}, `${d.slots.proven} proven, ${d.slots.unproven} not yet proven and ${d.slots.missing} missing, of ${d.total}. `,
            h("a", { href: "#/tree" }, "Open the tree"))),
        h("section", { class: "card" }, h("h2", {}, "Waiting for you"),
          todo.length ? h("ul", { class: "list" }, todo.map(([href, what, why]) =>
            h("li", {}, h("a", { href }, what), h("div", { class: "soft small" }, why))))
            : h("p", { class: "soft" }, "Nothing right now.")),
        h("section", { class: "card" }, h("h2", {}, "Last 7 days"),
          h("p", {}, `${plural(d.week.searches, "search", "searches")}, ${plural(d.week.records, "record")} added, ` +
            `${d.week.readings} read, ${plural(d.week.ruled_out, "wrong match", "wrong matches")} ruled out, ` +
            `${plural(d.week.proposals, "link")} proposed and ${d.week.approved} approved.`),
          h("p", { class: "soft small" }, `Hosted models this month: $${d.spent.toFixed(2)}` +
            (d.limit ? ` of $${d.limit.toFixed(2)}` : ", no limit set")))),
      h("section", { class: "card gap" }, h("h2", {}, "Lines being researched"),
        d.lines.length ? h("ul", { class: "list" }, d.lines.map((x) => {
          const [text, tone] = STATES[x.state] || [x.state, ""];
          return h("li", {}, h("div", { class: "row between" }, h("span", {}, "Parents of ",
            h("a", { href: `#/person/${x.person_id}` }, x.name)), h("span", { class: `tag ${tone}` }, text)),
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
  return [h("h1", {}, "Home"), live];
}

// Starting out ---------------------------------------------------------------------------

async function start() {
  const state = await api("state");
  const replace = state.people > 0;
  const confirmReplace = () => !replace || confirm("This replaces the current tree. A backup is made first. Continue?");
  const done = () => { toast("Research has started."); go(state.has_model ? "home" : "settings"); };
  if (!state.has_root && replace) return chooseRoot();
  return [h("h1", {}, replace ? "Start a new tree" : "Who should the research start with?"),
    h("div", { class: "steps" },
      h("p", {}, "Start with yourself or anyone else. The agent works upwards from this person, one set of parents at a time. " +
        "If you have a family file from another program, import it instead."),
      h("section", { class: "card" }, h("h2", {}, "Enter a person"), form({ class: "stack" }, async (el) => {
        if (!confirmReplace()) return;
        await api("start?replace=" + replace, { method: "POST", json: values(el) });
        done();
      }, personFields(), h("button", { type: "submit", class: "main" }, "Start here"))),
      h("section", { class: "card" }, h("h2", {}, "Import a family file"),
        h("p", { class: "soft" }, "Export a GEDCOM (.ged) file from Ancestry, FamilySearch, MyHeritage or your family tree program. " +
          "Everything in it starts out unproven."),
        form({ class: "stack" }, async (el) => {
          if (!confirmReplace()) return;
          const data = new FormData();
          data.append("file", el.elements.file.files[0]);
          data.append("replace", replace);
          const result = await api("import", { method: "POST", form: data });
          main.replaceChildren(...await chooseRoot(result));
        }, h("label", {}, "Family file", h("div", {}, h("input", { type: "file", name: "file", accept: ".ged,.gedcom", required: true }))),
        h("button", { type: "submit" }, "Import"))),
      h("section", { class: "card" }, h("h2", {}, "Try it with the Kennedy family"),
        h("p", { class: "soft" }, "Loads John F. Kennedy and his parents. The agent then looks for his grandparents."),
        act("Load the sample", async () => {
          if (!confirmReplace()) return;
          await api("sample?replace=" + replace, { method: "POST" });
          done();
        })))];
}

function personFields(p = {}, living = true) {
  return h("div", { class: "fields" }, field("First and middle names", "given", { value: p.given || "" }),
    field("Surname at birth", "surname", { value: p.surname || "" }),
    living !== "parent" && field("Sex", "sex", { value: p.sex || "", options: [["", "Not given"], ["M", "Male"], ["F", "Female"]] }),
    field("Living", "living", { value: p.living || "unknown", options: [["unknown", "Not sure"], ["yes", "Yes"], ["no", "No, has died"]] }),
    field("Born", "birth_date", { placeholder: "12 Mar 1942, or abt 1942" }), field("Born at", "birth_place", { placeholder: "Town, county, state" }),
    field("Died", "death_date"), field("Died at", "death_place"));
}

async function chooseRoot(result) {
  const list = h("ul", { class: "list" });
  const search = async (q) => {
    const found = await api("people?limit=50&q=" + encodeURIComponent(q));
    list.replaceChildren(...found.people.map((p) => h("li", { class: "row between" },
      h("span", {}, h("span", { class: "name" }, p.name), " ", h("span", { class: "soft" }, p.life)),
      act("Start with this person", async () => {
        await api("root", { method: "POST", json: { person_id: p.id } });
        go("tree");
      }))));
    if (!found.people.length) list.replaceChildren(h("li", { class: "soft" }, "No one by that name."));
  };
  await search("");
  return [h("h1", {}, "Choose the starting person"),
    result && h("p", {}, `${plural(result.people, "person", "people")} imported.`),
    result?.warnings.length ? h("details", { class: "card" }, h("summary", {}, "Some parts of the file were left out"),
      h("ul", {}, result.warnings.map((w) => h("li", {}, w)))) : null,
    h("section", { class: "card" }, field("Search by name", "q", { type: "search", oninput: (e) => search(e.target.value).catch((x) => toast(x.message)) }), list)];
}

// Tree -----------------------------------------------------------------------------------

async function tree() {
  const data = await api("tree");
  if (!data.slots.length) return start();
  const rows = 2 ** data.generations;
  const grid = h("div", { class: "pedigree-grid" });
  for (const s of data.slots) {
    const generation = Math.floor(Math.log2(s.number));
    const span = (rows / 2 ** generation) * 2;
    const at = (s.number - 2 ** generation) * span + 1;
    const provisional = s.link_status === "provisional";
    const look = s.state === "missing" ? "missing" : provisional ? "provisional" : s.state === "proven" && s.number > 1 ? "proven" : "";
    const words = provisional ? `Proposed · ${s.strength}` : s.state === "proven" && s.number > 1 ? "Proven" : "";
    const body = s.person_id
      ? h("a", { href: s.proposal_id ? `#/review/${s.proposal_id}` : `#/person/${s.person_id}`, title: s.name },
        h("span", { class: "name" }, s.name), h("span", { class: "small soft" }, [s.life, words].filter(Boolean).join(" · ")))
      : h("div", {}, h("span", { class: "small" }, s.role === "father" ? "Father" : "Mother"), h("br"),
        h("span", { class: "small" }, !s.child_id ? "Needs the person before" : s.research === "unresolved" ? "Unresolved for now" : "Not found yet"));
    grid.append(h("div", {
      class: `slot ${look} ${s.number > 1 ? s.role : ""} ${generation < data.generations ? "up" : ""}`,
      style: { gridColumn: String(generation + 1), gridRow: `${at} / span ${span}` },
    }, body));
  }
  const list = h("ul", { class: "list" });
  const search = async (q) => {
    const found = await api("people?q=" + encodeURIComponent(q));
    list.replaceChildren(...found.people.map((p) => h("li", {}, h("a", { href: `#/person/${p.id}`, class: "name" }, p.name), " ",
      h("span", { class: "soft" }, p.life), " ", p.status === "provisional" && h("span", { class: "tag warn" }, "Proposed"))),
      found.people.length < found.total && !q ? h("li", { class: "soft" }, `Showing ${found.people.length} of ${found.total}. Search to find others.`) : "");
  };
  await search("");
  return [h("h1", {}, "Tree"),
    h("div", { class: "key" }, [["proven", "Proven and approved"], ["", "In the tree, not yet proven"], ["provisional", "Proposed, waiting for you"], ["missing", "Missing"]]
      .map(([c, t]) => h("span", {}, h("i", { class: c }), t))),
    h("div", { class: "pedigree card", tabIndex: 0, role: "region", "aria-label": "Family tree" }, grid),
    h("section", { class: "card" }, h("h2", {}, "Everyone in the tree"),
      field("Search by name", "q", { type: "search", oninput: (e) => search(e.target.value).catch((x) => toast(x.message)) }), list),
    h("section", { class: "card" }, h("h2", {}, "Take the tree elsewhere"),
      h("p", { class: "soft" }, "Saves a GEDCOM file that other family tree programs open."), exportForm(),
      h("p", { class: "gap" }, h("a", { href: "#/start" }, "Start a new tree")))];
}

function exportForm() {
  const link = h("a", { class: "button", href: "/api/export" }, "Export");
  const box = h("div", { class: "stack" });
  const update = () => {
    const v = Object.fromEntries([...box.querySelectorAll("input")].map((i) => [i.name, i.checked]));
    link.href = `/api/export?provisional=${v.provisional}&living=${v.living}`;
  };
  box.append(check("Include people you have not approved yet", "provisional", false, update),
    check("Include details of people who may be living", "living", false, update), link);
  return box;
}

const FACTS = ["birth", "baptism", "death", "burial", "residence", "occupation", "immigration", "naturalization", "military", "probate"];

async function person(id) {
  const p = await api("person/" + id);
  const cap = (s) => s[0].toUpperCase() + s.slice(1);
  const parentRow = (role) => {
    const k = p.parents.find((x) => x.role === role);
    if (k) {
      return h("li", { class: "row between" }, h("span", {}, h("span", { class: "soft" }, cap(role) + ": "),
        h("a", { href: `#/person/${k.parent_id}` }, k.name), " ", k.status === "provisional" && h("span", { class: "tag warn" }, "Proposed"), " ",
        k.strength ? strength(k.strength) : h("span", { class: "tag" }, "Unproven")),
      k.status === "provisional" ? h("a", { href: `#/review/${k.proposal_id}` }, "Review") : act("Remove link", async () => {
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
  return [h("p", {}, h("a", { href: "#/tree" }, "Back to the tree")),
    h("h1", {}, p.name), h("p", { class: "soft" }, [p.life, p.is_root && "Starting person",
      p.maybe_living && "May be living, so not searched for online"].filter(Boolean).join(" · ")),
    p.research?.reason && h("p", { class: "note" }, p.research.reason),
    h("div", { class: "columns" },
      h("section", { class: "card" }, h("h2", {}, "Family"), h("ul", { class: "list" }, parentRow("father"), parentRow("mother"),
        p.spouses.map((s) => h("li", {}, h("span", { class: "soft" }, "Married: "), h("a", { href: `#/person/${s.id}` }, s.name),
          (s.date || s.place) && h("span", { class: "soft" }, " " + [s.date, s.place].filter(Boolean).join(", ")))),
        p.children.map((c) => h("li", {}, h("span", { class: "soft" }, "Child: "), h("a", { href: `#/person/${c.id}` }, c.name))))),
      h("section", { class: "card" }, h("h2", {}, "Details"), form({ class: "stack" }, async (el) => {
        await api("person/" + id, { method: "PATCH", json: values(el) });
        toast("Saved.");
        draw();
      }, h("div", { class: "fields" }, field("First and middle names", "given", { value: p.given }), field("Surname at birth", "surname", { value: p.surname }),
        field("Sex", "sex", { value: p.sex, options: [["", "Not given"], ["M", "Male"], ["F", "Female"]] }),
        field("Living", "living", { value: p.living, options: [["unknown", "Not sure"], ["yes", "Yes"], ["no", "No, has died"]] }),
        field("Notes", "notes", { type: "textarea", wide: true, value: p.notes })),
      h("div", { class: "row" }, h("button", { type: "submit" }, "Save"),
        !p.is_root && act("Make this the starting person", async () => {
          await api("root", { method: "POST", json: { person_id: p.id } });
          go("tree");
        }))),
      p.names.length ? h("p", { class: "soft gap" }, "Also: " + p.names.map((n) => `${n.given} ${n.surname} (${n.kind})`).join("; ")) : null)),
    h("section", { class: "card gap" }, h("h2", {}, "Facts and where they come from"),
      p.facts.length ? h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ["Fact", "Date", "Place or detail", "Source", ""].map((t) => h("th", {}, t)))),
        h("tbody", {}, p.facts.map((f) => h("tr", {}, h("td", {}, cap(f.type), " ", f.status === "provisional" && h("span", { class: "tag warn" }, "Proposed")),
          h("td", {}, f.date), h("td", {}, [f.value, f.place].filter(Boolean).join(", ")),
          h("td", {}, f.document_id ? h("a", { href: `#/records/doc/${f.document_id}` }, f.source || "Record") : f.source || "No source given",
            f.quote && h("div", { class: "soft small" }, `“${f.quote}”`)),
          h("td", {}, act("Remove", async () => { await api("fact/" + f.id, { method: "DELETE" }); draw(); }, { class: "link", "aria-label": `Remove ${f.type}` }))))))) : h("p", { class: "soft" }, "None yet."),
      h("details", { class: "gap" }, h("summary", {}, "Add a fact"), form({ class: "stack gap" }, async (el) => {
        await api(`person/${id}/facts`, { method: "POST", json: values(el) });
        draw();
      }, h("div", { class: "fields" }, field("Fact", "type", { options: FACTS.map((t) => [t, cap(t)]) }), field("Date", "date"), field("Place", "place"),
        field("Detail", "value"), field("Source", "source", { wide: true })), h("button", { type: "submit" }, "Add fact")))),
    p.proposals.length ? h("section", { class: "card" }, h("h2", {}, "Proposed parents"), h("ul", { class: "list" },
      p.proposals.map((x) => h("li", { class: "row" }, h("a", { href: `#/review/${x.id}` }, x.names), strength(x.strength), h("span", { class: "tag" }, cap(x.status)))))) : null,
    p.searches.length ? h("details", { class: "card" }, h("summary", {}, `${plural(p.searches.length, "search", "searches")} made`),
      h("ul", { class: "list gap" }, p.searches.map((s) => h("li", {}, `${s.description}: ${plural(s.results, "result")}`,
        h("div", { class: "soft small" }, `${s.source}, ${when(s.searched_at)}`))))) : null];
}

window.addEventListener("hashchange", () => { draw(); window.scrollTo(0, 0); });
window.addEventListener("signed-out", () => { if (main) boot(); });
window.addEventListener("redraw", draw);
boot().catch((error) => app.replaceChildren(h("div", { class: "gate card" }, h("p", { class: "error" }, error.message),
  act("Try again", () => location.reload()))));
