// Two pages where you settle what the tree says: things that cannot all be true, and conclusions to accept or reject.
import { act, api, field, form, h, plural, toast, values, when } from "./core.js";

const redraw = () => window.dispatchEvent(new Event("redraw"));
const person = (p) => h("a", { href: `#/person/${p.personId}` }, p.name, p.life && ` (${p.life})`);
const people = (list) => h("p", { class: "soft small" }, list.flatMap((p, i) => [i ? " · " : "", person(p)]));

// Conflicts -----------------------------------------------------------------------------------

const GROUPS = [["facts", "Dates and places that disagree"], ["order", "Dates that do not fit together"], ["family", "Parents and children that do not fit"], ["claims", "Different parents"],
  ["related", "Relationships that disagree"], ["role", "Relationships that disagree"], ["rejected", "Conclusions you rejected"], ["living", "Living or not"]];

export async function conflicts(which = "active") {
  const all = which === "all";
  const data = await api("conflicts?trees=" + (all ? "all" : "active"));
  const titles = [...new Set(GROUPS.map(([, title]) => title))];
  const groups = titles.map((title) => [title, data.conflicts.filter((c) => GROUPS.find(([kind]) => kind === c.kind)[1] === title)]).filter(([, list]) => list.length);
  return [h("h1", {}, "Conflicts"),
    h("p", {}, "These cannot all be true. Choose what is right, and the rest is set aside: still kept with its source, but no longer used. Everything here can be undone in the research trail."),
    h("div", { class: "tabs" }, [["active", "Active tree"], ["all", "Every tree"]].map(([id, name]) => h("a", { href: "#/conflicts/" + id, "aria-current": all === (id === "all") ? "page" : null }, name))),
    groups.map(([title, list]) => h("section", {}, h("h2", { class: "gap" }, title), list.map(conflict))),
    groups.length ? null : h("p", { class: "soft" }, "Nothing in the tree contradicts anything else."),
    data.fine.length ? h("details", { class: "card gap" }, h("summary", {}, `${plural(data.fine.length, "conflict")} you said are fine`), h("ul", { class: "list gap" }, data.fine.map((x) =>
      h("li", { class: "row between" }, h("div", {}, x.text, h("div", { class: "soft small" }, [x.reason, when(x.created_at)].filter(Boolean).join(" · "))),
        act("Reopen", async () => { await api("conflicts/fine/" + x.id, { method: "DELETE" }); redraw(); }))))) : null];
}

