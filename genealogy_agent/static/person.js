// Someone's profile: their facts in order of time, with the sources and family beside them, and the forms that change it all.
import { act, api, check, chooser, field, form, h, heading, KIN, menu, meta, outside, personFields, plural, standing, tabs, toast, values } from "./core.js";
import { addOther, buttons, change, dialog, editKind, face, mergeWith, otherActions, photos } from "./person-more.js";
import { icon } from "./icons.js";
import { questionsOf } from "./questions.js";
import { estimate } from "./review.js";
import { thumb } from "./tree-person.js";

const redraw = () => window.dispatchEvent(new Event("redraw"));
const cap = (s) => s && s[0].toUpperCase() + s.slice(1);
const said = (...parts) => parts.filter(Boolean).join(", ");

// The kinds of fact with a date and place, and what their detail is called.
const EVENTS = [["birth", "Birth"], ["baptism", "Baptism"], ["residence", "Residence"], ["occupation", "Occupation", "Occupation"], ["education", "Education", "School or degree"], ["religion", "Religion", "Religion or church"],
  ["military", "Military service", "Unit, rank or war"], ["immigration", "Moving to another country", "Ship or port"], ["naturalization", "Citizenship", "Detail"], ["divorce", "Divorce", "From whom"], ["death", "Death", "Cause"], ["burial", "Burial", "Cemetery or plot"], ["probate", "Will or estate", "Detail"], ["other", "Something else", "What it was"]];
const event = (type) => EVENTS.find(([id]) => id === type) || [type, cap(type)];
const LAST = { death: 9997, burial: 9998, probate: 9999 };
const yearOf = (date) => Number(/\b(1[0-9]|20)\d\d\b/.exec(date || "")?.[0]) || 0;

// The page ---------------------------------------------------------------------------------

export async function person(key, tab = "facts") {
  const p = await api("person/" + encodeURIComponent(key));
  const here = ["records", "research"].includes(tab) ? tab : "facts", at = `#/person/${p.personId}`;
  const body = here === "records" ? records(p) : here === "research" ? await research(p) : facts(p);
  return [header(p), tabs("Profile", [[at, "Facts", here === "facts"], [`${at}/records`, `Records (${p.artifacts.length})`, here === "records"], [`${at}/research`, "Research", here === "research"]]),
    p.claims ? h("p", { class: "note" }, "The agent suggests who their parents were. ", h("a", { href: `#/case/${p.personId}` }, "Review the suggestion")) : null,
    p.conflicts.map((c) => h("p", { class: "note" }, `${c.title} `, h("a", { href: c.key ? `#/review/conflicts-all/${encodeURIComponent(c.key)}` : `#/case/${c.caseId}` }, "Settle this conflict"))), body];
}

function header(p) {
  const best = (...types) => types.map((t) => p.facts.find((f) => f.type === t && !f.set_aside && (f.date || f.place))).find(Boolean);
  const born = best("birth", "baptism"), died = best("death", "burial");
  const line = (word, f) => f && h("p", {}, h("span", { class: "soft" }, word), " ", said(f.date, f.place));
  return h("div", { class: "profile-top" }, h("button", { type: "button", class: "portrait-button", title: "Photos", "aria-label": p.photos.length ? `Photos of ${p.name}` : `Add a photo of ${p.name}`, onclick: () => photos(p) }, face(p.photos.find((x) => x.portrait)?.uid, "portrait")), h("div", { class: "profile-name" }, heading(p.name || "No name", { back: ["#/people", "People"],
    actions: [act("Edit facts", () => editFacts(p), { class: "main" }), p.trees.length ? h("a", { class: "button", href: `#/tree/${p.trees[0].treeId}/${p.personId}` }, "See in the tree") : null, more(p)],
    about: [line("Born", born), p.living === "yes" ? h("p", {}, "Living") : line("Died", died) || (p.living === "no" ? h("p", {}, "Has died") : null),
      h("p", { class: "small" }, meta([p.is_root && "Starting person", p.off_limits ? "May be living, so not searched for online" : p.maybe_living && "May be living. You allowed research"]))] })));
}

