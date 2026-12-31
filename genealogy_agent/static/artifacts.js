// Records: every piece of evidence, what was read in it, and the people it is linked to.
import { act, api, check, copyText, field, form, h, heading, highlighted, line, menu, meta, outside, plural, scan, tabs, toast, values, when } from "./core.js";
import { readingForm } from "./reading.js";
import { paste, readAgain } from "./paste.js";
import { ocrReading } from "./ocr.js";
import { namedPeople } from "./relatives.js";

const redraw = () => window.dispatchEvent(new Event("redraw"));

const DOC = { new: ["Waiting to be read", ""], read: ["Read", "good"], failed: ["Could not be read", "bad"], manual: ["Needs typing in", "warn"] };

export async function artifacts(view = "all", id, which) {
  if (view === "item") return artifact(id);
  if (view === "add") return add(id);
  if (view === "paste") return paste(id, which);
  if (view === "again") return readAgain(id);
  const show = ["check", "waiting", "failed"].includes(view) ? view : "all";
  const [docs, dropped, older] = await Promise.all([api("artifacts?show=" + show), api("inbox"), api("artifacts/older")]);
  return [heading("Records", { about: h("p", {}, "Every scan, page and typed record, with what each one says."),
    actions: [h("a", { class: "button", href: "#/artifacts/paste" }, "Paste a link or record")] }),
    tabs("Show", [["all", "All"], ["check", "To check"], ["waiting", "Waiting to be read"], ["failed", "Could not be read"]].map(([key, name]) => ["#/artifacts/" + key, name, key === show])),
    show === "all" && inbox(dropped),
    show === "all" && again(older),
    docs.length ? h("ul", { class: "list boxed" }, docs.map((d) => {
      const [text, tone] = DOC[d.status];
      const item = line(`#/artifacts/item/${d.assetId}`, d.title, meta([d.source, plural(d.people, "person", "people") + " named", `Linked to ${d.linked}`, when(d.created_at)]),
        d.kind === "clue" && h("span", { class: "tag warn" }, "Secondhand"), h("span", { class: `tag ${tone}` }, text), d.unchecked && d.kind === "record" ? h("span", { class: "tag" }, "Not checked") : null);
      item.prepend(d.mime === "text/plain" ? h("span", { class: "mini thumb-text" }, "Text") : h("img", { class: "mini", src: `/api/artifact/${d.assetId}/thumbnail`, alt: "", loading: "lazy" }));
      return item;
    })) : h("p", { class: "soft" }, show === "all" ? "No records yet. Certificates, Bible pages, letters and census pages are the best place to start." : "None.")];
}

// Records read by a version that did not ask for everything. Reading them again costs requests, so it waits for a word.
function again(older) {
  if (older.waiting) return h("p", { class: "soft" }, `${plural(older.waiting, "record")} waiting to be read again for what was left out.`);
  if (!older.count) return null;
  const cost = older.dollars ? `, about $${older.dollars.toFixed(2)} at the average cost so far` : "";
  return h("section", { class: "note" }, h("p", {}, `${plural(older.count, "record")} may lack details, because earlier versions took down only what concerned the family. Reading them again takes ${plural(older.requests, "model request")}${cost}, and up to twice that where lines are left over. What they hold now is kept, with your corrections.`),
    act("Read them again", async () => { await api("artifacts/older", { method: "POST" }); redraw(); }));
}

// The files still in the inbox folder, and why. Those that were added have left it and are in the list of artifacts.
const LEFT = { problem: ["Not added", "bad"], stuck: ["Added, not removed", "warn"], deleted: ["Deleted here", ""] };
function inbox(files) {
  const waiting = files.filter((f) => f.state === "waiting").length, left = files.filter((f) => LEFT[f.state]);
  if (!files.length) return h("p", { class: "soft small" }, "You can also drop files into the inbox folder. They are moved here by themselves.");
  return h("section", { class: "block" }, h("h2", {}, "Still in the inbox folder"),
    waiting ? h("p", { class: "soft" }, `${plural(waiting, "file")} arriving.`) : null,
    left.length ? h("ul", { class: "list" }, left.map((f) => h("li", {}, h("span", { class: `tag ${LEFT[f.state][1]}` }, LEFT[f.state][0]), " ",
      f.state === "stuck" ? h("a", { href: `#/artifacts/item/${f.assetId}` }, f.name) : f.name, h("div", { class: "soft small" }, f.problem)))) : null);
}