function conflict(c) {
  const settle = async (json, done) => {
    await api("conflicts/" + c.key, { method: "POST", json });
    toast(done + " Undo is in the research trail.");
    redraw();
  };
  const favored = (s) => c.advice?.side_id && c.advice.side_kind === s.kind && c.advice.side_id === s.id;
  const side = (s) => h("li", { class: "row between" }, h("div", {}, h("span", { class: "name" }, s.text), " ", favored(s) && h("span", { class: `tag ${c.pick === "right" ? "good" : "warn"}` }, `Judge: likely ${c.pick}`), " ", s.claimed && h("span", { class: "tag warn" }, "Claimed"),
    s.kind === "fact" && h("div", { class: "soft small" }, s.artifact_id ? h("a", { href: `#/artifacts/item/${s.artifact_id}` }, s.source || "Artifact") : s.source || "No source given", s.quote && ` “${s.quote}”`)),
  h("div", { class: "row" }, s.sibling && act("They are half-siblings", () => settle({ action: "half", kind: s.kind, id: s.id }, "Changed to half-siblings.")), choose(s)));
  const choose = (s) => {
    const label = { "aria-label": `${c.pick === "right" ? "This is right" : "This is wrong"}: ${s.text}` };
    if (!c.pick) return null;
    if (s.case) return h("a", { class: "button", href: `#/case/${s.case}` }, "Decide in the case");
    if (c.pick === "right") return act("This is right", () => settle({ action: "right", kind: s.kind, id: s.id }, "Settled. The others are set aside."), label);
    if (s.kind === "rejection") return act("Accept it after all", () => settle({ action: "wrong", kind: s.kind, id: s.id }, "Accepted."));
    return act("This is wrong", () => settle({ action: "wrong", kind: s.kind, id: s.id }, { fact: "Set aside.", sex: "Corrected.", living: "Marked as no longer living." }[s.kind] || "Removed from the tree."), label);
  };
  return h("article", { class: "card" }, h("h3", {}, c.title), people(c.people), h("p", {}, c.detail), h("ul", { class: "list" }, c.sides.map(side)),
    c.advised && help(c),
    c.pick ? h("div", { class: "gap" },
      c.fact && h("details", {}, h("summary", {}, "None of these is right"), form({ class: "stack gap" }, (el) => settle({ action: "enter", ...values(el) }, "Settled with what you entered."),
        h("div", { class: "fields" }, field("Date", "date", { placeholder: "12 Mar 1842, or abt 1842" }), field("Place", "place", { placeholder: "Town, county, state" })), h("button", { type: "submit" }, "Use this instead"))),
      h("details", {}, h("summary", {}, "This is not a conflict"), form({ class: "stack gap" }, (el) => settle({ action: "fine", ...values(el) }, "Kept as it is."),
        h("p", { class: "soft" }, "Everything stays as it is. It is asked again only if one of these entries changes."), field("Why, if you want to note it", "reason", { maxLength: 1000 }), h("button", { type: "submit" }, "Keep them all"))))
      : h("a", { class: "button main gap", href: `#/case/${c.case}` }, "Weigh the evidence in the case"));
}

// What the judge makes of a conflict, other records that speak to it, and what the agent is looking for.
function help(c) {
  const a = c.advice;
  return h("div", { class: "gap" },
    c.records.length ? [h("h4", {}, "Other records that speak to this"), h("p", { class: "soft small" }, "Check that each is about the right person before you rely on it."), h("ul", { class: "list" }, c.records.map((r) =>
      h("li", { class: "row between" }, h("div", {}, h("span", { class: "name" }, r.text), " ", r.hearsay && h("span", { class: "tag warn" }, "Hearsay"),
        h("div", { class: "soft small" }, h("a", { href: `#/artifacts/item/${r.artifact_id}` }, r.title), r.made && `, ${r.made}`, r.quote && ` “${r.quote}”`)),
      act("Go by this record", async () => {
        await api(`conflicts/${c.key}/record`, { method: "POST", json: { reading_id: r.reading_id, type: r.type } });
        toast("Settled by this record. Undo is in the research trail.");
        redraw();
      }, { "aria-label": `Go by this record: ${r.title}` }))))] : null,
    h("h4", { class: "gap" }, "The judge’s advice"),
    a ? [h("p", {}, !a.side_id && h("strong", {}, "Not sure. "), a.justification), h("div", { class: "row soft small" }, `${a.judge}, ${when(a.created_at)}`, act("Ask again", async () => {
      await api(`conflicts/${c.key}/advice`, { method: "DELETE" });
      toast("The judge will weigh it again.");
      redraw();
    }, { class: "link" }))]
      : h("p", { class: "soft" }, c.why_not ? `The judge cannot advise on this. ${c.why_not}` : "The judge has not weighed this yet."),
    c.looking.length ? [h("h4", { class: "gap" }, "Records that would settle it"), h("ul", {}, c.looking.map((x) => h("li", {}, [x.title, x.years].filter(Boolean).join(", "), x.why && `. ${x.why}`,
      x.held && h("span", { class: "soft" }, " Not searched for, because they may be living.")))), h("p", { class: "soft small" }, "The agent searches the sources that hold these. Those only you can open are prepared under ", h("a", { href: "#/leads" }, "Leads"), ".")] : null);
}

// Deductions ----------------------------------------------------------------------------------

