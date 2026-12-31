// How one decision is shown: how sure it is, what is new, and the record itself with its words marked.
import { api, h, highlighted, meta, outside, scan } from "./core.js";
import { LEVELS } from "./run.js";

export const level = (x) => x.level && h("span", { class: "level" }, h("span", { class: `tag ${LEVELS[x.level][1]}` }, LEVELS[x.level][0]), h("span", { class: "soft small" }, x.why));

const TONE = { Different: "warn", New: "good", "More detail": "good" };

// What is new or different first. What the tree already has is folded away.
export function versus(lines) {
  const table = (list) => h("div", { class: "listing scroll" }, h("table", { class: "versus" }, h("thead", {}, h("tr", {}, ["", "In your tree", "In the records", ""].map((t) => h("th", { scope: "col" }, t)))),
    h("tbody", {}, list.map((x) => h("tr", {}, h("th", { scope: "row" }, x.label), h("td", {}, x.tree || h("span", { class: "soft" }, "Not known")),
      h("td", {}, x.record.length ? x.record.map((t) => h("div", {}, h("strong", {}, t))) : h("span", { class: "soft" }, "Nothing")), h("td", { class: `versus-says ${TONE[x.says] || ""}` }, x.says))))));
  const first = lines.filter((x) => x.matters), rest = lines.filter((x) => !x.matters);
  return h("section", {}, h("h2", {}, "New or different"), first.length ? table(first) : h("p", { class: "nothing" }, "The records say nothing the tree does not have."),
    rest.length ? h("details", { class: "gap" }, h("summary", {}, `Matching details (${rest.length})`), h("div", { class: "gap" }, table(rest))) : null);
}

// The same in a narrow column.
export function changes(lines) {
  const list = (some) => h("dl", { class: "changes" }, some.map((x) => h("div", {}, h("dt", {}, x.label), h("dd", {}, h("strong", {}, x.record.join("; ") || x.tree),
    h("span", { class: `small ${TONE[x.says] === "warn" ? "warn-text" : "soft"}` }, x.says === "New" ? "New to the tree" : x.says === "Not stated" ? "Only in the tree" : ["Same", "Fits"].includes(x.says) ? "Matches the tree" : `The tree has ${x.tree}`)))));
  const first = lines.filter((x) => x.matters), rest = lines.filter((x) => !x.matters);
  return [first.length ? h("section", {}, h("h3", {}, "New or different"), list(first)) : null, rest.length ? h("details", {}, h("summary", {}, `Matching details (${rest.length})`), list(rest)) : null];
}

const plain = (s) => s.toLowerCase().replace(/\s+/g, " ").trim();

// The records behind a decision, one at a time. Each is { assetId, title, quotes }.
export function viewer(records) {
  const all = new Map();
  for (const r of records.filter((x) => x.assetId)) all.set(r.assetId, { ...r, quotes: [...(all.get(r.assetId)?.quotes || []), ...r.quotes.filter(Boolean)] });
  const list = [...all.values()];
  if (!list.length) return null;
  const body = h("div", {}), picks = list.length > 1 ? h("div", { class: "row viewer-picks", role: "group", "aria-label": "Records" }) : null;
  const show = async (r) => {
    picks?.replaceChildren(...list.map((x) => h("button", { type: "button", "aria-pressed": String(x === r), onclick: () => show(x) }, x.title)));
    try {
      const d = await api("artifact/" + r.assetId);
      const holds = (x) => r.quotes.some((q) => plain(x.transcription).includes(plain(q)));
      const read = d.readings.find(holds) || d.readings[0];
      const text = read?.transcription || d.text, words = text && highlighted(text, r.quotes);
      const image = scan(d, read?.page_from || 1, read?.page_to || d.pages, r.quotes);
      body.replaceChildren(h("article", { class: "record" }, h("header", {}, h("h3", {}, h("a", { href: `#/artifacts/item/${d.assetId}` }, d.title)),
        h("div", { class: "soft small" }, meta([d.source, read?.record_date, read?.record_place, d.kind === "clue" && "Secondhand", outside(d.url, "Open the source")]))),
      // A picture cannot be marked itself, so the words read from it stand above it.
      h("div", { class: "record-body" }, words && image && d.mime !== "application/pdf" ? words : null, image, image && d.mime !== "application/pdf" ? null : words && image ? h("details", {}, h("summary", {}, "What the agent read"), words) : words)));
      const mark = words?.querySelector("mark");
      if (mark && words.checkVisibility()) words.scrollTop = mark.offsetTop - words.offsetTop - 40;
    } catch (error) { body.replaceChildren(h("p", { class: "error" }, error.message)); }
  };
  show(list[0]);
  return h("section", { class: "viewer", "aria-label": "Record" }, picks, body);
}
