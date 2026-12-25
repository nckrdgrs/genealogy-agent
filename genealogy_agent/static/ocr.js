// OCR: the switch and its model in Settings, and what it read on an artifact.
import { act, api, check, field, h, plural, toast } from "./core.js";

const gigabytes = (n) => `${(n / 1e9).toFixed(1)} GB`;

export function ocrSection(s, first) {
  const body = h("div", {});
  const status = h("div", { class: "gap", "aria-live": "polite" });
  let now = first, picked = first.model, polling = false;

  const send = async (json) => { now = await api("ocr", { method: "POST", json }); picked = now.model; draw(); };
  const words = () => {
    const m = now.models.find((x) => x.id === now.model);
    return {
      off: "", choose: "Choose a model below. Nothing is downloaded until you do.", starting: "Starting…",
      downloading: `Downloading ${m?.name}: ${gigabytes(now.done)} of ${gigabytes(now.total)}. You can leave this page.`,
      reading: `Reading ${now.reading}. ${plural(now.waiting, "deposition")} waiting.`,
      ready: now.waiting ? `Ready. ${plural(now.waiting, "deposition")} waiting.` : "Ready. Every image that has a deposition and is not checked has been read.",
      error: now.error,
    }[now.state];
  };
  const report = () => status.replaceChildren(...[
    words() && h("p", { class: now.state === "error" ? "error" : "soft" }, words()),
    now.state === "downloading" && h("progress", { class: "bar", max: now.total, value: now.done, "aria-label": "Download" }),
    now.state === "error" && act("Try again", () => send({})),
  ].filter(Boolean));
  const watch = () => {
    if (polling || now.state === "off" || now.state === "choose") return;
    polling = true;
    setTimeout(async () => {
      polling = false;
      if (!body.isConnected) return;
      const before = now.state;
      try { now = await api("ocr"); } catch (error) { toast(error.message); return; }
      if (before === now.state) report(); else draw();
      watch();
    }, now.state === "downloading" || now.state === "starting" ? 1500 : 5000);
  };

  // What the picked model is, what it costs to get, and the button that gets it.
  const choice = () => {
    const m = now.models.find((x) => x.id === picked);
    const using = picked === now.model;
    if (!picked) return [];
    if (!m) return using ? [] : [h("p", { class: "soft" }, "Nothing is downloaded. The privacy and spending rules of its endpoint apply."), act("Use this model", () => send({ model: picked }), { class: "main" })];
    const agree = m.terms && !using ? check(`I accept the license. ${m.terms}`, "accept", false) : null;
    return [h("p", {}, m.about), h("p", { class: "soft" }, `${gigabytes(m.size)} to download, about ${m.memory} of memory while it reads. License: `,
      h("a", { href: m.license_url, target: "_blank", rel: "noopener noreferrer" }, m.license), using && m.terms ? `. ${m.terms}` : "."),
    agree, using ? null : act(m.downloaded ? "Use this model" : "Download and use", () => send({ model: m.id, accept: Boolean(agree?.querySelector("input").checked) }), { class: "main" })];
  };
  const draw = () => {
    const own = s.endpoints.flatMap((e) => e.models.map((m) => [`${e.id}/${m.name}`, `${m.name} (${e.name})`]));
    const details = h("div", { class: "stack gap" }, choice());
    const spare = now.models.filter((m) => m.held && !(now.on && m.id === now.model));
    body.replaceChildren(...[
      now.fixed.ocr ? h("p", { class: "soft" }, `OCR is ${now.on ? "on" : "off"}. Set by ${now.fixed.ocr} in .env.`)
        : check("Read record images with OCR as well", "ocr", now.on, async (event) => {
          try { await send({ on: event.target.checked }); } catch (error) { event.target.checked = now.on; toast(error.message); }
        }),
      now.on && h("div", { class: "fields" }, field("OCR model", "ocr_model", { value: picked, wide: true, disabled: Boolean(now.fixed.ocr_model),
        hint: now.fixed.ocr_model ? `Set by ${now.fixed.ocr_model} in .env.` : "",
        options: [["", "Choose a model"], ...now.models.map((m) => [m.id, `${m.name}, ${m.downloaded ? "downloaded" : `${gigabytes(m.size)} download`}`]), ...own],
        onchange: (event) => { picked = event.target.value; details.replaceChildren(...choice().filter(Boolean)); } })),
      now.on && details, status,
      spare.length && h("ul", { class: "list gap" }, spare.map((m) => h("li", { class: "row between" }, h("span", {}, `${m.name} is on disk but not in use`),
        act("Delete its files", async () => { now = await api("ocr/" + m.id, { method: "DELETE" }); draw(); })))),
    ].filter(Boolean));
    report();
    watch();
  };
  draw();
  return h("section", { class: "card" }, h("h2", {}, "OCR"),
    h("p", {}, "A second reader for scans and photos. An OCR model copies the text by itself, and the app points out where it differs from the deposition."),
    h("p", { class: "soft" }, "Without a graphics card a census page can take a quarter of an hour or more. Research carries on meanwhile. A model on your own endpoint, such as Ollama, can use your graphics card."), body);
}

export function ocrReading(d, r) {
  if (!r.ocr_by && !r.ocr_error) return null;
  const again = act("Read it with OCR again", async () => {
    await api(`artifact/${d.id}/ocr`, { method: "POST" });
    toast("OCR will read it again when it is on and gets to it.");
    window.dispatchEvent(new Event("redraw"));
  });
  if (r.ocr_error) return h("p", { class: "note gap" }, `OCR could not read this: ${r.ocr_error} `, again);
  return h("details", { class: "card gap" }, h("summary", {}, `What OCR read, by ${r.ocr_by}`),
    h("p", { class: "soft gap" }, "OCR makes mistakes too, so a difference means one of the two is wrong. The scan decides."),
    r.ocr_text ? h("pre", { class: "ocr-text" }, r.ocr_text) : h("p", {}, "It found no text."), again);
}