async function artifact(id) {
  const d = await api("artifact/" + id);
  const after = (message) => { toast(message); redraw(); };
  const manual = !d.readings.length && d.status !== "new";
  return [heading(d.title, { back: ["#/artifacts", "Records"], about: meta([d.source, d.kind === "clue" ? "Secondhand, not proof" : "", d.pages > 1 ? `${d.pages} pages, ${d.pages_read} read` : "",
    d.ai_allowed ? "" : "Kept away from models", outside(d.url, "Open the source")], { class: "soft" }),
  actions: [d.older ? act("Read again for what was left out", async () => {
    await api(`artifacts/older?did=${id}`, { method: "POST" });
    after("The agent will add what was left out. Nothing you have is changed.");
  }) : null, !d.ai_allowed && d.readings.length === 1 && ["application/pdf", "text/plain"].includes(d.mime)
    ? h("a", { class: "button", href: `#/artifacts/again/${id}` }, "Read the file again") : null, d.ai_allowed ? act(d.readings.length ? "Read it again from scratch" : "Read it now", async () => {
    if (d.readings.length && !confirm("This discards what was read so far, including your corrections. Continue?")) return;
    await api(`artifact/${id}/read`, { method: "POST" });
    after("The agent will read it shortly.");
  }) : null, menu("More", d.ai_allowed ? act(d.mentions_living ? "Let hosted models read it" : "Keep it from hosted models", async () => {
    await api(`artifact/${id}/private`, { method: "POST", json: { private: !d.mentions_living } });
    after(d.mentions_living ? "Hosted models may read it now." : "Kept from hosted models.");
  }) : null, act("Delete", async () => {
    if (!confirm("Delete this record? Anything it alone supports is removed from the tree unless you approved it. This cannot be undone. Backups made before now still hold a copy.")) return;
    await api("artifact/" + id, { method: "DELETE" });
    location.hash = "#/artifacts";
  }, { class: "danger" }))] }),
    d.error && h("p", { class: "note" }, d.error),
    d.mentions_living && d.ai_allowed ? h("p", { class: "note" }, "This may name someone who is living, so it is kept from hosted models. If it does not, choose More, Let hosted models read it.") : null,
    manual ? h("div", { class: "compare gap" }, h("div", { class: "original" }, scan(d) || highlighted(d.text, [])), h("section", {}, h("h2", {}, "Type in what it says"),
      readingForm({}, { label: "Save", submit: async (reading) => {
        await api(`artifact/${id}/reading/0`, { method: "PUT", json: reading });
        after("Saved. The agent will compare it with the tree.");
      } }))) : null,
    d.readings.map((r) => h("section", { class: "block" },
      h("div", { class: "row between" }, h("h2", {}, d.pages > 1 ? `What it says, pages ${r.page_from}–${r.page_to}` : "What it says"),
        h("span", { class: `tag ${r.checked ? "good" : ""}` }, r.checked ? "Checked by you" : `Read by ${r.reader}, not checked`)),
      h("div", { class: "compare" }, h("div", { class: "original" }, scan(d, r.page_from, r.page_to) || highlighted(r.transcription, [...r.people, ...r.details].map((x) => x.quote))),
        h("section", {}, h("p", { class: "soft" }, "Compare this with the record and fix anything that is wrong."),
          readingForm(r, { label: "This is right", use: async (x) => {
            const { name } = await api(`artifact/${id}/detail/${x.id}`, { method: "POST" });
            after(`Added to ${name}’s page. Undo is in History.`);
          }, submit: async (reading) => {
            await api(`artifact/${id}/reading/${r.id}`, { method: "PUT", json: reading });
            after("Saved. Matches built on this record are being worked out again.");
          } }))),
      ocrReading(d, r),
      r.compared.length ? h("details", { class: "gap" }, h("summary", {}, "Who it was compared with"),
        h("ul", { class: "gap" }, r.compared.map((c) => h("li", {}, `${c.name}: `, c.outcome === "match" ? "a match" : c.detail)))) : null)),
    d.status === "new" ? h("p", { class: "gap soft" }, "Waiting to be read.") : null,
    d.status === "new" && !d.readings.length ? (scan(d) || highlighted(d.text, [])) : null,
    d.readings.some((r) => r.people.length) ? namedPeople(id, true) : null,
    savedFiles(d, id, after),
    people(d),
    h("p", { class: "soft small" }, meta([h("span", {}, "Record ID ", h("code", {}, d.assetId)), d.original_name !== d.title && d.original_name]))];
}

