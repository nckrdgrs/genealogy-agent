import { act, api, check, field, form, h, highlighted, outside, plural, scan, strength, toast, values, when } from "./core.js";
import { readingForm } from "./reading.js";

const redraw = () => window.dispatchEvent(new Event("redraw"));
const full = (p) => p && `${p.given} ${p.surname}`.trim();
const VERDICT = { yes: ["Second check agrees", "good"], unsure: ["Second check is unsure", "warn"], "not asked": ["No second check", ""] };

export async function review(id) {
  const status = ["approved", "denied"].includes(id) ? id : "pending";
  const list = await api("proposals?status=" + status);
  const chosen = Number(id) || list[0]?.id;
  const tabs = h("div", { class: "tabs" }, [["pending", "To decide"], ["approved", "Approved"], ["denied", "Denied"]].map(([key, name]) =>
    h("a", { href: key === "pending" ? "#/review" : "#/review/" + key, "aria-current": key === status ? "page" : null }, name)));
  if (!chosen) {
    return [h("h1", {}, "Review"), tabs, h("p", { class: "soft" }, status === "pending"
      ? "Nothing to decide yet. When a record names a missing parent, the link appears here with its proof."
      : "None yet.")];
  }
  return [h("h1", {}, "Review"), tabs, h("div", { class: "review" },
    h("nav", { "aria-label": "Proposed links" }, list.map((p) => h("button", {
      class: "pick", "aria-current": String(p.id === chosen), onclick: () => { location.hash = `#/review/${p.id}`; },
    }, h("span", { class: "soft small" }, `Parents of ${p.child}`), h("div", { class: "name" }, p.names),
    strength(p.strength), " ", h("span", { class: "soft small" }, plural(p.records, "record"))))),
    await proposal(chosen))];
}

async function proposal(id) {
  const p = await api("proposal/" + id);
  const clue = p.evidence.every((e) => e.document.kind === "clue");
  return h("div", {},
    h("section", { class: "card" },
      h("p", { class: "soft" }, "Parents of ", h("a", { href: `#/person/${p.child_id}` }, full(p.child))),
      h("h2", {}, [full({ given: p.father_given, surname: p.father_surname }), full({ given: p.mother_given, surname: p.mother_surname })].filter(Boolean).join(" and ")),
      h("p", {}, strength(p.strength), " ", h("span", { class: "tag" }, p.status === "pending" ? (p.placed ? "In the tree as proposed" : "Not in the tree") : p.status)),
      p.note && h("p", { class: "note" }, p.note), p.conflicts.map((c) => h("p", { class: "note" }, c)),
      h("p", {}, p.argument),
      p.mother_given && !p.mother_surname && h("p", { class: "soft" }, "The mother’s maiden name is not known yet."),
      p.ruled_out.length ? h("details", {}, h("summary", {}, `${plural(p.ruled_out.length, "other match", "other matches")} ruled out`),
        h("ul", { class: "gap" }, p.ruled_out.map((x) => h("li", {}, x)))) : null),
    p.evidence.map(evidence),
    p.status === "pending" ? decide(p, clue) : p.decided_at && h("p", { class: "soft" }, `Decided ${when(p.decided_at)}. You can undo this in the research trail.`));
}

function evidence(e) {
  const [verdict, tone] = VERDICT[e.verdict] || [e.verdict, ""];
  const d = e.document;
  const image = scan(d, e.reading.page_from, e.reading.page_to);
  const words = highlighted(e.reading.transcription, [e.child, e.father, e.mother].filter(Boolean).flatMap((p) => [p.quote, p.relation]));
  return h("section", { class: "card" },
    h("div", { class: "row between" }, h("h3", {}, h("a", { href: `#/records/doc/${d.id}` }, d.title)),
      h("span", { class: "row" }, d.kind === "clue" && h("span", { class: "tag warn" }, "Clue, not proof"),
        d.kind !== "clue" && h("span", { class: `tag ${tone}` }, verdict),
        h("span", { class: "tag" }, e.reading.checked ? "Reading checked" : "Reading not checked"))),
    h("p", { class: "soft small" }, [d.source, e.reading.record_type, e.reading.record_date, e.reading.record_place].filter(Boolean).join(" · "), " ", outside(d.url, "Open the source")),
    h("div", { class: image ? "compare" : "" }, image, h("div", {}, words)),
    h("div", { class: "columns gap" },
      h("div", {}, h("h3", {}, "Why it may be the same person"), h("ul", {}, e.supports.map((s) => h("li", {}, s)))),
      h("div", {}, h("h3", {}, "What counts against it"), e.against.length ? h("ul", {}, e.against.map((s) => h("li", {}, s))) : h("p", { class: "soft" }, "Nothing found."))),
    !e.stated && h("p", { class: "note" }, "The record does not state the relationship outright. It is inferred from the household."),
    e.opinion && h("p", {}, e.opinion),
    [["Child", e.child], ["Father", e.father], ["Mother", e.mother]].flatMap(([label, p]) =>
      (p?.flags || []).map((f) => h("p", { class: "note small" }, `${label}: ${f}`))));
}

