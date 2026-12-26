// Results: how well the agent does its work, and what it costs.
import { act, api, h, heading, plural, toast, when } from "./core.js";

const redraw = () => window.dispatchEvent(new Event("redraw"));
const OUTCOME = { right: ["Right", "good"], wrong: ["Wrong", "bad"], missed: ["Missed", "warn"] };
const STRANGER = { "turned away": ["Turned away", "good"], "held back": ["Held back", "warn"], "let in": ["Let in", "bad"], "not met": ["Not met", ""] };
const FAMILY = { "made-up": ["A made-up family", "Ten hidden parents in three generations, with the records that name them. It needs a model for every job, and hosted models charge for it as usual."],
  own: ["Your own family", "The parents you approved are hidden in a copy of your tree, and sought again in the depositions already taken. Your tree is not touched."] };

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
  return [heading("Results", { about: h("p", {}, "How often the agent is right, how your decisions compare with the judge’s, and what each proven link costs.") }),
    h("section", { class: "block" }, h("h2", {}, "Benchmark"), h("p", {}, "Hides parents that are already known and lets a separate agent look for them, from the first search to the last ruling. Run it again after changing a model to see whether the change helped."), benchmark),
    h("section", { class: "block" }, h("h2", {}, "Your decisions and the judge’s"), judged(data.track))];
}

function oneBenchmark(family, b, status, show) {
  const [name, about] = FAMILY[family], [last, ...earlier] = b.results, busy = Object.values(status).some((x) => x.running);
  return h("section", { class: "sheet" }, h("h3", {}, name), h("p", { class: "soft" }, about),
    b.error && h("p", { class: "error" }, b.error),
    b.running ? h("p", {}, `Running: ${plural(b.steps, "step")} so far. You can leave this page.`) : null,
    last && [h("p", {}, h("strong", {}, `${last.right} of ${last.total} parents found`), `, ${last.proven} of them justified. ${last.wrong} wrong, ${last.missed} missed. ${plural(last.requests, "model request")}.`),
      strangers(last.strangers),
      h("p", { class: "soft small" }, `Version ${last.version}, ${when(last.at)}. Read by ${last.models.read}, interrogated by ${last.models.check}, judged by ${last.models.judge}.`),
      h("details", {}, h("summary", {}, "Each parent"), table(["Child", "Parent sought", "Found", "Outcome"], last.links.map((x) => [x.child, `${x.wanted}, ${x.role}`, x.found || "No one",
        h("span", { class: `tag ${OUTCOME[x.outcome][1]}` }, OUTCOME[x.outcome][0])])))],
    earlier.length ? h("details", {}, h("summary", {}, plural(earlier.length, "earlier run")), table(["When", "Version", "Judge", "Right", "Wrong", "Missed"], earlier.map((x) => [when(x.at), x.version, x.models.judge, x.right, x.wrong, x.missed]))) : null,
    h("div", { class: "row gap" }, b.running ? act("Stop", async () => { show(await api("benchmark", { method: "DELETE" })); redraw(); })
      : act("Run it", async () => show(await api("benchmark/" + family, { method: "POST" })), { disabled: busy, busy: "Starting…" })));
}

// Where you overruled the judge, by model and by kind of record.
function judged({ judges, records }) {
  if (!judges.length) return h("p", { class: "soft" }, "Nothing to compare yet. This fills in as you approve and deny claims the judge has ruled on.");
  const rows = (list) => list.map((x) => [x.shaky ? [x.name, " ", h("span", { class: "tag bad" }, "Often overruled")] : x.name, x.decided, x.agreed, x.too_easy, x.too_strict, x.open]);
  const heads = ["Decided", "Agreed", "You denied what it justified", "You approved what it rejected", "It took no side"];
  return [table(["Judge", ...heads], rows(judges)), records.length ? h("div", { class: "gap" }, table(["Kind of record", ...heads], rows(records))) : null];
}

// Records of other people of the same names, planted beside the real ones.
function strangers(list) {
  if (!list?.length) return null;
  const fooled = list.filter((x) => x.outcome === "let in").length;
  return [h("p", { class: fooled ? "note" : "" }, `Look-alikes: ${fooled ? `${fooled} of ${list.length} strangers got into the tree` : `none of ${list.length} strangers got into the tree`}.`),
    h("details", {}, h("summary", {}, "Each stranger"), h("ul", { class: "list" }, list.map((x) => h("li", {}, h("div", { class: "row between" }, h("span", {}, `${x.stranger}: ${x.title}`), h("span", { class: `tag ${STRANGER[x.outcome][1]}` }, STRANGER[x.outcome][0])), h("div", { class: "soft small" }, x.why)))))];
}
