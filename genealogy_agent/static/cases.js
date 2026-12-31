// Questions: every one that is open about the family, then one page for who someone's parents were. Your tree beside the records, the agent's answer, your decision.
import { act, api, check, everyTree, field, form, h, heading, highlighted, listing, mark, meta, outside, plural, scan, someone, standing, strength, toast, values, VERDICTS, when } from "./core.js";
import { caseTabs, gist, question, TAB, waitingFor } from "./questions.js";
import { namedPeople } from "./relatives.js";

const redraw = () => window.dispatchEvent(new Event("redraw"));
const full = (p) => p && `${p.given} ${p.surname}`.trim();
const cap = (s) => s[0].toUpperCase() + s.slice(1);
const STATES = { settled: ["Closed", "good"], review: ["Waiting for you", "warn"], waiting: ["Waiting for you", "warn"], searching: ["Being researched", ""], unresolved: ["Stuck for now", "bad"] };
const HELD = { yes: ["Same person", "good"], unsure: ["Maybe someone else", "warn"], "not asked": ["Not double-checked", ""] };

// The question that suggested parents put to you.
export const asks = (c) => c.claim.includes(" and ") ? `Were ${c.claim} the parents of ${c.name}?` : `Was ${c.claim} a parent of ${c.name}?`;

export async function cases(which = "active") {
  const trees = "?trees=" + (which === "all" ? "all" : "active");
  const [list, asked, appeals] = await Promise.all([api("cases" + trees), api("questions" + trees), api("appeals" + trees)]);
  const verdict = (c) => c.doubted ? h("span", { class: "tag warn" }, "New records speak against it") : c.on_appeal ? h("span", { class: "tag" }, "Taking a second look") : mark(VERDICTS[c.ruling]) || h("span", { class: "tag" }, "No answer yet");
  const lives = new Map([...asked, ...list].map((p) => [p.personId, p]));
  const yours = [...list.filter((c) => c.pending || c.doubted).map((c) => ({ href: `#/case/${c.personId}`, title: asks(c), cells: [someone(c.name, c.life), verdict(c)] })),
    ...waitingFor(asked).map((q) => ({ href: `#/case/${q.personId}/${q.kind}`, title: q.title, about: gist(q), cells: [someone(lives.get(q.personId).name, lives.get(q.personId).life), mark(VERDICTS[q.ruling]) || h("span", { class: "tag" }, q.answers.length > 1 ? `${q.answers.length} possible answers` : "No answer yet")] }))];
  // The rest take one row for each person, with the questions they are about side by side.
  const settled = (c) => c.settled;
  const group = (parents, others, look) => [...lives.keys()].flatMap((id) => {
    const p = lives.get(id), c = list.find((x) => x.personId === id && !x.pending && !x.doubted && parents(x));
    const kinds = [c && ["", "Parents"], ...(asked.find((x) => x.personId === id)?.questions || []).filter(others).map((q) => [q.kind, TAB[q.kind]])].filter(Boolean);
    return kinds.length ? [{ href: `#/case/${id}${kinds[0][0] && "/" + kinds[0][0]}`, title: p.name, about: p.life, cells: [h("div", { class: "row above" }, kinds.map(([kind, name]) => h("a", { href: `#/case/${id}${kind && "/" + kind}` }, name))), look(c)] }] : [];
  });
  const open = group((c) => !settled(c), (q) => q.status === "open", (c) => [c ? mark(STATES[c.state]) || h("span", { class: "tag" }, "Waiting its turn") : h("span", { class: "tag" }, "Being researched"), c?.reason && h("div", { class: "soft small" }, c.reason)]);
  const done = group(settled, (q) => q.status === "answered" || q.status === "closed", (c) => c?.decided ? h("span", { class: "tag good" }, "Parents approved") : h("span", { class: "tag good" }, c ? "Parents in your tree" : "Answered"));
  return [heading("Questions", { about: h("p", {}, "The agent found an answer and needs your yes or no.") }),
    yours.length ? listing(["Question", "Person", "Agent’s answer"], yours, { label: "Waiting for you" }) : h("p", { class: "nothing" }, lives.size ? "Nothing needs your answer. The agent adds more as it finds records." : "No questions yet. They open once the active tree has a starting person."),
    rehear(appeals, trees),
    open.length ? h("section", { class: "block after" }, h("h2", {}, "Still being researched"), h("p", { class: "soft" }, "Nothing for you to do here yet."), listing(["Person", "Looking for", "How it stands"], open, { label: "Still being researched" })) : null,
    done.length ? h("details", { class: "block big after" }, h("summary", {}, `Answered (${done.length})`), h("div", { class: "gap" }, listing(["Person", "Questions", "How it stands"], done, { label: "Answered" }))) : null,
    everyTree("cases", which === "all")];
}

