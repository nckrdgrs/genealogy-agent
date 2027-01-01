import { searching } from "./paste.js";
import { act, api, check, everyTree, field, form, h, heading, listing, menu, meta, outside, plural, tabs, toast, values, when } from "./core.js";
import { endpointScreen, modelSection } from "./models.js";
import { ocrSection } from "./ocr.js";
import { table } from "./results.js";
import { forget, told, view } from "./run.js";
import { lookupBar } from "./waiting.js";

const redraw = () => window.dispatchEvent(new Event("redraw"));

// History -------------------------------------------------------------------------------------

const KINDS = [["", "Everything"], ["search", "Searches"], ["artifact", "Records"], ["reading", "Records read"], ["proposal", "Parents suggested"],
  ["evidence", "More records for a suggestion"], ["ruling", "The agent’s answers"], ["appeal", "Second looks"], ["different", "Ruled out"], ["weak", "Too vague"], ["unnamed", "No parent named"], ["unresolved", "Stuck for now"],
  ["approve", "Approved"], ["deny", "Rejected"], ["answer", "Answers accepted or rejected"], ["question", "Questions closed or opened"], ["conflict", "Conflicts settled"], ["advice", "Advice on conflicts"], ["deduction", "Relationships"], ["edit", "Your edits"], ["error", "Problems"]];

const EVERYONE = "everyone"; // in the address, where a personId would be

export async function trail(person = EVERYONE, kind = "", source = "") {
  const query = (before = 0) => `trail?person_id=${person === EVERYONE ? "" : encodeURIComponent(person)}&kind=${encodeURIComponent(kind === "-" ? "" : kind)}&source=${encodeURIComponent(source)}&before=${before}`;
  const data = await api(query());
  const move = (p, k, s) => { location.hash = `#/trail/${p}/${encodeURIComponent(k || "-")}/${encodeURIComponent(s || "")}`; };
  const list = h("ul", { class: "list boxed" });
  const more = act("Show older", async () => {
    const next = await api(query(more.dataset.before));
    show(next);
  });
  const show = (d) => {
    list.append(...d.events.map((e) => h("li", { class: "row between" }, h("div", {}, e.message, " ",
      e.undone ? h("span", { class: "tag" }, "Undone") : null,
      h("div", { class: "soft small" }, meta([when(e.at), { agent: "Agent", you: "You", app: "App" }[e.actor], e.source, e.artifact_id && h("a", { href: `#/artifacts/item/${e.assetId}` }, "Record"),
        e.proposal_id && h("a", { href: `#/case/${e.personId}` }, "Question"), e.person && h("a", { href: `#/person/${e.personId}` }, e.person)]))),
    e.can_undo ? act("Undo", async () => {
      await api("undo/" + e.id, { method: "POST" });
      toast("Undone.");
      redraw();
    }) : null)));
    more.dataset.before = d.events.at(-1)?.id || 0;
    more.classList.toggle("hide", !d.more);
  };
  show(data);
  return [heading("History", { about: h("p", {}, "Everything that was found, answered and changed. Your decisions can be undone here.") }), h("div", { class: "fields filters" },
    field("Person", "person", { value: person, options: [[EVERYONE, "Everyone"], ...data.people.map((p) => [p.personId, p.name])], onchange: (e) => move(e.target.value, kind, source) }),
    field("Kind", "kind", { value: kind === "-" ? "" : kind, options: KINDS, onchange: (e) => move(person, e.target.value, source) }),
    field("Source", "source", { value: source, options: [["", "Every source"], ...data.sources.map((s) => [s, s])], onchange: (e) => move(person, kind, e.target.value) })),
  data.events.length ? list : h("p", { class: "soft" }, "Nothing here yet."), more];
}

// To look up ---------------------------------------------------------------------------------------

