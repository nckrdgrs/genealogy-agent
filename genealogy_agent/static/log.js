// The live action log: what is queued, then each step the agent takes, with the requests it sent beneath it. New steps arrive by themselves,
// and only what changed is redrawn, so opened steps, selected text and the place on the page stay as they are.
import { api, field, h, heading as title, linked, plural, toast } from "./core.js";

const WORD = { running: "Running", success: "Success", failed: "Failed" };
const PAGE = 60;
const clock = (iso) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });

function took(a) {
  const seconds = Math.max(0, Math.round((new Date(a.finished_at || Date.now()) - new Date(a.started_at)) / 1000));
  return seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
}

function dayOf(iso) {
  const date = new Date(iso), today = new Date(), yesterday = new Date();
  yesterday.setDate(today.getDate() - 1);
  if (date.toDateString() === today.toDateString()) return "Today";
  if (date.toDateString() === yesterday.toDateString()) return "Yesterday";
  return date.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long", year: "numeric" });
}

// Addresses are easier to read without their %20s.
function plain(text) {
  try { return decodeURIComponent(text.replaceAll("+", " ")); } catch { return text; }
}

const status = (a) => h("span", { class: `status ${a.status}` }, WORD[a.status]);
const time = (a) => {
  const el = h("span", { class: "soft log-time" }, `${clock(a.started_at)}, `);
  const length = h("span", {}, took(a));
  if (a.status === "running") { length.dataset.since = a.started_at; }
  el.append(length);
  return el;
};
const outcome = (a) => a.detail && h("div", { class: a.status === "failed" ? "log-why" : "soft" }, a.detail);

// Each step's requests stay folded once it has finished, unless one failed or the user decides otherwise.
const folded = new Map();

function step(a) {
  const failed = a.requests.filter((r) => r.status === "failed").length;
  let requests = null;
  if (a.requests.length) {
    requests = h("details", { class: "log-requests", open: folded.get(a.id) ?? (a.status === "running" || failed > 0) },
      h("summary", { onclick: () => folded.set(a.id, !requests.open) }, plural(a.requests.length, "request"), failed ? `, ${failed} failed` : ""),
      a.requests.map((r) => h("div", { class: "log-line log-request" }, status(r),
        h("div", { class: "log-what" }, h("div", { class: "log-address" }, plain(r.label)), outcome(r)), time(r))));
  }
  return h("article", { class: `log-step ${a.status}` }, h("div", { class: "log-line" }, status(a),
    h("div", { class: "log-what" }, h("div", {}, h("strong", {}, a.phase), " ", a.phase === "Request" ? h("span", { class: "log-address" }, plain(a.label)) : a.label),
      outcome(a), a.person && h("div", { class: "small" }, h("a", { href: `#/case/${a.person_id}` }, a.person)), requests),
    time(a)));
}

// The searches and leads whose turn has not come. A few show at first, because hundreds may be waiting.
const QUEUED = 5, MORE = 50;
let unfolded = true; // kept while the user looks at other screens

function queued(job) {
  const rest = job.resting_until && `Waiting until ${new Date(job.resting_until).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" })} to ask ${job.source} again. ${job.error}`;
  return h("article", { class: "log-step" }, h("div", { class: "log-line" }, h("span", { class: "status queued" }, "Queued"),
    h("div", { class: "log-what" }, h("div", {}, h("strong", {}, "Discovery"), " ", job.label), rest && h("div", { class: "soft" }, rest),
      h("div", { class: "small" }, h("a", { href: `#/case/${job.person_id}` }, job.person)))));
}

