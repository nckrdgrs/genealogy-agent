// Small helpers shared by every screen. Text is always set as text, never as HTML.

export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className = value;
    else if (key === "style") Object.assign(el.style, value);
    else if (key in el && key !== "list" && key !== "form") el[key] = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  el.append(...children.flat(4).filter((c) => c !== null && c !== undefined && c !== false && c !== ""));
  return el;
}

export class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

export async function api(path, { method = "GET", json, form } = {}) {
  const options = { method, headers: {} };
  if (method !== "GET") options.headers["X-Genealogy"] = "1";
  if (json !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(json);
  }
  if (form) options.body = form;
  let response;
  try {
    response = await fetch("/api/" + path, options);
  } catch {
    throw new ApiError(0, "The app is not answering. Check that its container is running.");
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    let message = body.detail;
    if (Array.isArray(message)) {
      const first = message[0] || {};
      message = `${String((first.loc || []).at(-1) || "").replaceAll("_", " ")}: ${first.msg || "not valid"}`;
    }
    if (response.status === 401 && path !== "login") window.dispatchEvent(new Event("signed-out"));
    throw new ApiError(response.status, message || `Something went wrong (error ${response.status}).`);
  }
  return body;
}

let timer;
// `undo` takes back what the message tells of. It gets a button and the letter U, and the message stays a little longer.
export function toast(message, undo) {
  const box = document.getElementById("toast");
  box.replaceChildren(h("span", {}, linked(message)), ...undo ? [act("Undo", async () => {
    try { await undo(); toast("Undone."); } finally { window.dispatchEvent(new Event("redraw")); }
  }, { key: "u" })] : []);
  box.classList.add("show");
  clearTimeout(timer);
  timer = setTimeout(() => box.classList.remove("show"), undo ? 12000 : 6000);
}

// How to take back decisions, from the answers the server gave to them, or nothing when they cannot be.
export function undoing(...made) {
  const ids = made.map((x) => x?.undo).filter(Boolean);
  return ids.length ? async () => { for (const id of ids.toReversed()) await api("undo/" + id, { method: "POST" }); } : null;
}

// Turns the name of a screen in a message into a link to it, so "Undo is in History" leads there.
const PLACES = { "History": "#/trail", "Settings": "#/settings", "Records page": "#/artifacts", "Conflicts": "#/conflicts", "Sources": "#/sources", "Logs page": "#/logs" };
export const linked = (message) => message.split(new RegExp(`\\b(${Object.keys(PLACES).join("|")})\\b`))
  .map((part) => (PLACES[part] ? h("a", { href: PLACES[part] }, part) : part));

// Short details side by side, such as a source, a date and a place.
export const meta = (parts, attrs = {}) => h("span", { ...attrs, class: `meta ${attrs.class || ""}`.trim() }, parts.filter(Boolean).map((x) => h("span", {}, x)));

// The top of a screen: the way back, the title, what it is about, and what can be done here.
export function heading(title, { back, about, actions } = {}) {
  return h("header", { class: "top" }, back && h("a", { class: "back", href: back[0] }, back[1]),
    h("div", { class: "top-row" }, h("h1", {}, title), actions && h("div", { class: "row" }, actions)), about && h("div", { class: "about" }, about));
}

export const tabs = (label, items) => h("nav", { class: "tabs", "aria-label": label }, items.map(([href, name, here]) => h("a", { href, "aria-current": here ? "page" : null }, name)));

// Under a list: the way to the same list for every tree, and back.
export const everyTree = (page, all) => h("p", { class: "after small" }, h("a", { href: `#/${page}/${all ? "active" : "all"}` }, all ? "Show only the active tree" : "Show every tree"));

// One line of a list. The whole line opens it.
export const line = (href, title, about, ...side) => h("li", { class: "line" }, h("div", { class: "line-main" }, h("a", { class: "line-title", href }, title), about && h("div", { class: "soft small" }, about)),
  h("div", { class: "line-side" }, side));

