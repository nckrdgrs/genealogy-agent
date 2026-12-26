// Artifacts: every piece of evidence, its deposition, and the people it is linked to.
import { act, api, check, field, form, h, highlighted, outside, plural, scan, toast, values, when } from "./core.js";
import { readingForm } from "./reading.js";
import { paste } from "./paste.js";
import { ocrReading } from "./ocr.js";
import { namedPeople } from "./relatives.js";

const redraw = () => window.dispatchEvent(new Event("redraw"));

const DOC = { new: ["Waiting to be deposed", ""], read: ["Deposed", "good"], failed: ["Could not be deposed", "bad"], manual: ["Needs typing in", "warn"] };

export async function artifacts(view = "all", id, which) {
  if (view === "item") return artifact(id);
  if (view === "add") return add(id);
  if (view === "paste") return paste(id, which);
  const show = ["check", "waiting", "failed"].includes(view) ? view : "all";
  const [docs, dropped] = await Promise.all([api("artifacts?show=" + show), api("inbox")]);
  return [h("div", { class: "row between" }, h("h1", {}, "Artifacts"), h("div", { class: "row" }, h("a", { class: "button", href: "#/artifacts/paste" }, "Paste a link or record"), h("a", { class: "button main", href: "#/artifacts/add" }, "Add artifacts"))),
    h("div", { class: "tabs" }, [["all", "All"], ["check", "To check"], ["waiting", "Waiting to be deposed"], ["failed", "Could not be deposed"]].map(([key, name]) =>
      h("a", { href: "#/artifacts/" + key, "aria-current": key === show ? "page" : null }, name))),
    show === "all" && inbox(dropped),
    docs.length ? h("ul", { class: "list card" }, docs.map((d) => {
      const [text, tone] = DOC[d.status];
      return h("li", { class: "row between" }, h("div", { class: "row nowrap" }, d.mime === "text/plain" ? h("span", { class: "mini thumb-text" }, "Text") : h("img", { class: "mini", src: `/api/artifact/${d.id}/thumbnail`, alt: "", loading: "lazy" }),
        h("div", {}, h("a", { href: `#/artifacts/item/${d.id}` }, d.title),
        h("div", { class: "soft small" }, [d.source, plural(d.people, "person", "people") + " named", `linked to ${d.linked}`, when(d.created_at)].filter(Boolean).join(" · ")))),
      h("span", { class: "row" }, d.kind === "clue" && h("span", { class: "tag warn" }, "Hearsay"), h("span", { class: `tag ${tone}` }, text),
        d.unchecked && d.kind === "record" ? h("span", { class: "tag" }, "Not checked") : null));
    })) : h("p", { class: "soft" }, show === "all" ? "No artifacts yet. Certificates, Bible pages, letters and census pages are the best place to start." : "None.")];
}

// What became of the files in the inbox folder. Problems are always in sight; the rest unfolds.
function inbox(files) {
  const problems = files.filter((f) => f.state === "problem"), waiting = files.filter((f) => f.state === "waiting");
  const added = files.filter((f) => f.state === "added");
  if (!files.length) return h("p", { class: "soft small" }, "You can also drop files into the inbox folder. They are added here by themselves.");
  return h("section", { class: "card" }, h("h2", {}, "Inbox folder"),
    problems.length ? h("ul", { class: "list" }, problems.map((f) => h("li", {}, h("span", { class: "tag bad" }, "Not added"), " ", f.name, h("div", { class: "soft small" }, f.problem)))) : null,
    waiting.length ? h("p", { class: "soft" }, `${plural(waiting.length, "file")} arriving.`) : null,
    added.length ? h("details", {}, h("summary", {}, `${plural(added.length, "file")} added`), h("ul", { class: "list" }, added.map((f) => h("li", { class: "row between" },
      f.status === "deleted" ? h("span", {}, f.name) : h("a", { href: `#/artifacts/item/${f.artifact_id}` }, f.name),
      f.status === "deleted" ? h("span", { class: "tag" }, "No longer in the app") : h("span", { class: `tag ${DOC[f.status][1]}` }, DOC[f.status][0]))))) : null);
}

