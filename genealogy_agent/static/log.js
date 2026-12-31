// The Agent page: its jobs down the left, and on the right the steps of the one that is open, each with what was sent and what came back.
// New jobs arrive by themselves, and only what changed is drawn again, so opened steps, selected text and the place on the page stay as they are.
import { api, field, h, heading as title, linked, plural, toast, VERDICTS } from "./core.js";

const WORD = { running: "Running", success: "Done", failed: "Failed" };
// The kinds of job as the server names them, and what they are called here.
const JOB = { Discovery: "Search", Deposition: "Read", Interrogation: "Double-check", Ruling: "Decide", Advice: "Weigh a conflict", Review: "Look back", Request: "Request", Inbox: "Inbox", "Judge test": "Test of deciding" };
const PURPOSE = { read: "Read the record", check: "Double-check the match", judge: "Decide the answer", plan: "Plan the search", ocr: "Copy the text with OCR" };
const jobName = (phase) => JOB[phase] || phase;
const PAGE = 60;
const clock = (iso) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });

function took(a) {
  const seconds = Math.max(0, Math.round((new Date(a.finished_at || Date.now()) - new Date(a.started_at)) / 1000));
  return seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
}

function dayOf(iso) {
  const date = new Date(iso), today = new Date(), yesterday = new Date();
  yesterday.setDate(today.getDate() - 1);
  if (date.toDateString() === today.toDateString()) return "Done today";
  if (date.toDateString() === yesterday.toDateString()) return "Yesterday";
  return date.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long", year: "numeric" });
}

// Addresses are easier to read without their %20s.
function plain(text) {
  try { return decodeURIComponent(text.replaceAll("+", " ")); } catch { return text; }
}

const status = (a) => h("span", { class: `status ${a.status}` }, WORD[a.status]);
const time = (a) => {
  const el = h("span", {}, took(a));
  if (a.status === "running") el.dataset.since = a.started_at;
  return el;
};

// What a model said ----------------------------------------------------------------------------

const KEY = { ruling: "Answer", justification: "Reasons", relies_on: "Relies on", leads: "Records to look for", missing: "What is missing", stated: "Stated outright", against: "Against", argument: "Weighing it up", same_person: "Same person", deductive: "What must be true", inductive: "What is likely" };
const keyName = (key) => KEY[key] || (key[0].toUpperCase() + key.slice(1)).replaceAll("_", " ");
const empty = (x) => x === null || x === undefined || x === "" || (typeof x === "object" && !Object.keys(x).length);

// An answer in JSON, laid out as names and values. What is empty is left out.
function laidOut(x) {
  if (typeof x === "boolean") return x ? "Yes" : "No";
  if (typeof x !== "object") return VERDICTS[x]?.[0] || String(x);
  if (Array.isArray(x)) return x.every((y) => typeof y !== "object" && String(y).length < 25) ? x.map(laidOut).join(", ") : h("ol", { class: "told-list" }, x.filter((y) => !empty(y)).map((y) => h("li", {}, laidOut(y))));
  return h("dl", { class: "told" }, Object.entries(x).filter(([, y]) => !empty(y)).flatMap(([key, y]) => [h("dt", {}, keyName(key)), h("dd", {}, laidOut(y))]));
}

function readable(reply) {
  try {
    const found = JSON.parse(reply.slice(reply.indexOf("{"), reply.lastIndexOf("}") + 1));
    return Object.values(found).every(empty) ? h("p", { class: "soft" }, "Nothing to report. Every part of the answer is empty.") : laidOut(found);
  } catch { return h("div", { class: "said" }, reply); }
}

let exact = localStorage.getItem("exact") === "1"; // whether texts show word for word
const pane = (name, about, ...body) => h("section", { class: "pane" }, h("h4", {}, name, about && h("span", { class: "soft small" }, about)), h("div", { class: "pane-body", tabIndex: 0 }, body));