// Answers given before the instructions to the model last changed, which can be asked again together.
function rehear({ older, waiting }, trees) {
  if (!older && !waiting) return null;
  return h("section", { class: "sheet after" }, h("h2", {}, "Second looks"),
    older ? [h("p", {}, `${plural(older, "open question was", "open questions were")} answered before the agent was told who gave the information, which records are copies, what was missing and who else had the name. It can weigh the same records again and give a new answer. Answers that are already well supported are left alone.`),
      act(older === 1 ? "Look again at the older answer" : `Look again at all ${older} older answers`, async () => {
        const { filed } = await api("appeals" + trees, { method: "POST" });
        toast(`${plural(filed, "second look")} asked for. Each answer stands until the agent has looked again.`);
        redraw();
      })] : null,
    waiting ? h("div", { class: `row between${older ? " gap" : ""}` }, h("span", {}, `${plural(waiting, "second look")} waiting.`), act(waiting === 1 ? "Call it off" : "Call them all off", async () => {
      await api("appeals" + trees, { method: "DELETE" });
      toast("Called off. The answers stand.");
      redraw();
    })) : null);
}

export async function oneCase(id, kind = "") {
  if (kind) return question(id, kind);
  const [c, asked] = await Promise.all([api("case/" + id), api("questions/" + id)]);
  const known = await api("person/" + c.personId);
  const [only, second] = c.claims.filter((p) => !p.moot);
  const title = only && !second && only.status === "pending" ? asks({ claim: only.names, name: c.name }) : `Who were the parents of ${c.name}?`;
  return [heading(title, { back: ["#/cases", "Back to Questions"], actions: h("a", { class: "button", href: `#/person/${c.personId}` }, "Open the person"),
    about: meta([title.includes(c.name) ? c.life : c.name, c.off_limits ? "May be living, so not searched for online" : c.maybe_living && "May be living. You allowed research"]) }),
    caseTabs(id, "parents", asked.questions),
    c.parents.some((k) => k.status !== "provisional") && inTree(c),
    c.sought.length > 0 && c.research?.reason && c.research.state !== "review" && !c.claims.some((p) => p.status === "pending") && h("p", { class: "note" }, c.research.reason),
    c.claims.length ? c.claims.filter((p) => !p.moot).map((p) => claim(p, known, c.claims.length > 1 || p.status !== "pending")) : c.sought.length ? h("p", { class: "nothing" }, `No record has named ${c.sought.length === 2 ? "the parents" : `the ${c.sought[0]}`} yet. The agent goes on looking.`) : null,
    c.claims.some((p) => p.moot) ? h("details", { class: "block big after" }, h("summary", {}, `Records that need no decision (${c.claims.filter((p) => p.moot).length})`), h("div", { class: "gap" }, c.claims.filter((p) => p.moot).map((p) => claim(p, known, true)))) : null,
    research(c, id)];
}