export async function leads(which = "active", id = "") {
  if (which === "person") return personLeads(id);
  const people = await api("leads?trees=" + (which === "all" ? "all" : "active"));
  forget();
  const { sort } = view(), much = (p) => p.prepared + p.open;
  const order = { easy: (a, b) => much(b) - much(a) || a.distance - b.distance, close: (a, b) => a.distance - b.distance, name: (a, b) => a.name.localeCompare(b.name) }[sort];
  const yours = people.filter((p) => p.prepared || p.open).sort(order);
  const rest = people.filter((p) => !p.prepared && !p.open);
  const now = (p) => meta([p.waiting && `${p.waiting} to open`, p.followed && `${p.followed} opened`, p.failed && `${p.failed} could not be opened`, p.dismissed && `${p.dismissed} dismissed`, p.finished && plural(p.finished, "finished search", "finished searches")]);
  const row = (p) => ({ href: `#/leads/person/${p.personId}`, title: p.name || "No name", about: p.life });
  return [heading("To look up", { about: h("p", {}, "Records on sites the agent cannot search, or may not copy. Look them up yourself.") }),
    lookupBar(which === "all" ? "leads-all" : "leads", yours.length, redraw),
    yours.length ? listing(["Person", "For you"], yours.map((p) => ({ ...row(p), cells: [[p.prepared ? h("div", {}, h("span", { class: "tag warn" }, plural(p.prepared, "search", "searches") + " to run")) : null, p.open ? h("div", {}, h("span", { class: "tag warn" }, plural(p.open, "page") + " to open")) : null]], verb: "Look up" })), { label: "For you to look up" })
      : h("p", { class: "nothing" }, people.length ? "Nothing for you to look up." : "Nothing yet. Searches appear here as the agent works."),
    rest.length ? h("details", { class: "block big after" }, h("summary", {}, `With the agent (${rest.length})`), h("p", { class: "soft gap" }, "Nothing for you to do. Open a person to see what was found for them."), listing(["Person", "What was found"], rest.map((p) => ({ ...row(p), cells: [h("span", { class: "soft small" }, now(p))] })), { label: "With the agent" })) : null,
    everyTree("leads", which === "all")];
}

async function personLeads(id) {
  const p = await api("leads/" + id);
  const open = p.requests.filter((r) => r.status === "open"), closed = p.requests.filter((r) => r.status !== "open");
  const said = (message, undo) => { told(message, undo); redraw(); };
  const close = (r, status, message) => closing(r, status, message, said);
  const lead = (x) => h("li", { class: "row between" }, h("div", {},
    x.artifact_id ? h("a", { href: `#/artifacts/item/${x.assetId}` }, x.title) : outside(x.url, x.title) || x.title,
    x.detail && h("div", { class: "small" }, x.detail),
    h("div", { class: "soft small" }, meta([x.source_name, x.search && `Found by searching for ${x.search}`]))),
  h("div", { class: "row nowrap end" }, saveCopy(x), x.status === "open" ? dismiss(x, said) : x.status === "dismissed" ? act("Reopen", async () => { await api(`lead/${x.id}/dismiss`, { method: "DELETE" }); said("Reopened."); }) : null));
  const group = (status, title, about, shut) => {
    const found = p.leads.filter((x) => x.status === status);
    if (!found.length) return null;
    const body = [about && h("p", { class: "soft" }, about), h("ul", { class: "list boxed" }, found.map(lead))];
    return shut ? h("details", { class: "block" }, h("summary", {}, `${title} (${found.length})`), body) : h("section", { class: "block" }, h("h2", {}, `${title} (${found.length})`), body);
  };
  return [heading(`To look up for ${p.name || "someone without a name"}`, { back: ["#/leads", "Back to To look up"], about: p.life && h("p", { class: "soft" }, p.life),
    actions: [h("a", { class: "button", href: `#/case/${id}` }, "Questions about them"), menu("More", h("a", { class: "button", href: `#/person/${p.personId}` }, "Open the person"), h("a", { class: "button", href: `#/artifacts/paste/person/${id}` }, "Paste a link or record"))] }),
    open.length ? h("section", { class: "block" }, h("h2", {}, "For you to search"),
      h("p", { class: "soft" }, "Open the search, then paste the record’s link or the copied page. Saving it finishes the search."), open.map((r) => lookup(r, said))) : null,
    group("open", "For you to open", "The agent found these but may not copy them, or could not open them."),
    group("new", "To open next", "The agent opens these in turn."),
    group("fetched", "Opened by the agent"),
    group("failed", "Could not be opened", "", true),
    group("dismissed", "Dismissed", "", true),
    closed.length ? h("details", { class: "block" }, h("summary", {}, `Finished searches (${closed.length})`), h("ul", { class: "list gap" }, closed.map((r) =>
      h("li", { class: "row between" }, h("div", {}, r.title, h("div", { class: "soft small" }, meta([r.source_name, r.status === "done" ? "Added" : "Nothing found"]))),
        act("Reopen", close(r, "open", "Reopened.")))))) : null,
    p.requests.length || p.leads.length ? null : h("p", { class: "soft" }, "Nothing to look up for this person yet.")];
}

