// Everyone an artifact names. Those not yet in the tree can be added, with the relationships the artifact gives.
import { act, api, chooser, form, h, personFields, plural, RELATIONS, toast, values } from "./core.js";

const WORDS = Object.fromEntries(RELATIONS);
const named = (p) => `${p.given} ${p.surname}`.trim() || "Someone without a name";

// Loads when first opened, because comparing every name with everyone here takes a moment.
export function namedPeople(id, open = false) {
  const body = h("div", { class: "gap" });
  const load = async () => {
    const people = await api(`artifact/${id}/people`);
    const missing = people.filter((p) => !p.person_id).length;
    body.replaceChildren(
      h("p", { class: "soft" }, people.length ? missing ? `${plural(missing, "person", "people")} not yet matched to someone in the tree. Add anyone you recognise. If a relationship or name was read wrongly, correct it above and save that first.`
        : "Everyone named here is in the tree." : "No one is named in this record."),
      h("ul", { class: "list" }, people.map((p) => entry(p, id, load))));
  };
  let loaded = false;
  const first = () => {
    if (loaded || !box.open) return;
    loaded = true;
    load().catch((error) => { loaded = false; body.replaceChildren(h("p", { class: "error" }, error.message)); });
  };
  const box = h("details", { class: open ? "block big" : "gap", open, ontoggle: first }, h("summary", {}, "People this names"), body);
  first();
  return box;
}

function entry(p, artifact, reload) {
  const details = [p.birth_date && `born ${p.birth_date}`, p.birth_place, p.death_date && `died ${p.death_date}`, p.residence && `lived at ${p.residence}`].filter(Boolean).join(", ");
  return h("li", {}, h("div", { class: "row between" }, h("div", {}, h("span", { class: "name" }, named(p)), details && h("span", { class: "soft" }, ` ${details}`),
    p.proposed.length ? h("div", { class: "soft small" }, p.proposed.map((r) => `${WORDS[r.type]} ${r.name}`).join("; ")) : null),
  p.person_id ? h("span", {}, h("span", { class: "tag good" }, "In the tree"), " ", h("a", { href: `#/person/${p.personId}` }, p.tree_name)) : p.alike.length ? h("span", { class: "tag warn" }, "May already be in the tree") : h("span", { class: "tag" }, "Not in the tree")),
  p.person_id && !p.proposed.length ? null : h("details", { class: "gap" }, h("summary", {}, p.person_id ? "Add these relationships" : p.alike.length ? "Say who this is" : "Add to the tree"), adding(p, artifact, reload)));
}

// The form that adds someone a record names. Afterwards `done` gets the person who is now in the tree.
export function adding(p, artifact, done) {
  const rows = h("div", {});
  const none = h("p", { class: "soft" }, "The record does not tie them to anyone in the tree. Choose a relationship below, or they will not appear in any tree.");
  const add = (r) => {
    none.remove();
    rows.append(h("div", { class: "relation row", "data-person": r.person_id },
      h("input", { type: "checkbox", checked: true, "aria-label": `Include the relationship with ${r.name}` }),
      h("select", { "aria-label": `What they are to ${r.name}` }, RELATIONS.map(([v, t]) => h("option", { value: v, selected: v === r.type }, t))),
      h("strong", {}, r.name), r.sure === false && h("span", { class: "tag warn" }, "Matched by name only"),
      (r.because || r.quote) && h("span", { class: "soft small" }, r.because || `“${r.quote}”`), r.stated === false && !r.because && h("span", { class: "soft small" }, "Inferred, not stated")));
  };
  if (p.proposed.length) p.proposed.forEach(add); else rows.append(none);
  const relations = () => [...rows.querySelectorAll(".relation")].filter((x) => x.querySelector("input").checked)
    .map((x) => ({ type: x.querySelector("select").value, person_id: Number(x.dataset.person) }));
  const send = async (who) => {
    const made = await api(`artifact/${artifact}/people/${p.id}`, { method: "POST", json: { ...who, relations: relations() } });
    toast(`${made.name} is in the tree. Undo is in History.`);
    await done(made);
  };
  const other = h("details", { class: "gap", onkeydown: (e) => { if (e.key === "Enter" && e.target.type === "search") e.preventDefault(); } }, h("summary", {}, "Add another relationship"));
  other.addEventListener("toggle", () => {
    if (other.open && other.children.length === 1) other.append(h("p", { class: "soft gap" }, "Choose who they are related to, then set the relationship above."), chooser((x) => add({ type: "child_of", person_id: x.id, name: x.name })));
  });
  const ties = [h("h4", {}, "How they are related"), rows, other];
  if (p.person_id) return h("div", { class: "stack gap" }, ties, h("div", {}, act("Add relationships", () => send({ person_id: p.person_id }), { class: "main" })));
  const pick = h("details", { class: "gap" }, h("summary", {}, "They are already here under another name"));
  pick.addEventListener("toggle", () => {
    if (pick.open && pick.children.length === 1) pick.append(chooser((x) => send({ person_id: x.id })));
  });
  return h("div", { class: "gap" },
    p.alike.length ? h("div", { class: "note" }, h("p", {}, "Someone like this is already here. Is it the same person?"),
      h("div", { class: "row" }, p.alike.map((x) => act(`Yes, ${x.name} ${x.life}`.trim(), () => send({ person_id: x.id }))))) : null,
    form({ class: "stack" }, (el) => {
      const v = values(el);
      return send({ person: Object.fromEntries(FIELDS.map((k) => [k, v[k]])) });
    }, personFields({ ...p, living: p.death_date ? "no" : "unknown" }),
    p.sex === "F" && h("p", { class: "soft small" }, "A married woman is often listed under her husband’s surname. If you enter her surname at birth, the one written here is kept as well."),
    ties, h("p", { class: "soft small" }, "A full brother or sister also gets the parents already confirmed in the tree."),
    h("div", {}, h("button", { type: "submit", class: "main" }, "Add to the tree"))), pick);
}

const FIELDS = ["given", "surname", "sex", "living", "birth_date", "birth_place", "death_date", "death_place"];