// The parents who are known, and whether anything is still looked for.
function inTree(c) {
  return h("section", { class: "block" }, h("h2", {}, "In your tree"), h("ul", { class: "cards" }, c.parents.filter((k) => k.status !== "provisional").map((k) => h("li", {}, h("a", { href: `#/person/${k.personId}` }, k.name), h("div", { class: "soft small" }, cap(k.role)), standing({ ...k, settled: !c.sought.includes(k.role) })))),
    h("p", { class: "soft gap" }, c.sought.length ? `The agent is looking for ${c.sought.length === 2 ? "records that prove them" : `the ${c.sought[0]}`}.` : "The agent does not search for them. What records say of the family besides, such as brothers and sisters, is still put to you."));
}

// What the agent did to get here. Folded, because the decision seldom needs it.
function research(c, id) {
  const part = (title, about, ...body) => h("section", {}, h("h3", {}, title), about && h("p", { class: "soft" }, about), body);
  const searched = c.searches.length || c.leads.length || c.requests.length;
  return h("details", { class: "block big after" }, h("summary", {}, "How the agent researched this"), h("div", { class: "columns gap" },
    part("Searches", searched ? "" : "Nothing has been searched yet.",
      c.review && h("details", {}, h("summary", {}, "What the agent thought on looking back"), h("p", {}, c.review.assessment),
        c.review.theories.length ? [h("p", { class: "soft" }, "Theories it works with. They guide the search and prove nothing."), h("ul", { class: "list" }, c.review.theories.map((t) => h("li", {}, h("div", { class: "row between" }, h("span", {}, t.theory), h("span", { class: `tag ${t.state === "likely" ? "good" : ""}` }, cap(t.state))),
          [["For", t.for], ["Against", t.against], ["To test it", t.next]].map(([label, text]) => text && h("div", { class: "soft small" }, `${label}: ${text}`)))))] : null,
        c.review.searches.length ? h("ul", {}, c.review.searches.map((x) => h("li", {}, suggestion(x)))) : null,
        h("p", { class: "soft small" }, `${c.review.reviewer}, ${when(c.review.created_at)}. It only suggests where to look.`)),
      c.leads.length ? h("details", {}, h("summary", {}, plural(c.leads.length, "search result")), h("ul", { class: "list" }, c.leads.map((x) => h("li", { class: "row between" },
        x.artifact_id ? h("a", { href: `#/artifacts/item/${x.assetId}` }, x.title) : outside(x.url, x.title) || h("span", {}, x.title), h("span", { class: "tag" }, LEAD[x.status]))))) : null,
      c.searches.length ? h("details", {}, h("summary", {}, plural(c.searches.length, "search", "searches")), h("ul", { class: "list" }, c.searches.map((s) =>
        h("li", {}, `${s.description}: ${plural(s.results, "result")}`, h("div", { class: "soft small" }, `${s.source}, ${when(s.searched_at)}`))))) : null,
      c.requests.length ? h("p", { class: "gap" }, h("a", { href: `#/leads/person/${id}` }, `${plural(c.requests.length, "search", "searches")} for you to run`)) : null),
    c.circle.length ? part("People around them", "Each of these had a part in more than one of the family’s records without being named as family. They may be kin.",
      h("ul", { class: "list" }, c.circle.map((x) => h("li", {}, x.name, h("div", { class: "soft small" }, x.records.flatMap((r, n) => [n ? ", " : "", `${r.role} in `, h("a", { href: `#/artifacts/item/${r.assetId}` }, r.title)])))))) : null,
    c.candidates.length ? part("People of this name", "The records seem to describe more than one person of this name. The app sorts each record to one of them by dates, places and relatives.",
      h("ul", { class: "list" }, c.candidates.map((x) => h("li", {}, h("div", { class: "row between" }, h("span", {}, cap(x.summary)), x.ours && h("span", { class: "tag good" }, "The one you are researching")),
        x.records.length ? h("div", { class: "soft small" }, x.records.flatMap((r, n) => [n ? ", " : "", h("a", { href: `#/artifacts/item/${r.assetId}` }, r.title)])) : null)))) : null,
    c.examined.length ? part("Records compared", "", h("ul", { class: "list" }, c.examined.map((x) =>
      h("li", {}, h("div", { class: "row between" }, h("a", { href: `#/artifacts/item/${x.assetId}` }, x.title), h("span", { class: "tag" }, { match: "Used", different: "Someone else", weak: "Too vague", unnamed: "Names no parent" }[x.outcome] || x.outcome)),
        x.detail && h("div", { class: "soft small" }, x.detail))))) : null));
}

