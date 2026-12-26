// Cases: every open question about the family, then one page for who someone's parents were. Discovery, depositions, testimony, the ruling, your decision.
import { act, api, check, field, form, h, heading, highlighted, line, meta, outside, plural, scan, strength, tabs, toast, values, when } from "./core.js";
import { caseLine, caseTabs, question, questionLine, waitingFor } from "./questions.js";
import { namedPeople } from "./relatives.js";

const redraw = () => window.dispatchEvent(new Event("redraw"));
const full = (p) => p && `${p.given} ${p.surname}`.trim();
const cap = (s) => s[0].toUpperCase() + s.slice(1);
export const STATES = { settled: ["Closed", "good"], review: ["Waiting for your decision", "warn"], waiting: ["Waiting for you", "warn"],
  searching: ["Under investigation", ""], unresolved: ["Cold case", "bad"] };
export const VERDICTS = { justified: ["Justified", "good"], insufficient: ["Insufficient evidence", "warn"], "not justified": ["Not justified", "bad"] };
const HELD = { yes: ["Held up under interrogation", "good"], unsure: ["Unsure under interrogation", "warn"], "not asked": ["Not interrogated", ""] };
const tag = (pair) => pair && h("span", { class: `tag ${pair[1]}` }, pair[0]);

export async function cases(which = "active") {
  const trees = "?trees=" + (which === "all" ? "all" : "active");
  const [list, asked, appeals] = await Promise.all([api("cases" + trees), api("questions" + trees), api("appeals" + trees)]);
  const parents = (c) => caseLine(`#/case/${c.person_id}`, `Who were the parents of ${c.name}?`, [c.claim && h("div", { class: "claimed" }, c.claim), meta([c.life, !c.claim && (c.reason || (c.state !== "settled" && "Waiting its turn."))])],
    c.on_appeal && h("span", { class: "tag" }, "On appeal"), c.ruling && tag(VERDICTS[c.ruling]), c.doubted ? h("span", { class: "tag warn" }, "New evidence against it") : c.pending ? null : c.decided ? h("span", { class: "tag good" }, "Approved") : tag(STATES[c.state]));
  const settled = (c) => !c.pending && !c.doubted && (c.decided || c.state === "settled");
  // One entry for each person: the parents first, then the other questions.
  const people = new Map(asked.map((p) => [p.person_id, { ...p, parents: null }]));
  for (const c of list) people.set(c.person_id, { person_id: c.person_id, name: c.name, life: c.life, questions: [], ...people.get(c.person_id), parents: c });
  const all = [...people.values()];
  const waiting = [...list.filter((c) => c.pending || c.doubted).map(parents), ...waitingFor(asked).map((q) => questionLine(q.person_id, q))];
  const lines = (p, keepParents, keep) => [p.parents && keepParents(p.parents) && parents(p.parents), ...p.questions.filter(keep).map((q) => questionLine(p.person_id, q))].filter(Boolean);
  const group = (keepParents, keep, one, many) => all.map((p) => [p, lines(p, keepParents, keep)]).filter(([, found]) => found.length).map(([p, found], n) =>
    h("details", { class: "case-group", open: n < 3 && one === "open case" }, h("summary", {}, h("span", { class: "name" }, p.name), " ", h("span", { class: "soft small" }, meta([p.life, plural(found.length, one, many)]))), h("ul", { class: "list" }, found)));
  const open = group((c) => !c.pending && !c.doubted && !settled(c), (q) => q.status === "open", "open case");
  const done = group(settled, (q) => q.status === "answered" || q.status === "closed", "answered case");
  return [heading("Cases", { about: h("p", {}, "Each case asks one question about one person: who their parents were, when and where they were born and died, where they lived, who they married, and whether they had brothers or sisters. The agent gathers evidence, a judge rules, and the last word is yours.") }),
    tabs("Trees", [["#/cases/active", "Active tree", which !== "all"], ["#/cases/all", "Every tree", which === "all"]]),
    rehear(appeals, trees),
    waiting.length ? h("section", { class: "block" }, h("h2", {}, "Waiting for your decision"), h("ul", { class: "list" }, waiting)) : null,
    open.length ? h("section", { class: "block" }, h("h2", {}, "Open"), open) : null,
    done.length ? h("section", { class: "block" }, h("h2", {}, "Answered"), done) : null,
    all.length ? null : h("p", { class: "soft" }, "No cases yet. They open once the active tree has a starting person.")];
}