function decide(p, clue) {
  const reason = field("Reason, if you want to keep one", "reason");
  return form({ class: "decide stack" }, async (el) => {
    const { replace = false, reason: _, ...corrections } = values(el);
    await api(`proposal/${p.id}/approve`, { method: "POST", json: { corrections, replace } });
    toast("Approved. Undo is in the research trail.");
    location.hash = "#/review";
    redraw();
  }, h("h3", {}, "Your decision"),
  clue && h("p", { class: "soft" }, "This rests only on clues. If you approve it, the parents join the tree but stay marked unproven, and the agent keeps looking for records."),
  h("div", { class: "fields" }, [["father_given", "Father’s first names"], ["father_surname", "Father’s surname"], ["mother_given", "Mother’s first names"], ["mother_surname", "Mother’s maiden name"]]
    .map(([name, label]) => field(label, name, { value: p[name] }))),
  p.replaces && check("Replace the parent already in the tree", "replace", false),
  reason,
  h("div", { class: "row" }, h("button", { type: "submit", class: "main" }, "Approve"),
    act("Deny", async () => {
      await api(`proposal/${p.id}/deny`, { method: "POST", json: { reason: reason.querySelector("input").value } });
      toast("Denied and remembered. Undo is in the research trail.");
      location.hash = "#/review";
      redraw();
    }, { class: "danger" })));
}

// Records ----------------------------------------------------------------------------------

const DOC = { new: ["Waiting to be read", ""], read: ["Read", "good"], failed: ["Could not be read", "bad"], manual: ["Needs typing in", "warn"] };

export async function records(view = "all", id) {
  if (view === "doc") return record(id);
  if (view === "add") return add(id);
  const show = ["check", "waiting", "failed"].includes(view) ? view : "all";
  const docs = await api("documents?show=" + show);
  return [h("div", { class: "row between" }, h("h1", {}, "Records"), h("a", { class: "button main", href: "#/records/add" }, "Add records")),
    h("div", { class: "tabs" }, [["all", "All"], ["check", "To check"], ["waiting", "Waiting to be read"], ["failed", "Could not be read"]].map(([key, name]) =>
      h("a", { href: "#/records/" + key, "aria-current": key === show ? "page" : null }, name))),
    docs.length ? h("ul", { class: "list card" }, docs.map((d) => {
      const [text, tone] = DOC[d.status];
      return h("li", { class: "row between" }, h("div", {}, h("a", { href: `#/records/doc/${d.id}` }, d.title),
        h("div", { class: "soft small" }, [d.source, plural(d.people, "person", "people") + " named", when(d.created_at)].filter(Boolean).join(" · "))),
      h("span", { class: "row" }, d.kind === "clue" && h("span", { class: "tag warn" }, "Clue"), h("span", { class: `tag ${tone}` }, text),
        d.unchecked && d.kind === "record" ? h("span", { class: "tag" }, "Not checked") : null));
    })) : h("p", { class: "soft" }, show === "all" ? "No records yet. Certificates, Bible pages, letters and census pages are the best place to start." : "None.")];
}

async function record(id) {
  const d = await api("document/" + id);
  const after = (message) => { toast(message); redraw(); };
  const manual = !d.readings.length && d.status !== "new";
  return [h("p", {}, h("a", { href: "#/records" }, "Back to records")), h("h1", {}, d.title),
    h("p", { class: "soft" }, [d.source, d.kind === "clue" ? "Clue, not proof" : "", d.pages > 1 ? `${d.pages} pages, ${d.pages_read} read` : "",
      d.ai_allowed ? "" : "Kept away from models"].filter(Boolean).join(" · "), " ", outside(d.url, "Open the source")),
    d.error && h("p", { class: "note" }, d.error),
    h("div", { class: "row" }, d.ai_allowed ? act(d.readings.length ? "Read it again" : "Read it now", async () => {
      if (d.readings.length && !confirm("This discards the current reading, including your corrections. Continue?")) return;
      await api(`document/${id}/read`, { method: "POST" });
      after("The agent will read it shortly.");
    }) : null, act("Delete", async () => {
      if (!confirm("Delete this record? Anything it alone supports is removed from the tree unless you approved it. This cannot be undone.")) return;
      await api("document/" + id, { method: "DELETE" });
      location.hash = "#/records";
    }, { class: "danger" })),
    manual ? h("div", { class: "compare gap" }, scan(d) || highlighted(d.text, []), h("section", { class: "card" }, h("h2", {}, "Type in what it says"),
      readingForm({}, { label: "Save", submit: async (reading) => {
        await api(`document/${id}/reading/0`, { method: "PUT", json: reading });
        after("Saved. The agent will compare it with the tree.");
      } }))) : null,
    d.readings.map((r) => h("div", { class: "gap" },
      h("div", { class: "row between" }, h("h2", {}, d.pages > 1 ? `Pages ${r.page_from}–${r.page_to}` : "Reading"),
        h("span", { class: `tag ${r.checked ? "good" : ""}` }, r.checked ? "Checked by you" : `Read by ${r.reader}, not checked`)),
      h("div", { class: "compare" }, scan(d, r.page_from, r.page_to) || highlighted(r.transcription, r.people.map((p) => p.quote)),
        h("section", { class: "card" }, h("p", { class: "soft" }, "Compare this with the record and fix anything that is wrong."),
          readingForm(r, { label: "This is right", submit: async (reading) => {
            await api(`document/${id}/reading/${r.id}`, { method: "PUT", json: reading });
            after("Saved. Matches built on this record are being worked out again.");
          } }))),
      r.compared.length ? h("details", { class: "card gap" }, h("summary", {}, "How it was compared with the tree"),
        h("ul", { class: "gap" }, r.compared.map((c) => h("li", {}, `${c.name}: `, c.outcome === "match" ? "matches" : c.detail)))) : null)),
    d.status === "new" ? h("p", { class: "gap soft" }, "Waiting to be read.") : null,
    d.status === "new" && !d.readings.length ? (scan(d) || highlighted(d.text, [])) : null];
}

