// A family report to read on the screen, print, or save as a PDF from the browser.
import { api, check, field, h, heading, outside, plural } from "./core.js";
import { face } from "./person-more.js";

const WORDS = { birth: "Born", baptism: "Baptized", death: "Died", burial: "Buried", residence: "Lived", occupation: "Worked as", immigration: "Moved to another country", naturalization: "Became a citizen", military: "Served", divorce: "Divorced", probate: "Will or estate", education: "School", religion: "Religion", other: "Also" };
const ROWS = ["Starting person", "Parents", "Grandparents", "Great-grandparents"];
const generation = (n) => ROWS[n] || `${n - 2}× great-grandparents`;
const said = (...parts) => parts.filter(Boolean).join(", ");
const cite = (n) => n && h("sup", {}, h("a", { href: `#source-${n}`, onclick: (e) => { e.preventDefault(); document.getElementById(`source-${n}`)?.scrollIntoView({ block: "center" }); } }, String(n)));

export async function report(tid, personId = "") {
  if (!tid) tid = (await api("state")).tree?.treeId;
  if (!tid) return h("p", {}, "Start a tree first.");
  const body = h("div", { class: "report" });
  const options = { generations: 5, living: false };
  const draw = async () => {
    const data = await api(`tree/${tid}/report?` + new URLSearchParams({ ...options, ...(personId ? { person_id: personId } : {}) }));
    body.replaceChildren(...pages(data));
  };
  await draw();
  const tools = h("div", { class: "row report-tools" },
    field("Generations of ancestors", "generations", { value: "5", options: [1, 2, 3, 4, 5, 6, 8, 10, 12].map((n) => [n, String(n)]), onchange: (e) => { options.generations = e.target.value; draw(); } }),
    check("Include details of people who may be living", "living", false, (e) => { options.living = e.target.checked; draw(); }),
    h("button", { type: "button", class: "main", onclick: () => window.print() }, "Print or save as PDF"));
  return [h("div", { class: "report-head" }, heading("Family report", { back: [`#/tree/${tid}`, "Tree"], about: h("p", {}, "Everyone who is known, with numbered sources. Suggestions you have not approved are left out.") }), tools), body];
}

function pages(data) {
  const count = data.generations.flat().filter((p) => !p.same_as).length;
  return [h("h1", { class: "report-title" }, `The ancestors of ${data.name}`),
    h("p", { class: "soft" }, `${plural(count, "person", "people")} in ${plural(data.generations.length, "generation")}. A father has twice the number of his child, and a mother one more.`),
    ...data.generations.map((row, n) => h("section", {}, h("h2", {}, generation(n)), row.map(one))),
    data.sources.length ? h("section", {}, h("h2", {}, "Sources"), h("ol", { class: "report-sources" }, data.sources.map((s) => h("li", { id: `source-${s.number}` }, said(s.title, s.from), " ", outside(s.url, s.url, { class: "small" }))))) : null].filter(Boolean);
}

function one(p) {
  if (p.same_as) return h("article", {}, h("h3", {}, `${p.number}. ${p.name}`), h("p", { class: "soft" }, `The same person as number ${p.same_as}.`));
  if (p.hidden) return h("article", {}, h("h3", {}, `${p.number}. Living`));
  const wed = p.marriages.map((m) => h("li", {}, h("strong", {}, said(m.date, m.place) ? "Married " : "Partner "), said(m.name, m.date, m.place), cite(m.source), m.note && h("div", { class: "soft small words-plain" }, m.note)));
  return h("article", {}, h("div", { class: "report-person" }, p.photo && face(p.photo, "portrait"), h("div", {}, h("h3", {}, `${p.number}. ${p.name}`),
    p.names.length ? h("p", { class: "soft small" }, `Also ${p.names.join(", ")}`) : null,
    p.parents.length ? h("p", { class: "small" }, p.parents.map((x) => `${x.word[0].toUpperCase()}${x.word.slice(1)}: ${x.name}`).join(". ")) : null)),
  h("ul", {}, p.facts.map((f) => h("li", {}, f.stated ? f.stated : [h("strong", {}, `${WORDS[f.type] || f.type} `), said(f.value, f.date, f.place)], cite(f.source), f.note && h("div", { class: "soft small words-plain" }, f.note))), wed,
    p.children.length ? h("li", {}, h("strong", {}, "Children "), p.children.join(", ")) : null),
  p.notes && h("p", { class: "words-plain" }, p.notes));
}