// Rulings made before the judge's instructions last changed, which can be appealed together.
function rehear({ older, waiting }, trees) {
  if (!older && !waiting) return null;
  return h("section", { class: "sheet" }, h("h2", {}, "Appeals"),
    older ? [h("p", {}, `${plural(older, "open case was", "open cases were")} ruled on before the judge was told who gave the information, which records are copies, what was missing and who else had the name. On appeal, the judge hears the same testimony again and writes a new ruling. Claims already justified are left alone.`),
      act(older === 1 ? "Appeal the older ruling" : `Appeal all ${older} older rulings`, async () => {
        const { filed } = await api("appeals" + trees, { method: "POST" });
        toast(`${plural(filed, "appeal")} filed. Each ruling stands until the judge has heard its appeal.`);
        redraw();
      }, { class: "main" })] : null,
    waiting ? h("div", { class: `row between${older ? " gap" : ""}` }, h("span", {}, `${plural(waiting, "appeal")} waiting to be heard.`), act(waiting === 1 ? "Withdraw it" : "Withdraw them all", async () => {
      await api("appeals" + trees, { method: "DELETE" });
      toast("Withdrawn. The rulings stand.");
      redraw();
    })) : null);
}

export async function oneCase(id, kind = "") {
  if (kind) return question(id, kind);
  const [c, asked] = await Promise.all([api("case/" + id), api("questions/" + id)]);
  const open = c.claims.filter((x) => x.status === "pending");
  const testimony = c.claims.reduce((n, x) => n + x.evidence.length, 0);
  const ruled = c.claims.find((x) => x.rulings.some((r) => r.standing) || x.status === "approved");
  const decided = c.claims.find((x) => x.status === "approved");
  const stages = [["Discovery", `${plural(c.searches.length, "search", "searches")}, ${plural(c.leads.length, "lead")}`, c.searches.length || c.leads.length || testimony],
    ["Deposed", plural(c.examined.length, "artifact"), c.examined.length], ["Testimony", plural(testimony, "artifact"), testimony],
    ["Ruling", decided && !decided.rulings.length ? "Yours" : ruled ? VERDICTS[ruled.rulings[0]?.verdict]?.[0] || "Yours" : "None yet", ruled],
    ["Your decision", decided ? "Approved" : open.length ? "Needed" : "None yet", decided]];
  return [heading(`Who were the parents of ${c.name}?`, { back: ["#/cases", "Cases"], actions: h("a", { class: "button", href: `#/person/${c.personId}` }, "Open the person"),
    about: meta([c.life, c.off_limits ? "May be living, so not searched for online" : c.maybe_living && "May be living. You allowed research"], { class: "soft" }) }),
    caseTabs(id, "parents", asked.questions),
    h("ol", { class: "stages" }, stages.map(([name, text, done]) => h("li", { class: done ? "done" : "" }, h("strong", {}, name), h("span", { class: "soft small" }, text)))),
    c.research?.reason && h("p", { class: "note" }, c.research.reason),
    c.claims.length ? c.claims.map(claim) : h("p", { class: "soft" }, "No one has testified yet."),
    h("div", { class: "columns" }, h("section", {}, h("h2", {}, "Discovery"),
      !(c.searches.length || c.leads.length || c.requests.length) && h("p", { class: "soft" }, "Nothing has been searched yet."),
      c.review && h("details", {}, h("summary", {}, "What the last review of this case said"), h("p", {}, c.review.assessment),
        c.review.theories.length ? [h("p", { class: "soft" }, "Theories it works with. They guide the search and are never evidence."), h("ul", { class: "list" }, c.review.theories.map((t) => h("li", {}, h("div", { class: "row between" }, h("span", {}, t.theory), h("span", { class: `tag ${t.state === "likely" ? "good" : ""}` }, t.state[0].toUpperCase() + t.state.slice(1))),
          [["For", t.for], ["Against", t.against], ["To test it", t.next]].map(([label, text]) => text && h("div", { class: "soft small" }, `${label}: ${text}`)))))] : null,
        c.review.searches.length ? h("ul", {}, c.review.searches.map((x) => h("li", {}, suggestion(x)))) : null,
        h("p", { class: "soft small" }, `${c.review.reviewer}, ${when(c.review.created_at)}. It only suggests where to look, and is not evidence.`)),
      c.leads.length ? h("details", {}, h("summary", {}, plural(c.leads.length, "lead")), h("ul", { class: "list" }, c.leads.map((x) => h("li", { class: "row between" },
        x.artifact_id ? h("a", { href: `#/artifacts/item/${x.artifact_id}` }, x.title) : outside(x.url, x.title) || h("span", {}, x.title), h("span", { class: "tag" }, LEAD[x.status]))))) : null,
      c.searches.length ? h("details", {}, h("summary", {}, plural(c.searches.length, "search", "searches")), h("ul", { class: "list" }, c.searches.map((s) =>
        h("li", {}, `${s.description}: ${plural(s.results, "lead")}`, h("div", { class: "soft small" }, `${s.source}, ${when(s.searched_at)}`))))) : null,
      c.requests.length ? h("p", { class: "gap" }, h("a", { href: `#/leads/person/${id}` }, plural(c.requests.length, "prepared search", "prepared searches"))) : null),
    c.circle.length ? h("section", {}, h("h2", {}, "People around them"),
      h("p", { class: "soft" }, "Each of these had a part in more than one of the family’s records without being named as family. They may be kin."),
      h("ul", { class: "list" }, c.circle.map((x) => h("li", {}, x.name, h("div", { class: "soft small" }, x.records.flatMap((r, n) => [n ? ", " : "", `${r.role} in `, h("a", { href: `#/artifacts/item/${r.id}` }, r.title)])))))) : null,
    c.candidates.length ? h("section", {}, h("h2", {}, "People of this name"),
      h("p", { class: "soft" }, "The records seem to describe more than one person of this name. The app sorts each record to one of them by dates, places and relatives."),
      h("ul", { class: "list" }, c.candidates.map((x) => h("li", {}, h("div", { class: "row between" }, h("span", {}, cap(x.summary)), x.ours && h("span", { class: "tag good" }, "The one you are researching")),
        x.records.length ? h("div", { class: "soft small" }, x.records.flatMap((r, n) => [n ? ", " : "", h("a", { href: `#/artifacts/item/${r.id}` }, r.title)])) : null)))) : null,
    c.examined.length ? h("section", {}, h("h2", {}, "Artifacts examined"), h("ul", { class: "list" }, c.examined.map((x) =>
      h("li", {}, h("div", { class: "row between" }, h("a", { href: `#/artifacts/item/${x.id}` }, x.title), h("span", { class: "tag" }, { match: "Testified", different: "Ruled out", weak: "Too vague", unnamed: "Names no parent" }[x.outcome] || x.outcome)),
        x.detail && h("div", { class: "soft small" }, x.detail))))) : null)];
}

