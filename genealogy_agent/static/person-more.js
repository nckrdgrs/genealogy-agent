// What a profile can do beyond its facts: photos, further parents, and two entries that are one person.
import { act, api, chooser, field, form, h, personFields, plural, toast, values } from "./core.js";
import { icon } from "./icons.js";

const redraw = () => window.dispatchEvent(new Event("redraw"));
const UNDO = "Undo is in History.";

// The round picture beside a name: their portrait, or an outline where there is none.
export const face = (photo, shape = "face") => h("span", { class: shape }, photo ? h("img", { src: `/api/photo/${photo}?small=true`, alt: "", loading: "lazy" }) : icon("person"));

export function dialog(title, ...content) {
  const box = h("dialog", { class: "dialog", "aria-label": title }, h("div", { class: "row between nowrap" }, h("h2", {}, title), h("button", { type: "button", class: "link", onclick: () => box.close() }, "Close")), content);
  const leave = () => box.close();
  box.addEventListener("close", () => { window.removeEventListener("hashchange", leave); box.remove(); });
  window.addEventListener("hashchange", leave);
  document.body.append(box);
  box.showModal();
  return box;
}

export const buttons = (label, box, ...more) => h("div", { class: "row" }, h("button", { type: "submit", class: "main" }, label), h("button", { type: "button", onclick: () => box().close() }, "Cancel"), more);

// Runs one change from the page itself or from a dialog, then shows the page as it now is.
export async function change(work, done, box) {
  await work();
  box?.close();
  toast(`${done} ${UNDO}`);
  redraw();
}

// Photos -----------------------------------------------------------------------------------

export function photos(p) {
  const send = async (files) => {
    const data = new FormData();
    for (const file of files) data.append("files", file);
    const { added } = await api(`person/${p.personId}/photos`, { method: "POST", form: data });
    if (!added) throw new Error("This photo is already here.");
    await change(() => null, `${plural(added, "photo")} added.`, box);
  };
  const one = (x) => h("li", {}, h("img", { src: `/api/photo/${x.uid}`, alt: x.title || `Photo of ${p.name}`, loading: "lazy" }), x.title && h("p", { class: "small" }, x.title),
    h("div", { class: "row" }, x.portrait ? h("span", { class: "tag good" }, "Portrait") : act("Use as portrait", () => change(() => api(`photo/${x.uid}/portrait`, { method: "POST" }), "Saved.", box), { class: "link" }),
      act("Remove", () => change(() => api("photo/" + x.uid, { method: "DELETE" }), "Removed.", box), { class: "link quiet" })));
  const box = dialog(`Photos of ${p.name || "this person"}`, p.photos.length ? h("ul", { class: "photos" }, p.photos.map(one)) : null,
    form({ class: "stack gap" }, (el) => send(el.elements.files.files), h("label", {}, "Add photos", h("div", {}, h("input", { type: "file", name: "files", multiple: true, required: true, accept: "image/*" }))),
      h("p", { class: "soft small" }, "Photos stay on this computer and are never shown to a model. A certificate or another paper belongs under Records, where the agent reads it."),
      buttons("Add", () => box)));
}

// Further parents ----------------------------------------------------------------------------

const KINDS = [["", "By birth, or not known"], ["adoptive", "Adoptive"], ["foster", "Foster"], ["step", "Step"], ["other", "Another kind, such as a guardian"]];

export function addOther(p) {
  let chosen = null; // someone already here
  const who = h("div", {});
  const next = (v) => {
    chosen = null;
    who.replaceChildren(v === "new" ? personFields({}, "parent") : chooser((x) => { chosen = x; who.replaceChildren(h("p", {}, h("strong", {}, x.name), " ", h("span", { class: "soft" }, x.life))); }));
  };
  next("new");
  const box = dialog(`Another parent of ${p.name}`, h("p", { class: "soft" }, "Such as an adoptive mother or a stepfather. They are shown and exported, but only the line of the first two parents is researched. You can change which line that is."),
    form({ class: "stack" }, (el) => {
      const { role, kind, from, q, ...person } = values(el);
      if (from === "here" && !chosen) throw new Error("Choose who it is.");
      return change(() => api(`person/${p.personId}/other-parent`, { method: "POST", json: { role, kind, ...(chosen ? { person_id: chosen.id } : { person }) } }), "Added.", box);
    }, h("div", { class: "fields" }, field("Who they were", "role", { value: "father", options: [["father", "Father"], ["mother", "Mother"]] }), field("Kind of parent", "kind", { value: "adoptive", options: KINDS }),
      field("Person", "from", { value: "new", options: [["new", "Someone new"], ["here", "Someone already here"]], onchange: (e) => next(e.target.value) })), who, buttons("Add", () => box)));
}