async function artifact(id) {
  const d = await api("artifact/" + id);
  const after = (message) => { toast(message); redraw(); };
  const manual = !d.readings.length && d.status !== "new";
  return [h("p", {}, h("a", { href: "#/artifacts" }, "Back to artifacts")), h("h1", {}, d.title),
    h("p", { class: "soft" }, [d.source, d.kind === "clue" ? "Hearsay, not proof" : "", d.pages > 1 ? `${d.pages} pages, ${d.pages_read} deposed` : "",
      d.ai_allowed ? "" : "Kept away from models"].filter(Boolean).join(" · "), " ", outside(d.url, "Open the source")),
    h("p", { class: "soft small" }, "assetId ", h("code", {}, d.assetId), d.original_name !== d.title && ` · ${d.original_name}`),
    d.error && h("p", { class: "note" }, d.error),
    people(d),
    d.readings.some((r) => r.people.length) ? namedPeople(d.id, true) : null,
    h("div", { class: "row" }, d.ai_allowed ? act(d.readings.length ? "Depose it again" : "Depose it now", async () => {
      if (d.readings.length && !confirm("This discards the current deposition, including your corrections. Continue?")) return;
      await api(`artifact/${id}/read`, { method: "POST" });
      after("The agent will depose it shortly.");
    }) : null, act("Delete", async () => {
      if (!confirm("Delete this artifact? Anything it alone supports is removed from the tree unless you approved it. This cannot be undone. Backups made before now still hold a copy.")) return;
      await api("artifact/" + id, { method: "DELETE" });
      location.hash = "#/artifacts";
    }, { class: "danger" })),
    manual ? h("div", { class: "compare gap" }, scan(d) || highlighted(d.text, []), h("section", { class: "card" }, h("h2", {}, "Type in what it says"),
      readingForm({}, { label: "Save", submit: async (reading) => {
        await api(`artifact/${id}/reading/0`, { method: "PUT", json: reading });
        after("Saved. The agent will compare it with the tree.");
      } }))) : null,
    d.readings.map((r) => h("div", { class: "gap" },
      h("div", { class: "row between" }, h("h2", {}, d.pages > 1 ? `Deposition, pages ${r.page_from}–${r.page_to}` : "Deposition"),
        h("span", { class: `tag ${r.checked ? "good" : ""}` }, r.checked ? "Checked by you" : `Taken by ${r.reader}, not checked`)),
      h("div", { class: "compare" }, scan(d, r.page_from, r.page_to) || highlighted(r.transcription, r.people.map((p) => p.quote)),
        h("section", { class: "card" }, h("p", { class: "soft" }, "Compare this with the record and fix anything that is wrong."),
          readingForm(r, { label: "This is right", submit: async (reading) => {
            await api(`artifact/${id}/reading/${r.id}`, { method: "PUT", json: reading });
            after("Saved. Matches built on this record are being worked out again.");
          } }))),
      ocrReading(d, r),
      r.compared.length ? h("details", { class: "card gap" }, h("summary", {}, "Who it was compared with"),
        h("ul", { class: "gap" }, r.compared.map((c) => h("li", {}, `${c.name}: `, c.outcome === "match" ? "testified" : c.detail)))) : null)),
    d.status === "new" ? h("p", { class: "gap soft" }, "Waiting to be deposed.") : null,
    d.status === "new" && !d.readings.length ? (scan(d) || highlighted(d.text, [])) : null];
}

// The people an artifact is about. The agent links those it testified for; anyone else can be linked by hand.
function people(d) {
  const found = h("ul", { class: "list" });
  const search = async (q) => {
    const list = q.trim() ? (await api("people?limit=8&q=" + encodeURIComponent(q))).people : [];
    found.replaceChildren(...list.map((p) => h("li", { class: "row between" }, h("span", {}, p.name, " ", h("span", { class: "soft" }, p.life)), act("Link", async () => {
      await api(`artifact/${d.id}/person`, { method: "POST", json: { person_id: p.id } });
      redraw();
    }))));
  };
  return h("section", { class: "card" }, h("h2", {}, "People"), d.people.length ? h("ul", { class: "list" }, d.people.map((p) => h("li", { class: "row between" },
    h("a", { href: `#/person/${p.personId}` }, p.name), p.roles.includes("linked") ? act("Unlink", async () => {
      await api(`artifact/${d.id}/person/${p.id}`, { method: "DELETE" });
      redraw();
    }, { class: "link" }) : h("span", { class: "soft small" }, "Linked by its testimony")))) : h("p", { class: "soft" }, "Not linked to anyone yet."),
  h("details", { class: "gap" }, h("summary", {}, "Link to someone"), field("Search by name", "q", { type: "search", oninput: (e) => search(e.target.value).catch((x) => toast(x.message)) }), found));
}

const census = (done) => h("section", { class: "card" }, h("h2", {}, "Get a 1940 census page"),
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
  return [h("p", {}, h("a", { href: "#/artifacts" }, "Back to artifacts")), h("h1", {}, "Add artifacts"),
    h("div", { class: "steps" },
      kind === "1940" && census(done),
      kind !== "type" && h("section", { class: "card" }, h("h2", {}, "Upload photos, scans or PDFs"), form({ class: "stack" }, async (el) => {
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
      h("section", { class: "card" }, h("h2", {}, "Type in what a record says"),
        h("p", { class: "soft" }, "Best for FamilySearch, whose rules bar AI use of its records. Nothing you type here goes to a model. ", h("a", { href: "#/artifacts/paste" }, "Pasting the page"), " is quicker."),
        readingForm({}, { label: "Save record", submit: async (reading, v) => {
          await api("artifacts/typed", { method: "POST", json: { title: v.title, source: v.source, url: v.url, reading } });
          done("Saved. The agent will compare it with the tree.");
        }, extra: h("div", { class: "fields" }, field("Title", "title", { required: true, placeholder: "Death certificate of Thomas Hawthorne" }),
          field("Source", "source", { value: "FamilySearch" }), field("Web address", "url", { type: "url" })) })),
      kind !== "type" && kind !== "1940" && census(done),
      kind !== "type" && h("section", { class: "card" }, h("h2", {}, "Add from a public archive"),
        h("p", { class: "soft" }, "Paste the address of an image or PDF at the National Archives, Library of Congress, Internet Archive, JFK Library or Wikimedia."),
        form({ class: "stack" }, async (el) => {
          await api("artifacts/address", { method: "POST", json: values(el) });
          done("Record added.");
        }, h("div", { class: "fields" }, field("Address", "url", { type: "url", required: true, wide: true }), field("Title", "title", { wide: true })),
        h("button", { type: "submit" }, "Add")))) ];
}
