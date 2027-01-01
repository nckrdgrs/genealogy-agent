// Model endpoints, the models enabled on each, and which model does which job.
import { act, api, check, field, form, h, heading, toast, values, VERDICTS } from "./core.js";
import { icon } from "./icons.js";

const PRESETS = {
  ollama: { name: "Ollama", provider: "openai", base_url: "http://host.docker.internal:11434/v1", hosted: false },
  openai: { name: "OpenAI", provider: "openai", base_url: "https://api.openai.com/v1", hosted: true },
  anthropic: { name: "Anthropic", provider: "anthropic", base_url: "", hosted: true },
  other: { name: "My endpoint", provider: "openai", base_url: "http://", hosted: false },
};
const JOBS = [["reading_endpoint", "Reads records", "reads records"], ["reasoning_endpoint", "Double-checks matches", "double-checks matches"], ["judge_endpoint", "Decides the answer", "decides the answer"]];
// Models that step in when the one for a job is down, has spent its share, or may not see private records.
const BACKUPS = [["reading_backup", "Reads records instead"], ["reasoning_backup", "Double-checks instead"], ["judge_backup", "Decides instead"]];
const SMALL = [["small_endpoint", "Does the easy work"]];
const SORT = [["sorting_endpoint", "Sorts search results"]];
const SECOND = [["second_judge_endpoint", "Gives a second opinion"]];
const said = (verdict) => (VERDICTS[verdict]?.[0] || verdict).toLowerCase();
let openNext = ""; // the endpoint just added, whose list of models opens by itself

