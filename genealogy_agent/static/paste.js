// Bringing in a record from another site: paste its link or the copied page, or send it with the bookmark button.
import { act, api, field, form, h, heading, meta, outside, plural, toast, when } from "./core.js";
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

const setup = () => h("details", { class: "block" }, h("summary", {}, "Set up a one-click button"),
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
function review(d, { person, request, file, stored }) {
  const mine = d.searches.filter((s) => !person || s.person_id === person.person_id);
  const last = localStorage.getItem("searching");
  const chosen = mine.find((s) => s.id === request?.id)
    || mine.find((s) => String(s.id) === last && (s.fits || !mine.some((x) => x.fits)))
    || mine.find((s) => s.fits && s.source_name === d.source);
  const which = mine.length ? field("Finishes this search", "search", { wide: true, value: chosen?.id ?? "",
    options: [["", "None of them"], ...mine.map((s) => [s.id, `${s.person}: ${s.title}, ${s.source_name}`])] }) : null;
  const whose = (v) => {
    const search = d.searches.find((s) => String(s.id) === v.search);
    return { request_id: search?.id ?? null, person_id: person?.person_id ?? search?.person_id ?? null };
  };
  const finish = (id, message) => {
    brought = null;
    toast(message);
    location.hash = `#/artifacts/item/${id}`;
  };
  const original = stored && h("p", {}, h("a", { href: `/api/artifact/${stored}/file`, target: "_blank", rel: "noopener" }, "Download the original"));
  if (stored && !d.reading) { // too much for the form, or nothing in it that plain code can read
    const waiting = d.status === "new";
    return [h("section", {}, h("h2", {}, d.title), original,
      h("p", {}, waiting ? "The app cannot fill in the form from this file by itself. The agent will read it, and you can check what it read afterwards."
        : "This has been read in several parts. You can check each on the record's own page."),
      person || mine.length ? form({ class: "stack" }, async (el) => {
        const saved = await api(`artifact/${stored}/found`, { method: "POST", json: whose({ search: el.elements.search?.value }) });
        finish(saved.assetId, waiting ? "Saved. The agent will read it." : "Saved.");
      }, which, h("div", { class: "row" }, h("button", { type: "submit", class: "main" }, person ? `Use it for ${person.name}` : "Use it for this search")))
        : h("p", {}, h("a", { href: `#/artifacts/item/${stored}` }, "Open the record")))];
  }
  const by = d.again ? "The app read the file again, without a model. Saving puts this in place of what the record holds now, so look for corrections you made earlier."
    : !stored || d.reader === "the app" ? "Check this against the record before you save it. No model was used."
    : !d.reader ? "The app cannot read this file by itself, and a model may not or could not. Type in what it says."
      : d.reader === "you" ? "This is what you typed in or checked before." : `This was read by ${d.reader}. Check it against the record before you save it.`;
  return [h("p", { class: "note" }, by, stored ? "" : " Nothing has been saved yet."), original,
    h("section", {}, readingForm(d.reading, { label: "Save record", submit: async (reading, v) => {
      const record = { title: v.title, source: v.source, url: v.url, reading, ...whose(v) };
      const saved = stored ? await api(`artifact/${stored}/found`, { method: "POST", json: record }) : file ? await api("artifacts/printed/save", { method: "POST", form: upload(file, { body: JSON.stringify(record) }) })
        : await api("artifacts/typed", { method: "POST", json: record });
      finish(saved.assetId, "Saved. The agent will compare it with the tree.");
    }, extra: h("div", { class: "fields" }, field("Title", "title", { required: true, wide: true, value: d.title, maxLength: 200 }),
      field("Source", "source", { value: d.source }), field("Web address", "url", { type: "url", value: d.url }),
      which) }))];
}

// The files that came in through the inbox folder, latest first. One dropped in while this is open appears by itself.
function fromInbox(choose) {
  let limit = 6, mark = "", seen = false;
  const list = h("ul", { class: "list" }), notes = h("div", {});
  const more = h("button", { type: "button", class: "hide", onclick: () => { limit = Math.min(limit * 3, 200); refresh().catch((error) => toast(error.message)); } }, "Show older files");
  const item = (f) => h("li", { class: "row nowrap" },
    f.mime === "text/plain" ? h("span", { class: "mini thumb-text" }, "Text") : h("img", { class: "mini", src: `/api/artifact/${f.assetId}/thumbnail`, alt: "", loading: "lazy" }),
    h("div", {}, act(f.original_name, () => choose(f.assetId), { class: "link" }),
      h("div", { class: "soft small" }, meta([`Came in ${when(f.at)}`, !f.original_name.includes(f.title) && f.title, f.people.length ? `Linked to ${f.people.join(", ")}` : ""]))));
  async function refresh() {
    const page = await api("inbox/recent?limit=" + limit);
    const now = JSON.stringify([page, page.files.map((f) => when(f.at))]);
    if (now === mark) return;
    mark = now;
    list.replaceChildren(...page.files.map(item));
    more.classList.toggle("hide", !page.more || limit >= 200);
    notes.replaceChildren(...[
      page.arriving && h("p", { class: "soft" }, `${plural(page.arriving, "file")} arriving.`),
      page.problems && h("p", { class: "soft" }, `${plural(page.problems, "file")} in the inbox could not be added. `, h("a", { href: "#/artifacts" }, "See why")),
      !page.files.length && !page.arriving && h("p", { class: "soft" }, "Nothing has come in yet. Put a file into the inbox folder and it appears here within about 10 seconds."),
    ].filter(Boolean));
  }
  const el = h("section", { class: "sheet stack" }, h("h2", {}, "Choose a file from the inbox"), notes, list, more);
  const timer = setInterval(() => {
    if (el.isConnected) seen = true; else if (seen) return clearInterval(timer);
    if (seen && !el.classList.contains("hide") && !document.hidden) refresh().catch(() => {}); // the next try may go better
  }, 3000);
  return { el, refresh };
}

export async function paste(kind = "", id = "") {
  const request = kind === "search" ? await api("request/" + id) : null;
  let person = kind === "person" ? await api("leads/" + id) : null;
  let link = "", site = "";
  if (request) {
    person = await api("leads/" + request.personId);
    site = request.source_name;
  }
  const out = h("div", {});
  const box = field("Link or copied page", "text", { type: "textarea", required: true, autofocus: true,
    placeholder: "https://…, or the whole page", onpaste: () => setTimeout(() => el.requestSubmit()) });
  const show = (d, file, stored) => {
    for (const x of [el, inbox.el]) x.classList.add("hide");
    out.replaceChildren(...review(d, { person, request, file, stored }).flat().filter(Boolean), act("Choose something else", () => {
      out.replaceChildren();
      for (const x of [el, inbox.el]) x.classList.remove("hide");
    }));
    scrollTo(0, 0);
  };
  const choose = async (id) => show(await api(`artifact/${id}/draft${request ? "?request_id=" + request.requestId : ""}`), null, id);
  const inbox = fromInbox(choose);
  const take = async (file) => {
    if (!file) return;
    try {
      if (file.type === "application/pdf" || /\.pdf$/i.test(file.name)) {
        let draft;
        try { draft = await api("artifacts/printed", { method: "POST", form: upload(file) }); } catch (error) { if (error.status !== 422) throw error; }
        if (draft) return show(draft, file);
      }
      // A scan or photo has no text to fill the form in from, so it is stored first, like one from the inbox.
      const data = new FormData();
      data.append("files", file);
      if (request) data.append("request_id", request.id);
      if (site) data.append("source", site);
      const result = await api("artifacts", { method: "POST", form: data });
      if (result.problems.length) throw new Error(result.problems.join(" "));
      await choose(result.assetIds[0]);
    } catch (error) { toast(error.message); }
  };
  const el = form({ class: "sheet stack" }, async () => {
    const area = el.elements.text, text = area.value.trim();
    if (!/^https?:\/\/\S+$/.test(text)) {
      show(await api("artifacts/pasted", { method: "POST", json: { text, url: link, source: link ? "" : site } }));
      return;
    }
    const result = await api("artifacts/link", { method: "POST", json: { url: text, person_id: person?.person_id ?? null, request_id: request?.id ?? null } });
    if (result.draft) return show(result.draft);
    if (result.id) {
      toast("Added. The agent will read it shortly.");
      location.hash = `#/artifacts/item/${result.assetId}`;
      return;
    }
    link = text;
    area.value = "";
    area.focus();
    out.replaceChildren(h("div", { class: "note" }, h("p", {}, result.copy, " Your browser can open it, so:"),
      h("ol", {}, h("li", {}, outside(text, "Open the page")), h("li", {}, "Select everything with Ctrl+A and copy it with Ctrl+C. On a Mac, use Cmd."), h("li", {}, "Come back and paste it above. The link is kept with it.")),
      h("p", {}, "The one-click button below does all three.")));
  }, box, h("div", { class: "row" }, h("button", { type: "submit", class: "main" }, "Read it")),
  h("label", {}, "Or upload a PDF, scan or photo ", h("input", { type: "file", accept: "image/*,.pdf,.txt,.tif,.tiff", onchange: async (e) => {
    await take(e.target.files[0]);
    e.target.value = "";
  } })));
  el.addEventListener("dragover", (e) => e.preventDefault());
  el.addEventListener("drop", (e) => {
    if (!e.dataTransfer.files.length) return;
    e.preventDefault();
    take(e.dataTransfer.files[0]);
  });
  await inbox.refresh();
  return [heading(person ? `Paste a record for ${person.name}` : "Paste a link or record", { back: person ? [`#/leads/person/${person.personId}`, `To look up for ${person.name}`] : ["#/artifacts", "Records"] }),
    h("p", {}, "Paste a link to a record, paste the record's whole page, choose a file that came in through the inbox, or upload one. The app fills in the form for you to check. FamilySearch and other sites that need a sign-in work with the copied page, the PDF or the one-click button, not the link. A link to a newspaper page at the Library of Congress, or to an item at the Digital Public Library of America, saves the scan and the text at once."),
    h("div", { class: "steps" }, el, inbox.el, out, setup())];
}

// A stored page read anew by plain code, for the user to check and save in place of what is there.
export async function readAgain(id) {
  const d = await api(`artifact/${id}/draft?fresh=true`);
  return [heading("Read the file again", { back: [`#/artifacts/item/${id}`, "The record"] }), h("div", { class: "steps" }, review(d, { stored: id }))];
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
  return [heading("Check this record", { back: ["#/artifacts", "Records"] }), h("div", { class: "steps" }, review(d, {}))];
}