const LEAD = { new: "To investigate", fetched: "Followed", open: "For you to open", dismissed: "Dismissed", failed: "Dead end" };

const argument = (a) => h("li", {}, a.premises.length ? h("ul", { class: "premises" }, a.premises.map((p) => h("li", {}, p))) : null, h("p", { class: a.holds === false ? "warn-text" : "" }, "Therefore: " + a.conclusion));

function reasons(deductive, inductive) {
  const side = (title, about, list) => h("div", {}, h("h4", {}, title), h("p", { class: "soft small" }, about),
    list.length ? h("ol", { class: "arguments" }, list.map(argument)) : h("p", { class: "soft" }, "None."));
  return h("div", { class: "columns gap" }, side("Deductive", "What must be true if the premises are.", deductive), side("Inductive", "What the evidence makes likely.", inductive));
}

// One record the judge asked for, such as "Death record of the father, 1870–1880, Ohio. It may name his children."
function wanted(x, p) {
  return recordOf(x, x.who === "person" ? full(p.child) : `the ${x.who}`);
}

const suggestion = (x) => recordOf(x, full(x));

function recordOf(x, whose) {
  const years = x.from && (x.from === x.to ? x.from : `${x.from}–${x.to}`);
  return `${[`${cap(x.record)} record of ${whose}`, years, x.place].filter(Boolean).join(", ")}. ${x.why}`;
}