export function editKind(p, k) {
  const box = dialog(`${k.name}, ${k.word} of ${p.name}`, form({ class: "stack" }, (el) => change(() => api("link/" + k.id, { method: "PATCH", json: values(el) }), "Saved.", box),
    field("Kind of parent", "kind", { value: k.kind, options: KINDS }), buttons("Save", () => box)));
}

export const otherActions = (k) => h("div", { class: "row" }, act("Research this line", async () => {
  await change(() => api(`other-parent/${k.id}/follow`, { method: "POST" }), "The research now follows this line.");
}, { class: "link", "aria-label": `Research the line of ${k.name} instead` }), act("Remove", async () => {
  if (confirm(`Remove ${k.name} as the ${k.word}? You can undo this in History.`)) await change(() => api("other-parent/" + k.id, { method: "DELETE" }), "Removed.");
}, { class: "link quiet", "aria-label": `Remove the link to ${k.name}` }));

// Two entries for one person ------------------------------------------------------------------

async function join(stays, goes, box) {
  const done = await api(`person/${stays.personId}/merge`, { method: "POST", json: { person_id: goes.id } });
  box?.close();
  toast(done.conflicts ? `Merged. What the two disagree on is under Conflicts. ${UNDO}` : `Merged. ${UNDO}`);
  if (location.hash.startsWith("#/person/")) location.hash = `#/person/${done.personId}`;
  redraw();
}

export function mergeWith(p) {
  const part = h("div", { class: "stack" });
  const pick = () => part.replaceChildren(chooser((x) => (x.id === p.id ? toast("Choose someone else.") : ask(x))));
  const ask = (x) => part.replaceChildren(h("p", {}, "All that is known of ", h("strong", {}, x.name || "No name"), ` ${x.life} moves to `, h("strong", {}, p.name || "No name"), ` ${p.life}.`),
    h("ul", {}, h("li", {}, "Facts, records, photos and relatives of both are kept."), h("li", {}, "Where they disagree, both facts stay and become a conflict for you to settle."), h("li", {}, `The name ${x.name} is kept as another name, if it differs.`)),
    h("div", { class: "row" }, act("Merge", () => join(p, x, box), { class: "main" }), act("Choose someone else", pick)));
  const box = dialog(`The same person as ${p.name}`, h("p", { class: "soft" }, "Choose the other entry for this person."), part);
  pick();
}

// The pairs on the People page.
export async function twins() {
  const pairs = await api("people/twins");
  if (!pairs.length) return null;
  const side = (x) => h("div", {}, h("a", { href: `#/person/${x.personId}` }, x.name), " ", h("span", { class: "soft" }, x.life), h("div", { class: "soft small" }, [x.places.join("; "), x.relatives.length && `with ${x.relatives.join(", ")}`].filter(Boolean).join(". ") || "No places or relatives known"));
  return h("details", { class: "block sheet", open: pairs.length < 4 }, h("summary", {}, h("strong", {}, `${plural(pairs.length, "pair")} may be the same person`)),
    h("ul", { class: "list gap" }, pairs.map(({ a, b, problem }) => h("li", {}, h("div", { class: "columns" }, side(a), side(b)), problem && h("p", { class: "soft small gap-small" }, problem),
      h("div", { class: "row gap-small" }, act("Merge them", () => (a.facts >= b.facts ? join(a, b) : join(b, a)), { disabled: Boolean(problem) }),
        act("Two people", () => change(() => api(`person/${a.personId}/apart`, { method: "POST", json: { person_id: b.id } }), "They will not be offered again."), { class: "link" }))))));
}
