// Two pages where you settle what the tree says: things that cannot all be true, and relationships worked out from the rest. Each is a list that opens one at a time.
import { act, api, everyTree, field, form, h, heading, listing, meta, plural, tabs as tabBar, toast, values, when } from "./core.js";

const redraw = () => window.dispatchEvent(new Event("redraw"));
const person = (p) => h("a", { href: `#/person/${p.personId}` }, p.name, p.life && ` (${p.life})`);
const people = (list) => h("p", { class: "small" }, meta(list.map(person)));

// Conflicts -----------------------------------------------------------------------------------

const GROUPS = [["facts", "Dates and places that disagree"], ["order", "Dates that do not fit together"], ["family", "Parents and children that do not fit"], ["claims", "Different parents"],
  ["related", "Relationships that disagree"], ["role", "Relationships that disagree"], ["rejected", "Conclusions you rejected"], ["living", "Living or not"], ["never", "What you said of their life"]];

const back = (list) => { if (location.hash === list) redraw(); else location.hash = list; };

export async function conflicts(which = "active", key = "") {
  const all = which !== "active";
  const data = await api("conflicts?trees=" + (all ? "all" : "active"));
  if (which === "item") {
    const c = data.conflicts.find((x) => x.key === key);
    return c ? conflict(c) : [heading("This is settled", { back: ["#/conflicts", "Back to Conflicts"] }), h("p", { class: "soft" }, "Nothing in the tree contradicts this any more.")];
  }
  const kind = (c) => GROUPS.find(([k]) => k === c.kind)[1];
  const order = GROUPS.map(([, title]) => title);
  const rows = data.conflicts.map((c) => [order.indexOf(kind(c)), { href: c.pick ? `#/conflicts/item/${encodeURIComponent(c.key)}` : `#/case/${c.caseId}`, title: c.title, about: kind(c),
    cells: [c.people.map((p) => h("div", {}, p.name, p.life && h("span", { class: "soft small" }, ` ${p.life}`))), c.advice?.side_id ? h("span", { class: "tag good" }, "Has a favorite") : h("span", { class: "tag" }, c.advice ? "Not sure" : "No answer yet")] }]).sort((x, y) => x[0] - y[0]).map(([, row]) => row);
  return [heading("Conflicts", { about: h("p", {}, "These cannot all be true. Choose the one that is right, and the rest is set aside with its source.") }),
    rows.length ? listing(["Conflict", "Person", "Agent’s answer"], rows, { label: "Conflicts" }) : h("p", { class: "nothing" }, "Nothing in the tree contradicts anything else."),
    data.fine.length ? h("details", { class: "block big after" }, h("summary", {}, `Kept as they are (${data.fine.length})`), h("ul", { class: "list gap" }, data.fine.map((x) =>
      h("li", { class: "row between" }, h("div", {}, x.text, h("div", { class: "soft small" }, meta([x.reason, when(x.created_at)]))),
        act("Reopen", async () => { await api("conflicts/fine/" + x.id, { method: "DELETE" }); redraw(); }))))) : null,
    everyTree("conflicts", all)];
}