export function modelSection(data, setting, save) {
  let { settings: s, judging } = data;
  const result = h("div", {});
  const jobs = h("div", {});
  let sight = {}; // model: whether it accepts images, where that is known
  const enabled = {}; // endpoint id: the box listing its enabled models
  const at = (e, m, what) => `endpoint/${e.id}/${what}?model=${encodeURIComponent(m.name)}`;

  const refresh = async () => {
    ({ settings: s, judging } = await api("settings"));
    draw();
    look();
  };
  const look = () => api("sight").then((found) => {
    const news = JSON.stringify(found) !== JSON.stringify(sight) && [found, sight].some((x) => Object.values(x).includes(false));
    sight = found;
    if (news) draw(); // only then, because drawing closes what is open
  }, () => {});
  const draw = () => {
    for (const e of s.endpoints) enabled[e.id]?.replaceChildren(...models(e));
    jobs.replaceChildren(...chooseJobs());
  };
  const change = async (e, json) => { await api(`endpoint/${e.id}/model`, { method: "PUT", json }); await refresh(); };

  // Ten rulings can take a local model many minutes, so the test runs in the app and this only asks how far it is.
  const showJudging = async (e, m) => {
    const t = await api(at(e, m, "judge-test"));
    const r = t.result;
    if (t.running) {
      result.replaceChildren(h("p", { class: "soft" }, `${m.name} is deciding made-up questions: ${t.done} of ${t.total} done. You can leave this page.`));
      setTimeout(() => { if (result.isConnected) showJudging(e, m).catch((x) => toast(x.message)); }, 3000);
      return;
    }
    if (t.error) result.replaceChildren(h("p", { class: "error" }, t.error));
    else if (r) {
      result.replaceChildren(h("div", { class: "sheet" }, h("h3", {}, `${m.name}: ${r.passed} of ${r.total} answers were right`), h("p", { class: r.good ? "" : "note" }, r.summary),
        h("ul", {}, r.checks.map((c) => h("li", {}, `${c.ok ? "Right" : "Wrong"}: ${c.label}. Answered “${said(c.ruled)}”${c.ok ? "" : `, should be “${c.expected.split(" or ").map(said).join(" or ")}”`}.`)))));
    }
    await refresh();
  };
  const testReading = async (e, m) => {
    result.replaceChildren(h("p", { class: "soft" }, "Reading two made-up records. A local model can take several minutes."));
    try {
      const r = await api(at(e, m, "test"), { method: "POST" });
      result.replaceChildren(h("div", { class: "sheet" }, h("h3", {}, `${m.name}: ${r.passed} of ${r.total} checks passed`), h("p", {}, r.summary),
        h("ul", {}, r.checks.map((c) => h("li", {}, `${c.ok ? "Passed" : "Failed"}: ${c.label}`)))));
    } catch (error) { result.replaceChildren(h("p", { class: "error" }, error.message)); }
  };
  const judged = ({ running, result: r }) => running ? h("span", { class: "tag" }, "Test of deciding running")
    : r && h("span", { class: `tag ${r.stale ? "" : r.good ? "good" : "bad"}` }, r.stale ? "Test of deciding out of date" : `Deciding ${r.passed} of ${r.total}`);

  const models = (e) => e.models.length ? [h("ul", { class: "list" }, e.models.map((m) => {
    const ref = `${e.id}/${m.name}`, test = judging[ref];
    const does = JOBS.filter(([job]) => (s[job] || (job === "judge_endpoint" ? s.reasoning_endpoint : "")) === ref).map((j) => j[2]);
    if (BACKUPS.some(([job]) => s[job] === ref)) does.push("steps in for another");
    if (s.small_endpoint === ref) does.push("does the easy work");
    if (s.sorting_endpoint === ref) does.push("sorts search results");
    if (s.second_judge_endpoint === ref) does.push("gives a second opinion");
    const blind = sight[ref] === false, reads = ["reading_endpoint", "reading_backup", "ocr_model"].some((job) => s[job] === ref);
    const unpriced = e.hosted && s.monthly_limit && !m.price_in && !m.price_out;
    return h("li", {}, h("div", { class: "row between" }, h("div", {}, h("span", { class: "name" }, m.name), " ", judged(test), unpriced && h("span", { class: "tag warn" }, "Needs prices"),
      blind && h("span", { class: `tag ${reads ? "bad" : ""}` }, "Text only"),
      h("div", { class: "soft small" }, does.length ? does.join(", ").replace(/^./, (c) => c.toUpperCase()) : "No job yet"),
      blind && reads && h("p", { class: "note" }, "This model does not accept images, so it cannot read scans or photos. Choose another for that job.")),
    h("span", { class: "row" }, act("Test reading", () => testReading(e, m), { busy: "Testing…" }),
      act("Test deciding", async () => { await api(at(e, m, "judge-test"), { method: "POST" }); await showJudging(e, m); }, { busy: "Starting…" }),
      test.running || test.result || test.error ? act("Last test of deciding", () => showJudging(e, m)) : null,
      e.id === "env" ? null : act("Turn off", () => change(e, { name: m.name, enabled: false })))),
    e.id === "env" ? null : h("details", { class: "small" }, h("summary", {}, "Prices and longest answer"),
      unpriced && h("p", { class: "note" }, "Hosted models need prices while there is a monthly limit, so this one cannot be used yet."),
      form({ class: "stack gap" }, async (el) => {
        const v = values(el);
        await change(e, { name: m.name, price_in: Number(v.price_in), price_out: Number(v.price_out), max_tokens: Number(v.max_tokens) });
        toast("Saved.");
      }, h("div", { class: "fields" }, field("Price per million tokens in, US dollars", "price_in", { type: "number", min: 0, step: "any", value: m.price_in }),
        field("Price per million tokens out, US dollars", "price_out", { type: "number", min: 0, step: "any", value: m.price_out }),
        field("Longest answer, in tokens", "max_tokens", { type: "number", min: 256, max: 128000, value: m.max_tokens })), h("button", { type: "submit" }, "Save"))));
  }))] : [h("p", { class: "note" }, "No model is enabled here yet. Choose one from the list.")];

  // The models an endpoint says it offers. Choosing one enables it. One that is not listed can be typed in.
  const picker = (e) => {
    const find = h("input", { type: "search", "aria-label": `Find a model on ${e.name}`, placeholder: "Find a model, or type its name", autocomplete: "off" });
    const options = h("div", { class: "options" });
    const panel = h("div", { class: "dropdown-panel hide" }, find, options);
    const button = h("button", { type: "button", "aria-expanded": "false", onclick: () => toggle(panel.classList.contains("hide")) }, "Choose models", icon("down"));
    const box = h("div", { class: "dropdown", onkeydown: (event) => { if (event.key === "Escape") { toggle(false); button.focus(); } } }, button, panel);
    const outside = (event) => { if (!box.contains(event.target)) toggle(false); };
    let offered = null, problem = "";
    const mine = () => s.endpoints.find((x) => x.id === e.id)?.models || [];
    const option = (name, prices = {}) => check(name, name, mine().some((m) => m.name === name), async (event) => {
      const tick = event.target, on = tick.checked;
      tick.disabled = true;
      try {
        await change(e, { name, enabled: on, ...(on && (prices.price_in || prices.price_out) ? { price_in: prices.price_in, price_out: prices.price_out } : {}) });
        toast(on ? `${name} is enabled. Give it a job below.` : `${name} is turned off.`);
      } catch (error) { tick.checked = !on; toast(error.message); }
      tick.disabled = false;
      if (document.activeElement === document.body) tick.focus(); // disabling it took the focus away
      if (!(offered || []).some((m) => m.name === name)) list();
    });
    const list = () => {
      const q = find.value.trim();
      const known = [...(offered || []), ...mine().filter((m) => !(offered || []).some((o) => o.name === m.name)).map((m) => ({ name: m.name }))];
      const shown = known.filter((m) => m.name.toLowerCase().includes(q.toLowerCase()));
      options.replaceChildren(...[
        problem && h("p", { class: "soft small" }, `${problem} You can still type a model’s name above.`),
        !offered && !problem && h("p", { class: "soft small" }, `Asking ${e.name} what it offers…`),
        offered && !offered.length > 0 && h("p", { class: "soft small" }, `${e.name} says it has no models yet.`),
        ...shown.map((m) => option(m.name, m)),
        q && !known.some((m) => m.name === q) && act(`Enable “${q}”`, async () => { await change(e, { name: q }); find.value = ""; toast(`${q} is enabled. Give it a job below.`); list(); }, { class: "link" }),
      ].filter(Boolean));
    };
    const toggle = (open) => {
      panel.classList.toggle("hide", !open);
      button.setAttribute("aria-expanded", String(open));
      document.removeEventListener("pointerdown", outside);
      if (!open) return;
      document.addEventListener("pointerdown", outside);
      find.value = "";
      find.focus();
      problem = "";
      list();
      api(`endpoint/${e.id}/models`).then((found) => { offered = found; }, (error) => { offered = null; problem = error.message; }).then(list);
    };
    find.addEventListener("input", list);
    if (openNext === e.id) { openNext = ""; setTimeout(() => toggle(true)); }
    return box;
  };

  const choose = (jobs, choices) => h("div", { class: "fields" }, jobs.map(([job, label]) => setting(label, job, {
    value: s[job], options: [["", { judge_endpoint: "Same as the one that double-checks", judge_backup: "Same as the one that double-checks instead" }[job] || "None"], ...choices],
    onchange: async (event) => {
      try { await save({ [job]: event.target.value }); } catch (error) { toast(error.message); }
      await refresh();
    } })));
  const chooseJobs = () => {
    const choices = s.endpoints.flatMap((e) => e.models.map((m) => [`${e.id}/${m.name}`, `${m.name} (${e.name})`]));
    if (!choices.length) return [];
    return [h("h3", { class: "gap" }, "Which model does what"), choose(JOBS, choices),
      ...choices.length > 1 ? [h("h3", { class: "gap" }, "When that model is not available"), h("p", { class: "soft" }, "A model that steps in when the first one is down, has spent its share, or may not be shown a private record. A local one keeps the work going once a hosted one has reached its limit."), choose(BACKUPS, choices),
        h("h3", { class: "gap" }, "A small model for the easy work"), h("p", { class: "soft" }, "It double-checks records that already fit well. Anything it has the least doubt about is asked again of the model above, so a small, quick or cheap one will do."), choose(SMALL, choices),
        h("h3", { class: "gap" }, "A decision model to sort search results"), h("p", { class: "soft" }, "A decision model writes no text. It only says how likely something is, which makes it quick and cheap. This one looks at new search results, and those it finds unlikely to be about the person are opened last. None is dropped. Choose one made for this, such as nimble in Ollama, and give it no other job. With None, or when it gives no answer, the small model above sorts them."), choose(SORT, choices),
        h("h3", { class: "gap" }, "A second opinion"), h("p", { class: "soft" }, "When the agent accepts parents on little evidence, against other records, or of a kind you often rejected, this model weighs them too, without being told the first answer. The more careful of the two answers stands. Choose a different model from the one that decides."), choose(SECOND, choices)] : []];
  };

  const endpoints = s.endpoints.map((e) => h("div", { class: "endpoint" }, h("div", { class: "row between" },
    h("div", {}, h("h3", {}, e.name, " ", h("span", { class: "tag" }, e.hosted ? "Hosted" : "Local")), h("div", { class: "soft small" }, e.base_url || "api.anthropic.com")),
    e.id === "env" ? h("span", { class: "tag" }, "From .env") : h("span", { class: "row" }, picker(e), h("a", { class: "button", href: "#/settings/endpoint/" + e.id }, "Edit"))),
  enabled[e.id] = h("div", {}, models(e))));
  jobs.append(...chooseJobs());
  look();
  return h("section", {}, h("h2", {}, "Models"),
    h("p", { class: "soft" }, "Add an endpoint, enable the models you want from its list, then give each job a model. Reading records needs one that accepts images. Deciding with a different model from the one that double-checks gives a more independent answer."),
    endpoints.length ? endpoints : h("p", { class: "note" }, "No endpoint yet. Records cannot be read until you add one and enable a model."),
    result, jobs,
    h("div", { class: "row gap" }, "Add an endpoint: ", Object.entries({ ollama: "Ollama", openai: "OpenAI", anthropic: "Anthropic", other: "Another endpoint" }).map(([id, name]) =>
      h("a", { href: "#/settings/endpoint/new-" + id, class: "button" }, name))));
}