const LEAD = { new: "To open", fetched: "Opened", open: "For you to open", dismissed: "Dismissed", failed: "Could not be opened" };

const argument = (a) => h("li", {}, a.premises.length ? h("ul", { class: "premises" }, a.premises.map((p) => h("li", {}, p))) : null, h("p", { class: a.holds === false ? "warn-text" : "" }, "So: " + a.conclusion));

function reasons(deductive, inductive) {
  const side = (title, list) => list.length ? h("div", {}, h("h4", {}, title), h("ol", { class: "arguments" }, list.map(argument))) : null;
  return deductive.length || inductive.length ? [side("What must be true if the records are right", deductive), side("What the records make likely", inductive)] : h("p", { class: "soft" }, "None written down.");
}

// One record the agent would like to see, such as "Death record of the father, 1870–1880, Ohio. It may name his children."
function wanted(x, p) {
  return recordOf(x, x.who === "person" ? full(p.child) : `the ${x.who}`);
}

const suggestion = (x) => recordOf(x, full(x));

function recordOf(x, whose) {
  const years = x.from && (x.from === x.to ? x.from : `${x.from}–${x.to}`);
  return `${[`${cap(x.record)} record of ${whose}`, years, x.place].filter(Boolean).join(", ")}. ${x.why}`;
}

// How one detail of the tree and of a record go together. Dates count as the same detail when their year agrees.
const plainly = (s) => s.toLowerCase().normalize("NFD").replace(/[^a-z0-9 ]/g, "").replace(/\s+/g, " ").trim();
const yearOf = (s) => (s.match(/\b\d{4}\b/) || [])[0];
function against(tree, record, date) {
  if (!record) return ["Not stated", ""];
  if (!tree) return ["New", "good"];
  const words = (s) => date ? plainly(s).replace(/\b([a-z]{3})[a-z]+/g, "$1") : plainly(s);
  const a = words(tree), b = words(record);
  if (a === b || a.includes(b)) return ["Same", "good"];
  if (b.includes(a) || a.split(" ").every((word) => b.includes(word))) return ["More detail", "good"];
  if (!date) return ["Different", "warn"];
  const apart = Math.abs(yearOf(tree) - yearOf(record));
  return apart === 0 ? [record.length > tree.length ? "More detail" : "Same", "good"] : apart <= 2 ? ["Close", "good"] : ["Different", "warn"];
}
const WEIGHT = ["Different", "More detail", "New", "Close", "Same", "Not stated"];

