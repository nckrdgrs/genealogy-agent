// Results: how well the agent does its work, and what it costs.
import { act, api, h, heading, plural, toast, when } from "./core.js";

const redraw = () => window.dispatchEvent(new Event("redraw"));
const OUTCOME = { right: ["Right", "good"], wrong: ["Wrong", "bad"], missed: ["Missed", "warn"] };
const STRANGER = { "turned away": ["Turned away", "good"], "held back": ["Held back", "warn"], "let in": ["Let in", "bad"], "not met": ["Not met", ""] };
const FAMILY = { "made-up": ["A made-up family", "Ten hidden parents in three generations, with the records that name them. It needs a model for every job, and hosted models charge for it as usual."],
  searching: ["Choosing searches", "The made-up family again, with its records spread over ten archives and only 25 searches allowed. It runs twice: in the agent’s usual order, and with your model choosing each step. Use it to decide whether to turn that on."],
  own: ["Your own family", "The parents you approved are hidden in a copy of your tree, and sought again in the records already read. Your tree is not touched."] };

export const table = (heads, rows) => h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, heads.map((t) => h("th", {}, t)))), h("tbody", {}, rows.map((row) => h("tr", {}, row.map((x) => h("td", {}, x)))))));

export async function results() {
  const data = await api("results");
  const benchmark = h("div", { class: "stack-wide" });
  const show = (status) => {
    benchmark.replaceChildren(...Object.entries(status).map(([family, b]) => oneBenchmark(family, b, status, show)));
    if (Object.values(status).some((b) => b.running)) setTimeout(async () => {
      if (!benchmark.isConnected) return;
      try { show((await api("results")).benchmark); } catch (error) { toast(error.message); }
    }, 3000);
  };
  show(data.benchmark);
  return [heading("Results", { about: h("p", {}, "How often the agent is right, how often you agree with it, and what each proven link costs.") }),
    data.digests.length ? h("section", { class: "block" }, h("h2", {}, "Week by week"), weekly(data.digests[0]),
      data.digests.length > 1 ? h("details", {}, h("summary", {}, plural(data.digests.length - 1, "earlier week")), data.digests.slice(1).map(weekly)) : null) : null,
    data.scorecard.length ? h("section", { class: "block" }, h("h2", {}, "The models you use now"), h("p", {}, "What their last tests say. A model that decides must not accept a stranger, not even once."),
      table(["Job", "Model", "Result", ""], data.scorecard.map((x) => [x.job, x.model, h("span", { class: `tag ${x.state || "warn"}` }, { good: "Passed", bad: "Did not pass" }[x.state] || "Not known"), x.text]))) : null,
    h("section", { class: "block" }, h("h2", {}, "Benchmark"), h("p", {}, "Hides parents that are already known and lets a separate agent look for them, from the first search to the last answer. Run it again after changing a model to see whether the change helped."), benchmark),
    h("section", { class: "block" }, h("h2", {}, "Your decisions and the agent’s"), judged(data.track)),
    data.reader.corrections ? h("section", { class: "block" }, h("h2", {}, "What the reader learned from you"), h("p", {}, `You corrected ${plural(data.reader.corrections, "detail")} in what it read. Only the letters that were confused are kept, never a name.`),
      data.reader.lessons.length ? h("ul", {}, data.reader.lessons.map((x) => h("li", {}, x))) : h("p", { class: "soft" }, "No slip came up twice yet.")) : null,
    h("section", { class: "block" }, h("h2", {}, "Cost of a proven link"), spent(data.costs))];
}