const more = (p) => menu("More", h("a", { class: "button", href: `#/leads/person/${p.personId}` }, "To look up"), h("a", { class: "button", href: `#/artifacts/paste/person/${p.personId}` }, "Paste a link or record"),
  act("Photos", () => photos(p)), act("Merge with another entry", () => mergeWith(p)), p.trees.length ? h("a", { class: "button", href: `#/report/${p.trees[0].treeId}/${p.personId}` }, "Family report") : null,
  p.trees.slice(1).map((t) => h("a", { class: "button", href: `#/tree/${t.treeId}/${p.personId}` }, `See in ${t.name}`)),
  act("Start a tree from here", async () => { const t = await api("trees", { method: "POST", json: { person_id: p.id } }); window.dispatchEvent(new Event("trees-changed")); location.hash = "#/tree/" + t.treeId; }),
  act("Delete", async () => {
    if (!confirm(`Delete ${p.name} from every tree? You can undo this in History.`)) return;
    await api("person/" + p.personId, { method: "DELETE" });
    location.hash = "#/people";
  }, { class: "danger" }));

// Facts ------------------------------------------------------------------------------------

const SINGLE = ["never married", "partner, never married"];
const told = (p, topic) => p.stated.find((t) => t.id === topic).held;
const inWords = (p, topic) => p.stated.find((t) => t.id === topic).choices.find((c) => c.type === told(p, topic))?.text;

function facts(p) {
  const choice = new Map(p.stated.flatMap((t) => t.choices.map((c) => [c.type, c]))), single = SINGLE.includes(told(p, "marriage"));
  const used = p.facts.filter((f) => !f.set_aside && !choice.has(f.type)), aside = p.facts.filter((f) => f.set_aside);
  const born = yearOf(used.find((f) => f.type === "birth" && f.status !== "provisional")?.date);
  const weddings = p.spouses.filter((s) => s.date || s.place || !(single || p.children.some((c) => c.with.includes(s.id))));
  const rows = [...used.map((f) => ({ f, year: yearOf(f.date), order: LAST[f.type] || (f.type === "birth" ? -2 : f.type === "baptism" ? -1 : 9000) })), ...weddings.map((s) => ({ s, year: yearOf(s.date), order: 8000 }))]
    .sort((a, b) => (a.f?.type === "birth" ? -1 : 0) - (b.f?.type === "birth" ? -1 : 0) || (a.year || a.order) - (b.year || b.order) || a.order - b.order);
  const general = p.facts.filter((f) => !f.set_aside && choice.has(f.type));
  return h("div", { class: "profile" },
    h("section", {}, h("div", { class: "row between column-head" }, h("h2", {}, "Facts"), act("Add a fact", () => addFact(p))),
      rows.length ? h("ol", { class: "timeline" }, rows.map((r) => entry(p, r, born))) : h("p", { class: "nothing" }, "No facts yet. Add what you know, and the agent starts from there."),
      h("div", { class: "row between gap" }, h("h3", {}, "Their life in general"), act("Change", () => editFacts(p, true), { class: "link", "aria-label": "Change what you know of their life in general" })), general.length ? h("ul", { class: "list boxed" }, general.map((f) => {
        const x = choice.get(f.type);
        return h("li", { class: "row between nowrap" }, h("div", {}, h("strong", {}, x.text), h("div", { class: "soft small" }, x.effect)), act("Remove", () => change(() => api("fact/" + f.id, { method: "DELETE" }), "Removed."), { class: "link quiet", "aria-label": `Remove: ${x.text}` }));
      })) : h("p", { class: "soft" }, "Say what you know, such as that they never married, married again or left a will. The agent looks for what fits and skips what does not."),
      p.marital.length ? h("p", { class: "gap" }, h("strong", {}, "In the records: "), p.marital.map((x, n) => [n ? ", " : "", `${x.status} in `, h("a", { href: `#/artifacts/item/${x.assetId}`, title: x.title }, x.year)]), ".") : null,
      aside.length ? h("details", { class: "gap" }, h("summary", {}, `Set aside (${aside.length})`), h("p", { class: "soft small gap-small" }, "Kept with their source, but nothing goes by them."), h("ul", { class: "list" }, aside.map((f) => h("li", { class: "row between" },
        h("div", { class: "soft" }, h("strong", {}, choice.get(f.type)?.text || event(f.type)[1]), " ", said(f.date, f.value, f.place), h("div", { class: "small" }, from(f))),
        h("div", { class: "row" }, act("Use again", () => change(() => api("fact/" + f.id, { method: "PATCH", json: { set_aside: false } }), "Used again."), { class: "link" }), act("Remove", () => change(() => api("fact/" + f.id, { method: "DELETE" }), "Removed."), { class: "link quiet" })))))) : null),
    h("section", {}, h("div", { class: "row column-head" }, h("h2", {}, "Sources")), sources(used)),
    family(p, single));
}