function claim(p) {
  const [ruling, ...earlier] = p.rulings;
  const current = ruling && (ruling.standing || p.status !== "pending");
  const hearsay = p.evidence.every((e) => e.artifact.kind === "clue");
  const pending = p.status === "pending";
  return h("article", { class: `claim-card ${p.status}` },
    h("div", { class: "row between" }, h("h2", { class: "question" }, p.names), h("span", { class: "row" }, !(current && ruling.verdict === "justified") && strength(p.strength), pending ? h("span", { class: "tag" }, p.placed ? "In the tree as claimed" : "Not in the tree") : h("span", { class: "tag" }, `${cap(p.status)} by you`))),
    doubt(p), p.note && h("p", { class: "note" }, p.note), p.conflicts.map((c) => h("p", { class: "note" }, c)),
    p.shared.length ? h("p", { class: "note" }, `This couple is already known as the parents of ${p.shared.join(", ")}, so they were linked rather than added again.`) : null,
    h("div", { class: pending ? "claim-body" : "claim-body whole" },
      h("section", { class: "ruling" }, h("div", { class: "row between" }, h("h3", {}, "The ruling"), current && tag(VERDICTS[ruling.verdict])),
        current ? [h("p", { class: "justification" }, ruling.justification), ruling.missing && h("p", {}, h("strong", {}, "What would settle it: "), ruling.missing),
          ruling.leads.length ? h("div", {}, h("strong", {}, "Records to look for next"), h("ul", {}, ruling.leads.map((x) => h("li", {}, wanted(x, p))))) : null,
          h("p", { class: "soft small" }, signed(ruling)), secondOpinion(ruling.second),
          h("details", {}, h("summary", {}, "Reasoning"), reasons(ruling.deductive, ruling.inductive))]
          : [h("p", { class: "justification" }, p.argument), pending && h("p", { class: "soft" }, ruling ? "The testimony has changed, so the judge will rule again." : "The judge has not ruled yet."),
            h("details", {}, h("summary", {}, "Reasoning"), reasons(p.reasoning.filter((s) => s.kind === "deductive"), p.reasoning.filter((s) => s.kind === "inductive")))],
        earlier.length ? h("details", {}, h("summary", {}, plural(earlier.length, "earlier ruling")), h("ul", { class: "list" }, earlier.map((r) => h("li", {}, tag(VERDICTS[r.verdict]), h("p", {}, r.justification), h("div", { class: "soft small" }, signed(r)))))) : null,
        appeal(p)),
      pending && decide(p, hearsay),
      h("section", { class: "testimonies" }, h("h3", {}, "Testimony"), p.evidence.map(testify),
        p.ruled_out.length ? h("details", { class: "gap" }, h("summary", {}, `${plural(p.ruled_out.length, "other artifact")} ruled out`), h("ul", { class: "gap" }, p.ruled_out.map((x) => h("li", {}, x)))) : null,
        !pending && p.decided_at && h("p", { class: "soft gap" }, `Decided ${when(p.decided_at)}. You can undo this in the `, h("a", { href: "#/trail" }, "research trail"), "."))));
}

// Something new speaks against parents you approved. Only you decide what follows from it.
function doubt(p) {
  if (!p.doubt) return null;
  const answer = (what, said) => async () => { await api(`proposal/${p.id}/${what}`, { method: "POST" }); toast(said); redraw(); };
  return h("div", { class: "sheet" }, h("h3", {}, "New evidence speaks against this"), h("ul", {}, p.doubt.reasons.map((x) => h("li", {}, x))),
    h("p", { class: "soft" }, "You approved these parents, so they stay in the tree unless you say otherwise. If you open the case again, the judge hears the claim afresh and you decide anew."),
    h("div", { class: "row" }, act("Keep my approval", answer("keep", "Kept. The same evidence is not brought up again."), { class: "main" }),
      act("Open the case again", answer("reopen", "Opened again. Undo is in the research trail."))));
}

function secondOpinion(x) {
  if (!x) return null;
  return h("details", { open: x.verdict !== x.first }, h("summary", {}, x.verdict === x.first ? "A second judge agreed" : "A second judge disagreed, so the lower verdict stands"),
    h("p", {}, x.verdict !== x.first && `The first judge ruled “${x.first}” and the second “${x.verdict}”: `, x.justification), h("p", { class: "soft small" }, x.judge));
}

const signed = (r) => `${r.judge}${r.on_appeal ? ", on appeal" : ""}, ${when(r.created_at)}${r.grounds ? `. Grounds: ${r.grounds}` : ""}`;

function appeal(p) {
  if (p.appeal?.status === "open") {
    if (p.status === "denied") return null;
    return h("div", { class: "row between gap" }, h("span", {}, "An appeal is waiting to be heard. This ruling stands until then.", p.appeal.grounds && h("span", { class: "soft" }, ` Grounds: ${p.appeal.grounds}`)),
      act("Withdraw the appeal", async () => {
        await api(`proposal/${p.id}/appeal`, { method: "DELETE" });
        toast("Withdrawn. The ruling stands.");
        redraw();
      }));
  }
  const dismissed = p.appeal && h("p", { class: "note gap" }, `The last appeal was dismissed, so the ruling stands. ${p.appeal.outcome}`);
  if (p.cannot_appeal) return dismissed;
  return [dismissed, h("details", { class: "gap" }, h("summary", {}, "Appeal this ruling"),
    form({ class: "stack gap" }, async (el) => {
      await api(`proposal/${p.id}/appeal`, { method: "POST", json: values(el) });
      toast("Appeal filed. The ruling stands until the judge has heard it.");
      redraw();
    }, h("p", { class: "soft" }, "The judge hears the same testimony afresh and writes a new ruling. This one is kept below it.", p.status === "approved" && " Your approval stands whatever the judge rules."),
    field("Grounds, if you have any", "grounds", { type: "textarea", maxLength: 1000, hint: "Your judge model reads this as argument, not as evidence. Leave out anyone living if you use a hosted model." }),
    h("button", { type: "submit" }, "File the appeal")))];
}