// What a week brought, written by the agent on the Monday after it.
export function weekly(d) {
  const began = new Date(d.week + "T12:00"), day = (x) => x.toLocaleDateString(undefined, { day: "numeric", month: "long" });
  const people = (list, count, text) => h("ul", { class: "list" }, list.map((x) => h("li", {}, h("a", { href: `#/case/${x.personId}` }, x.name), text(x))), count > list.length ? h("li", { class: "soft" }, `And ${count - list.length} more.`) : null);
  return h("section", { class: "sheet" }, h("h3", {}, `${day(began)} to ${day(new Date(began.getTime() + 6 * 864e5))}`),
    h("p", {}, `${plural(d.done.searches, "search", "searches")}, ${plural(d.done.records, "record")} found, ${plural(d.done.readings, "record")} read, ${plural(d.done.rulings, "answer")} and ${plural(d.done.ruled_out, "wrong match", "wrong matches")} ruled out. ${plural(d.requests, "model request")}, $${d.dollars.toFixed(2)}.`),
    d.proven_count ? [h("p", {}, h("strong", {}, `Parents well supported for ${plural(d.proven_count, "person", "people")}`)), people(d.proven, d.proven_count, (x) => `: ${x.parents}`)] : h("p", { class: "soft" }, "No parents were well supported."),
    d.stuck_count ? h("details", {}, h("summary", {}, `${plural(d.stuck_count, "line")} stuck`), people(d.stuck, d.stuck_count, (x) => h("div", { class: "soft small" }, x.why))) : null,
    d.waiting.claims || d.waiting.searches ? h("p", {}, `Waiting for you when this was written: ${plural(d.waiting.claims, "question")} and ${plural(d.waiting.searches, "prepared search", "prepared searches")}.`) : null);
}

// How a run compares with the one before it, and what was different.
function since(last, before) {
  const more = last.right - before.right, wrong = last.wrong - before.wrong;
  const found = more ? `${Math.abs(more)} ${more > 0 ? "more" : "fewer"} found` : "As many found";
  const other = Object.entries({ read: "reads", check: "double-checks", judge: "decides" }).filter(([k]) => last.models[k] !== before.models[k]).map(([k, word]) => `${last.models[k]} ${word} instead of ${before.models[k]}`);
  if (last.version !== before.version) other.push(`version ${last.version} instead of ${before.version}`);
  return `${found} and ${wrong ? `${Math.abs(wrong)} ${wrong > 0 ? "more" : "fewer"} wrong` : "as many wrong"} than in the run before. ${other.length ? `What changed: ${other.join(", ")}.` : "Nothing was changed between them, so this is chance."}`.replace("As many found and as many wrong than", "As many found and as many wrong as");
}

function oneBenchmark(family, b, status, show) {
  const [name, about] = FAMILY[family], [last, ...earlier] = b.results, busy = Object.values(status).some((x) => x.running);
  return h("section", { class: "sheet" }, h("h3", {}, name), h("p", { class: "soft" }, about),
    b.error && h("p", { class: "error" }, b.error),
    b.running ? h("p", {}, `Running: ${plural(b.steps, "step")} so far. You can leave this page.`) : null,
    last && [h("p", {}, h("strong", {}, `${last.right} of ${last.total} parents found`), `, ${last.proven} of them well supported. ${last.wrong} wrong, ${last.missed} missed. ${plural(last.requests, "model request")}.`),
      earlier.length ? h("p", {}, since(last, earlier[0])) : null,
      last.usual ? h("p", { class: "note" }, `That was with the model choosing. In the usual order: ${last.usual.right} of ${last.usual.total} found, ${last.usual.wrong} wrong, with ${plural(last.usual.requests, "model request")}. `, last.better ? "Letting the model choose found more, with no more mistakes. Run it again to see whether that holds, then turn it on in Settings, Research." : "Letting the model choose was no better here, so leave it off.") : null,
      strangers(last.strangers),
      h("p", { class: "soft small" }, `Version ${last.version}, ${when(last.at)}. Read by ${last.models.read}, double-checked by ${last.models.check}, decided by ${last.models.judge}.`),
      h("details", {}, h("summary", {}, "Each parent"), table(["Child", "Parent sought", "Found", "Outcome"], last.links.map((x) => [x.child, `${x.wanted}, ${x.role}`, x.found || "No one",
        h("span", { class: `tag ${OUTCOME[x.outcome][1]}` }, OUTCOME[x.outcome][0])])))],
    earlier.length ? h("details", {}, h("summary", {}, plural(earlier.length, "earlier run")), table(["When", "Version", "Model that decides", "Right", "Wrong", "Missed"], earlier.map((x) => [when(x.at), x.version, x.models.judge, x.right, x.wrong, x.missed]))) : null,
    h("div", { class: "row gap" }, b.running ? act("Stop", async () => { show(await api("benchmark", { method: "DELETE" })); redraw(); })
      : act("Run it", async () => show(await api("benchmark/" + family, { method: "POST" })), { disabled: busy, busy: "Starting…" })));
}