// A table whose rows open a page. The whole row is the link, and the button shows it. A row is { href, title, about, cells, verb }.
export const listing = (heads, rows, { label } = {}) => h("div", { class: "listing scroll" }, h("table", { "aria-label": label }, h("thead", {}, h("tr", {}, heads.map((t) => h("th", { scope: "col" }, t)), h("th", {}, h("span", { class: "unseen" }, "Open")))),
  h("tbody", {}, rows.map((r) => h("tr", {}, h("td", {}, h("a", { class: "row-title", href: r.href }, r.title), r.about && h("div", { class: "soft small" }, r.about)), r.cells.map((c) => h("td", {}, c)),
    h("td", { class: "row-open" }, h("span", { class: "button", "aria-hidden": "true" }, r.verb || "Open")))))));

// Someone in a list: the name, with their years beneath.
export const someone = (name, life) => [h("div", {}, name), life && h("div", { class: "soft small" }, life)];

// A button that opens a short list of less common actions.
export function menu(label, ...items) {
  const box = h("details", { class: "menu" }, h("summary", { class: "button" }, label), h("div", { class: "menu-list" }, items));
  box.addEventListener("focusout", (e) => { if (e.relatedTarget && !box.contains(e.relatedTarget)) box.open = false; });
  box.addEventListener("keydown", (e) => { if (e.key === "Escape") { box.open = false; box.firstChild.focus(); } });
  const away = (e) => { if (!box.contains(e.target)) box.open = false; };
  box.addEventListener("toggle", () => { if (box.open) document.addEventListener("pointerdown", away); else document.removeEventListener("pointerdown", away); });
  return box;
}

// Runs an action from a button: disables it meanwhile and shows any problem.
// `key` is the letter that presses it, on the pages for reviewing.
export function act(label, work, { key, ...attrs } = {}) {
  const button = h("button", {
    type: "button", ...attrs, ...keyed(key), onclick: async () => {
      if (button.disabled) return;
      button.disabled = true;
      const words = [...button.childNodes];
      if (attrs.busy) button.textContent = attrs.busy;
      try { await work(button); } catch (error) { toast(error.message); }
      button.disabled = false;
      if (attrs.busy) button.replaceChildren(...words);
    },
  }, label, hint(key));
  return button;
}

export const keyed = (key) => (key ? { "data-key": key, "aria-keyshortcuts": key } : {});
export const hint = (key) => key && h("kbd", { "aria-hidden": "true" }, key.split(" ")[0].toUpperCase());

export function form(attrs, submit, ...children) {
  const problem = h("p", { class: "error hide", role: "alert" });
  const el = h("form", {
    ...attrs, onsubmit: async (event) => {
      event.preventDefault();
      const button = el.querySelector("button[type=submit]");
      if (button?.disabled) return;
      if (button) button.disabled = true;
      problem.classList.add("hide");
      try {
        await submit(el);
      } catch (error) {
        problem.textContent = error.message;
        problem.classList.remove("hide");
      }
      if (button) button.disabled = false;
    },
  }, children, problem);
  return el;
}

export function field(label, name, attrs = {}) {
  const { wide, options, hint, ...rest } = attrs;
  let input;
  if (options) {
    input = h("select", { name, ...rest }, options.map(([value, text]) =>
      h("option", { value, selected: String(value) === String(rest.value ?? "") }, text)));
  } else if (rest.type === "textarea") {
    input = h("textarea", { name, ...rest, type: undefined });
  } else {
    input = h("input", { name, type: "text", ...rest });
  }
  return h("label", { class: wide ? "wide" : "" }, label, input, hint && h("span", { class: "small" }, hint));
}

export function check(label, name, checked, onchange) {
  return h("label", { class: "check" }, h("input", { type: "checkbox", name, checked, onchange }), h("span", {}, label));
}

export const values = (el) => Object.fromEntries([...el.elements].filter((x) => x.name && x.type !== "file")
  .map((x) => [x.name, x.type === "checkbox" ? x.checked : x.value.trim()]));