export function endpointScreen(editing, s, keys, save) {
  const preset = editing.startsWith("new-") ? PRESETS[editing.slice(4)] : null;
  const e = preset || s.endpoints.find((x) => x.id === editing);
  if (!e) throw new Error("There is no such endpoint.");
  const id = () => {
    const base = preset.name.toLowerCase().replaceAll(/[^a-z0-9]+/g, "-");
    let n = 1, name = base;
    while (s.endpoints.some((x) => x.id === name)) name = `${base}-${++n}`;
    return name;
  };
  return [heading(preset ? `Add ${e.name}` : e.name, { back: ["#/settings", "Settings"] }),
    form({ class: "stack steps" }, async (el) => {
      const { key, ...v } = values(el);
      const made = { ...(preset ? { id: id(), models: [] } : e), ...v, provider: e.provider, timeout: Number(v.timeout) };
      await save({ endpoints: preset ? [...s.endpoints, made] : s.endpoints.map((x) => (x.id === made.id ? made : x)) }, key ? { [made.id]: key } : {});
      if (!made.models.length) openNext = made.id;
      location.hash = "#/settings";
    }, h("div", { class: "fields" }, field("Name", "name", { value: e.name, required: true, wide: true }),
      field("Address", "base_url", { value: e.base_url, wide: true, required: e.provider === "openai", hint: e.provider === "anthropic" ? "Leave empty for Anthropic’s own service." : "Usually ends in /v1. Inside Docker, host.docker.internal means this computer." }),
      field("API key", "key", { type: "password", autocomplete: "off", wide: true, placeholder: keys[e.id] ? "Saved. Enter a new one to replace it." : "", hint: "Stored encrypted. Local models usually need none." }),
      field("Give up after, in seconds", "timeout", { type: "number", min: 10, max: 3600, value: e.timeout || 600 })),
    check("This is a hosted service, so privacy and spending rules apply", "hosted", e.hosted),
    preset && h("p", { class: "soft" }, "Next, choose from the models it offers."),
    h("div", { class: "row" }, h("button", { type: "submit", class: "main" }, "Save"), !preset && act("Remove", async () => {
      if (!confirm(`Remove ${e.name}?`)) return;
      const freed = Object.fromEntries([...JOBS, ...BACKUPS, ...SMALL, ...SORT, ...SECOND].filter(([job]) => s[job].split("/")[0] === e.id).map(([job]) => [job, ""]));
      if (s.ocr_model.startsWith(e.id + "/")) freed.ocr_model = "";
      await save({ endpoints: s.endpoints.filter((x) => x.id !== e.id), ...freed });
      location.hash = "#/settings";
    }, { class: "danger" })))];
}