// The record's own file and those kept beside it, such as the scan of a newspaper page, to copy or download.
const KINDS = { "application/pdf": "PDF", "text/plain": "Text", "image/jpeg": "JPEG image", "image/png": "PNG image", "image/tiff": "TIFF image", "image/webp": "WebP image", "image/gif": "GIF image" };
const size = (n) => n < 1e6 ? `${Math.max(1, Math.round(n / 1000))} KB` : `${(n / 1e6).toFixed(1)} MB`;
function savedFiles(d, id, after) {
  const said = d.text || d.readings.map((r) => r.transcription).filter(Boolean).join("\n\n");
  const base = `/api/artifact/${id}/`;
  const item = (name, about, ...actions) => h("li", { class: "row between" }, h("div", {}, name, h("div", { class: "soft small" }, about)), h("div", { class: "row nowrap end" }, actions));
  return h("section", { class: "block" }, h("div", { class: "row between" }, h("h2", {}, "Files"),
    d.more_files ? act("Download the scan", async () => {
      await api(`artifact/${id}/files`, { method: "POST" });
      after("The scan is saved with this record.");
    }, { busy: "Downloading…" }) : null),
  h("ul", { class: "list" },
    item(d.mime === "text/plain" ? "The text that was saved" : "The record", KINDS[d.mime] || d.mime,
      said ? act(d.text ? "Copy" : "Copy what it says", () => copyText(said)) : null, h("a", { class: "button", href: base + "file", download: "" }, "Download")),
    d.attached.map((x) => {
      const href = `${base}files/${x.uid}`;
      return item(x.name, `${KINDS[x.mime] || x.mime}, ${size(x.size)}`,
        x.mime === "text/plain" ? act("Copy", async () => copyText(await (await fetch(href)).text())) : h("a", { class: "button", href: href + "?show=true", target: "_blank", rel: "noopener" }, "Open"),
        h("a", { class: "button", href, download: "" }, "Download"));
    })));
}

// The people an artifact is about. The agent links those it testified for; anyone else can be linked by hand.
function people(d) {
  const found = h("ul", { class: "list" });
  const search = async (q) => {
    const list = q.trim() ? (await api("people?limit=8&q=" + encodeURIComponent(q))).people : [];
    found.replaceChildren(...list.map((p) => h("li", { class: "row between" }, h("span", {}, p.name, " ", h("span", { class: "soft" }, p.life)), act("Link", async () => {
      await api(`artifact/${d.assetId}/person`, { method: "POST", json: { person_id: p.id } });
      redraw();
    }))));
  };
  return h("section", { class: "block" }, h("h2", {}, "Linked to"), d.people.length ? h("ul", { class: "list" }, d.people.map((p) => h("li", { class: "row between" },
    h("a", { href: `#/person/${p.personId}` }, p.name), p.roles.includes("linked") ? act("Unlink", async () => {
      await api(`artifact/${d.assetId}/person/${p.personId}`, { method: "DELETE" });
      redraw();
    }, { class: "link" }) : h("span", { class: "soft small" }, "Linked by what it says")))) : h("p", { class: "soft" }, "Not linked to anyone yet."),
  h("details", { class: "gap" }, h("summary", {}, "Link to someone"), field("Search by name", "q", { type: "search", oninput: (e) => search(e.target.value).catch((x) => toast(x.message)) }), found));
}