function conflict(c) {
  const settle = async (json, done) => {
    await api("conflicts/" + c.key, { method: "POST", json });
    toast(done + " Undo is in History.");
    back("#/conflicts");
  };
  const favored = (s) => c.advice?.side_id && c.advice.side_kind === s.kind && c.advice.side_id === s.id;
  const side = (s) => h("li", { class: `side-of ${favored(s) && c.pick === "right" ? "favored" : ""}` }, h("div", { class: "question" }, s.text),
    h("div", { class: "soft small" }, s.kind === "fact" && [s.artifact_id ? h("a", { href: `#/artifacts/item/${s.assetId}` }, s.source || "Record") : s.source || "No source given", s.quote && ` “${s.quote}”`]),
    h("div", {}, favored(s) && h("span", { class: `tag ${c.pick === "right" ? "good" : "warn"}` }, `The agent says: likely ${c.pick}`), " ", !!s.claimed && h("span", { class: "tag warn" }, "Suggested")),
    h("div", { class: "row" }, choose(s), s.sibling && act("They are half-siblings", () => settle({ action: "half", kind: s.kind, id: s.id }, "Changed to half-siblings."))));
  const choose = (s) => {
    const label = { "aria-label": `${c.pick === "right" ? "This is right" : "This is wrong"}: ${s.text}` };
    if (!c.pick) return null;
    if (s.case) return h("a", { class: "button", href: `#/case/${s.caseId}` }, "Decide on the question");
    if (c.pick === "right") return act("This is right", () => settle({ action: "right", kind: s.kind, id: s.id }, "Settled. The others are set aside."), label);
    if (s.kind === "rejection") return act("It is right after all", () => settle({ action: "wrong", kind: s.kind, id: s.id }, "Accepted."));
    return act("This is wrong", () => settle({ action: "wrong", kind: s.kind, id: s.id }, { fact: "Set aside.", sex: "Corrected.", living: "Marked as no longer living." }[s.kind] || "Removed from the tree."), label);
  };
  return [heading(c.title, { back: ["#/conflicts", "Back to Conflicts"], about: people(c.people) }),
    h("div", { class: "review" }, h("div", { class: "stack-wide" }, h("section", {}, h("p", { class: "soft" }, c.detail), h("ul", { class: "sides" }, c.sides.map(side))), c.advised && records(c)),
      h("aside", { class: "panel" }, c.advised && advice(c), h("section", {}, h("h3", {}, "Your decision"),
        c.pick ? [h("p", { class: "soft" }, c.pick === "right" ? "Choose the one that is right. The others are set aside, not deleted." : "Choose the one that is wrong."),
          c.fact && h("details", {}, h("summary", {}, "None of these is right"), form({ class: "stack gap" }, (el) => settle({ action: "enter", ...values(el) }, "Settled with what you entered."),
            field("Date", "date", { placeholder: "12 Mar 1842, or abt 1842" }), field("Place", "place", { placeholder: "Town, county, state" }), h("button", { type: "submit" }, "Use this instead"))),
          h("details", {}, h("summary", {}, "This is not a conflict"), form({ class: "stack gap" }, (el) => settle({ action: "fine", ...values(el) }, "Kept as it is."),
            h("p", { class: "soft" }, "Everything stays as it is. It is asked again only if one of these entries changes."), field("Why, if you want to note it", "reason", { maxLength: 1000 }), h("button", { type: "submit" }, "Keep them all")))]
          : h("a", { class: "button main", href: `#/case/${c.caseId}` }, "Compare the records"))))];
}

// Other records that speak to a conflict, and what the agent is looking for.
function records(c) {
  return [c.records.length ? h("section", {}, h("h2", {}, "Other records that speak to this"), h("p", { class: "soft" }, "Check that each is about the right person before you rely on it."), h("ul", { class: "cards" }, c.records.map((r) =>
    h("li", { class: "row between" }, h("div", {}, h("span", { class: "name" }, r.text), " ", r.hearsay && h("span", { class: "tag warn" }, "Secondhand"),
      h("div", { class: "soft small" }, h("a", { href: `#/artifacts/item/${r.assetId}` }, r.title), r.made && `, ${r.made}`, r.quote && ` “${r.quote}”`)),
    act("Go by this record", async () => {
      await api(`conflicts/${c.key}/record`, { method: "POST", json: { reading_id: r.reading_id, type: r.type } });
      toast("Settled by this record. Undo is in History.");
      back("#/conflicts");
    }, { "aria-label": `Go by this record: ${r.title}` }))))) : null,
  c.looking.length ? h("section", {}, h("h2", {}, "Records that would settle it"), h("ul", {}, c.looking.map((x) => h("li", {}, [x.title, x.years].filter(Boolean).join(", "), x.why && `. ${x.why}`,
    x.held && h("span", { class: "soft" }, " Not searched for, because they may be living.")))), h("p", { class: "soft small" }, "The agent searches the sources that hold these. Those only you can open are prepared under ", h("a", { href: "#/leads" }, "To look up"), ".")) : null];
}

function advice(c) {
  const a = c.advice;
  return h("section", {}, h("h3", {}, "The agent’s answer"), a ? [h("p", {}, !a.side_id && h("strong", {}, "Not sure. "), a.justification), h("p", { class: "soft small" }, `${a.judge}, ${when(a.created_at)}`), act("Ask again", async () => {
    await api(`conflicts/${c.key}/advice`, { method: "DELETE" });
    toast("The agent will weigh it again.");
    redraw();
  }, { class: "link" })] : h("p", { class: "soft" }, c.why_not ? `The agent cannot help with this one. ${c.why_not}` : "The agent has not weighed this yet."));
}

// Relationships -------------------------------------------------------------------------------

