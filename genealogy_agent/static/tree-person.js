// The panel beside the tree: who is selected, and adding or changing people without leaving it.
import { maiden, shown } from "./tree-graph.js";
import { act, api, chooser, field, form, h, KIN, meta, personFields, plural, RELATIONS, standing, toast, values } from "./core.js";

const cap = (s) => s && s[0].toUpperCase() + s.slice(1);
export const head = (title, close) => h("div", { class: "row between nowrap" }, h("h2", {}, title), h("button", { type: "button", class: "link", onclick: close }, "Close"));

// ctx: g (the family), tid, person (the selected one), about (what they are to the starting person), link (theirs to their child),
// show(id, personId) to select someone, close(), done(id) after a change, to(mode, role) to change what the panel shows.
export async function profile(ctx) {
  const { g, tid, person, link } = ctx;
  const p = await api("person/" + person.personId);
  const claim = [...g.data.links].find((l) => l.a === p.id && l.status === "provisional");
  const family = [...p.parents.map((k) => [cap(k.role), k.parent_id, k]), ...p.other_parents.map((k) => [cap(k.word), k.parent_id, k]), ...p.spouses.map((s) => ["Partner", s.id, s]),
    ...p.children.map((c) => ["Child", c.id, c]), ...p.relatives.map((r) => [KIN[r.type], r.person_id, r])];
  return [head(shown(person), ctx.close), h("p", { class: "soft" }, meta([maiden(person), p.life || "Dates unknown", ctx.about])),
    link && h("p", {}, standing(link)),
    h("div", { class: "stack-row" }, h("a", { class: "button main", href: `#/person/${p.personId}` }, "Profile"),
      h("button", { type: "button", onclick: () => ctx.to("add") }, "Add relative"), h("button", { type: "button", onclick: () => ctx.to("edit", p) }, "Edit"),
      h("a", { class: "button", href: `#/case/${claim ? g.people.get(claim.b).personId : p.personId}` }, claim ? "Review the suggestion" : "Questions"),
      p.id !== g.data.base && h("a", { class: "button", href: `#/tree/${tid}/${p.personId}` }, "View their tree")),
    p.facts.some((f) => !f.set_aside) ? h("ul", { class: "list small gap" }, p.facts.filter((f) => !f.set_aside).slice(0, 5).map((f) => h("li", {}, h("strong", {}, (p.stated.flatMap((t) => t.choices).find((x) => x.type === f.type)?.text || cap(f.type)) + " "), [f.date, f.value, f.place].filter(Boolean).join(", ")))) : null,
    family.length ? h("section", { class: "gap" }, h("h3", {}, "Family"), h("ul", { class: "list small" }, family.map(([what, id, who]) =>
      h("li", {}, h("span", { class: "soft" }, what + ": "), h("button", { type: "button", class: "link", onclick: () => ctx.show(id, who.personId) }, who.name))))) : null,
    h("section", { class: "gap" }, h("h3", {}, "Records"), p.artifacts.length ? h("div", { class: "thumbs" }, p.artifacts.slice(0, 6).map(thumb)) : h("p", { class: "soft small" }, "None yet."))];
}

const KINDS = [["father", "Father"], ["mother", "Mother"], ["spouse", "Spouse"], ["child", "Child"], ["sibling", "Brother or sister"], ["other", "Someone else"]];
const TYPE = { father: "parent_of", mother: "parent_of", spouse: "spouse_of", child: "child_of", sibling: "sibling_of" };