// One request to a model: all it was sent beside all it answered.
function exchange(x, a) {
  const pictures = x.images ? plural(x.images, "picture") + " of the record went along." : "";
  const waiting = a.status === "running" ? "Waiting for the answer…" : a.status === "failed" ? `No answer. ${a.detail}` : "It answered with nothing.";
  return h("div", { class: "panes" },
    pane("Sent to the model", x.tokens_in ? `${x.tokens_in.toLocaleString()} tokens` : "", exact
      ? h("pre", {}, [x.system && `SYSTEM\n${x.system}`, `USER\n${x.prompt}`, pictures && `[${pictures}]`].filter(Boolean).join("\n\n"))
      : [x.prompt && h("div", { class: "said" }, x.prompt), pictures && h("p", { class: "soft" }, pictures), x.system && h("details", {}, h("summary", {}, "Its standing instructions"), h("div", { class: "said" }, x.system))]),
    pane("The model’s answer", x.tokens_out ? `${x.tokens_out.toLocaleString()} tokens` : "", !x.reply ? h("p", { class: "soft" }, waiting) : exact ? h("pre", {}, x.reply) : readable(x.reply)));
}

// The steps of a job ---------------------------------------------------------------------------

const opened = new Map(); // step id: whether the user opened it. Steps start folded
const texts = new Map(); // request id: what was sent and answered, once finished

function step(a) {
  const model = Boolean(a.purpose), body = h("div", { class: "step-body" });
  const show = async () => {
    if (!model) {
      const [, method, address] = /^([A-Z]+) (.*)$/s.exec(a.label) || [0, "", a.label];
      return body.replaceChildren(h("div", { class: "panes" }, pane("Sent to the site", method, h("div", { class: "said log-address" }, exact ? address : plain(address))),
        pane("What came back", "", h("p", { class: a.status === "failed" ? "log-why" : "" }, a.detail || (a.status === "running" ? "Waiting for the site…" : "Nothing was noted.")))));
    }
    try {
      const x = texts.get(a.id) || await api(`action/${a.id}/exchange`);
      if (a.status !== "running") texts.set(a.id, x);
      if (texts.size > 60) texts.delete(texts.keys().next().value);
      body.replaceChildren(exchange(x, a));
    } catch (error) { body.replaceChildren(h("p", { class: "soft" }, error.message)); }
  };
  const box = h("details", { class: `step ${a.status}`, open: opened.get(a.id) ?? false, ontoggle: () => { if (box.open && !body.firstChild) show(); } },
    h("summary", { onclick: () => opened.set(a.id, !box.open) }, h("span", { class: "step-name" }, h("strong", {}, model ? PURPOSE[a.purpose] || a.purpose : /openai|anthropic|\/v1 · /.test(a.label) ? "Ask a model" : "Ask a site"), h("span", { class: "soft small" }, model ? a.model : siteOf(a.label))),
      h("span", { class: "step-facts" }, model && a.tokens_in ? h("span", {}, `${a.tokens_in.toLocaleString()} in, ${a.tokens_out.toLocaleString()} out`) : null, time(a), status(a))), body);
  if (box.open) show();
  return box;
}

const siteOf = (label) => { try { return new URL(label.split(" ").find((x) => /^https?:/.test(x))).host; } catch { return ""; } };

function details(a) {
  const steps = a.requests.length ? a.requests : a.phase === "Request" ? [a] : [];
  const failed = steps.filter((r) => r.status === "failed").length;
  const toggle = h("button", { type: "button", onclick: () => {
    exact = !exact;
    localStorage.setItem("exact", exact ? "1" : "0");
    window.dispatchEvent(new Event("exact"));
  } }, exact ? "Show plain view" : "Show exact text");
  return [h("header", { class: "job-top" }, h("div", {}, h("h2", {}, `${jobName(a.phase)}: ${plain(a.label)}`),
    h("p", { class: "soft" }, status(a), h("span", {}, `${new Date(a.started_at).toLocaleDateString([], { dateStyle: "medium" })}, ${clock(a.started_at)}`), h("span", {}, "Took ", time(a)), a.person && h("a", { href: `#/case/${a.personId}` }, a.person))), steps.length ? toggle : null),
  a.detail && h("p", { class: a.status === "failed" ? "error" : "outcome" }, a.status !== "failed" && h("strong", {}, "Came to: "), VERDICTS[a.detail.toLowerCase()]?.[0] || a.detail),
  steps.length ? [h("h3", {}, `${plural(steps.length, "step")}${failed ? `, ${failed} failed` : ""}`), steps.map(step)] : h("p", { class: "soft" }, "This job sent nothing to a model or a site.")];
}