export function when(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  const minutes = Math.round((Date.now() - date) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  if (minutes < 60 * 12) return `${Math.round(minutes / 60)} h ago`;
  return date.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}

// How the agent answers a question, in plain words.
export const VERDICTS = { justified: ["Well supported", "good"], insufficient: ["Not enough proof yet", "warn"], "not justified": ["Not supported", "bad"] };
export const mark = (pair) => pair && h("span", { class: `tag ${pair[1]}` }, pair[0]);

const STRENGTH = { proven: ["Well supported", "good"], probable: ["Probable", "warn"], possible: ["Possible", ""] };
// Where a parent in the tree comes from, and whether anything is still looked for.
const ORIGIN = { you: "Entered by you", file: "From your file", approved: "Approved by you" };
export const standing = (link) => link.status === "provisional" ? h("span", { class: "tag warn" }, "Suggested, waiting for you")
  : [h("span", { class: `tag ${link.settled ? "good" : ""}` }, ORIGIN[link.origin]), " ", link.strength === "proven" ? strength("proven") : !link.settled && h("span", { class: "tag" }, "Looking for proof")];
export const strength = (word) => STRENGTH[word] && h("span", { class: `tag ${STRENGTH[word][1]}` }, STRENGTH[word][0]);

// What one person is to another: "Ann <words> Bob".
export const RELATIONS = [["parent_of", "is a parent of"], ["child_of", "is a child of"], ["spouse_of", "is married to"], ["sibling_of", "is a brother or sister of"],
  ["half_sibling_of", "is a half-brother or half-sister of"], ["step_parent_of", "is a step-parent of"], ["step_child_of", "is a stepchild of"],
  ["grandparent_of", "is a grandparent of"], ["grandchild_of", "is a grandchild of"], ["aunt_uncle_of", "is an aunt or uncle of"],
  ["niece_nephew_of", "is a niece or nephew of"], ["cousin_of", "is a cousin of"], ["in_law_of", "is an in-law of"], ["relative_of", "is another relative of"]];

// What a relative is to someone.
export const KIN = { child_of: "Child", sibling_of: "Brother or sister", shares_parent: "Brother or sister, one parent in common", half_sibling_of: "Half-brother or half-sister", step_parent_of: "Step-parent",
  adoptive_parent_of: "Adoptive parent", adopted_child_of: "Adopted child", foster_parent_of: "Foster parent", foster_child_of: "Foster child", other_parent_of: "Another parent", other_child_of: "Child of another parent",
  step_child_of: "Stepchild", grandparent_of: "Grandparent", grandchild_of: "Grandchild", aunt_uncle_of: "Aunt or uncle", niece_nephew_of: "Niece or nephew", cousin_of: "Cousin",
  in_law_of: "In-law", relative_of: "Relative" };

export const plural = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;

// Web addresses from records are only ever opened, in a new tab, when they really are web addresses.
export const outside = (url, text, attrs = {}) => /^https?:\/\//.test(url || "")
  ? h("a", { href: url, target: "_blank", rel: "noopener noreferrer", ...attrs }, text) : null;

// Browsers offer the clipboard only over https or on this computer, so elsewhere the old way is used.
export async function copyText(text) {
  if (navigator.clipboard && isSecureContext) await navigator.clipboard.writeText(text);
  else {
    const area = h("textarea", { value: text, readOnly: true, style: { position: "fixed", opacity: "0" } });
    document.body.append(area);
    area.select();
    const done = document.execCommand("copy");
    area.remove();
    if (!done) throw new Error("Your browser did not allow copying. Download the file instead.");
  }
  toast("Copied.");
}

// The transcription with some quoted words highlighted.
export function highlighted(text, quotes) {
  const box = h("div", { class: "words", tabIndex: 0 });
  const spans = [];
  for (const quote of quotes.filter(Boolean)) {
    const pattern = quote.trim().split(/\s+/).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("\\s+");
    const match = pattern && new RegExp(pattern, "i").exec(text);
    if (match) spans.push([match.index, match.index + match[0].length]);
  }
  spans.sort((a, b) => a[0] - b[0]);
  let at = 0;
  for (const [start, end] of spans) {
    if (end <= at) continue;
    box.append(text.slice(at, Math.max(start, at)), h("mark", {}, text.slice(Math.max(start, at), end)));
    at = end;
  }
  box.append(text.slice(at));
  return box;
}

// Words quoted from it are marked on the page where the file holds its own text, as a PDF often does.
export function scan(doc, first = 1, last = doc.pages, quotes = []) {
  if (doc.mime === "text/plain") return null;
  const box = h("div", { class: "scan", tabIndex: 0, "aria-label": "Record image" });
  for (let n = first; n <= last; n++) {
    const page = h("div", { class: "scan-page" }, h("img", {
      src: `/api/artifact/${doc.assetId}/page/${n}`, alt: `${doc.title}, page ${n}`, loading: "lazy",
      onclick: () => box.classList.toggle("zoomed"),
    }));
    box.append(page);
    if (doc.mime === "application/pdf" && quotes.length) markWords(page, box, `artifact/${doc.assetId}/page/${n}/marks?` + new URLSearchParams([...new Set(quotes)].slice(0, 40).map((q) => ["q", q])));
  }
  return h("div", {}, box, h("p", { class: "small soft" }, "Select the image to zoom. ",
    h("a", { href: `/api/artifact/${doc.assetId}/file` }, "Download the original")));
}

async function markWords(page, box, address) {
  try {
    const spots = await api(address), image = page.firstChild;
    page.append(...spots.map(([left, top, width, height]) => h("i", { class: "spot", style: { left: `${left * 100}%`, top: `${top * 100}%`, width: `${width * 100}%`, height: `${height * 100}%` } })));
    const show = () => { if (!box.scrollTop && spots.length) box.scrollTop = page.offsetTop + Math.min(...spots.map((s) => s[1])) * page.offsetHeight - 60; };
    if (image.complete && image.naturalHeight) show(); else image.addEventListener("load", show, { once: true });
  } catch { /* the page can be read without marks */ }
}

// The fields that describe a person.
export function personFields(p = {}, living = true) {
  return h("div", { class: "fields" }, field("First and middle names", "given", { value: p.given || "" }),
    field("Surname at birth", "surname", { value: p.surname || "" }),
    living !== "parent" && field("Sex", "sex", { value: p.sex || "", options: [["", "Not given"], ["M", "Male"], ["F", "Female"]] }),
    field("Living", "living", { value: p.living || "unknown", options: [["unknown", "Not sure"], ["yes", "Yes"], ["no", "No, has died"]] }),
    field("Born", "birth_date", { value: p.birth_date || "", placeholder: "12 Mar 1942, or abt 1942" }), field("Born at", "birth_place", { value: p.birth_place || "", placeholder: "Town, county, state" }),
    field("Died", "death_date", { value: p.death_date || "" }), field("Died at", "death_place", { value: p.death_place || "" }));
}

// A searchable list of everyone here, to choose one of them.
export function chooser(choose, first) {
  const list = h("ul", { class: "list" });
  const show = (found) => list.replaceChildren(...(found.length ? found.map((p) => h("li", { class: "row between" },
    h("span", {}, h("span", { class: "name" }, p.name), " ", h("span", { class: "soft" }, p.life)), act("Choose", () => choose(p)))) : [h("li", { class: "soft" }, "No one by that name.")]));
  const search = async (q) => show(!q && first ? first : (await api("people?limit=20&q=" + encodeURIComponent(q))).people);
  search("").catch((x) => toast(x.message));
  return h("div", {}, field("Search by name", "q", { type: "search", oninput: (e) => search(e.target.value).catch((x) => toast(x.message)) }), list);
}