const from = (f) => f.artifact_id ? h("a", { href: `#/artifacts/item/${f.assetId}` }, f.source || "Record") : f.source || "No source given";

function entry(p, { f, s, year }, born) {
  const age = year && born && year > born ? `About age ${year - born}` : "";
  const when = h("div", { class: "timeline-when" }, h("strong", {}, year || ""), age && h("div", { class: "soft small" }, age));
  if (s) {
    return h("li", {}, when, h("div", { class: "timeline-card" }, h("div", { class: "row between nowrap" }, h("h3", {}, "Marriage"), act("Edit", () => editMarriage(p, s), { class: "link", "aria-label": `Edit the marriage to ${s.name}` })),
      h("p", {}, h("a", { href: `#/person/${s.personId}` }, s.name || "No name")), said(s.date, s.place) ? h("p", {}, said(s.date, s.place)) : h("p", { class: "soft" }, "Date and place not known"), s.note && h("p", { class: "words-plain small" }, s.note), s.source && h("p", { class: "soft small" }, s.source)));
  }
  const title = event(f.type)[1], suggested = f.status === "provisional";
  return h("li", {}, when, h("div", { class: "timeline-card" }, h("div", { class: "row between nowrap" }, h("h3", {}, title, " ", suggested && h("span", { class: "tag warn" }, "Suggested")),
    h("div", { class: "row nowrap" }, suggested ? h("a", { href: `#/case/${p.personId}` }, "Review") : [act("Edit", () => editFact(f), { class: "link", "aria-label": `Edit ${title.toLowerCase()}` }),
      act("Remove", () => change(() => api("fact/" + f.id, { method: "DELETE" }), "Removed."), { class: "link quiet", "aria-label": `Remove ${title.toLowerCase()}` })])),
  f.value && h("p", {}, f.value), said(f.date, f.place) && h("p", {}, said(f.date, f.place)), f.note && h("p", { class: "words-plain small" }, f.note), h("p", { class: "soft small" }, from(f), f.quote && ` “${f.quote}”`)));
}

// Each source once, with the facts that rest on it.
function sources(used) {
  const found = new Map();
  for (const f of used) {
    if (!f.artifact_id && (!f.source || f.source === "Entered by you")) continue;
    const key = f.artifact_id ? `a${f.artifact_id}` : f.source;
    if (!found.has(key)) found.set(key, { f, what: new Set() });
    found.get(key).what.add(event(f.type)[1]);
  }
  const mine = used.filter((f) => f.source === "Entered by you").length;
  return [found.size ? h("ul", { class: "list boxed" }, [...found.values()].map(({ f, what }) => h("li", {}, from(f), h("div", { class: "soft small" }, [...what].join(", "))))) : h("p", { class: "soft" }, "No record supports these facts yet."),
    mine ? h("p", { class: "soft small gap" }, `${plural(mine, "fact")} entered by you, without a record.`) : null];
}

// Family -----------------------------------------------------------------------------------