export async function deductions(which = "start", limit = 50) {
  if (which === "estimates") return estimated();
  const everyone = which === "everyone";
  const data = await api(`deductions?about=${everyone ? "everyone" : "start"}&limit=${Number(limit) || 50}`);
  const fills = data.waiting.filter((x) => x.fills), rest = data.waiting.filter((x) => !x.fills);
  return [h("h1", {}, "Deductions"),
    h("p", {}, "If the relationships in your tree are right, these must be true too. Accept each one, or reject it if you know better. A rejection means something it rests on is wrong, so it goes to the conflicts page with everything behind it."),
    tabs(everyone ? "everyone" : "start"),
    fills.length ? h("section", {}, h("h2", { class: "gap" }, "Missing from the tree"), h("p", { class: "soft" }, "Accepting one of these adds it to the tree."), fills.map(deduction)) : null,
    rest.length ? h("section", {}, h("h2", { class: "gap" }, "Relationships"), rest.map(deduction)) : null,
    data.total ? null : h("p", { class: "soft" }, "Nothing is waiting. More conclusions appear as parents, brothers, sisters and couples are confirmed."),
    data.total > data.waiting.length ? h("p", {}, `Showing ${data.waiting.length} of ${data.total}. `, h("a", { href: `#/deductions/${everyone ? "everyone" : "start"}/${data.waiting.length + 100}` }, "Show more")) : null,
    data.decided.length ? h("details", { class: "card gap" }, h("summary", {}, `${data.decided.length} decided`), h("ul", { class: "list gap" }, data.decided.map((d) =>
      h("li", { class: "row between" }, h("div", {}, d.text, " ", h("span", { class: `tag ${d.status === "accepted" ? "good" : "bad"}` }, d.status === "accepted" ? "Accepted" : "Rejected"),
        h("div", { class: "soft small" }, [d.premises.join("; "), when(d.decided_at)].join(" · "))),
      d.fills ? h("a", { class: "small", href: "#/trail/0/deduction" }, "Undo in the research trail") : act("Ask again", async () => { await api("deductions/" + d.id, { method: "DELETE" }); redraw(); }))))) : null];
}

const tabs = (here) => h("div", { class: "tabs" }, [["start", "About the starting person"], ["everyone", "About everyone in the tree"], ["estimates", "Estimated dates"]].map(([id, name]) =>
  h("a", { href: "#/deductions/" + id, "aria-current": here === id ? "page" : null }, name)));

export const estimate = (x) => h("div", {}, h("strong", {}, `${x.type === "birth" ? "Born" : "Died"} ${x.text}`), " ", h("span", { class: "tag" }, "Estimate"), h("ul", { class: "premises" }, x.reasons.map((r) => h("li", {}, r + "."))));

async function estimated() {
  const list = await api("estimates");
  return [h("h1", {}, "Deductions"),
    h("p", {}, "Likely years for people whose dates are missing, worked out from their family. These are estimates, not facts: they are never stored or used as evidence, and each one goes away once a date is known."),
    tabs("estimates"),
    list.length ? h("ul", { class: "list card" }, list.map((p) => h("li", {}, h("a", { class: "name", href: `#/person/${p.personId}` }, p.name), p.estimates.map(estimate)))) : h("p", { class: "soft" }, "Nobody here is missing a date that their family could help with.")];
}

function deduction(x) {
  const decide = (accept) => async () => {
    await api("deductions", { method: "POST", json: { a: x.a, type: x.type, b: x.b, accept } });
    toast(accept ? "Accepted. Undo is in the research trail." : "Rejected. Go to Conflicts to say what is wrong.");
    redraw();
  };
  return h("article", { class: "card" }, h("ul", { class: "premises" }, x.premises.map((p) => h("li", {}, p + "."))),
    h("h3", { class: "gap" }, `Therefore ${x.text}.`), people(x.people),
    h("div", { class: "row" }, act("Accept", decide(true), { class: "main", "aria-label": `Accept that ${x.text}` }), act("Reject", decide(false), { class: "danger", "aria-label": `Reject that ${x.text}` })));
}