export function adding(ctx, role) {
  const { g, person } = ctx, held = Object.fromEntries(Object.entries(g.parents.get(person.id) || {}).filter(([, l]) => l.status !== "suggested"));
  const start = [head(role ? `Add ${role === "other" ? "a relative" : KINDS.find(([k]) => k === role)[1].toLowerCase()}` : "Add relative", ctx.close),
    h("p", { class: "soft" }, "For ", h("button", { type: "button", class: "link", onclick: () => ctx.show(person.id) }, person.name))];
  if (!role) {
    return [...start, person.beyond && h("p", { class: "soft small" }, "Their parents are already known. Choose View their tree to see them."),
      h("div", { class: "choices" }, KINDS.filter(([k]) => !held[k] && !(person.beyond && (k === "father" || k === "mother")))
        .map(([k, t]) => h("button", { type: "button", onclick: () => ctx.to("add", k) }, t)))];
  }
  const partners = g.partnersOf(person.id).map((id) => g.people.get(id)).filter((p) => p && !p.suggestion);
  const other = role === "child" && partners.length ? field(person.sex === "F" ? "Father" : person.sex === "M" ? "Mother" : "Other parent", "other",
    { value: partners[0].id, options: [...partners.map((p) => [p.id, p.name]), ["", "Someone else, or not known"]] }) : null;
  const type = role === "other" ? field(`What they are to ${person.name}`, "type", { value: "cousin_of", options: RELATIONS }) : null;
  const father = person.sex === "M" ? person : partners.find((p) => p.sex === "M");
  const surname = role === "father" || role === "sibling" ? person.surname : role === "child" ? father?.surname : "";
  const sex = role === "father" ? "M" : role === "mother" ? "F" : role === "spouse" ? { M: "F", F: "M" }[person.sex] || "" : "";
  const relations = () => {
    const kin = [{ type: type ? type.querySelector("select").value : TYPE[role], person_id: person.id }];
    const parent = Number(other?.querySelector("select").value);
    return parent ? [...kin, { type: "child_of", person_id: parent }] : kin;
  };
  const send = async (who) => {
    const made = await api("people", { method: "POST", json: { ...who, relations: relations() } });
    toast(`${made.name} is in the tree. Undo is in History.`);
    ctx.done(made.person_id);
  };
  const known = h("div", {});
  const pick = h("details", { class: "gap" }, h("summary", {}, "Choose someone already here"));
  pick.addEventListener("toggle", () => { if (pick.open && pick.children.length === 1) pick.append(chooser((x) => send({ person_id: x.id }))); });
  return [...start, type, other, form({ class: "stack gap" }, async (el) => {
    const v = { sex, ...values(el) };
    if (!v.given && !v.surname) throw new Error("Give at least one name.");
    const alike = await api("people/alike?" + new URLSearchParams({ given: v.given, surname: v.surname, birth_date: v.birth_date }));
    if (!alike.length) return send({ person: v });
    known.replaceChildren(h("div", { class: "note" }, h("p", {}, "Someone like this is already here. Is it the same person?"),
      h("div", { class: "row" }, alike.map((p) => act(`Yes, ${p.name} ${p.life}`.trim(), () => send({ person_id: p.id }))), act("No, add someone new", () => send({ person: v })))));
  }, personFields({ surname, sex }, role === "father" || role === "mother" ? "parent" : true), known,
  role === "sibling" && h("p", { class: "soft small" }, "They also get the parents already confirmed in the tree. For a half-brother or half-sister, choose Someone else."),
  h("button", { type: "submit", class: "main" }, "Add to the tree")), pick];
}

// Birth and death can be changed here. One from a record is evidence, so it is set aside and yours is entered beside it.
export function editing(ctx, p) {
  const shown = (kind) => p.facts.filter((f) => f.type === kind && !f.set_aside).sort((a, b) => ["confirmed", "imported", "provisional"].indexOf(a.status) - ["confirmed", "imported", "provisional"].indexOf(b.status) || a.id - b.id)[0];
  const vital = (kind, on, at) => {
    const f = shown(kind);
    if (f?.status === "provisional") return h("p", { class: "soft small wide" }, `${on} ${[f.date, f.place].filter(Boolean).join(", ")}, suggested by ${f.source || "a record"}. `, h("a", { href: `#/case/${p.personId}` }, "Review it"));
    return [field(on, `${kind}_date`, { value: f?.date || "", placeholder: "12 Mar 1942, or abt 1942" }), field(at, `${kind}_place`, { value: f?.place || "", placeholder: "Town, county, state" })];
  };
  return [head("Edit", ctx.close), form({ class: "stack" }, async (el) => {
    await api("person/" + p.personId, { method: "PATCH", json: values(el) });
    toast("Saved. Undo is in History.");
    ctx.done(p.id);
  }, h("div", { class: "fields" }, field("First and middle names", "given", { value: p.given }), field("Surname at birth", "surname", { value: p.surname }),
    field("Sex", "sex", { value: p.sex, options: [["", "Not given"], ["M", "Male"], ["F", "Female"]] }),
    field("Living", "living", { value: p.living, options: [["unknown", "Not sure"], ["yes", "Yes"], ["no", "No, has died"]] }),
    vital("birth", "Born", "Born at"), vital("death", "Died", "Died at")),
  h("div", { class: "row" }, h("button", { type: "submit", class: "main" }, "Save"), h("button", { type: "button", onclick: () => ctx.show(p.id) }, "Cancel")))];
}

export function finding(ctx) {
  const list = h("ul", { class: "list" });
  const show = (q) => {
    const want = q.toLowerCase().split(/\s+/).filter(Boolean);
    const found = [...ctx.g.people.values()].filter((p) => !p.suggestion && want.every((w) => `${p.name} ${p.married}`.toLowerCase().includes(w)));
    list.replaceChildren(...found.slice(0, 50).map((p) => h("li", {}, h("button", { type: "button", class: "pick", onclick: () => ctx.show(p.id) }, h("span", { class: "name" }, shown(p)), " ", h("span", { class: "soft" }, meta([maiden(p), p.life]))))));
    if (!found.length) list.replaceChildren(h("li", { class: "soft" }, "No one by that name in this tree."));
    else if (found.length > 50) list.append(h("li", { class: "soft" }, `${plural(found.length - 50, "more person", "more people")}. Type more of the name.`));
  };
  show("");
  return [head("Find a person", ctx.close), field("Name", "q", { type: "search", oninput: (e) => show(e.target.value) }), list];
}

export function thumb(a) {
  return h("a", { class: "thumb", href: `#/artifacts/item/${a.assetId}`, title: a.title },
    a.mime === "text/plain" ? h("span", { class: "thumb-text" }, "Text") : h("img", { src: `/api/artifact/${a.assetId}/thumbnail`, alt: "", loading: "lazy" }),
    h("span", { class: "thumb-title" }, a.title));
}
