// One decision at a time: what it is in a sentence, what is new, the record beside it, and the next one straight after.
import { doubt, decide, reasons } from "./cases.js";
import { act, api, h, heading, plural, toast, VERDICTS } from "./core.js";
import { lookup, lookupPage } from "./manage.js";
import { answerButtons } from "./questions.js";
import { changes, level, viewer } from "./record.js";
import { conflictParts } from "./review.js";
import { address, again, following, forget, keepUp, load, move, previous, setOf, skip, told, wholePage } from "./run.js";

const fold = (title, ...body) => h("details", {}, h("summary", {}, title), h("div", { class: "gap-small" }, body));
const bullets = (list, attrs) => list.map((x) => h("li", attrs || {}, x));
const why = (supports, against) => h("ul", {}, bullets(supports), bullets(against.map((x) => `Against: ${x}`), { class: "warn-text" }));

export async function deck(name = "all", key = "") {
  const items = await load(name), run = keepUp(name, items, key === "done" ? "" : key), [, , home, title] = setOf(name);
  if (!key) {
    key = following() || "done";
    history.replaceState(null, "", address(name, key));
  }
  const x = items.find((i) => i.key === key), at = run.keys.indexOf(key) + 1;
  const bar = (...more) => h("div", { class: "deck-bar" }, h("a", { href: home }, title === "To look up" ? "Back to the list" : `Back to ${title}`), at ? h("div", { class: "deck-at" }, h("strong", {}, `${at} of ${run.keys.length}`), h("progress", { max: run.keys.length, value: run.keys.filter((k) => !run.waiting.has(k)).length, "aria-label": "Decided so far" })) : null,
    h("div", { class: "row deck-do" }, more));
  if (key === "done") return finished(run, bar());
  if (!x) return [bar(following(key) ? act("Next", () => move(key), { key: "s", class: "main" }) : null), heading("This is decided"), h("p", { class: "soft" }, "It is no longer waiting for you, or what it rested on has changed.")];

  const box = h("div", { class: "deck" });
  // Nothing here can be pressed again once it is decided, while the next one loads.
  const finish = (message, made) => { box.inert = true; told(message, made); move(key); };
  const { left, right, lead = x.summary } = await SHOWN[x.kind](x, finish);
  const before = previous(key);
  box.append(bar(before && act("Previous", () => { location.hash = address(name, before); }, { key: "p" }), act("Skip", () => skip(key), { key: "s" })),
    h("header", { class: "deck-top" }, h("h1", {}, x.title), h("div", { class: "row deck-about" }, h("a", { href: `#/person/${x.person.personId}` }, x.person.name), x.person.life && h("span", { class: "soft" }, x.person.life), level(x)), lead && (x.parts?.length ? h("dl", { class: "lead parts" }, x.parts.map(([label, text]) => h("div", {}, h("dt", {}, label), h("dd", {}, text)))) : h("p", { class: "lead" }, lead))),
    h("div", { class: `deck-body ${left ? "" : "alone"}` }, left && h("div", { class: "deck-left" }, left), right));
  return [box];
}

function finished(run, bar) {
  const left = run.keys.filter((k) => run.waiting.has(k)).length, gone = run.keys.length - left;
  forgetWhenEmpty(left);
  return [bar, heading(!run.keys.length ? "Nothing to review" : left ? "That is all of them for now" : "All done"),
    h("p", { class: "lead" }, [gone && `You decided ${gone}.`, left && `You skipped ${left}.`].filter(Boolean).join(" ") || "Nothing here is waiting for you. The agent adds more as it finds records."),
    h("div", { class: "row" }, left ? act(`Go through the ${plural(left, "skipped one")}`, again, { class: "main" }) : h("a", { class: "button main", href: "#/todo" }, "See what else needs you"), h("a", { class: "button", href: "#/underway" }, "See what is with the agent"))];
}

const forgetWhenEmpty = (left) => { if (!left) forget(); };

// What speaks against a decision comes before the buttons.
const notes = (list) => list.length ? h("div", {}, list.map((t) => h("p", { class: "note small" }, t))) : null;

const everything = (x) => h("p", { class: "small" }, wholePage(x.href, x.key, "See everything about this question"));

