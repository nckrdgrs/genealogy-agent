// People found in records who are not in the tree: where they would go, the list of them, and adding one.
import { act, check, h, meta, RELATIONS, toast } from "./core.js";
import { adding } from "./relatives.js";
import { head } from "./tree-person.js";

const WORDS = Object.fromEntries(RELATIONS);
const KIN_BACK = { step_child_of: "step_parent_of", niece_nephew_of: "aunt_uncle_of", grandchild_of: "grandparent_of" };
const nameOf = (s) => `${s.given} ${s.surname}`.trim();
const bornOf = (s) => [s.birth_date && `born ${s.birth_date}`, s.death_date && `died ${s.death_date}`].filter(Boolean).join(", ");
const tiesOf = (s) => s.proposed.map((r) => `${WORDS[r.type]} ${r.name}`);

export const switchedOn = () => localStorage.getItem("tree-suggestions") !== "off";

// Puts each suggestion into the family as if it were true, marked so that every layout draws it as a suggestion.
// Someone who may already be here, or has no free place, is only in the list.
export function place(data, suggestions) {
  const people = new Map(data.people.map((p) => [p.id, p])), taken = new Set(data.links.map((l) => `${l.b} ${l.role}`));
  for (const s of suggestions) {
    if (s.alike.length) continue;
    const id = -s.id, links = [], couples = [], kin = [];
    for (const r of s.proposed) {
      const other = people.get(r.person_id);
      if (!other) continue;
      if (r.type === "parent_of" || r.type === "child_of") {
        const [a, b, sex] = r.type === "parent_of" ? [id, other.id, s.sex] : [other.id, id, other.sex];
        const role = { M: "father", F: "mother" }[sex];
        if (role && !taken.has(`${b} ${role}`) && !links.some((l) => l.b === b && l.role === role)) links.push({ a, b, role, status: "suggested" });
      } else if (r.type === "spouse_of") couples.push({ a: other.id, b: id });
      else kin.push(KIN_BACK[r.type] ? { a: other.id, type: KIN_BACK[r.type], b: id } : { a: id, type: r.type, b: other.id });
    }
    if (!links.length && !couples.length && !kin.length) continue;
    for (const l of links) taken.add(`${l.b} ${l.role}`);
    data.links.push(...links);
    data.couples.push(...couples);
    if (!links.length && !couples.length) data.kin.push(kin[0]); // one line is enough
    data.people.push({ id, name: nameOf(s), married: "", surname: s.surname, sex: s.sex, life: s.birth_date ? `b. ${s.birth_date}` : "", status: "suggested", research: "", beyond: true, suggestion: s });
  }
}

const sources = (s) => h("span", { class: "soft small" }, "Found in ", s.records.map((r, i) => [i ? ", " : "", h("a", { href: `#/artifacts/item/${r.assetId}` }, r.title), r.hearsay ? " (secondhand)" : ""]));

// ctx: list (all suggestions), close(), open(suggestion), find(suggestion) to its card if it has one, drawAll(on), turnDown(suggestion)
export function listing(ctx) {
  const n = ctx.list.length;
  return [head("People found in records", ctx.close),
    h("p", { class: "soft" }, n ? "Your records name these people beside your family, but they are not in the tree. Open one to check it and add it." : "Nobody to suggest now. When a record names a relative who is not in the tree, they appear here."),
    n ? check("Show them on the tree", "suggestions", switchedOn(), (e) => ctx.drawAll(e.target.checked)) : null,
    n ? h("ul", { class: "list gap" }, ctx.list.map((s) => h("li", {},
      h("button", { type: "button", class: "pick", onclick: () => ctx.open(s) }, h("span", { class: "name" }, nameOf(s)), " ", h("span", { class: "soft" }, bornOf(s)),
        h("div", { class: "small" }, tiesOf(s).slice(0, 2).join("; "), tiesOf(s).length > 2 && `; and ${tiesOf(s).length - 2} more`), s.alike.length ? h("span", { class: "tag warn" }, "May already be here") : null),
      h("div", { class: "pick-under" }, sources(s))))) : null];
}

export function offer(ctx, s) {
  return [head(nameOf(s), ctx.close), h("p", { class: "soft" }, meta(["Not in the tree", bornOf(s), s.birth_place])),
    h("p", {}, sources(s)),
    h("div", { class: "stack-row" }, h("button", { type: "button", onclick: ctx.all }, `See all suggestions (${ctx.list.length})`),
      act("Don’t suggest again", async () => { await ctx.turnDown(s); toast(`${nameOf(s)} will not be suggested again. Undo is in History.`); })),
    s.next.length ? h("p", { class: "soft small" }, `Once ${s.given} is in the tree, the same record may also bring up ${s.next.slice(0, 6).join(", ")}${s.next.length > 6 ? ` and ${s.next.length - 6} more` : ""}.`) : null,
    h("p", { class: "soft small" }, "This is what the record says. Correct anything that is wrong before you add it."),
    adding(s, s.records[0].assetId, ctx.added)];
}