function family(p, single) {
  const one = (what, who, ...extra) => h("li", { class: "kin" }, h("span", { class: "face" }, icon("person")), h("div", {}, what && h("div", { class: "soft small" }, what), h("a", { href: `#/person/${who.personId}` }, who.name || "No name"), who.life && h("div", { class: "soft small" }, who.life), extra));
  const parent = (role) => {
    const k = p.parents.find((x) => x.role === role);
    if (!k) return h("li", { class: "kin" }, h("span", { class: "face" }, icon("person")), act(`Add the ${role}`, () => addParent(p, role), { class: "link" }));
    return one(cap(k.word), k, h("div", {}, standing(k)), k.status === "provisional" ? h("a", { href: `#/case/${p.personId}` }, "Review") : h("div", { class: "row" }, act("Kind", () => editKind(p, k), { class: "link quiet", "aria-label": `Say what kind of parent ${k.name} is` }), act("Remove", async () => {
      if (confirm(`Remove ${k.name} as the ${role}? You can undo this in History.`)) await change(() => api("link/" + k.id, { method: "DELETE" }), "Removed.");
    }, { class: "link quiet", "aria-label": `Remove the link to ${k.name}` })));
  };
  const drop = (r) => r.kin_id && h("div", {}, act("Remove", async () => {
    if (confirm(`Remove this relationship with ${r.name}? You can undo this in History.`)) await change(() => api("kin/" + r.kin_id, { method: "DELETE" }), "Removed.");
  }, { class: "link quiet", "aria-label": `Remove the relationship with ${r.name}` }));
  const SIBLINGS = ["sibling_of", "half_sibling_of", "shares_parent"];
  const siblings = p.relatives.filter((r) => SIBLINGS.includes(r.type)), others = p.relatives.filter((r) => !SIBLINGS.includes(r.type));
  const kinOf = (r) => one(KIN[r.type] + (r.deduced ? ", worked out from the tree" : ""), r, drop(r));
  const child = (c) => one("Child", c), theirs = (s) => p.children.filter((c) => c.with.includes(s.id));
  const rest = p.children.filter((c) => !p.spouses.some((s) => c.with.includes(s.id)));
  const list = (items) => h("ul", { class: "list" }, items);
  return h("section", { class: "family" }, h("div", { class: "row between column-head" }, h("h2", {}, "Family"), p.trees.length ? h("a", { class: "button", href: `#/tree/${p.trees[0].treeId}/${p.personId}` }, "Add in the tree") : null),
    h("h3", {}, "Parents"), list([parent("father"), parent("mother"), ...p.other_parents.map((k) => one(cap(k.word), k, otherActions(k)))]), act("Add an adoptive, step or other parent", () => addOther(p), { class: "link small" }),
    h("h3", {}, "Brothers and sisters"), siblings.length ? list(siblings.map(kinOf)) : h("p", { class: "soft" }, told(p, "siblings") === "no brothers or sisters" ? "None" : "None known"),
    h("h3", {}, "Marriage and children"), told(p, "marriage") && h("p", {}, inWords(p, "marriage")), p.spouses.map((s) => list([one(!(s.date || s.place) && (single || theirs(s).length) ? "Partner" : "Married", s), theirs(s).map(child)])), rest.length ? list(rest.map(child)) : null,
    told(p, "children") === "no children" ? h("p", {}, "No children") : !p.spouses.length && !p.children.length && !told(p, "marriage") ? h("p", { class: "soft" }, "None known") : null,
    others.length || p.other_children.length ? [h("h3", {}, "Other relatives"), list([...p.other_children.map((k) => one(`Child, as ${k.word}`, k)), ...others.map(kinOf)])] : null);
}

// The other pages of the profile -------------------------------------------------------------

const records = (p) => h("section", {}, p.artifacts.length ? h("div", { class: "thumbs" }, p.artifacts.map(thumb)) : h("p", { class: "nothing" }, "None linked yet. Open a record to link it to this person."),
  h("p", { class: "gap" }, h("a", { class: "button", href: `#/artifacts/paste/person/${p.personId}` }, "Paste a link or record")));

async function research(p) {
  return h("div", { class: "stack-wide" }, p.research?.reason && h("p", { class: "note" }, p.research.reason), p.maybe_living && living(p), await questionsOf(p.personId, p.parents), await elsewhere(p),
    p.estimates.length ? h("section", {}, h("h2", {}, "Estimated dates"), h("p", { class: "soft" }, "Worked out from their family. An estimate is not a fact and is never used as evidence."), p.estimates.map(estimate)) : null,
    h("section", {}, h("h2", {}, "Notes"), p.notes ? h("p", { class: "words-plain" }, p.notes) : h("p", { class: "soft" }, "None. Add some under Edit facts."), h("p", { class: "soft small gap" }, "Person ID ", h("code", {}, p.personId))));
}