async function parents(x, finish) {
  const p = await api("proposal/" + x.claim), ruling = p.rulings.find((r) => r.standing);
  const flags = p.evidence.flatMap((e) => [[e.sibling ? "Sibling" : "Child", e.child], ["Father", e.father], ["Mother", e.mother]].flatMap(([label, who]) => (who?.flags || []).map((f) => `${label}: ${f}`)));
  return {
    left: viewer(p.evidence.map((e) => ({ assetId: e.artifact.assetId, title: e.artifact.title, quotes: [e.child, e.father, e.mother].filter(Boolean).flatMap((who) => [who.quote, who.relation]) }))),
    right: h("aside", { class: "panel" }, notes([...p.conflicts, ...flags]), x.kind === "doubt" ? doubt(p, finish) : decide(p, finish, true), changes(x.lines),
      h("section", { class: "folds" },
        fold("Why the agent thinks so", ruling ? [h("p", {}, h("strong", {}, `${VERDICTS[ruling.verdict][0]}. `), ruling.justification), ruling.missing && h("p", {}, h("strong", {}, "What would settle it: "), ruling.missing), reasons(ruling.deductive, ruling.inductive)]
          : [h("p", {}, p.argument), reasons(p.reasoning.filter((s) => s.kind === "deductive"), p.reasoning.filter((s) => s.kind === "inductive"))]),
        fold(`Why this is thought to be ${x.person.name}`, p.evidence.map((e) => [p.evidence.length > 1 && h("h4", {}, e.artifact.title), why(e.supports, e.against), !e.stated && h("p", { class: "small" }, "The record does not state the relationship outright. It is inferred from the household.")])),
        everything(x))),
  };
}

async function answer(x, finish) {
  const p = await api("questions/" + x.person.personId), q = p.questions.find((y) => y.kind === x.question), a = q?.answers.find((y) => y.id === x.answer);
  if (!a) throw new Error("This has changed since the list was made. Go back and open it again.");
  return {
    left: viewer(a.findings.map((f) => ({ assetId: f.assetId, title: f.title, quotes: [f.quote || p.name, f.words] }))),
    right: h("aside", { class: "panel" }, notes(a.differs.length ? [`The tree has something else: ${a.differs.join("; ")}. If you approve this, both are kept until you choose between them under Conflicts.`] : []),
      h("section", { class: "stack decide" }, h("h3", {}, "Your decision"), a.person && !a.person.surname && a.relation === "spouse_of" ? h("p", { class: "soft small" }, "The record gives her married name, so her surname at birth is left empty.") : null, answerButtons(p, q, a, finish, true)),
      changes(x.lines),
      h("section", { class: "folds" },
        q.known.length ? fold("Already in your tree", h("ul", {}, bullets(q.known))) : null,
        fold("Why the agent thinks so", q.ruling ? h("p", {}, q.ruling.justification) : h("p", { class: "soft" }, q.why_not || "The agent has not weighed this yet.")),
        fold(`Why this is thought to be ${p.name}`, a.findings.map((f) => [a.findings.length > 1 && h("h4", {}, f.title), why(f.supports, f.against), !f.stated && !f.note && h("p", { class: "small" }, "Inferred, not stated.")])),
        everything(x))),
  };
}

function relationship(x, finish) {
  const say = (accept) => async () => {
    const made = await api("deductions", { method: "POST", json: { a: x.a, type: x.type, b: x.b, accept } });
    finish(accept ? "Approved." : "Noted as wrong. Go to Conflicts to say which fact is wrong.", made);
  };
  return { lead: null, left: h("section", {}, h("h2", {}, "It follows from your tree"), h("ol", { class: "cards" }, x.premises.map((t) => h("li", {}, `${t[0].toUpperCase()}${t.slice(1)}.`)), h("li", { class: "so" }, `So ${x.title}`))),
    right: h("aside", { class: "panel" }, h("section", { class: "stack decide" }, h("h3", {}, "Your decision"), h("p", { class: "soft" }, `${x.fills ? "If it is right, it is added to your tree. " : ""}If it is wrong, one of the facts must be wrong, and it moves to Conflicts.`),
      h("div", { class: "pair" }, act("Approve", say(true), { class: "main", key: "a" }), act("Reject", say(false), { class: "danger", key: "r" })))) };
}

async function conflict(x, finish) {
  const c = (await api("conflicts?trees=all")).conflicts.find((y) => y.key === x.key);
  if (!c) throw new Error("This has changed since the list was made. Go back and open it again.");
  const { sides, others, side } = conflictParts(c, finish, (href, text) => wholePage(href, x.key, text));
  return { lead: x.summary, left: [sides, viewer(c.sides.map((s) => ({ assetId: s.assetId, title: s.source || "Record", quotes: [s.quote] }))), others], right: side };
}

async function search(x, finish) {
  const p = await api("leads/" + x.person.personId);
  const r = x.kind === "search" ? p.requests.find((y) => y.requestId === x.request) : p.leads.find((y) => y.id === x.lead);
  if (!r) { toast("This is finished already."); throw new Error("This is finished already. Go back and open the next one."); }
  return { lead: null, left: null, right: h("div", {}, x.kind === "search" ? lookup(r, finish, true) : lookupPage({ ...r, personId: x.person.personId }, finish, true), h("p", {}, h("a", { href: `#/leads/person/${x.person.personId}` }, `Everything to look up for ${x.person.name}`))) };
}

const SHOWN = { parents, doubt: parents, answer, relationship, conflict, search, page: search };
