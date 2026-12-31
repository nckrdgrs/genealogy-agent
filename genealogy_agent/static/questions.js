// The questions beside who someone's parents were: birth, death, homes, brothers and sisters, and marriage.
import { act, api, field, form, h, heading, KIN, mark, meta, strength, tabs, toast, values, VERDICTS, when } from "./core.js";
import { settled } from "./run.js";

const redraw = () => window.dispatchEvent(new Event("redraw"));
export const TAB = { birth: "Birth", death: "Death", residence: "Homes", siblings: "Brothers and sisters", marriage: "Marriage", divorce: "Divorce", widowed: "Widowed", children: "Children", military: "Military service", immigration: "Moving", naturalization: "Citizenship", baptism: "Baptism", burial: "Grave", obituary: "Obituary", probate: "Will or estate" };
const STATUS = { decide: ["Waiting for you", "warn"], open: ["Being researched", ""], answered: ["Answered", "good"], closed: ["Closed by you", ""] };

// The questions whose answer can be that there was none, and the fact that says so.
const NONE = { marriage: ["never married", "They never married"], siblings: ["no brothers or sisters", "They had no brothers or sisters"] };

// What a list says beneath a question.
export const gist = (q) => q.status === "decide" ? q.answers.slice(0, 3).join("; ") + (q.answers.length > 3 ? `, and ${q.answers.length - 3} more` : "") : q.known.length ? (q.status === "open" ? "So far: " : "") + q.known.slice(0, 4).join("; ") : "";
export const state = (q) => mark(VERDICTS[q.ruling]) || mark(STATUS[q.status]);

// The questions about one person, side by side. The parents have a page of their own.
export const caseTabs = (id, here, list) => tabs("Questions about this person", [[`#/case/${id}`, "Parents", here === "parents"], ...list.map((q) => [`#/case/${id}/${q.kind}`, TAB[q.kind] + (q.status === "decide" ? ` (${q.answers.length})` : ""), here === q.kind])]);

export async function question(id, kind) {
  const p = await api("questions/" + id);
  const q = p.questions.find((x) => x.kind === kind);
  if (!q) return [heading("This question is not open", { back: ["#/cases", "Back to Questions"] }), h("p", { class: "soft" }, "It is not asked about someone who may be living."), h("a", { href: `#/case/${id}` }, `Questions about ${p.name}`)];
  const decide = async (json, done) => {
    const { undo } = await api(`questions/${id}/${kind}`, { method: "POST", json });
    settled(done, undo);
  };
  return [heading(q.title, { back: ["#/cases", "Back to Questions"], actions: h("a", { class: "button", href: `#/person/${p.personId}` }, "Open the person"), about: meta([p.life, STATUS[q.status][0], p.off_limits && "May be living, so not searched for online"]) }),
    caseTabs(id, kind, p.questions),
    p.working ? null : h("p", { class: "note" }, "The agent is not working on this. ", follow(p)),
    q.closed && h("div", { class: "note row between" }, h("span", {}, `You closed this question ${when(q.closed.created_at)}.`, q.closed.note && ` ${q.closed.note}`), act("Reopen", () => decide({ action: "reopen" }, "Reopened."))),
    h("div", { class: "review" }, h("div", { class: "stack-wide" },
      h("section", {}, h("h2", {}, "In your tree"), q.known.length ? h("ul", { class: "cards" }, q.known.map((x) => h("li", {}, x))) : h("p", { class: "nothing" }, "Nothing yet."),
        q.claimed.length ? h("p", { class: "note gap" }, `Approving the suggested parents would add: ${q.claimed.join("; ")}. `, h("a", { href: `#/case/${id}` }, "Decide it there")) : null),
      h("section", {}, h("h2", {}, "In the records"), q.answers.length ? q.answers.map((a) => answer(p, q, a)) : h("p", { class: "nothing" }, q.status === "answered" ? "No record says anything else." : "No record answers this yet.")),
      q.looking.length > 0 && !q.closed ? h("section", {}, h("h2", {}, "Records to look for"), h("ul", {}, q.looking.map((x) => h("li", {}, [x.title, x.years].filter(Boolean).join(", "), `. ${x.why}`))),
        h("p", { class: "soft small" }, p.off_limits ? "Nothing is searched for while they may be living. Records you add are still examined." : ["The agent searches the sources that hold these. Those only you can open are prepared under ", h("a", { href: "#/leads" }, "To look up"), "."])) : null),
    h("aside", { class: "panel" }, h("section", {}, h("h3", {}, "The agent’s answer"), q.answers.length ? ruling(q) : h("p", { class: "soft" }, q.closed ? "The question is closed." : q.status === "answered" ? "Your tree already has this, so the agent is not looking for it." : "None yet. It goes on looking."), h("a", { href: `#/log/${id}` }, "See how the agent got this")),
      NONE[kind] && !q.closed && !q.answers.length && !q.known.length ? h("section", {}, h("h3", {}, "If you know there was none"), h("p", { class: "soft" }, "It is kept on their profile as a fact, and the agent stops looking."), act(NONE[kind][1], async () => {
        await api("person/" + id, { method: "PATCH", json: { stated: { [NONE[kind][0]]: true } } });
        toast("Saved. Undo is in History.");
        redraw();
      })) : null,
      q.closed ? null : h("section", {}, h("details", {}, h("summary", {}, "Close this question"), form({ class: "stack gap" }, (el) => decide({ action: "close", ...values(el) }, "Closed. You can reopen it here."),
        h("p", { class: "soft" }, "The agent stops looking for an answer. Use this when it is not worth pursuing."), field("Note, if you want one", "note", { maxLength: 1000 }), h("button", { type: "submit" }, "Close the question"))))))];
}