function queueSection() {
  let limit = QUEUED, asked = 0, mark = "";
  const count = h("span", { class: "chip-count" });
  const jobs = h("div", {});
  const more = h("button", { type: "button", class: "hide", onclick: () => { limit += MORE; refresh().catch((error) => toast(error.message)); } }, "Show more");
  const el = h("details", { class: "log log-queue", open: unfolded, ontoggle: () => { unfolded = el.open; } }, h("summary", {}, "Queued ", count), jobs, more);

  async function refresh() {
    const mine = ++asked;
    // Only searches and leads queue up, so there is nothing to show beside another kind of step or a finished one.
    const apart = Boolean(wanted.status) || !["", "Discovery"].includes(wanted.phase);
    el.classList.toggle("hide", apart);
    if (apart) return;
    const page = await api("queue?" + new URLSearchParams({ person_id: wanted.person_id, q: wanted.q, limit }));
    if (mine !== asked || mark === JSON.stringify(page)) return;
    mark = JSON.stringify(page);
    count.textContent = page.total.toLocaleString();
    jobs.replaceChildren(...page.jobs.length ? page.jobs.map(queued)
      : [h("p", { class: "soft" }, wanted.q || Number(wanted.person_id) ? "Nothing in the queue matches." : "No searches are waiting.")]);
    more.classList.toggle("hide", page.total <= page.jobs.length || limit + MORE > 1000);
  }
  return { el, refresh, reset: () => { limit = QUEUED; } };
}

const wanted = { status: "", phase: "", person_id: "0", q: "" }; // kept while the user looks at other screens

export async function log() {
  const steps = new Map(); // id: the step as last sent
  const drawn = new Map(); // id or day: { mark, el }
  let more = false, asked = 0, seen = false;
  const ask = (extra) => api("actions?" + new URLSearchParams({ ...wanted, limit: PAGE, ...extra }));
  const choices = await api("actions/choices");

  const now = h("div", {});
  const chips = h("div", { class: "chips", role: "group", "aria-label": "Show" });
  const list = h("div", { class: "log" });
  const queue = queueSection();
  const older = h("button", { type: "button", class: "hide", onclick: async () => {
    older.disabled = true;
    const mine = asked;
    try {
      const page = await ask({ before: Math.min(...steps.keys()) });
      if (mine === asked) {
        for (const a of page.steps) steps.set(a.id, a);
        more = page.more;
        show();
      }
    } catch (error) { toast(error.message); }
    older.disabled = false;
  } }, "Show older");

  const chipFor = Object.fromEntries([["", "Everything"], ["running", "Running"], ["failed", "Failed"], ["success", "Success"]].map(([id, name]) => {
    const count = h("span", { class: "chip-count" });
    const el = h("button", { type: "button", class: `chip ${id}`, onclick: () => change({ status: id }) }, name, count);
    chips.append(el);
    return [id, { el, count }];
  }));

  function element(key, mark, make) {
    if (drawn.get(key)?.mark !== mark) drawn.set(key, { mark, el: make() });
    return drawn.get(key).el;
  }

  function show() {
    const nodes = [];
    let day = "";
    for (const a of [...steps.values()].sort((x, y) => y.id - x.id)) {
      if (dayOf(a.started_at) !== day) {
        day = dayOf(a.started_at);
        nodes.push(element(day, day, () => h("h2", { class: "log-day" }, day)));
      }
      nodes.push(element(a.id, JSON.stringify(a), () => step(a)));
    }
    if (!nodes.length) {
      const text = wanted.status || wanted.phase || wanted.q || Number(wanted.person_id) ? "Nothing in the log matches."
        : "Nothing yet. Each search, deposition, interrogation and ruling appears here as it happens.";
      nodes.push(element("none", text, () => h("p", { class: "soft" }, text)));
    }
    // Whoever has scrolled down to read keeps their place when steps arrive above it.
    const reading = window.scrollY > 0 && [...list.children].find((x) => x.getBoundingClientRect().bottom > 0 && nodes.includes(x));
    const before = reading && reading.getBoundingClientRect().top;
    const keep = new Set(nodes);
    for (const child of [...list.children]) if (!keep.has(child)) child.remove();
    nodes.forEach((node, i) => { if (list.children[i] !== node) list.insertBefore(node, list.children[i] || null); });
    if (reading) window.scrollBy(0, reading.getBoundingClientRect().top - before);
    older.classList.toggle("hide", !more);
  }

  function heading(page) {
    for (const [id, { el, count }] of Object.entries(chipFor)) {
      el.setAttribute("aria-pressed", String(wanted.status === id));
      count.textContent = page.counts[id || "all"].toLocaleString();
    }
    const text = page.paused ? "The agent is paused." : page.activity;
    if (now.dataset.text === text + page.blockers) return;
    now.dataset.text = text + page.blockers;
    now.replaceChildren(h("p", {}, h("strong", {}, "Now: "), text), ...page.blockers.map((b) => h("p", { class: "note" }, linked(b))));
  }

  // Asks for the newest steps. What the answer covers replaces what was known, and older pages stay.
  async function refresh() {
    const mine = asked;
    const page = await ask({});
    if (mine !== asked) return;
    const from = page.more ? page.steps.at(-1).id : 0;
    if (!page.more || !steps.size) more = page.more;
    // More than a page may have arrived while the tab was hidden. Start again rather than leave a gap.
    if (page.more && steps.size && !page.steps.some((a) => steps.has(a.id))) { steps.clear(); more = true; }
    for (const id of [...steps.keys()]) if (id >= from) steps.delete(id);
    for (const a of page.steps) steps.set(a.id, a);
    heading(page);
    show();
  }

  function change(what) {
    Object.assign(wanted, what);
    asked++;
    steps.clear();
    queue.reset();
    Promise.all([refresh(), queue.refresh()]).catch((error) => toast(error.message));
  }

  let round = 0;
  async function poll() {
    if (list.isConnected) seen = true; else if (seen) return;
    if (!document.hidden) {
      for (const el of list.querySelectorAll("[data-since]")) el.textContent = took({ started_at: el.dataset.since });
      try {
        await refresh();
        if (++round % 3 === 0) await queue.refresh(); // it takes more working out than the log
      } catch { /* the next try may work */ }
    }
    setTimeout(poll, 1500);
  }

  await Promise.all([refresh(), queue.refresh()]);
  setTimeout(poll, 1500);
  let typing;
  return [title("Action log", { about: now }),
    h("div", { class: "log-tools" }, chips, h("div", { class: "fields" },
      field("Step", "phase", { value: wanted.phase, options: [["", "Every step"], ...choices.phases.map((p) => [p, p])], onchange: (e) => change({ phase: e.target.value }) }),
      field("Person", "person_id", { value: wanted.person_id, options: [["0", "Everyone"], ...choices.people.map((p) => [p.id, p.name])], onchange: (e) => change({ person_id: e.target.value }) }),
      field("Search", "q", { type: "search", value: wanted.q, placeholder: "A site, a model, a name", oninput: (e) => {
        clearTimeout(typing);
        typing = setTimeout(() => change({ q: e.target.value }), 300);
      } }))), queue.el, list, older];
}