const census = (done) => h("section", { class: "card" }, h("h2", {}, "Get a 1940 census page"),
  h("p", { class: "soft" }, "Enter where the family is listed and the page is downloaded from the National Archives. The free FamilySearch index gives the enumeration district and sheet number."),
  form({ class: "stack" }, async (el) => {
    await api("documents/census", { method: "POST", json: values(el) });
    done("Page added. Check that the sheet number at its top right is the one you wanted.");
  }, h("div", { class: "fields" }, field("State", "state", { required: true, placeholder: "Massachusetts" }),
    field("Enumeration district", "district", { required: true, placeholder: "11-87" }),
    field("Sheet", "sheet", { required: true, placeholder: "5B" })),
  h("button", { type: "submit" }, "Get the page")));

function add(kind) {
  const done = (message) => {
    toast(message);
    if (location.hash.startsWith("#/records/add")) location.hash = "#/records"; // unless the user went elsewhere meanwhile
  };
  return [h("p", {}, h("a", { href: "#/records" }, "Back to records")), h("h1", {}, "Add records"),
    h("div", { class: "steps" },
      kind === "1940" && census(done),
      kind !== "type" && h("section", { class: "card" }, h("h2", {}, "Upload photos, scans or PDFs"), form({ class: "stack" }, async (el) => {
        const data = new FormData();
        for (const f of el.elements.files.files) data.append("files", f);
        for (const key of ["source"]) if (el.elements[key].value) data.append(key, el.elements[key].value);
        data.append("mentions_living", el.elements.mentions_living.checked);
        data.append("ai_allowed", !el.elements.keep.checked);
        const result = await api("documents", { method: "POST", form: data });
        if (result.problems.length) throw new Error(result.problems.join(" "));
        done(`${plural(result.added.length, "record")} added.`);
      }, h("label", {}, "Files", h("div", {}, h("input", { type: "file", name: "files", multiple: true, required: true, accept: "image/*,.pdf,.txt,.tif,.tiff" }))),
      field("Where they came from", "source", { placeholder: "Family papers, county clerk, 1950 census" }),
      check("Names someone who may be living. Keep it from hosted models.", "mentions_living", false),
      check("Keep it from every model. I will type in what it says. Use this for FamilySearch images.", "keep", false),
      h("button", { type: "submit", class: "main" }, "Upload"))),
      h("section", { class: "card" }, h("h2", {}, "Type in what a record says"),
        h("p", { class: "soft" }, "Best for FamilySearch, whose rules bar AI use of its records. Nothing you type here goes to a model."),
        readingForm({}, { label: "Save record", submit: async (reading, v) => {
          await api("documents/typed", { method: "POST", json: { title: v.title, source: v.source, url: v.url, reading } });
          done("Saved. The agent will compare it with the tree.");
        }, extra: h("div", { class: "fields" }, field("Title", "title", { required: true, placeholder: "Death certificate of Thomas Hawthorne" }),
          field("Source", "source", { value: "FamilySearch" }), field("Web address", "url", { type: "url" })) })),
      kind !== "type" && kind !== "1940" && census(done),
      kind !== "type" && h("section", { class: "card" }, h("h2", {}, "Add from a public archive"),
        h("p", { class: "soft" }, "Paste the address of an image or PDF at the National Archives, Library of Congress, Internet Archive, JFK Library or Wikimedia."),
        form({ class: "stack" }, async (el) => {
          await api("documents/address", { method: "POST", json: values(el) });
          done("Record added.");
        }, h("div", { class: "fields" }, field("Address", "url", { type: "url", required: true, wide: true }), field("Title", "title", { wide: true })),
        h("button", { type: "submit" }, "Add")))) ];
}