// Line by line: what the tree has now, beside what the records say.
function compare(p, known) {
  const fact = (type, key) => known.facts.find((f) => f.type === type && f.status !== "provisional" && !f.set_aside && f[key])?.[key] || "";
  const parent = (role) => known.parents.find((k) => k.role === role && k.status !== "provisional")?.name || "";
  const own = p.evidence.filter((e) => !e.sibling);
  const said = (list, of) => [...new Map(list.map(of).filter(Boolean).map((x) => [plainly(x), x])).values()];
  const child = (key) => said(own, (e) => e.child?.[key]);
  const rows = [["Name", full(p.child), said(own, (e) => full(e.child))], ["Born", fact("birth", "date"), child("birth_date"), true], ["Born at", fact("birth", "place"), child("birth_place")],
    ["Died", fact("death", "date"), child("death_date"), true], ["Died at", fact("death", "place"), child("death_place")], ["Father", parent("father"), said(p.evidence, (e) => full(e.father))], ["Mother", parent("mother"), said(p.evidence, (e) => full(e.mother))]];
  return h("section", {}, h("h2", {}, "Compare"), h("div", { class: "listing scroll" }, h("table", { class: "versus" }, h("thead", {}, h("tr", {}, ["", "In your tree", "In the records", ""].map((t) => h("th", { scope: "col" }, t)))),
    h("tbody", {}, rows.filter(([, tree, found]) => tree || found.length).map(([label, tree, found, date]) => {
      const [says, tone] = (found.length ? found : [""]).map((x) => against(tree, x, date)).sort((x, y) => WEIGHT.indexOf(x[0]) - WEIGHT.indexOf(y[0]))[0];
      return h("tr", {}, h("th", { scope: "row" }, label), h("td", {}, tree || h("span", { class: "soft" }, "Not known")), h("td", {}, found.length ? found.map((x) => h("div", {}, h("strong", {}, x))) : h("span", { class: "soft" }, "Nothing")), h("td", { class: `versus-says ${tone}` }, says));
    })))));
}

function claim(p, known, titled) {
  const [ruling, ...earlier] = p.rulings;
  const current = ruling && (ruling.standing || p.status !== "pending");
  const pending = p.status === "pending";
  return h("article", { class: `claim-card ${p.status}` },
    titled && h("div", { class: "row between block" }, h("h2", { class: "question" }, p.names), p.moot ? h("span", { class: "tag" }, "Nothing to decide") : pending ? h("span", { class: "tag" }, p.placed ? "In the tree as suggested" : "Not in the tree") : mark(p.status === "approved" ? ["Approved by you", "good"] : ["Rejected by you", "bad"])),
    p.moot && h("p", { class: "note" }, p.moot), doubt(p), p.note && h("p", { class: "note" }, p.note), !p.moot && p.conflicts.map((c) => h("p", { class: "note" }, c)),
    p.shared.length ? h("p", { class: "note" }, `This couple is already known as the parents of ${p.shared.join(", ")}, so they were linked rather than added again.`) : null,
    h("div", { class: "review" },
      h("div", { class: "stack-wide" }, compare(p, known),
        h("section", {}, h("h2", {}, "What the records say"), h("div", { class: p.evidence.length > 1 ? "records two" : "records" }, p.evidence.map((e) => testify(e, full(p.child)))),
          p.ruled_out.length ? h("details", { class: "gap" }, h("summary", {}, `${plural(p.ruled_out.length, "other record")} turned out to be about someone else`), h("ul", { class: "gap" }, p.ruled_out.map((x) => h("li", {}, x)))) : null)),
      h("aside", { class: "panel" },
        h("section", {}, h("h3", {}, "The agent’s answer"),
          current ? [h("p", {}, mark(VERDICTS[ruling.verdict])), h("p", {}, ruling.justification), ruling.missing && h("p", {}, h("strong", {}, "What would settle it: "), ruling.missing)]
            : [strength(p.strength) && h("p", {}, strength(p.strength)), h("p", {}, p.argument), pending && !p.moot && h("p", { class: "soft" }, ruling ? "The records have changed, so the agent will answer again." : "The agent has not weighed this yet.")],
          h("a", { href: `#/log/${p.childId}` }, "See how the agent got this")),
        p.moot ? h("details", {}, h("summary", {}, "Decide it anyway"), decide(p)) : pending ? decide(p) : h("section", {}, h("h3", {}, "Your decision"), h("p", {}, `${cap(p.status === "denied" ? "rejected" : p.status)}${p.decided_at ? ` ${when(p.decided_at)}` : ""}. You can undo this in `, h("a", { href: "#/trail" }, "History"), ".")),
        h("section", {}, h("details", {}, h("summary", {}, "The reasoning"), current ? reasons(ruling.deductive, ruling.inductive) : reasons(p.reasoning.filter((s) => s.kind === "deductive"), p.reasoning.filter((s) => s.kind === "inductive")),
          current && h("p", { class: "soft small" }, signed(ruling))),
        current && ruling.leads.length ? h("details", {}, h("summary", {}, "Records to look for next"), h("ul", {}, ruling.leads.map((x) => h("li", {}, wanted(x, p))))) : null,
        current && secondOpinion(ruling.second),
        earlier.length ? h("details", {}, h("summary", {}, plural(earlier.length, "earlier answer")), h("ul", { class: "list" }, earlier.map((r) => h("li", {}, mark(VERDICTS[r.verdict]), h("p", {}, r.justification), h("div", { class: "soft small" }, signed(r)))))) : null,
        appeal(p)))));
}