// What the agent is doing, at the foot of the menu on every screen, with the switch that pauses it.
export function agentStatus() {
  const word = h("strong", {}, "Connecting"), text = h("span", { class: "agent-now" });
  let paused = false, seen = false;
  const button = h("button", { type: "button", class: "small-button hide", onclick: async () => {
    button.disabled = true;
    try { await api("agent", { method: "POST", json: { paused: !paused } }); await refresh(); } catch (error) { toast(error.message); }
    button.disabled = false;
  } });
  const box = h("section", { class: "agent", "aria-label": "Agent" }, h("div", { class: "row between nowrap" }, word, button), h("a", { href: "#/log", title: "Open the action log" }, text));
  const refresh = async () => {
    const page = await api("actions?limit=1");
    paused = page.paused;
    const stuck = !paused && page.blockers.length;
    box.dataset.state = paused ? "paused" : stuck ? "stuck" : "working";
    word.textContent = paused ? "Paused" : stuck ? "Needs attention" : "Working";
    text.textContent = paused ? "No research until you resume it." : page.activity;
    button.textContent = paused ? "Resume" : "Pause";
    button.classList.toggle("main", paused);
    button.classList.remove("hide");
  };
  const poll = async () => {
    if (box.isConnected) seen = true; else if (seen) return;
    if (!document.hidden) try { await refresh(); } catch { word.textContent = "Not answering"; box.dataset.state = "stuck"; }
    setTimeout(poll, 3000);
  };
  poll();
  return box;
}