// The page -------------------------------------------------------------------------------------

const wanted = { status: "", phase: "", person_id: "", q: "" }; // kept while the user looks at other screens
const QUEUED = 3, MORE = 50;
const folded = new Set(JSON.parse(localStorage.getItem("folded") || "[]")); // the groups of jobs the user folded away
let chosen = 0; // the job the user opened; 0 follows the latest

export async function log(person = "") {
  if (person) { Object.assign(wanted, { status: "", phase: "", person_id: person, q: "" }); chosen = 0; }
  const jobs = new Map(); // id: the job as last sent
  const drawn = new Map(); // id or heading: { mark, el }
  let more = false, asked = 0, seen = false, limit = QUEUED, queueMark = "", shownMark = "";
  const ask = (extra) => api("actions?" + new URLSearchParams({ ...wanted, limit: PAGE, ...extra }));
  const choices = await api("actions/choices");

  const now = h("div", { class: "now" });
  const list = h("div", { class: "jobs-list" }), queue = h("div", {});
  const open = h("section", { class: "job", "aria-label": "The job that is open", "aria-live": "off" });
  const older = h("button", { type: "button", class: "hide", onclick: async () => {
    older.disabled = true;
    const mine = asked;
    try {
      // Jobs of a folded day stay out of sight, so carry on to a day that shows.
      for (let n = 0, last; n < 20 && (!n || (more && folded.has(last))); n++) {
        const page = await ask({ before: Math.min(...jobs.keys()) });
        if (mine !== asked) break;
        for (const a of page.steps) jobs.set(a.id, a);
        more = page.more;
        last = dayOf(newest().at(-1).started_at);
      }
      if (mine === asked) show();
    } catch (error) { toast(error.message); }
    older.disabled = false;
  } }, "Show older");

  function element(key, mark, make) {
    if (drawn.get(key)?.mark !== mark) drawn.set(key, { mark, el: make() });
    return drawn.get(key).el;
  }

  // The name of a group of jobs. Clicking it folds the group away or brings it back.
  const group = (key, text) => h("h2", { class: "jobs-head" }, h("button", { type: "button", "aria-expanded": String(!folded.has(key)), onclick: (e) => {
    if (!folded.delete(key)) folded.add(key);
    localStorage.setItem("folded", JSON.stringify([...folded].slice(-30)));
    e.currentTarget.setAttribute("aria-expanded", String(!folded.has(key)));
    show();
  } }, text));
  const queueName = h("span", {}), queueBody = h("div", {});
  queue.append(group("queue", queueName), queueBody);

  // One job in the list on the left. Choosing it opens it on the right.
  const job = (a) => h("button", { type: "button", class: `job-line ${a.status}`, "aria-current": a.id === current()?.id ? "true" : null, "data-id": a.id, onclick: () => { chosen = a.id; show(); } },
    h("span", { class: "job-title" }, `${jobName(a.phase)}: ${plain(a.label)}`),
    h("span", { class: "job-about" }, status(a), h("span", { class: "soft" }, clock(a.started_at)), a.requests.length ? h("span", { class: "soft" }, plural(a.requests.length, "step")) : null));

  const newest = () => [...jobs.values()].sort((x, y) => y.id - x.id);
  function current() {
    if (jobs.has(chosen)) return jobs.get(chosen);
    const all = newest();
    return all.find((a) => a.status === "running") || all[0];
  }

  function show() {
    const nodes = [], all = newest(), running = all.filter((a) => a.status === "running"), here = current();
    const add = (a) => nodes.push(element(a.id, JSON.stringify([a, a.id === here?.id]), () => job(a)));
    if (running.length) {
      nodes.push(element("now", "now", () => group("now", "Now")));
      if (!folded.has("now")) running.forEach(add);
    }
    queueBody.classList.toggle("hide", folded.has("queue"));
    nodes.push(queue);
    let day = "";
    for (const a of all.filter((x) => x.status !== "running")) {
      if (dayOf(a.started_at) !== day) {
        day = dayOf(a.started_at);
        nodes.push(element(day, day, () => group(day, day)));
      }
      if (!folded.has(day)) add(a);
    }
    if (!all.length) {
      const text = wanted.status || wanted.phase || wanted.q || wanted.person_id ? "No job matches." : "Nothing yet. Each search, record read and answer appears here as it happens.";
      nodes.push(element("none", text, () => h("p", { class: "soft jobs-none" }, text)));
    }
    const keep = new Set(nodes), focus = list.contains(document.activeElement) && document.activeElement.dataset.id;
    for (const child of [...list.children]) if (!keep.has(child)) child.remove();
    nodes.forEach((node, i) => { if (list.children[i] !== node) list.insertBefore(node, list.children[i] || null); });
    if (focus && !list.contains(document.activeElement)) list.querySelector(`[data-id="${focus}"]`)?.focus();
    older.classList.toggle("hide", !more);
    openJob(here);
  }

  function openJob(a) {
    const mark = JSON.stringify([a, exact]);
    if (mark === shownMark) return;
    shownMark = mark;
    open.replaceChildren(...(a ? details(a) : [h("p", { class: "soft" }, "Choose a job to see its steps.")]).flat(3).filter(Boolean));
  }

  // The switch that pauses the agent, and what it is doing.
  function heading(page) {
    const mark = JSON.stringify([page.paused, page.activity, page.blockers]);
    if (now.dataset.mark === mark) return;
    now.dataset.mark = mark;
    const button = h("button", { type: "button", class: page.paused ? "main" : "", onclick: async () => {
      button.disabled = true;
      try { await api("agent", { method: "POST", json: { paused: !page.paused } }); await refresh(); window.dispatchEvent(new Event("agent-changed")); } catch (error) { toast(error.message); }
      button.disabled = false;
    } }, page.paused ? "Resume the agent" : "Pause the agent");
    now.replaceChildren(h("div", { class: "row between nowrap" }, h("p", {}, page.paused ? "The agent is paused. It does no research until you resume it." : page.activity), button), ...page.blockers.map((b) => h("p", { class: "note" }, linked(b))));
  }

  // The searches whose turn has not come. A few show at first, because hundreds may be waiting.
  async function refreshQueue() {
    const mine = asked, apart = Boolean(wanted.status) || !["", "Discovery"].includes(wanted.phase);
    queue.classList.toggle("hide", apart);
    if (apart) return;
    const page = await api("queue?" + new URLSearchParams({ person_id: wanted.person_id, q: wanted.q, limit }));
    if (mine !== asked || queueMark === JSON.stringify(page)) return;
    queueMark = JSON.stringify(page);
    queueName.textContent = `Up next (${page.total.toLocaleString()})`;
    queueBody.replaceChildren(page.held ? h("p", { class: "soft jobs-none" }, page.held) : "", ...page.jobs.length ? page.jobs.map((x) => h("div", { class: "job-line queued" }, h("span", { class: "job-title" }, x.label), h("span", { class: "job-about" }, h("a", { href: `#/case/${x.personId}` }, x.person),
        x.resting_until && h("span", { class: "soft" }, `Waiting until ${new Date(x.resting_until).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" })} to ask ${x.source} again. ${x.error}`))))
        : [h("p", { class: "soft jobs-none" }, "No searches are waiting.")],
      page.total > page.jobs.length && limit + MORE <= 1000 ? h("button", { type: "button", class: "link jobs-more", onclick: () => { limit += MORE; refreshQueue().catch((error) => toast(error.message)); } }, "Show more") : "");
  }

  // Asks for the newest jobs. What the answer covers replaces what was known, and older pages stay.
  async function refresh() {
    const mine = asked;
    const page = await ask({});
    if (mine !== asked) return;
    const from = page.more ? page.steps.at(-1).id : 0;
    if (!page.more || !jobs.size) more = page.more;
    // More than a page may have arrived while the tab was hidden. Start again rather than leave a gap.
    if (page.more && jobs.size && !page.steps.some((a) => jobs.has(a.id))) { jobs.clear(); more = true; }
    for (const id of [...jobs.keys()]) if (id >= from) jobs.delete(id);
    for (const a of page.steps) jobs.set(a.id, a);
    heading(page);
    show();
  }

  function change(what) {
    Object.assign(wanted, what);
    asked++;
    chosen = 0;
    jobs.clear();
    limit = QUEUED;
    Promise.all([refresh(), refreshQueue()]).catch((error) => toast(error.message));
  }

  let round = 0;
  async function poll() {
    if (list.isConnected) seen = true; else if (seen) return window.removeEventListener("exact", show);
    if (!document.hidden) {
      for (const el of open.querySelectorAll("[data-since]")) el.textContent = took({ started_at: el.dataset.since });
      try {
        await refresh();
        if (++round % 3 === 0) await refreshQueue(); // it takes more working out than the rest
      } catch { /* the next try may work */ }
    }
    setTimeout(poll, 1500);
  }

  await Promise.all([refresh(), refreshQueue()]);
  window.addEventListener("exact", show);
  setTimeout(poll, 1500);
  let typing;
  return [title("Agent", { about: h("p", {}, "Each job the agent does, with what it sent to the models and sites and what came back.") }), now,
    h("div", { class: "fields filters" },
      field("Show", "status", { value: wanted.status, options: [["", "Everything"], ["running", "Running"], ["failed", "Failed"], ["success", "Done"]], onchange: (e) => change({ status: e.target.value }) }),
      field("Kind of job", "phase", { value: wanted.phase, options: [["", "Every kind"], ...choices.phases.map((p) => [p, jobName(p)])], onchange: (e) => change({ phase: e.target.value }) }),
      field("Person", "person_id", { value: wanted.person_id, options: [["", "Everyone"], ...choices.people.map((p) => [p.personId, p.name])], onchange: (e) => change({ person_id: e.target.value }) }),
      field("Search", "q", { type: "search", value: wanted.q, placeholder: "A site, a model, a name", oninput: (e) => {
        clearTimeout(typing);
        typing = setTimeout(() => change({ q: e.target.value }), 300);
      } })),
    h("div", { class: "work" }, h("nav", { class: "jobs", "aria-label": "Jobs" }, list, older), open)];
}

// How the agent is doing, in the bar on every screen. It opens the Agent page, where it can be paused.
export function agentStatus() {
  const word = h("span", {}, "Connecting");
  let seen = false;
  const box = h("a", { class: "agent", href: "#/log" }, h("span", {}, "Agent: "), word);
  const refresh = async () => {
    const page = await api("actions?limit=1"), stuck = !page.paused && page.blockers.length;
    box.dataset.state = page.paused ? "paused" : stuck ? "stuck" : "working";
    word.textContent = page.paused ? "Paused" : stuck ? "Needs attention" : "Working";
    box.title = page.paused ? "No research until you resume it." : page.activity;
  };
  const again = () => refresh().catch(() => {});
  window.addEventListener("agent-changed", again);
  const poll = async () => {
    if (box.isConnected) seen = true; else if (seen) return window.removeEventListener("agent-changed", again);
    if (!document.hidden) try { await refresh(); } catch { word.textContent = "Not answering"; box.dataset.state = "stuck"; }
    setTimeout(poll, 3000);
  };
  poll();
  return box;
}