export async function deductions(which = "start", limit = 50, type = "", b = "") {
  if (which === "estimates") return estimated();
  if (which === "item") return deduction(limit, type, b);
  const everyone = which === "everyone";
  const data = await api(`deductions?about=${everyone ? "everyone" : "start"}&limit=${Number(limit) || 50}`);
  return [heading("Relationships", { about: h("p", {}, "Worked out from people already in your tree. If the tree is right, these must be true too.") }),
    tabs(everyone ? "everyone" : "start"),
    data.waiting.length ? listing(["Relationship", "Because", "If you approve"], data.waiting.map((x) => ({ href: `#/deductions/item/${x.people[0].personId}/${x.type}/${x.people[1].personId}`, title: `${x.text}.`, cells: [h("span", { class: "soft" }, cap(`${x.premises.join(", and ")}.`)), x.fills ? h("span", { class: "tag good" }, "Added to the tree") : h("span", { class: "tag" }, "Noted")] })), { label: "Relationships" })
      : h("p", { class: "nothing" }, "Nothing is waiting. More appear as parents, brothers, sisters and couples are confirmed."),
    data.total > data.waiting.length ? h("p", { class: "gap" }, `Showing ${data.waiting.length} of ${data.total}. `, h("a", { href: `#/deductions/${everyone ? "everyone" : "start"}/${data.waiting.length + 100}` }, "Show more")) : null,
    data.decided.length ? h("details", { class: "block big after" }, h("summary", {}, `Decided (${data.decided.length})`), h("ul", { class: "list gap" }, data.decided.map((d) =>
      h("li", { class: "row between" }, h("div", {}, d.text, " ", h("span", { class: `tag ${d.status === "accepted" ? "good" : "bad"}` }, d.status === "accepted" ? "Right" : "Wrong"),
        h("div", { class: "soft small" }, meta([d.premises.join("; "), when(d.decided_at)]))),
      d.fills ? h("a", { class: "small", href: "#/trail/everyone/deduction" }, "Undo in History") : act("Ask again", async () => { await api("deductions/" + d.id, { method: "DELETE" }); redraw(); }))))) : null];
}

const cap = (s) => s[0].toUpperCase() + s.slice(1);
const tabs = (here) => tabBar("Show", [["start", "About the starting person"], ["everyone", "About everyone in the tree"], ["estimates", "Estimated dates"]].map(([id, name]) => ["#/deductions/" + id, name, here === id]));

export const estimate = (x) => h("div", {}, h("strong", {}, `${x.type === "birth" ? "Born" : "Died"} ${x.text}`), " ", h("span", { class: "tag" }, "Estimate"), h("ul", { class: "premises" }, x.reasons.map((r) => h("li", {}, r + "."))));

async function estimated() {
  const list = await api("estimates");
  return [heading("Relationships", { about: h("p", {}, "Likely years for people whose dates are missing, worked out from their family. They are never used as evidence, and each goes away once a date is known.") }),
    tabs("estimates"),
    list.length ? h("ul", { class: "list" }, list.map((p) => h("li", {}, h("a", { class: "name", href: `#/person/${p.personId}` }, p.name), p.estimates.map(estimate)))) : h("p", { class: "soft" }, "Nobody here is missing a date that their family could help with.")];
}

async function deduction(a, type, b) {
  const x = (await api("deductions?about=everyone&limit=1000")).waiting.find((y) => y.people[0].personId === a && y.type === type && y.people[1].personId === b);
  if (!x) return [heading("This is decided", { back: ["#/deductions", "Back to Relationships"] }), h("p", { class: "soft" }, "It is no longer waiting, or the tree no longer leads to it.")];
  const decide = (accept) => async () => {
    await api("deductions", { method: "POST", json: { a: x.a, type: x.type, b: x.b, accept } });
    toast(accept ? "Approved. Undo is in History." : "Noted as wrong. Go to Conflicts to say which fact is wrong.");
    back("#/deductions");
  };
  return [heading(`${x.text}`, { back: ["#/deductions", "Back to Relationships"], about: people(x.people) }),
    h("div", { class: "review" }, h("section", {}, h("h2", {}, "How the agent got there"), h("ol", { class: "cards" }, x.premises.map((p) => h("li", {}, `${cap(p)}.`)), h("li", { class: "so" }, `So ${x.text}.`))),
      h("aside", { class: "panel" }, h("section", {}, h("h3", {}, "The agent’s answer"), h("p", {}, h("span", { class: "tag good" }, "Follows from your tree")), h("p", {}, `This follows from ${x.premises.length === 1 ? "one fact" : `${x.premises.length} facts`} already in your tree. No model was asked.`)),
        h("section", { class: "stack decide" }, h("h3", {}, "Your decision"), h("p", { class: "soft" }, x.fills ? "If it is right, it is added to your tree. If it is wrong, one of the facts must be wrong, and it moves to Conflicts." : "If this is wrong, one of the facts must be wrong, and it moves to Conflicts."),
          act("That’s right", decide(true), { class: "main" }), act("That’s wrong", decide(false), { class: "danger" }))))];
}