const setSearch = (r, status) => api("request/" + r.requestId, { method: "POST", json: { status } });
const closing = (r, status, message, finish) => async () => {
  await setSearch(r, status);
  finish(message, status === "open" ? null : () => setSearch(r, "open"));
};
const dismiss = (x, finish, key) => act("Dismiss", async () => {
  await api(`lead/${x.id}/dismiss`, { method: "POST" });
  finish("Dismissed.", () => api(`lead/${x.id}/dismiss`, { method: "DELETE" }));
}, { key });

// Has the app copy a page that was found, on the sources that allow it, and opens the record.
const saveCopy = (x, attrs = {}) => x.can_save ? act("Save a copy", async () => {
  const saved = await api(`lead/${x.id}/save`, { method: "POST" });
  toast("Saved. The agent will read it.");
  location.hash = `#/artifacts/item/${saved.assetId}`;
}, { busy: "Saving…", ...attrs }) : null;

// One search to run by hand: what to look for, where, and what came of it. With `keys`, the letter R says that nothing was found.
export function lookup(r, finish, keys = false) {
  const add = r.source === "census-1940" ? h("a", { class: "button", href: "#/artifacts/add/1940" }, "Get the page")
    : h("a", { class: "button", href: r.ai_allowed ? "#/artifacts/add" : "#/artifacts/add/type" }, r.ai_allowed ? "Upload a file" : "Type it in");
  return h("section", { class: "sheet request" }, h("div", {}, h("h3", { class: "question" }, r.title), h("p", { class: "soft" }, r.source_name), h("p", {}, r.why), r.limits && h("p", { class: "soft small" }, r.limits + ".")),
    h("pre", { class: "terms" }, r.terms),
    h("div", { class: "row" }, outside(r.url, "Open the search", { class: "button main", onclick: () => searching(r.id) }), h("a", { class: r.url ? "button" : "button main", href: `#/artifacts/paste/search/${r.requestId}` }, "Paste what I found"),
      act("Found nothing", closing(r, "nothing", "Noted. This search will not be asked for again.", finish), { key: keys && "r" }), menu("More", add, act("I have added it", closing(r, "done", "Thanks. The next search will be prepared.", finish)))));
}

// One page the agent found but could not open.
export const lookupPage = (x, finish, keys = false) => h("section", { class: "sheet" }, h("h3", { class: "question" }, x.title), h("p", { class: "soft" }, x.source_name), x.detail && h("p", {}, x.detail),
  h("div", { class: "row" }, outside(x.url, "Open the page", { class: "button main" }), saveCopy(x), h("a", { class: "button", href: `#/artifacts/paste/person/${x.personId}` }, "Paste what I found"), dismiss(x, finish, keys && "r")));

// Settings ------------------------------------------------------------------------------------

const SECTIONS = [["models", "Models"], ["research", "Research"], ["privacy", "Privacy and spending"], ["web", "Web search"], ["ocr", "OCR"], ["app", "App"]];

