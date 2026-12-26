// The form for checking a reading, or typing in what a record says.
import { act, check, field, form, h, RELATIONS, values } from "./core.js";

export const TYPES = ["birth", "baptism", "marriage", "death", "burial", "obituary", "census", "probate", "military",
  "immigration", "bible", "letter", "newspaper", "family tree", "other"];
const MORE = [["death_date", "Died"], ["death_place", "Died at"], ["residence", "Lived at"], ["occupation", "Occupation"]];
const PARTS = ["informant", "witness", "sponsor", "bondsman", "executor", "neighbor", "official"];

export function readingForm(reading, { submit, label, transcription = true, extra = [] }) {
  let next = 1;
  const people = h("div", {});
  const links = h("div", {});

  const names = () => [...people.children].map((box) => {
    const v = (name) => box.querySelector(`[name=${name}]`).value.trim();
    return [box.dataset.key, `${v("given")} ${v("surname")}`.trim() || "Unnamed"];
  });
  // Keep the relation menus in step with the people above them.
  const sync = () => {
    const options = names();
    for (const select of links.querySelectorAll("select.who")) {
      const value = select.value;
      select.replaceChildren(...options.map(([key, name]) => h("option", { value: key, selected: key === value }, name)));
    }
  };

  function addPerson(p = {}) {
    const key = `p${next++}`;
    const input = (name, text, attrs = {}) => field(text, name, { value: p[name] || "", oninput: sync, ...attrs });
    const box = h("div", { class: "person-box" },
      (p.flags || []).map((flag) => h("p", { class: "note small" }, flag)),
      (p.ocr?.notes || []).map((text) => h("p", { class: "note small" }, text)),
      p.ocr?.agrees && h("p", { class: "soft small" }, "OCR read the same."),
      h("div", { class: "fields" }, input("given", "First and middle names"), input("surname", "Surname"),
        input("sex", "Sex", { options: [["", "Not given"], ["M", "Male"], ["F", "Female"]], value: p.sex || "" }),
        input("age", "Age"), input("birth_date", "Born"), input("birth_place", "Born at")),
      h("details", { class: "gap", open: p.role || MORE.some(([name]) => p[name]) }, h("summary", {}, "More details"),
        h("div", { class: "fields" }, MORE.map(([name, text]) => input(name, text)),
          input("role", "Named as", { options: [["", "Family, or not said"], ...PARTS.map((t) => [t, t[0].toUpperCase() + t.slice(1)])], value: p.role || "" }))),
      h("div", { class: "gap" }, h("button", {
        type: "button", class: "link", onclick: () => {
          box.remove();
          for (const row of [...links.children]) {
            if ([...row.querySelectorAll("select.who")].some((s) => s.value === key)) row.remove();
          }
          sync();
        },
      }, "Remove this person")));
    box.dataset.key = key;
    box.dataset.quote = p.quote || "";
    box.dataset.was = p.id || "";
    people.append(box);
    return key;
  }

  function addLink(a, type, b, stated = true, quote = "") {
    const who = (value, label2) => h("select", { class: "who", "aria-label": label2 },
      names().map(([key, name]) => h("option", { value: key, selected: key === value }, name)));
    const row = h("div", { class: "person-box" },
      h("div", { class: "fields" }, who(a, "First person"),
        h("select", { "aria-label": "Relationship", class: "type" },
          RELATIONS.map(([v, t]) =>
            h("option", { value: v, selected: v === type }, t))),
        who(b, "Second person")),
      h("div", { class: "row between gap" }, check("The record says this directly", "stated", stated),
        h("button", { type: "button", class: "link", onclick: () => row.remove() }, "Remove")));
    row.dataset.quote = quote;
    links.append(row);
  }

  const keys = new Map((reading.people || []).map((p) => [p.id, addPerson(p)]));
  if (!keys.size) addPerson();
  for (const r of reading.relations || []) addLink(keys.get(r.a_id), r.type, keys.get(r.b_id), Boolean(r.stated), r.quote);

  const collect = (el) => {
    const pick = (box) => Object.fromEntries([...box.querySelectorAll("input, select")].filter((x) => x.name)
      .map((x) => [x.name, x.value.trim()]));
    const top = values(el);
    return {
      transcription: top.transcription ?? reading.transcription ?? "", record_type: top.record_type,
      record_date: top.record_date, record_place: top.record_place, informant: top.informant,
      people: [...people.children].map((box) => ({ id: box.dataset.key, quote: box.dataset.quote, was: box.dataset.was, ...pick(box) })),
      relations: [...links.children].map((row) => {
        const [a, b] = row.querySelectorAll("select.who");
        return { a: a.value, b: b.value, type: row.querySelector("select.type").value,
          stated: row.querySelector("[name=stated]").checked, quote: row.dataset.quote };
      }),
    };
  };

  return form({ class: "stack" }, (el) => submit(collect(el), values(el)), extra,
    h("div", { class: "fields" },
      field("Kind of record", "record_type", { value: reading.record_type || "other", options: TYPES.map((t) => [t, t[0].toUpperCase() + t.slice(1)]) }),
      field("Date of the record", "record_date", { value: reading.record_date || "" }),
      field("Place", "record_place", { value: reading.record_place || "" }),
      field("Who gave the information", "informant", { value: reading.informant || "" })),
    transcription && field("What the record says", "transcription", { type: "textarea", value: reading.transcription || "" }),
    h("h3", {}, "People named in the record"), people,
    h("button", { type: "button", onclick: () => { addPerson(); sync(); } }, "Add a person"),
    h("h3", {}, "How they are related"), links,
    act("Add a relationship", () => { const n = names(); addLink(n[1]?.[0] || n[0]?.[0], "parent_of", n[0]?.[0]); }),
    h("div", { class: "row form-end" }, h("button", { type: "submit", class: "main" }, label)));
}