// Every site that fits, to open by hand. Nothing is sent to one until its link is pressed.
async function elsewhere(p) {
  const found = p.off_limits ? [] : await api(`person/${p.personId}/elsewhere`);
  if (!found.length) return null;
  const list = (title, some) => some.length ? [h("h3", {}, title), h("ul", { class: "list" }, some.map((s) => h("li", {}, outside(s.url, s.name), h("div", { class: "soft small" }, meta([s.good_for.join(", "), s.limits])))))] : [];
  return h("section", {}, h("h2", {}, "Search other sites yourself"), h("p", { class: "soft" }, "These fit when and where this person lived. The agent prepares a search only where it needs one, so the rest are here to open when you like."),
    h("details", {}, h("summary", {}, plural(found.length, "site")), list("Opens with the name filled in", found.filter((s) => s.filled)), list("Type the name in yourself", found.filter((s) => !s.filled))));
}

const living = (p) => h("section", { class: "sheet" }, h("h2", {}, "Research on someone who may be living"),
  h("p", {}, p.off_limits ? "This person is not known to have died, so the agent leaves them out of every search."
    : p.living === "yes" ? "You allowed this. The agent searches for them in the sources that can hold a record of someone living. Graves, death records, obituaries and wills are left out."
      : "You allowed this. The agent searches for them as it does for someone who has died, graves and death records included, because you have not said whether they are living."),
  !p.off_limits && p.living === "unknown" && h("div", { class: "row gap" }, act("They are living", () => change(() => api("person/" + p.personId, { method: "PATCH", json: { living: "yes" } }), "Saved. Graves and death records are left out from now on."))),
  h("p", { class: "soft small" }, "Their name, years and places go to those sources. What is found is kept from hosted models unless you change that in Settings, so it waits for a local model."),
  check("Research this person anyway", "research_living", !p.off_limits, async (e) => {
    const on = e.target.checked;
    try {
      await api("person/" + p.personId, { method: "PATCH", json: { research_living: on } });
      toast(on ? "The agent may now research this person." : "Searches for this person have stopped.");
    } catch (error) { toast(error.message); }
    redraw();
  }));

// Forms --------------------------------------------------------------------------------------

const DATE = { placeholder: "12 Mar 1842, or abt 1842" }, PLACE = { placeholder: "Town, county, state" };

// Everything the research starts from, in one form. Only what was changed is sent.
function editFacts(p, general = false) {
  const vital = (type) => p.facts.filter((f) => f.type === type && !f.set_aside).sort((a, b) => ["confirmed", "imported", "provisional"].indexOf(a.status) - ["confirmed", "imported", "provisional"].indexOf(b.status) || a.id - b.id)[0];
  const pair = (type, on, at) => {
    const f = vital(type);
    if (f?.status === "provisional") return h("p", { class: "soft small wide" }, `${on} ${said(f.date, f.place)}, suggested by ${f.source || "a record"}. `, h("a", { href: `#/case/${p.personId}` }, "Review it"));
    return [field(on, `${type}_date`, { ...DATE, value: f?.date || "" }), field(at, `${type}_place`, { ...PLACE, value: f?.place || "" })];
  };
  const menus = p.stated.filter((t) => t.held || !(t.after_death && p.living === "yes")).map((t) => {
    const hint = h("div", { class: "small gap-small" });
    const show = (type) => {
      const c = t.choices.find((x) => x.type === type);
      hint.replaceChildren(!c ? "" : h("span", { class: c.against ? "warn-text" : "soft" }, c.against ? `Your tree has ${c.against}. Both are kept, as a conflict for you to settle.` : c.effect));
    };
    const box = field(t.label, `stated:${t.id}`, { value: t.held, options: [["", "Not known"], ...t.choices.map((c) => [c.type, c.label])], onchange: (e) => show(e.target.value) });
    show(t.held);
    return h("div", {}, box, t.have && h("div", { class: "soft small gap-small" }, `In your tree: ${t.have}`), hint);
  });
  let before;
  const el = form({ class: "stack-form" }, async (el) => {
    const json = {}, chosen = {};
    for (const [name, value] of Object.entries(values(el))) {
      if (value === before[name]) continue;
      if (!name.startsWith("stated:")) json[name] = value;
      else if (value) chosen[value] = true; // it takes the place of the one before
      else chosen[before[name]] = false;
    }
    if (Object.keys(chosen).length) json.stated = chosen;
    if (!Object.keys(json).length) return box.close();
    await change(() => api("person/" + p.personId, { method: "PATCH", json }), "Saved. The agent goes by this from now on.", box);
  }, h("fieldset", {}, h("legend", {}, "Name"), h("div", { class: "fields" }, field("First and middle names", "given", { value: p.given }), field("Surname at birth", "surname", { value: p.surname }),
    field("Sex", "sex", { value: p.sex, options: [["", "Not given"], ["M", "Male"], ["F", "Female"]] })), otherNames(p, () => box)),
  h("fieldset", {}, h("legend", {}, "Birth and death"), h("div", { class: "fields two" }, pair("birth", "Born", "Born at"), field("Living", "living", { value: p.living, wide: true, options: [["unknown", "Not sure"], ["yes", "Yes"], ["no", "No, has died"]] }), pair("death", "Died", "Died at"))),
  h("fieldset", {}, h("legend", {}, "Marriage, family and life"), h("p", { class: "soft small" }, "What you choose decides what the agent looks for. To give a date, a place or a name, use Add a fact."), h("div", { class: "fields two" }, menus)),
  h("fieldset", {}, h("legend", {}, "Notes"), field("For yourself. The agent does not read these.", "notes", { type: "textarea", value: p.notes })),
  buttons("Save", () => box));
  before = values(el);
  const box = dialog(`Edit facts: ${p.name}`, el);
  if (general) el.querySelector("[name^='stated:']").closest("fieldset").scrollIntoView();
}

