// Two pages where you settle what the tree says: things that cannot all be true, and relationships worked out from the rest. Each is a list that opens one at a time.
import { act, api, everyTree, field, form, h, heading, meta, tabs as tabBar, toast, values, when } from "./core.js";
import { address, load } from "./run.js";
import { grouped, waitingList } from "./waiting.js";

const redraw = () => window.dispatchEvent(new Event("redraw"));

// Conflicts -----------------------------------------------------------------------------------

export async function conflicts(which = "active", key = "") {
  if (which === "item") return forward(address("conflicts-all", key));
  if (which === "people") return grouped("conflicts");
  const all = which === "all";
  const [data, list] = await Promise.all([api("conflicts?trees=" + (all ? "all" : "active")), waitingList(all ? "conflicts-all" : "conflicts", "conflicts", "Nothing in the tree contradicts anything else.")]);
  return [heading("Conflicts", { about: h("p", {}, "These cannot all be true. Choose the one that is right, and the rest is set aside with its source.") }),
    list,
    data.fine.length ? h("details", { class: "block big after" }, h("summary", {}, `Kept as they are (${data.fine.length})`), h("ul", { class: "list gap" }, data.fine.map((x) =>
      h("li", { class: "row between" }, h("div", {}, x.text, h("div", { class: "soft small" }, meta([x.reason, when(x.created_at)]))),
        act("Reopen", async () => { await api("conflicts/fine/" + x.id, { method: "DELETE" }); redraw(); }))))) : null,
    everyTree("conflicts", all)];
}

// What disagrees, and beside it what the agent thinks and the other ways to settle it. `whole` links to a question's own page.
export function conflictParts(c, finish, whole) {
  const settle = async (json, done) => {
    const { undo } = await api("conflicts/" + c.key, { method: "POST", json });
    finish(done, undo);
  };
  const favored = (s) => Boolean(c.advice?.side_id) && c.advice.side_kind === s.kind && c.advice.side_id === s.id;
  const side = (s, n) => h("li", { class: `side-of ${favored(s) && c.pick === "right" ? "favored" : ""}` }, h("div", { class: "question" }, s.text),
    h("div", { class: "soft small" }, s.kind === "fact" && [s.artifact_id ? h("a", { href: `#/artifacts/item/${s.assetId}` }, s.source || "Record") : s.source || "No source given", s.quote && ` “${s.quote}”`]),
    h("div", {}, favored(s) && h("span", { class: `tag ${c.pick === "right" ? "good" : "warn"}` }, `The agent says: likely ${c.pick}`), " ", !!s.claimed && h("span", { class: "tag warn" }, "Suggested")),
    h("div", { class: "row" }, choose(s, n + 1), s.sibling && act("They are half-siblings", () => settle({ action: "half", kind: s.kind, id: s.id }, "Changed to half-siblings."))));
  const choose = (s, n) => {
    const label = { key: `${n}${favored(s) ? " a" : ""}`, "aria-label": `${c.pick === "right" ? "This is right" : "This is wrong"}: ${s.text}` };
    if (!c.pick) return null;
    if (s.case) return whole(`#/case/${s.caseId}`, "Decide on the question");
    if (c.pick === "right") return act("This is right", () => settle({ action: "right", kind: s.kind, id: s.id }, "Settled. The others are set aside."), label);
    if (s.kind === "rejection") return act("It is right after all", () => settle({ action: "wrong", kind: s.kind, id: s.id }, "Accepted."), label);
    return act("This is wrong", () => settle({ action: "wrong", kind: s.kind, id: s.id }, { fact: "Set aside.", sex: "Corrected.", living: "Marked as no longer living." }[s.kind] || "Removed from the tree."), label);
  };
  return { sides: h("ul", { class: "sides" }, c.sides.map(side)), others: c.advised && records(c, finish),
    side: h("aside", { class: "panel" }, c.advised && advice(c), h("section", {}, h("h3", {}, "Your decision"),
        c.pick ? [h("p", { class: "soft" }, c.pick === "right" ? `Choose the one that is right, or press its number. The others are set aside, not deleted.` : "Choose the one that is wrong, or press its number.", c.sides.some(favored) && " Press A to go with the agent."),
          c.fact && h("details", {}, h("summary", {}, "None of these is right"), form({ class: "stack gap" }, (el) => settle({ action: "enter", ...values(el) }, "Settled with what you entered."),
            field("Date", "date", { placeholder: "12 Mar 1842, or abt 1842" }), field("Place", "place", { placeholder: "Town, county, state" }), h("button", { type: "submit" }, "Use this instead"))),
          h("details", {}, h("summary", {}, "This is not a conflict"), form({ class: "stack gap" }, (el) => settle({ action: "fine", ...values(el) }, "Kept as it is."),
            h("p", { class: "soft" }, "Everything stays as it is. It is asked again only if one of these entries changes."), field("Why, if you want to note it", "reason", { maxLength: 1000 }), h("button", { type: "submit" }, "Keep them all")))]
          : h("p", {}, whole(`#/case/${c.caseId}`, "Compare the records and decide")))) };
}

