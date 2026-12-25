// Bringing in a record from another site: paste its link or the copied page, or send it with the bookmark button.
import { act, api, field, form, h, outside, toast } from "./core.js";
import { readingForm } from "./reading.js";

const LONGEST = 60000; // characters the button sends, so the address stays within what browsers accept
let brought = null; // what the button sent, kept while the page is redrawn

// The search last opened from the app, so that what comes back can be matched to it.
export const searching = (id) => localStorage.setItem("searching", id);

// Runs on the other site when the user presses the bookmark. It sends that one page, or the selected part of it.
function button() {
  const code = `(()=>{const s=String(getSelection()),t=(s.length>40?s:document.body.innerText).slice(0,${LONGEST}).replace(/[\\ud800-\\udfff]/g,"");` +
    `window.open(${JSON.stringify(location.origin)}+"/#/bring/"+encodeURIComponent(JSON.stringify({text:t,url:location.href,title:document.title})),"genealogy-agent")})()`;
  return "javascript:" + encodeURIComponent(code);
}

const setup = () => h("details", { class: "card" }, h("summary", {}, "Set up a one-click button"),
  h("p", { class: "gap" }, "Drag this to your browser's bookmarks bar. Then press it on any record page, and the record opens here, filled in."),
  h("p", {}, h("a", { class: "button", href: button(), onclick: (e) => { e.preventDefault(); toast("Drag this to your bookmarks bar instead."); } }, "Send to Genealogy agent")),
  h("p", { class: "soft small" }, "No bookmarks bar? Add any bookmark, then replace its address with this:"),
  h("input", { readOnly: true, value: button(), "aria-label": "Address of the button", onfocus: (e) => e.target.select() }),
  h("p", { class: "soft small gap" }, "It works in the browser where you use this app, and sends only the page you press it on. If it does nothing on a site, copy the page instead."));

function upload(file, more = {}) {
  const data = new FormData();
  data.append("file", file);
  for (const [key, value] of Object.entries(more)) data.append(key, value);
  return data;
}

// The filled-in form, for the user to check and save.
function review(d, { person, request, file }) {
  const mine = d.searches.filter((s) => !person || s.person_id === person.person_id);
  const last = localStorage.getItem("searching");
  const chosen = mine.find((s) => s.id === request)
    || mine.find((s) => String(s.id) === last && (s.fits || !mine.some((x) => x.fits)))
    || mine.find((s) => s.fits && s.source_name === d.source);
  return [h("p", { class: "note" }, "Check this against the record before you save it. Nothing has been saved yet, and no model was used."),
    h("section", { class: "card" }, readingForm(d.reading, { label: "Save record", submit: async (reading, v) => {
      const search = d.searches.find((s) => String(s.id) === v.search);
      const record = { title: v.title, source: v.source, url: v.url, reading,
        request_id: search?.id ?? null, person_id: person?.person_id ?? search?.person_id ?? null };
      const saved = file ? await api("artifacts/printed/save", { method: "POST", form: upload(file, { body: JSON.stringify(record) }) })
        : await api("artifacts/typed", { method: "POST", json: record });
      brought = null;
      toast("Saved. The agent will compare it with the tree.");
      location.hash = `#/artifacts/item/${saved.id}`;
    }, extra: h("div", { class: "fields" }, field("Title", "title", { required: true, wide: true, value: d.title, maxLength: 200 }),
      field("Source", "source", { value: d.source }), field("Web address", "url", { type: "url", value: d.url }),
      mine.length ? field("Finishes this search", "search", { wide: true, value: chosen?.id ?? "",
        options: [["", "None of them"], ...mine.map((s) => [s.id, `${s.person}: ${s.title}, ${s.source_name}`])] }) : null) }))];
}