const ruling = (q) => h("div", {}, q.ruling ? [q.answers.length === 1 && h("p", {}, mark(VERDICTS[q.answers[0].verdict])), h("p", {}, q.ruling.justification), h("p", { class: "soft small" }, `${q.ruling.judge}, ${when(q.ruling.created_at)}`)]
  : h("p", { class: "soft" }, q.why_not ? `The agent gave no answer. ${q.why_not}` : "The agent has not weighed this yet."));

function answer(p, q, a) {
  return h("article", { class: "sheet" }, h("div", { class: "row between" }, h("h3", { class: "question" }, a.text), mark(VERDICTS[a.verdict]) || strength(a.strength)),
    a.differs.length ? h("p", { class: "note" }, `The tree has something else: ${a.differs.join("; ")}. If you approve this, choose between them under `, h("a", { href: "#/conflicts" }, "Conflicts"), ".") : null,
    h("ul", { class: "list" }, a.findings.map((f) => h("li", {}, h("a", { href: `#/artifacts/item/${f.assetId}` }, f.title), " ", f.hearsay && h("span", { class: "tag warn" }, "Secondhand"),
      h("div", { class: "soft small" }, meta([f.made, f.text !== a.text && f.text, f.quote && `“${f.quote}”`])), f.note && h("div", { class: "small" }, f.note), !f.stated && !f.note && h("div", { class: "small" }, "Inferred, not stated."),
      f.supports.length || f.against.length ? h("details", {}, h("summary", {}, `Why this is thought to be ${p.name}`), h("ul", {}, f.supports.map((x) => h("li", {}, x)), f.against.map((x) => h("li", { class: "warn-text" }, `Against: ${x}`)))) : null))),
    a.relation === "spouse_of" && !a.person.surname && h("p", { class: "soft small gap" }, "The record gives her married name, so her surname at birth is left empty."),
    h("div", { class: "row gap" }, answerButtons(p, q, a)));
}

// Approve or reject one answer. With `keys`, the letters A and R do it too.
export function answerButtons(p, q, a, finish = settled, keys = false) {
  const decide = (action, said) => async () => {
    const { undo } = await api(`questions/${p.personId}/${q.kind}`, { method: "POST", json: { action, answer: a.id } });
    finish(said, undo);
  };
  return [a.person ? adding(p, a, finish, keys) : act("Approve", decide("accept", "Approved."), { class: "main", "aria-label": `Approve: ${a.text}`, key: keys && "a" }),
    act("Reject", decide("reject", "Rejected."), { "aria-label": `Reject: ${a.text}`, class: "danger", key: keys && "r" })];
}

// A relative goes into the tree through the record that names them, as someone new or someone already here.
function adding(p, a, finish, keys) {
  const send = (type, who) => async () => {
    const made = await api(`artifact/${a.assetId}/people/${a.id}`, { method: "POST", json: { ...who, relations: [{ type, person_id: p.person_id }] } });
    finish(`${made.name} is in the tree.`, made.undo);
  };
  const person = { ...a.person, living: a.person.death_date ? "no" : "unknown" };
  const others = a.alike.filter((x) => x.id !== p.person_id);
  const half = a.relation === "sibling_of" && act("Add as half-brother or half-sister", send("half_sibling_of", { person }));
  return [others.map((x) => act(`This is ${x.name} ${x.life}, already here`.replace(" ,", ","), send(a.relation, { person_id: x.id }), { class: "main" })),
    act(others.length ? "Add as someone new" : a.relation === "spouse_of" ? "Add to the tree as married" : `Add as ${KIN[a.relation].toLowerCase()}`, send(a.relation, { person }), { class: others.length ? "" : "main", key: keys && !others.length && "a" }), half,
    h("a", { class: "button", href: `#/artifacts/item/${a.assetId}` }, "Check the details first")];
}

const follow = (p) => act(p.chosen ? "Stop researching them" : "Research them", async () => {
  await api("questions/" + p.personId, { method: "POST", json: { open: !p.chosen } });
  toast(p.chosen ? "The agent leaves them out from now on." : "The agent now looks for answers about them, their parents included.");
  redraw();
});

// The questions as they stand, for a person's own page.
export async function questionsOf(id, parents = []) {
  const settled = ["father", "mother"].every((role) => parents.some((k) => k.role === role && k.settled));
  const p = await api("questions/" + id);
  return h("section", {}, h("div", { class: "row between" }, h("h2", {}, "Questions"), p.chosen || !p.working ? follow(p) : null),
    p.working ? null : h("p", { class: "soft" }, "By itself the agent researches the starting person and direct ancestors you have confirmed. For anyone else in the active tree, you can ask it to."),
    h("ul", { class: "list boxed" }, caseLine(`#/case/${id}`, `Who were the parents of ${p.name}?`, parents.filter((k) => k.status !== "provisional").map((k) => k.name).join("; "), settled && mark(STATUS.answered)),
      p.questions.map((q) => questionLine(id, { ...q, ruling: "", answers: q.answers.map((a) => a.text) }))));
}

// One question in a list.
export const caseLine = (href, title, about, ...side) => h("li", { class: "line" }, h("div", { class: "line-main" }, h("a", { class: "line-title question", href }, title), about && h("div", { class: "soft small" }, about)), h("div", { class: "line-side" }, side));
export const questionLine = (id, q) => caseLine(`#/case/${id}/${q.kind}`, q.title, gist(q), state(q));

export const waitingFor = (list) => list.flatMap((p) => p.questions.filter((q) => q.status === "decide").map((q) => ({ ...q, personId: p.personId })));