export async function settings(view = "models", id = "") {
  const here = SECTIONS.some(([key]) => key === view) ? view : "models";
  const [data, ocr] = await Promise.all([api("settings"), here === "ocr" ? api("ocr") : null]);
  const { settings: s, fixed, keys, web, usage, spent, backups, records } = data;
  const save = async (changes, newKeys = {}) => {
    await api("settings", { method: "PUT", json: { settings: changes, keys: newKeys } });
    toast("Saved.");
  };
  if (view === "endpoint") return endpointScreen(id, s, keys, save);
  // A setting that .env decides is shown but cannot be changed here.
  const setting = (label, name, attrs) => field(label, name, { ...attrs, disabled: Boolean(fixed[name]), hint: fixed[name] ? `Set by ${fixed[name]} in .env.` : attrs.hint });
  const parts = {
    models: () => modelSection(data, setting, save),
    ocr: () => ocrSection(s, ocr),
    privacy: () => h("section", {}, h("h2", {}, "Privacy and spending"),
      h("p", {}, "Hosted models receive the records and family details they are asked about. Local models keep everything on your own network."),
      form({ class: "stack" }, async (el) => {
        const v = values(el);
        await save({ withhold_living: v.withhold_living ?? s.withhold_living, spread_budget: v.spread_budget ?? s.spread_budget, monthly_limit: Number(v.monthly_limit) });
        redraw();
      }, fixed.withhold_living ? h("p", { class: "soft" }, `People who may be living are ${s.withhold_living ? "kept from" : "sent to"} hosted models. Set by ${fixed.withhold_living} in .env.`)
        : check("Keep people who may be living from hosted models", "withhold_living", s.withhold_living),
      h("div", { class: "fields" }, setting("Monthly limit for hosted models, in US dollars", "monthly_limit", { type: "number", min: 0, step: "0.01", value: s.monthly_limit, hint: "0 means no limit. One request may go slightly over." })),
      fixed.spread_budget ? h("p", { class: "soft" }, `The limit is ${s.spread_budget ? "" : "not "}shared out over the days. Set by ${fixed.spread_budget} in .env.`) : check("Share the limit out over the days of the month", "spread_budget", s.spread_budget),
      h("p", { class: "soft" }, `Spent this month: $${spent.toFixed(2)}`),
      usage.length ? h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ["Model", "Requests", "Tokens in", "Tokens out", "Cost"].map((t) => h("th", {}, t)))),
        h("tbody", {}, usage.map((u) => h("tr", {}, h("td", {}, u.model), h("td", {}, u.calls), h("td", {}, u.tokens_in.toLocaleString()), h("td", {}, u.tokens_out.toLocaleString()), h("td", {}, `$${u.cost.toFixed(2)}`)))))) : null,
      h("button", { type: "submit" }, "Save"))),
    research: () => h("section", {}, h("h2", {}, "Research"), form({ class: "stack" }, async (el) => {
      const v = values(el);
      await save({ timezone: v.timezone, check_known: v.check_known ?? s.check_known, untested_judge: v.untested_judge ?? s.untested_judge, guided: v.guided ?? s.guided, ...Object.fromEntries(["work_from", "work_to", "generations", "recheck_days", "open_requests", "most_suggestions", "reads_per_search", "unread_limit"].map((k) => [k, Number(v[k])])) });
      redraw();
    }, h("div", { class: "fields" },
      setting("Work from", "work_from", { value: s.work_from, options: [...Array(24).keys()].map((n) => [n, `${String(n).padStart(2, "0")}:00`]) }),
      setting("Work until", "work_to", { value: s.work_to, options: [...Array(24).keys()].map((n) => [n + 1, `${String(n + 1).padStart(2, "0")}:00`]) }),
      setting("Time zone", "timezone", { value: s.timezone, hint: `Yours is ${Intl.DateTimeFormat().resolvedOptions().timeZone}` }),
      setting("Generations to find", "generations", { value: s.generations, options: [1, 2, 3, 4, 5, 6].map((n) => [n, `${n} (${2 ** (n + 1) - 2} ancestors)`]) }),
      setting("Repeat old searches after, in days", "recheck_days", { type: "number", min: 1, max: 365, value: s.recheck_days }),
      setting("Most prepared searches open at once", "open_requests", { type: "number", min: 1, max: 50, value: s.open_requests }),
      setting("Most suggested parents waiting at once", "most_suggestions", { type: "number", min: 0, max: 500, value: s.most_suggestions, hint: "At this many, nobody new is researched until you decide on some. 0 means no limit." }),
      setting("Records read for each new search", "reads_per_search", { type: "number", min: 0, max: 50, value: s.reads_per_search, hint: "Applies while records wait to be read. 0 lets searches run freely." }),
      setting("Most records waiting to be read", "unread_limit", { type: "number", min: 0, max: 10000, value: s.unread_limit, hint: "At this many, searches and downloads stop until half are left. 0 means no limit." })),
    fixed.check_known ? h("p", { class: "soft" }, `Proof of parents already in the tree is ${s.check_known ? "" : "not "}looked for. Set by ${fixed.check_known} in .env.`)
      : [check("Also look for proof of parents already in the tree", "check_known", s.check_known), h("p", { class: "soft" }, "Off, the agent takes the parents you entered, imported or approved as known and looks only for what is missing.")],
    fixed.guided ? h("p", { class: "soft" }, `The model ${s.guided ? "chooses" : "does not choose"} what to search next. Set by ${fixed.guided} in .env.`)
      : [check("Let the model choose what to search next", "guided", s.guided), h("p", { class: "soft" }, "Off, the agent works through its searches in a fixed order. On, the model picks from that list, which takes more requests. First run “Choosing searches” under Agent, Results, to see whether your model does it better.")],
    fixed.untested_judge ? h("p", { class: "soft" }, `A model that has not passed Test deciding may ${s.untested_judge ? "" : "not "}decide. Set by ${fixed.untested_judge} in .env.`)
      : [check("Let a model decide that has not passed Test deciding", "untested_judge", s.untested_judge), h("p", { class: "soft" }, "Off, fixed rules decide until a model passes, and no parents are proven by them alone. The agent tests a new model by itself. On, a model that is easily fooled can put strangers forward as well supported.")],
    h("button", { type: "submit" }, "Save"))),
    web: () => webSearch(s, web, fixed, setting, save, data.scripts),
    app: () => [h("section", { class: "block" }, h("h2", {}, "Appearance"), field("Theme", "theme", { value: document.documentElement.dataset.theme, options: [["dark", "Dark"], ["light", "Light"]], onchange: (e) => {
      localStorage.setItem("theme", e.target.value);
      document.documentElement.dataset.theme = e.target.value;
    } })),
    h("section", { class: "block" }, h("h2", {}, "Backups"), h("p", { class: "soft" }, "Trees, research, original records, settings and added sources are backed up daily to data/backups. That folder is on the same disk, so copy it to another drive now and then."),
      records.total ? h("p", {}, `${records.saved} of ${plural(records.total, "record")} backed up.`) : null,
      records.problem ? h("p", { class: "soft" }, records.problem) : null,
      act("Back up now", async () => { const { problem } = await api("backup", { method: "POST" }); toast(problem || "Backed up."); redraw(); }),
      backups.length ? h("details", { class: "gap" }, h("summary", {}, plural(backups.length, "backup")), h("ul", { class: "gap" }, backups.map((b) =>
        h("li", {}, h("a", { href: "/api/backup/" + encodeURIComponent(b.name) }, b.name), ` ${(b.size / 1e6).toFixed(1)} MB`)))) : null),
    h("section", { class: "block" }, h("h2", {}, "Login"), form({ class: "stack" }, async (el) => {
      await api("password", { method: "POST", json: values(el) });
      el.reset();
      toast("Password changed. Other devices are signed out.");
    }, field("Current password", "current", { type: "password", required: true, autocomplete: "current-password" }),
    field("New password", "password", { type: "password", minLength: 8, required: true, autocomplete: "new-password" }),
    h("div", { class: "row" }, h("button", { type: "submit" }, "Change password"), act("Sign out", async () => { await api("logout", { method: "POST" }); location.reload(); }))))],
  };
  return [heading("Settings"), tabs("Settings", SECTIONS.map(([key, name]) => ["#/settings/" + key, name, key === here])), h("div", { class: "steps" }, parts[here]())];
}