// Other records that speak to a conflict, and what the agent is looking for.
function records(c, finish) {
  return [c.records.length ? h("section", {}, h("h2", {}, "Other records that speak to this"), h("p", { class: "soft" }, "Check that each is about the right person before you rely on it."), h("ul", { class: "cards" }, c.records.map((r) =>
    h("li", { class: "row between" }, h("div", {}, h("span", { class: "name" }, r.text), " ", r.hearsay && h("span", { class: "tag warn" }, "Secondhand"),
      h("div", { class: "soft small" }, h("a", { href: `#/artifacts/item/${r.assetId}` }, r.title), r.made && `, ${r.made}`, r.quote && ` “${r.quote}”`)),
    act("Go by this record", async () => {
      const { undo } = await api(`conflicts/${c.key}/record`, { method: "POST", json: { reading_id: r.reading_id, type: r.type } });
      finish("Settled by this record.", undo);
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

export async function deductions(which = "start", limit = "", type = "", b = "") {
  if (which === "estimates") return estimated();
  if (which === "item") {
    const x = (await load("deductions-all")).find((y) => y.people[0].personId === limit && y.type === type && y.people[1].personId === b);
    return forward(address("deductions-all", x?.key || "decided"));
  }
  if (which === "people") return grouped("deductions");
  const everyone = which === "everyone";
  const [data, list] = await Promise.all([api(`deductions?about=${everyone ? "everyone" : "start"}&limit=1`), waitingList(everyone ? "deductions-all" : "deductions", "deductions", "Nothing is waiting. More appear as parents, brothers, sisters and couples are confirmed.")]);
  return [heading("Relationships", { about: h("p", {}, "Worked out from people already in your tree. If the tree is right, these must be true too.") }),
    tabs(everyone ? "everyone" : "start"),
    list,
    data.decided.length ? h("details", { class: "block big after" }, h("summary", {}, `Decided (${data.decided.length})`), h("ul", { class: "list gap" }, data.decided.map((d) =>
      h("li", { class: "row between" }, h("div", {}, d.text, " ", h("span", { class: `tag ${d.status === "accepted" ? "good" : "bad"}` }, d.status === "accepted" ? "Right" : "Wrong"),
        h("div", { class: "soft small" }, meta([d.premises.join("; "), when(d.decided_at)]))),
      d.fills ? h("a", { class: "small", href: "#/trail/everyone/deduction" }, "Undo in History") : act("Ask again", async () => { await api("deductions/" + d.id, { method: "DELETE" }); redraw(); }))))) : null];
}

// Addresses from before decisions were gone through one at a time.
const forward = (to) => { location.replace(to); return []; };
const tabs = (here) => tabBar("Show", [["start", "About the starting person"], ["everyone", "About everyone in the tree"], ["estimates", "Estimated dates"]].map(([id, name]) => ["#/deductions/" + id, name, here === id]));

export const estimate = (x) => h("div", {}, h("strong", {}, `${x.type === "birth" ? "Born" : "Died"} ${x.text}`), " ", h("span", { class: "tag" }, "Estimate"), h("ul", { class: "premises" }, x.reasons.map((r) => h("li", {}, r + "."))));

async function estimated() {
  const list = await api("estimates");
  return [heading("Relationships", { about: h("p", {}, "Likely years for people whose dates are missing, worked out from their family. They are never used as evidence, and each goes away once a date is known.") }),
    tabs("estimates"),
    list.length ? h("ul", { class: "list" }, list.map((p) => h("li", {}, h("a", { class: "name", href: `#/person/${p.personId}` }, p.name), p.estimates.map(estimate)))) : h("p", { class: "soft" }, "Nobody here is missing a date that their family could help with.")];
}