const NAMES = [["married", "Married name"], ["nickname", "Nickname"], ["other", "Another spelling or name"]];
const otherNames = (p, box) => p.names.length ? h("ul", { class: "list small gap-small" }, p.names.map((n) => h("li", { class: "row between" }, h("span", {}, `${n.given} ${n.surname}`.trim(), h("span", { class: "soft" }, `, ${(NAMES.find(([k]) => k === n.kind)?.[1] || n.kind).toLowerCase()}`)),
  act("Remove", () => change(() => api("name/" + n.id, { method: "DELETE" }), "Removed.", box()), { class: "link quiet", "aria-label": `Remove the name ${n.given} ${n.surname}` })))) : null;

const eventFields = (type, f = {}) => h("div", { class: "fields two" }, field("Date", "date", { ...DATE, value: f.date || "" }), field("Place", "place", { ...PLACE, value: f.place || "" }),
  event(type)[2] || f.value ? field(event(type)[2] || "Detail", "value", { wide: true, value: f.value || "" }) : null, field("Where you know it from", "source", { wide: true, value: f.source === "Entered by you" ? "" : f.source || "", placeholder: "Family Bible, a letter, told by an aunt" }),
  field("Note", "note", { type: "textarea", wide: true, value: f.note || "" }));

function addFact(p) {
  const part = h("div", { class: "stack" });
  const choices = new Map(p.stated.flatMap((t) => t.choices.map((c) => [c.type, c])));
  let spouse = null; // someone already here, chosen from the list
  const group = (label, items) => h("optgroup", { label }, items.map(([value, text]) => h("option", { value }, text)));
  const pick = h("select", { name: "type", onchange: () => show(pick.value) }, h("option", { value: "" }, "Choose a fact"), group("It happened", [...EVENTS.slice(0, 9), ["marriage", "Marriage"], ...EVENTS.slice(9, 13), ["name", "Another name they went by"], EVENTS[13]]), p.stated.filter((t) => !(t.after_death && p.living === "yes")).map((t) => group(t.label, t.choices.filter((c) => c.type !== t.held).map((c) => [c.type, c.label]))));
  const marriage = () => {
    const who = h("div", {}), whom = field("Whom they married", "spouse", { options: [...p.spouses.map((s) => [s.id, s.name]), ["new", "Someone new"], ["here", "Someone already here"]], onchange: (e) => next(e.target.value) });
    const next = (v) => {
      spouse = null;
      who.replaceChildren(v === "new" ? h("div", { class: "fields" }, field("First and middle names", "given"), field("Surname at birth", "surname"), field("Sex", "sex", { value: { M: "F", F: "M" }[p.sex] || "", options: [["", "Not given"], ["M", "Male"], ["F", "Female"]] }), field("Living", "living", { value: "unknown", options: [["unknown", "Not sure"], ["yes", "Yes"], ["no", "No, has died"]] }))
        : v === "here" ? chooser((x) => { spouse = x; who.replaceChildren(h("p", {}, h("strong", {}, x.name), " ", h("span", { class: "soft" }, x.life))); }) : "");
    };
    next(p.spouses.length ? "" : "new");
    return [whom, who, h("div", { class: "fields two" }, field("Date", "date", DATE), field("Place", "place", PLACE))];
  };
  const show = (type) => {
    const none = choices.get(type);
    save.disabled = !type;
    part.replaceChildren(...[!type ? null : none ? [h("p", {}, none.effect), none.against && h("p", { class: "note" }, `Your tree has ${none.against}. Both are kept, as a conflict for you to settle.`)] : type === "marriage" ? marriage()
      : type === "name" ? h("div", { class: "fields" }, field("First and middle names", "given", { value: p.given }), field("Surname", "surname", { value: p.surname }), field("Kind", "kind", { value: "married", options: NAMES })) : eventFields(type)].flat(3).filter(Boolean));
  };
  const foot = buttons("Save", () => box), save = foot.querySelector("[type=submit]");
  const el = form({ class: "stack" }, async (el) => {
    const { type, spouse: whom, given, surname, sex, living, q, ...rest } = values(el), post = (path, json) => () => api(`person/${p.personId}/${path}`, { method: "POST", json });
    const saved = (work) => change(work, "Saved. The agent goes by this from now on.", box);
    if (choices.has(type)) return saved(() => api("person/" + p.personId, { method: "PATCH", json: { stated: { [type]: true } } }));
    if (type === "name") return saved(post("names", { given, surname, kind: rest.kind }));
    if (type !== "marriage") return saved(post("facts", { type, ...rest }));
    if (whom === "here" && !spouse) throw new Error("Choose who they married.");
    return saved(post("marriage", { date: rest.date, place: rest.place, ...(whom === "new" ? { person: { given, surname, sex, living } } : { person_id: whom === "here" ? spouse.id : Number(whom) }) }));
  }, h("label", {}, "What do you know?", pick), part, foot);
  show("");
  const box = dialog(`Add a fact: ${p.name}`, el);
}