// Something new speaks against parents you approved. Only you decide what follows from it.
function doubt(p) {
  if (!p.doubt) return null;
  const answer = (what, said) => async () => { await api(`proposal/${p.id}/${what}`, { method: "POST" }); toast(said); redraw(); };
  return h("div", { class: "sheet" }, h("h3", {}, "New records speak against this"), h("ul", {}, p.doubt.reasons.map((x) => h("li", {}, x))),
    h("p", { class: "soft" }, "You approved these parents, so they stay in the tree unless you say otherwise. If you open the question again, the agent weighs it afresh and you decide anew."),
    h("div", { class: "row" }, act("Keep my approval", answer("keep", "Kept. The same records are not brought up again."), { class: "main" }),
      act("Open the question again", answer("reopen", "Opened again. Undo is in History."))));
}

function secondOpinion(x) {
  if (!x) return null;
  const said = (v) => VERDICTS[v][0].toLowerCase();
  return h("details", { open: x.verdict !== x.first }, h("summary", {}, x.verdict === x.first ? "A second model agreed" : "A second model disagreed, so the more careful answer stands"),
    h("p", {}, x.verdict !== x.first && `The first said “${said(x.first)}” and the second “${said(x.verdict)}”: `, x.justification), h("p", { class: "soft small" }, x.judge));
}

const signed = (r) => `${r.judge}${r.on_appeal ? ", on a second look" : ""}, ${when(r.created_at)}${r.grounds ? `. You said: ${r.grounds}` : ""}`;

function appeal(p) {
  if (p.appeal?.status === "open") {
    if (p.status === "denied") return null;
    return h("div", {}, h("p", {}, "A second look is waiting. This answer stands until then.", p.appeal.grounds && h("span", { class: "soft" }, ` You said: ${p.appeal.grounds}`)),
      act("Call it off", async () => {
        await api(`proposal/${p.id}/appeal`, { method: "DELETE" });
        toast("Called off. The answer stands.");
        redraw();
      }));
  }
  const dismissed = p.appeal && h("p", { class: "note gap" }, `The last second look did not happen, so the answer stands. ${p.appeal.outcome}`);
  if (p.cannot_appeal) return dismissed;
  return [dismissed, h("details", {}, h("summary", {}, "Ask the agent to look again"),
    form({ class: "stack gap" }, async (el) => {
      await api(`proposal/${p.id}/appeal`, { method: "POST", json: values(el) });
      toast("Asked. The answer stands until the agent has looked again.");
      redraw();
    }, h("p", { class: "soft" }, "It weighs the same records afresh and gives a new answer. This one is kept.", p.status === "approved" && " Your approval stands whatever it says."),
    field("What it should consider, if anything", "grounds", { type: "textarea", maxLength: 1000, hint: "The model reads this as your argument, not as proof. Leave out anyone living if you use a hosted model." }),
    h("button", { type: "submit" }, "Ask again")))];
}