export async function paste(kind = "", id = "") {
  const request = kind === "search" ? Number(id) : null;
  let person = kind === "person" ? await api("leads/" + id) : null;
  let link = "", site = "";
  if (request) {
    const search = await api("request/" + request);
    person = await api("leads/" + search.person_id);
    site = search.source_name;
  }
  const out = h("div", {});
  const box = field("Link or copied page", "text", { type: "textarea", required: true, autofocus: true,
    placeholder: "https://…, or the whole page", onpaste: () => setTimeout(() => el.requestSubmit()) });
  const show = (d, file) => { el.classList.add("hide"); out.replaceChildren(...review(d, { person, request, file }).flat(), act("Paste something else", () => {
    out.replaceChildren();
    el.classList.remove("hide");
  })); };
  const pdf = async (file) => {
    if (!file) return;
    try { show(await api("artifacts/printed", { method: "POST", form: upload(file) }), file); } catch (error) { toast(error.message); }
  };
  const el = form({ class: "card stack" }, async () => {
    const area = el.elements.text, text = area.value.trim();
    if (!/^https?:\/\/\S+$/.test(text)) {
      show(await api("artifacts/pasted", { method: "POST", json: { text, url: link, source: link ? "" : site } }));
      return;
    }
    const result = await api("artifacts/link", { method: "POST", json: { url: text, person_id: person?.person_id ?? null, request_id: request } });
    if (result.draft) return show(result.draft);
    if (result.id) {
      toast("Added. The agent will depose it shortly.");
      location.hash = `#/artifacts/item/${result.id}`;
      return;
    }
    link = text;
    area.value = "";
    area.focus();
    out.replaceChildren(h("div", { class: "note" }, h("p", {}, result.copy, " Your browser can open it, so:"),
      h("ol", {}, h("li", {}, outside(text, "Open the page")), h("li", {}, "Select everything with Ctrl+A and copy it with Ctrl+C. On a Mac, use Cmd."), h("li", {}, "Come back and paste it above. The link is kept with it.")),
      h("p", {}, "The one-click button below does all three.")));
  }, box, h("div", { class: "row" }, h("button", { type: "submit", class: "main" }, "Read it")),
  h("label", {}, "Or the page printed to PDF", h("input", { type: "file", accept: ".pdf,application/pdf", onchange: async (e) => {
    await pdf(e.target.files[0]);
    e.target.value = "";
  } })));
  el.addEventListener("dragover", (e) => e.preventDefault());
  el.addEventListener("drop", (e) => {
    if (!e.dataTransfer.files.length) return;
    e.preventDefault();
    pdf(e.dataTransfer.files[0]);
  });
  return [h("p", {}, person ? h("a", { href: `#/leads/person/${person.person_id}` }, `Back to leads for ${person.name}`) : h("a", { href: "#/artifacts" }, "Back to artifacts")),
    h("h1", {}, person ? `Paste a record for ${person.name}` : "Paste a link or record"),
    h("p", {}, "Paste a link to a record, paste the record's whole page, or drop in a PDF you printed the page to. The app fills in the form for you to check. FamilySearch and other sites that need a sign-in work with the copied page, the PDF or the one-click button, not the link."),
    h("div", { class: "steps" }, el, out, setup())];
}

// Opened by the bookmark button, with the page in the address.
export async function bring(sent = "") {
  if (sent) {
    history.replaceState(null, "", "#/bring");
    try { brought = JSON.parse(sent); } catch { throw new Error("The page did not arrive whole. Copy it and paste it instead."); }
  }
  if (!brought) return paste();
  const { text = "", url = "", title = "" } = brought;
  let d;
  try {
    d = await api("artifacts/pasted", { method: "POST", json: { text: String(text), url: String(url).slice(0, 2000), title: String(title).slice(0, 500) } });
  } catch (error) {
    if (error.status === 401) throw error;
    return [h("h1", {}, "No record on that page"), h("p", { class: "error" }, error.message), h("p", {}, h("a", { href: "#/artifacts/paste" }, "Paste it instead"))];
  }
  return [h("p", {}, h("a", { href: "#/artifacts" }, "Back to artifacts")), h("h1", {}, "Check this record"), h("div", { class: "steps" }, review(d, {}))];
}