function webSearch(s, web, fixed, setting, save, scripts) {
  const address = h("div", { class: "stack" }, h("div", { class: "fields" }, setting("SearXNG address", "web_address", { value: s.web_address, wide: true, placeholder: "http://host.docker.internal:8888",
    hint: "Inside Docker, host.docker.internal means this computer. Its settings.yml must list json under search, formats." }),
  field("SearXNG API key (optional)", "searxng_key", { type: "password", autocomplete: "off", wide: true, disabled: Boolean(web.searxng_key_fixed),
    placeholder: web.searxng_key ? "Saved. Enter a new one to replace it." : "", hint: web.searxng_key_fixed ? `Set by ${web.searxng_key_fixed} in .env.` : "Only if yours asks for one. It is sent as X-API-Key." })),
  web.searxng_key && !web.searxng_key_fixed && check("Remove the saved key", "searxng_forget", false));
  const key = h("div", { class: "fields" }, field("Brave Search API key", "brave_key", { type: "password", autocomplete: "off", wide: true, disabled: Boolean(web.key_fixed),
    placeholder: web.key ? "Saved. Enter a new one to replace it." : "", hint: web.key_fixed ? `Set by ${web.key_fixed} in .env.` : "Brave charges for searches beyond its free monthly credit." }));
  const show = (provider) => { address.classList.toggle("hide", provider !== "searxng"); key.classList.toggle("hide", provider !== "brave"); };
  show(s.web_provider);
  const store = async (el) => {
    const v = values(el);
    await save({ web_provider: v.web_provider ?? s.web_provider, web_address: v.web_address });
    const given = { ...(v.brave_key ? { brave_key: v.brave_key } : {}), ...(v.searxng_key ? { searxng_key: v.searxng_key } : v.searxng_forget ? { searxng_key: "" } : {}) };
    await api("source/web-search", { method: "POST", json: { ...(web.fixed ? {} : { enabled: v.web_search }), credentials: given } });
  };
  const el = form({ class: "stack" }, async (f) => { await store(f); redraw(); },
    web.fixed ? h("p", { class: "soft" }, `Web search is ${web.enabled ? "on" : "off"}. Set by ${web.fixed} in .env.`) : check("Search the web", "web_search", web.enabled),
    h("div", { class: "fields" }, setting("Search with", "web_provider", { value: s.web_provider, options: [["searxng", "SearXNG, your own or another"], ["brave", "Brave Search API"]], onchange: (e) => show(e.target.value) })),
    address, key,
    h("div", { class: "row" }, h("button", { type: "submit" }, "Save"), act("Save and test", async () => {
      await store(el);
      toast((await api("source/web-search/test", { method: "POST" })).message);
    }, { busy: "Testing…" })));
  return [h("section", { class: "block" }, h("h2", {}, "Web search"),
    h("p", {}, "Lets the agent search the open web and read the pages it finds. A web page shows where to look, and is never proof. Names, years and places go to the search engine."), el), browserSection(s, fixed, setting, save, scripts, web.enabled)];
}