// One record, as a card: its picture or its words, and what it says about the parents.
function testify(e, name) {
  const d = e.artifact;
  const image = scan(d, e.reading.page_from, e.reading.page_to);
  const words = highlighted(e.reading.transcription, [e.child, e.father, e.mother].filter(Boolean).flatMap((p) => [p.quote, p.relation]));
  const said = [e.father && ["father", e.father], e.mother && ["mother", e.mother]].filter(Boolean).map(([role, p]) => `${role} ${full(p)}`).join(", ");
  return h("article", { class: "record" }, h("header", {}, h("h3", {}, h("a", { href: `#/artifacts/item/${d.assetId}` }, d.title)),
    h("div", { class: "soft small" }, meta([d.source, e.reading.record_type && cap(e.reading.record_type), e.reading.record_date, e.reading.record_place, outside(d.url, "Open the source")])),
    h("div", { class: "row gap-small" }, d.kind === "clue" ? h("span", { class: "tag warn" }, "Secondhand") : mark(HELD[e.verdict]), e.sibling && h("span", { class: "tag" }, `About a sibling, ${e.sibling}`), h("span", { class: "tag" }, e.reading.checked ? "Checked by you" : "Reading not checked"))),
  h("div", { class: "record-body" }, h("p", {}, `Names ${said}.`), image, image ? h("details", {}, h("summary", {}, "What the agent read"), words) : words,
    !e.stated && h("p", { class: "note" }, "The record does not state the relationship outright. It is inferred from the household."),
    [[e.sibling ? "Sibling" : "Child", e.child], ["Father", e.father], ["Mother", e.mother]].flatMap(([label, p]) => (p?.flags || []).map((f) => h("p", { class: "note small" }, `${label}: ${f}`))),
    h("details", {}, h("summary", {}, `Is this ${e.sibling || name}?`),
      h("h4", { class: "gap" }, "For"), h("ul", {}, e.supports.map((s) => h("li", {}, s))),
      h("h4", {}, "Against"), e.against.length ? h("ul", {}, e.against.map((s) => h("li", {}, s))) : h("p", { class: "soft" }, "Nothing found."),
      e.interrogation.length || e.opinion ? [h("h4", {}, "The double-check"),
        e.interrogation.length ? h("dl", { class: "interrogation" }, e.interrogation.flatMap((q) => [h("dt", {}, q.question), h("dd", {}, q.answer, q.quote && h("span", { class: "soft" }, ` “${q.quote}”`))])) : null,
        e.opinion && h("p", {}, e.opinion)] : null),
    namedPeople(d.assetId)));
}

function decide(p) {
  const reason = field("Reason, kept if you reject", "reason");
  const secondhand = p.evidence.every((e) => e.artifact.kind === "clue");
  const verdict = p.rulings[0]?.standing && p.rulings[0].verdict;
  return form({ class: "stack decide" }, async (el) => {
    const { replace = false, reason: _, ...corrections } = values(el);
    await api(`proposal/${p.id}/approve`, { method: "POST", json: { corrections, replace } });
    toast("Approved. Undo is in History.");
    redraw();
  }, h("h3", {}, "Your decision"),
  h("p", { class: "soft" }, secondhand ? "This rests only on secondhand sources. If you approve, the parents join the tree and the agent stops looking for others."
    : verdict === "justified" ? "If you approve, they become part of your tree and the agent goes on to their parents." : verdict ? "The agent does not find this proven. You can still approve it." : "You can decide without waiting for the agent."),
  p.replaces && check("Replace the parent already in the tree", "replace", false),
  h("button", { type: "submit", class: "main" }, "Approve"),
  act("Reject", async () => {
    await api(`proposal/${p.id}/deny`, { method: "POST", json: { reason: reason.querySelector("input").value } });
    toast("Rejected and remembered. Undo is in History.");
    redraw();
  }, { class: "danger" }),
  h("details", {}, h("summary", {}, "Correct the names first"), h("div", { class: "fields gap" }, [["father_given", "Father’s first names"], ["father_surname", "Father’s surname"], ["mother_given", "Mother’s first names"], ["mother_surname", "Mother’s maiden name"]]
    .map(([name, label]) => field(label, name, { value: p[name] })))),
  h("details", {}, h("summary", {}, "Give a reason"), reason));
}