const census = (done) => h("section", { class: "sheet" }, h("h2", {}, "Get a 1940 census page"),
  h("p", { class: "soft" }, "Enter where the family is listed and the page is downloaded from the National Archives. The free FamilySearch index gives the enumeration district and sheet number."),
  form({ class: "stack" }, async (el) => {
    await api("artifacts/census", { method: "POST", json: values(el) });
    done("Page added. Check that the sheet number at its top right is the one you wanted.");
  }, h("div", { class: "fields" }, field("State", "state", { required: true, placeholder: "Massachusetts" }),
    field("Enumeration district", "district", { required: true, placeholder: "11-87" }),
    field("Sheet", "sheet", { required: true, placeholder: "5B" })),
  h("button", { type: "submit" }, "Get the page")));

function add(kind) {
  const done = (message) => {
    toast(message);
    if (location.hash.startsWith("#/artifacts/add")) location.hash = "#/artifacts"; // unless the user went elsewhere meanwhile
  };
  return [heading("Add a record", { back: ["#/artifacts", "Records"] }),
    h("div", { class: "steps" },
      kind === "1940" && census(done),
      kind !== "type" && h("section", { class: "sheet" }, h("h2", {}, "Upload photos, scans or PDFs"), form({ class: "stack" }, async (el) => {
        const data = new FormData();
        for (const f of el.elements.files.files) data.append("files", f);
        for (const key of ["source"]) if (el.elements[key].value) data.append(key, el.elements[key].value);
        data.append("mentions_living", el.elements.mentions_living.checked);
        data.append("ai_allowed", !el.elements.keep.checked);
        const result = await api("artifacts", { method: "POST", form: data });
        if (result.problems.length) throw new Error(result.problems.join(" "));
        done(`${plural(result.added.length, "record")} added.`);
      }, h("label", {}, "Files", h("div", {}, h("input", { type: "file", name: "files", multiple: true, required: true, accept: "image/*,.pdf,.txt,.tif,.tiff" }))),
      field("Where they came from", "source", { placeholder: "Family papers, county clerk, 1950 census" }),
      check("Names someone who may be living. Keep it from hosted models.", "mentions_living", false),
      check("Keep it from every model. I will type in what it says. Use this for FamilySearch images.", "keep", false),
      h("button", { type: "submit", class: "main" }, "Upload"))),
      h("section", { class: "sheet" }, h("h2", {}, "Type in what a record says"),
        h("p", { class: "soft" }, "Best for FamilySearch, whose rules bar AI use of its records. Nothing you type here goes to a model. ", h("a", { href: "#/artifacts/paste" }, "Pasting the page"), " is quicker."),
        readingForm({}, { label: "Save record", submit: async (reading, v) => {
          await api("artifacts/typed", { method: "POST", json: { title: v.title, source: v.source, url: v.url, reading } });
          done("Saved. The agent will compare it with the tree.");
        }, extra: h("div", { class: "fields" }, field("Title", "title", { required: true, placeholder: "Death certificate of Thomas Hawthorne" }),
          field("Source", "source", { value: "FamilySearch" }), field("Web address", "url", { type: "url" })) })),
      kind !== "type" && kind !== "1940" && census(done),
      kind !== "type" && h("section", { class: "sheet" }, h("h2", {}, "Add from a public archive"),
        h("p", { class: "soft" }, "Paste the address of an image or PDF at the National Archives, Library of Congress, Internet Archive, JFK Library or Wikimedia."),
        form({ class: "stack" }, async (el) => {
          await api("artifacts/address", { method: "POST", json: values(el) });
          done("Record added.");
        }, h("div", { class: "fields" }, field("Address", "url", { type: "url", required: true, wide: true }), field("Title", "title", { wide: true })),
        h("button", { type: "submit" }, "Add")))) ];
}