function testify(e, index) {
  const d = e.artifact;
  const image = scan(d, e.reading.page_from, e.reading.page_to);
  const words = highlighted(e.reading.transcription, [e.child, e.father, e.mother].filter(Boolean).flatMap((p) => [p.quote, p.relation]));
  const said = [e.father && ["father", e.father], e.mother && ["mother", e.mother]].filter(Boolean).map(([role, p]) => `${role} ${full(p)}`).join(", ");
  return h("details", { class: "testimony", open: index === 0 },
    h("summary", {}, h("span", { class: "testimony-title" }, d.title), h("span", { class: "soft small" }, ` names ${said}`),
      h("span", { class: "row" }, e.sibling && h("span", { class: "tag" }, `About a sibling, ${e.sibling}`), d.kind === "clue" ? h("span", { class: "tag warn" }, "Hearsay") : tag(HELD[e.verdict]), h("span", { class: "tag" }, e.reading.checked ? "Deposition checked" : "Deposition not checked"))),
    h("p", { class: "soft small" }, meta([d.source, e.reading.record_type && cap(e.reading.record_type), e.reading.record_date, e.reading.record_place, h("a", { href: `#/artifacts/item/${d.id}` }, "Open the artifact"), outside(d.url, "Open the source")])),
    h("div", { class: image ? "compare" : "" }, image, words),
    namedPeople(d.id),
    h("div", { class: "columns gap" },
      h("div", {}, h("h4", {}, "For"), h("ul", {}, e.supports.map((s) => h("li", {}, s)))),
      h("div", {}, h("h4", {}, "Against"), e.against.length ? h("ul", {}, e.against.map((s) => h("li", {}, s))) : h("p", { class: "soft" }, "Nothing found."))),
    !e.stated && h("p", { class: "note" }, "The record does not state the relationship outright. It is inferred from the household."),
    e.interrogation.length || e.opinion ? h("section", {}, h("h4", {}, "Interrogation"),
      e.interrogation.length ? h("dl", { class: "interrogation" }, e.interrogation.flatMap((q) => [h("dt", {}, q.question), h("dd", {}, q.answer, q.quote && h("span", { class: "soft" }, ` “${q.quote}”`))])) : null,
      e.opinion && h("p", {}, e.opinion)) : null,
    [[e.sibling ? "Sibling" : "Child", e.child], ["Father", e.father], ["Mother", e.mother]].flatMap(([label, p]) => (p?.flags || []).map((f) => h("p", { class: "note small" }, `${label}: ${f}`))));
}

function decide(p, hearsay) {
  const reason = field("Reason, kept if you deny", "reason");
  const verdict = p.rulings[0]?.standing && p.rulings[0].verdict;
  return form({ class: "decide sheet stack" }, async (el) => {
    const { replace = false, reason: _, ...corrections } = values(el);
    await api(`proposal/${p.id}/approve`, { method: "POST", json: { corrections, replace } });
    toast("Approved. Undo is in the research trail.");
    redraw();
  }, h("h3", {}, "Your decision"),
  h("p", { class: "soft" }, hearsay ? "This rests only on hearsay. If you approve it, the parents join the tree but stay marked as not yet justified, and the agent keeps looking."
    : verdict === "justified" ? "Approve to uphold the ruling, or deny to overrule it." : verdict ? "Deny, or approve to overrule the ruling." : "You can decide without waiting for the judge."),
  p.replaces && check("Replace the parent already in the tree", "replace", false),
  h("div", { class: "row" }, h("button", { type: "submit", class: "main" }, "Approve"),
    act("Deny", async () => {
      await api(`proposal/${p.id}/deny`, { method: "POST", json: { reason: reason.querySelector("input").value } });
      toast("Denied and remembered. Undo is in the research trail.");
      redraw();
    }, { class: "danger" })),
  h("details", {}, h("summary", {}, "Correct the names first"), h("div", { class: "fields gap" }, [["father_given", "Father’s first names"], ["father_surname", "Father’s surname"], ["mother_given", "Mother’s first names"], ["mother_surname", "Mother’s maiden name"]]
    .map(([name, label]) => field(label, name, { value: p[name] })))),
  h("details", {}, h("summary", {}, "Give a reason"), reason));
}