// The optional container that runs the scripts of pages.
function browserSection(s, fixed, setting, save, scripts, searching) {
  const store = (el) => {
    const v = values(el);
    return save({ browser: v.browser ?? s.browser, browser_address: v.browser_address });
  };
  const el = form({ class: "stack" }, async (f) => { await store(f); redraw(); },
    fixed.browser ? h("p", { class: "soft" }, `The browser container is ${s.browser ? "on" : "off"}. Set by ${fixed.browser} in .env.`) : check("Use the browser container", "browser", s.browser),
    h("div", { class: "fields" }, setting("Browser address", "browser_address", { value: s.browser_address, wide: true, placeholder: "http://web-scrape:8090", hint: "Change it only if the container runs elsewhere. To start it, see web-scrape/README.md." })),
    h("div", { class: "row" }, h("button", { type: "submit" }, "Save"), act("Save and test", async () => {
      await store(el);
      toast((await api("browser/test", { method: "POST" })).message);
    }, { busy: "Testing…" })));
  return h("section", { class: "block" }, h("h2", {}, "Pages that need a browser"),
    h("p", {}, "Some pages are empty until their scripts run. The agent can open those in a browser that runs beside the app. It does not sign in or solve puzzles, and it follows each site's robots.txt. Other companies whose scripts are on a page can see that page's address."), el, scriptRuns(scripts, s.browser), secondTry(scripts.waiting, s.browser && searching));
}

// How often running the scripts of a page helped.
function scriptRuns(c, on) {
  const since = c.since && new Date(c.since).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" });
  return [c.pages ? h("p", { class: "gap" }, `${plural(c.pages, "page")} had scripts run since ${since}. ${c.helped} then had what was looked for (${Math.round((100 * c.helped) / c.pages)}%).`) : on && !c.down ? h("p", { class: "soft gap" }, "No page has needed it yet.") : null,
    c.down ? h("p", { class: "soft" }, `${plural(c.down, "page")} could not be tried, because the container did not answer.`) : null,
    c.pages ? h("details", { class: "gap" }, h("summary", {}, "By site"), table(["Site", "Pages", "Helped", "Still lacking", "Sign-in or puzzle"], c.sites.filter((x) => x.pages).map((x) => [x.host, x.pages, x.helped, x.lacking, x.stopped]))) : null];
}

function secondTry(waiting, ready) {
  return waiting ? h("div", { class: "gap" }, h("p", {}, `${plural(waiting, "page")} from earlier web searches did not name the person, and may only have needed scripts to run.`),
    ready ? null : h("p", { class: "soft" }, "To try again, turn on both web search and the browser container."),
    act("Try again", async () => { const { pages } = await api("browser/retry", { method: "POST" }); toast(`${plural(pages, "page")} will be opened again.`); redraw(); }, { disabled: !ready })) : null;
}