function editFact(f) {
  const box = dialog(`Edit ${event(f.type)[1].toLowerCase()}`, f.record_person_id || f.proposal_id ? h("p", { class: "soft" }, `This comes from ${f.source || "a record"}. What you save becomes your own entry, and what the record says is set aside, not deleted.`) : null,
    form({ class: "stack" }, (el) => {
      const v = values(el);
      return change(() => api("fact/" + f.id, { method: "PATCH", json: { ...v, source: v.source || "Entered by you" } }), "Saved. The agent goes by this from now on.", box);
    }, eventFields(f.type, f), buttons("Save", () => box)));
}

function editMarriage(p, s) {
  const box = dialog(`Marriage to ${s.name}`, form({ class: "stack" }, (el) => change(() => api("couple/" + s.couple, { method: "PATCH", json: values(el) }), "Saved.", box),
    h("div", { class: "fields two" }, field("Date", "date", { ...DATE, value: s.date }), field("Place", "place", { ...PLACE, value: s.place }), field("Where you know it from", "source", { wide: true, value: s.source }), field("Note", "note", { type: "textarea", wide: true, value: s.note })),
    buttons("Save", () => box, act("Remove the marriage", () => change(() => api("couple/" + s.couple, { method: "DELETE" }), "Removed.", box), { class: "danger" }))));
}

function addParent(p, role) {
  const box = dialog(`Add the ${role} of ${p.name}`, form({ class: "stack" }, (el) => change(() => api(`person/${p.personId}/parent`, { method: "POST", json: { ...values(el), role } }), "Added.", box),
    personFields({}, "parent"), buttons(`Add the ${role}`, () => box)));
}