// Where you overruled the judge, by model and by kind of record.
function judged({ judges, records }) {
  if (!judges.length) return h("p", { class: "soft" }, "Nothing to compare yet. This fills in as you approve and reject what the agent has answered.");
  const rows = (list) => list.map((x) => [x.shaky ? [x.name, " ", h("span", { class: "tag bad" }, "You often disagree")] : x.name, x.decided, x.agreed, x.too_easy, x.too_strict, x.open]);
  const heads = ["Decided", "Agreed", "You rejected what it supported", "You approved what it rejected", "It took no side"];
  return [table(["Model", ...heads], rows(judges)), records.length ? h("div", { class: "gap" }, table(["Kind of record", ...heads], rows(records))) : null];
}

const money = (n) => `$${n.toFixed(n && n < 0.1 ? 4 : 2)}`;

function spent(c) {
  const aside = [c.before.requests && `${plural(c.before.requests, "request")} (${money(c.before.dollars)}) came before the app noted what each was for.`,
    c.other.requests && `${plural(c.other.requests, "request")} (${money(c.other.dollars)}) went to tests and to records that fit nobody.`].filter(Boolean);
  return [h("p", {}, c.per_link ? [h("strong", {}, `${money(c.per_link.dollars)} for each of ${plural(c.proven, "proven link")}`), `, with ${c.per_link.requests} model requests and ${c.per_link.searches} requests to sources.`]
    : `No link is proven yet. So far: ${plural(c.requests, "model request")}, ${plural(c.searches, "request")} to sources, ${money(c.dollars)}.`),
    c.people.length ? h("details", {}, h("summary", {}, "By person"), table(["Person", "Proven links", "Model requests", "Requests to sources", "Cost"], c.people.map((p) => [h("a", { href: `#/case/${p.personId}` }, p.name), p.proven, p.requests, p.searches, money(p.dollars)])),
      c.more ? h("p", { class: "soft small" }, `And ${plural(c.more, "other")}.`) : null) : null,
    c.sources.length ? h("details", {}, h("summary", {}, "By source"), table(["Source", "Links it helped prove", "Records", "Requests", "Cost of reading"], c.sources.map((s) => [s.name, s.links, s.artifacts, s.searches, money(s.dollars)]))) : null,
    aside.length ? h("p", { class: "soft small" }, aside.join(" ")) : null];
}

// Records of other people of the same names, planted beside the real ones.
function strangers(list) {
  if (!list?.length) return null;
  const fooled = list.filter((x) => x.outcome === "let in").length;
  return [h("p", { class: fooled ? "note" : "" }, `Look-alikes: ${fooled ? `${fooled} of ${list.length} strangers got into the tree` : `none of ${list.length} strangers got into the tree`}.`),
    h("details", {}, h("summary", {}, "Each stranger"), h("ul", { class: "list" }, list.map((x) => h("li", {}, h("div", { class: "row between" }, h("span", {}, `${x.stranger}: ${x.title}`), h("span", { class: `tag ${STRANGER[x.outcome][1]}` }, STRANGER[x.outcome][0])), h("div", { class: "soft small" }, x.why)))))];
}
