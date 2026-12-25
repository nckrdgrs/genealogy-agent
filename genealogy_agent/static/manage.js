import { LEAD } from "./cases.js";
import { act, api, check, field, form, h, outside, plural, toast, values, when } from "./core.js";

const redraw = () => window.dispatchEvent(new Event("redraw"));

// Research trail ------------------------------------------------------------------------------

const KINDS = [["", "Everything"], ["search", "Searches"], ["artifact", "Artifacts"], ["reading", "Depositions"], ["proposal", "New claims"],
  ["evidence", "More testimony"], ["ruling", "Rulings"], ["appeal", "Appeals"], ["different", "Ruled out"], ["weak", "Too vague"], ["unnamed", "No parent named"], ["unresolved", "Cold cases"],
  ["approve", "Approved"], ["deny", "Denied"], ["edit", "Your edits"], ["error", "Problems"]];

export async function trail(person = "0", kind = "", source = "") {
  const query = (before = 0) => `trail?person_id=${Number(person) || 0}&kind=${encodeURIComponent(kind === "-" ? "" : kind)}&source=${encodeURIComponent(source)}&before=${before}`;
  const data = await api(query());
  const move = (p, k, s) => { location.hash = `#/trail/${p || 0}/${encodeURIComponent(k || "-")}/${encodeURIComponent(s || "")}`; };
  const list = h("ul", { class: "list card" });
  const more = act("Show older", async () => {
    const next = await api(query(more.dataset.before));
    show(next);
  });
  const show = (d) => {
    list.append(...d.events.map((e) => h("li", { class: "row between" }, h("div", {}, e.message, " ",
      e.undone ? h("span", { class: "tag" }, "Undone") : null,
      h("div", { class: "soft small" }, [when(e.at), { agent: "Agent", you: "You", app: "App" }[e.actor], e.source].filter(Boolean).join(" · "), " ",
        e.artifact_id && h("a", { href: `#/artifacts/item/${e.artifact_id}` }, "Artifact"), " ",
        e.proposal_id && h("a", { href: `#/case/${e.person_id}` }, "Case"), " ",
        e.person && h("a", { href: `#/person/${e.person_id}` }, e.person))),
    e.can_undo ? act("Undo", async () => {
      await api("undo/" + e.id, { method: "POST" });
      toast("Undone.");
      redraw();
    }) : null)));
    more.dataset.before = d.events.at(-1)?.id || 0;
    more.classList.toggle("hide", !d.more);
  };
  show(data);
  return [h("h1", {}, "Research trail"), h("div", { class: "fields card" },
    field("Person", "person", { value: person, options: [["0", "Everyone"], ...data.people.map((p) => [p.id, p.name])], onchange: (e) => move(e.target.value, kind, source) }),
    field("Kind", "kind", { value: kind === "-" ? "" : kind, options: KINDS, onchange: (e) => move(person, e.target.value, source) }),
    field("Source", "source", { value: source, options: [["", "Every source"], ...data.sources.map((s) => [s, s])], onchange: (e) => move(person, kind, e.target.value) })),
  data.events.length ? list : h("p", { class: "soft" }, "Nothing here yet."), more];
}

// Leads ---------------------------------------------------------------------------------------

export async function leads(which = "active") {
  const { requests: all, leads: open_, followed } = await api("leads?trees=" + (which === "all" ? "all" : "active"));
  const open = all.filter((r) => r.status === "open");
  const closed = all.filter((r) => r.status !== "open");
  const close = (r, status, message) => async () => {
    await api("request/" + r.id, { method: "POST", json: { status } });
    toast(message);
    redraw();
  };
  return [h("h1", {}, "Leads"),
    h("div", { class: "tabs" }, [["active", "Active tree"], ["all", "Every tree"]].map(([id, name]) => h("a", { href: "#/leads/" + id, "aria-current": (which === "all") === (id === "all") ? "page" : null }, name))),
    h("h2", {}, "For you to investigate"),
    h("p", {}, "These sources do not let programs search them, or need papers only you have. Open the prepared search, then bring back what you find. The agent keeps working on other cases meanwhile."),
    open.length ? open.map((r) => h("section", { class: "card" }, h("p", { class: "soft" }, r.source_name),
      h("h2", {}, r.title), h("p", {}, r.why), h("pre", { class: "terms" }, r.terms),
      r.limits && h("p", { class: "soft small" }, r.limits + "."),
      h("div", { class: "row" }, outside(r.url, "Open the search", { class: "button main" }),
        r.source === "census-1940" ? h("a", { class: "button", href: "#/artifacts/add/1940" }, "Get the page") : h("a", { class: "button", href: r.ai_allowed ? "#/artifacts/add" : "#/artifacts/add/type" }, r.ai_allowed ? "Upload what I found" : "Type in what I found"),
        act("I have added it", close(r, "done", "Thanks. The next search will be prepared.")),
        act("Found nothing", close(r, "nothing", "Noted. This search will not be asked for again."))))) : h("p", { class: "soft" }, "Nothing to look up right now."),
    open_.length ? h("section", { class: "card" }, h("h2", {}, "Catalog items that might help"),
      h("p", { class: "soft" }, "The agent found these but may not copy them, or could not open them."),
      h("ul", { class: "list" }, open_.map((x) => h("li", { class: "row between" }, h("div", {}, outside(x.url, x.title) || x.title,
        h("div", { class: "soft small" }, `${x.source_name} · for ${x.person}`)),
      act("Dismiss", async () => { await api(`lead/${x.id}/dismiss`, { method: "POST" }); redraw(); }))))) : null,
    followed.length ? h("section", { class: "card" }, h("h2", {}, "Investigated by the agent"), h("ul", { class: "list" }, followed.map((x) => h("li", { class: "row between" }, h("div", {},
      x.artifact_id ? h("a", { href: `#/artifacts/item/${x.artifact_id}` }, x.title) : outside(x.url, x.title) || x.title,
      h("div", { class: "soft small" }, `${x.source_name} · for ${x.person}`)), h("span", { class: `tag ${x.status === "failed" ? "bad" : ""}` }, LEAD[x.status]))))) : null,
    closed.length ? h("details", { class: "card" }, h("summary", {}, `${closed.length} finished`), h("ul", { class: "list gap" }, closed.map((r) =>
      h("li", { class: "row between" }, h("span", {}, `${r.title}, ${r.source_name}`, h("span", { class: "soft small" }, r.status === "done" ? " · Added" : " · Nothing found")),
        act("Reopen", close(r, "open", "Reopened.")))))) : null];
}

// Sources -------------------------------------------------------------------------------------

export async function sources() {
  const all = await api("sources");
  const card = (s) => {
    const set = (json) => api("source/" + s.id, { method: "POST", json });
    const state = !s.enabled ? ["Off", ""] : s.missing.length ? ["Needs a key", "warn"] : s.error ? ["Having trouble", "bad"] : ["On", "good"];
    return h("section", { class: "card" },
      h("div", { class: "row between" }, h("h2", {}, s.name), h("span", { class: `tag ${state[1]}` }, state[0])),
      h("p", {}, s.about), s.limits && h("p", { class: "soft small" }, s.limits + "."),
      h("p", { class: "soft small" }, [{ open: "Free and open", free: "Free with an account or key", paid: "Paid" }[s.cost], s.kind === "clue" && "Hearsay only", !s.ai_allowed && "Kept away from models",
        (s.mode === "automatic" || s.overridden) && `${plural(s.calls, "request")} this month`].filter(Boolean).join(" · ")),
      s.error && h("p", { class: "note" }, s.error),
      usageRules(s, set),
      s.id === "web-search" ? h("p", {}, h("a", { href: "#/settings" }, "Set it up in Settings")) : s.credentials.length ? form({ class: "stack" }, async (el) => { await set({ credentials: values(el) }); toast("Saved."); redraw(); },
        s.credentials.map((c) => h("div", {}, field(c.label, c.name, { type: "password", required: true, disabled: Boolean(c.fixed), hint: c.fixed && `Set by ${c.fixed} in .env.`, autocomplete: "off", placeholder: c.saved ? "Saved. Enter a new one to replace it." : "" }),
          outside(c.help_url, "How to get one", { class: "small" }))), h("button", { type: "submit" }, "Save key")) : null,
      h("div", { class: "row gap" }, s.fixed ? h("span", { class: "soft small" }, `${s.fixed} in .env decides this.`) : act(s.enabled ? "Turn off" : "Turn on", async () => { await set({ enabled: !s.enabled }); redraw(); }),
        s.mode === "automatic" && !s.missing.length ? act("Test", async () => {
          const r = await api(`source/${s.id}/test`, { method: "POST" });
          toast(r.message);
        }, { busy: "Testing…" }) : null, outside(s.website, "Website")));
  };
  // Off unless the user reads what the source asks and decides otherwise. Kept apart for each source.
  const usageRules = (s, set) => s.rules && h("div", { class: s.overridden ? "note" : "rules" },
    h("p", { class: "small" }, h("strong", {}, s.overridden ? "Usage rules overridden. " : "Usage rules. "), s.rules + "."),
    s.override_fixed ? h("p", { class: "soft small" }, `${s.override_fixed} in .env decides this.`)
      : check("Override this source’s usage rules", "override", s.overridden, async (e) => {
        const on = e.target.checked;
        if (on && !confirm(`${s.name}\n\n${s.rules}.\n\nIf you override this: ${s.unlocks}.\n\nAnything the site does about it falls on you. Continue?`)) { e.target.checked = false; return; }
        try { await set({ override: on }); } catch (error) { toast(error.message); }
        redraw();
      }));
  const group = (mode) => h("div", { class: "columns" }, all.filter((s) => s.mode === mode).map(card));
  return [h("h1", {}, "Sources"), h("h2", {}, "Searched by the agent"), group("automatic"),
    h("h2", { class: "gap" }, "Searched by you, prepared by the agent"),
    h("p", { class: "soft" }, "These sites do not permit programs or offer no connection for them. Turn one on and the agent prepares searches for it under Leads. Free ones come first. Sites for one country are only used for people with a place there."),
    group("assisted")];
}

// Settings ------------------------------------------------------------------------------------

const PRESETS = {
  ollama: { name: "Ollama", provider: "openai", base_url: "http://host.docker.internal:11434/v1", hosted: false },
  openai: { name: "OpenAI", provider: "openai", base_url: "https://api.openai.com/v1", hosted: true },
  anthropic: { name: "Anthropic", provider: "anthropic", base_url: "", hosted: true },
  other: { name: "My endpoint", provider: "openai", base_url: "http://", hosted: false },
};

export async function settings(editing) {
  const { settings: s, fixed, keys, web, usage, spent, backups, records, judging } = await api("settings");
  const save = async (changes, newKeys = {}) => {
    await api("settings", { method: "PUT", json: { settings: changes, keys: newKeys } });
    toast("Saved.");
  };
  if (editing) return endpointScreen(editing, s, keys, save);
  const choices = [["", "None"], ...s.endpoints.map((e) => [e.id, `${e.name} (${e.model})`])];
  const result = h("div", {});
  const used = (id) => [s.reading_endpoint === id && "takes depositions", s.reasoning_endpoint === id && "interrogates", (s.judge_endpoint || s.reasoning_endpoint) === id && "judges"].filter(Boolean).join(", ");
  // Ten rulings can take a local model many minutes, so the test runs in the app and this only asks how far it is.
  const tags = Object.fromEntries(s.endpoints.map((e) => [e.id, h("span", {})]));
  const showJudging = async (e) => {
    const t = await api(`endpoint/${e.id}/judge-test`);
    mark(e.id, t);
    const r = t.result;
    if (t.running) {
      result.replaceChildren(h("p", { class: "soft" }, `${e.name} is judging made-up cases: ${t.done} of ${t.total} ruled. You can leave this page.`));
      setTimeout(() => { if (result.isConnected) showJudging(e).catch((x) => toast(x.message)); }, 3000);
    } else if (t.error) result.replaceChildren(h("p", { class: "error" }, t.error));
    else if (r) {
      result.replaceChildren(h("div", { class: "card" }, h("h3", {}, `${e.name}: ${r.passed} of ${r.total} rulings were right`), h("p", { class: r.good ? "" : "note" }, r.summary),
        h("ul", {}, r.checks.map((c) => h("li", {}, `${c.ok ? "Right" : "Wrong"}: ${c.label}. Ruled “${c.ruled}”${c.ok ? "" : `, should be “${c.expected}”`}.`)))));
    }
  };
  const mark = (id, { running, result: r }) => tags[id].replaceChildren(...(running ? [h("span", { class: "tag" }, "Judge test running")]
    : r ? [h("span", { class: `tag ${r.stale ? "" : r.good ? "good" : "bad"}` }, r.stale ? "Judge test out of date" : `Judging ${r.passed} of ${r.total}`)] : []));
  for (const e of s.endpoints) mark(e.id, judging[e.id]);
  // A setting that .env decides is shown but cannot be changed here.
  const setting = (label, name, attrs) => field(label, name, { ...attrs, disabled: Boolean(fixed[name]), hint: fixed[name] ? `Set by ${fixed[name]} in .env.` : attrs.hint });
  return [h("h1", {}, "Settings"), h("div", { class: "steps" },
    h("section", { class: "card" }, h("h2", {}, "Models"),
      h("p", { class: "soft" }, "Use any model you like. Depositions need one that accepts images. A judge that is a different model from the interrogator gives a more independent ruling."),
      s.endpoints.length ? h("ul", { class: "list" }, s.endpoints.map((e) => h("li", { class: "row between" },
        h("div", {}, h("strong", {}, e.name), ` ${e.model} `, h("span", { class: "tag" }, e.hosted ? "Hosted" : "Local"), " ", tags[e.id],
          h("div", { class: "soft small" }, [e.base_url || "api.anthropic.com", used(e.id)].filter(Boolean).join(" · "))),
        h("span", { class: "row" }, act("Test reading", async () => {
          result.replaceChildren(h("p", { class: "soft" }, "Reading two made-up records. A local model can take several minutes."));
          try {
            const r = await api(`endpoint/${e.id}/test`, { method: "POST" });
            result.replaceChildren(h("div", { class: "card" }, h("h3", {}, `${e.name}: ${r.passed} of ${r.total} checks passed`), h("p", {}, r.summary),
              h("ul", {}, r.checks.map((c) => h("li", {}, `${c.ok ? "Passed" : "Failed"}: ${c.label}`)))));
          } catch (error) { result.replaceChildren(h("p", { class: "error" }, error.message)); }
        }, { busy: "Testing…" }), act("Test judging", async () => {
          await api(`endpoint/${e.id}/judge-test`, { method: "POST" });
          await showJudging(e);
        }, { busy: "Starting…" }), judging[e.id].running || judging[e.id].result || judging[e.id].error ? act("Last judge test", () => showJudging(e)) : null, e.id === "env" ? h("span", { class: "tag" }, "From .env") : h("a", { class: "button", href: "#/settings/" + e.id }, "Edit"))))) : h("p", { class: "note" }, "No model yet. Artifacts cannot be deposed until you add one."),
      result,
      h("p", { class: "gap" }, "Add: ", Object.entries({ ollama: "Ollama", openai: "OpenAI", anthropic: "Anthropic", other: "Another endpoint" }).map(([id, name]) =>
        [h("a", { href: "#/settings/new-" + id, class: "button" }, name), " "])),
      s.endpoints.length ? form({ class: "stack" }, async (el) => { await save(values(el)); redraw(); }, h("div", { class: "fields" },
        setting("Takes depositions", "reading_endpoint", { value: s.reading_endpoint, options: choices }),
        setting("Interrogates", "reasoning_endpoint", { value: s.reasoning_endpoint, options: choices }),
        setting("Judges", "judge_endpoint", { value: s.judge_endpoint, options: [["", "Same as interrogates"], ...choices.slice(1)] })), h("button", { type: "submit" }, "Save")) : null),
    h("section", { class: "card" }, h("h2", {}, "Privacy and spending"),
      h("p", {}, "Hosted models receive the records and family details they are asked about. Local models keep everything on your own network."),
      form({ class: "stack" }, async (el) => {
        const v = values(el);
        await save({ withhold_living: v.withhold_living ?? s.withhold_living, monthly_limit: Number(v.monthly_limit) });
        redraw();
      }, fixed.withhold_living ? h("p", { class: "soft" }, `People who may be living are ${s.withhold_living ? "kept from" : "sent to"} hosted models. Set by ${fixed.withhold_living} in .env.`)
        : check("Keep people who may be living from hosted models", "withhold_living", s.withhold_living),
      h("div", { class: "fields" }, setting("Monthly limit for hosted models, in US dollars", "monthly_limit", { type: "number", min: 0, step: "0.01", value: s.monthly_limit, hint: "0 means no limit. One request may go slightly over." })),
      h("p", { class: "soft" }, `Spent this month: $${spent.toFixed(2)}`),
      usage.length ? h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ["Model", "Requests", "Tokens in", "Tokens out", "Cost"].map((t) => h("th", {}, t)))),
        h("tbody", {}, usage.map((u) => h("tr", {}, h("td", {}, u.model), h("td", {}, u.calls), h("td", {}, u.tokens_in.toLocaleString()), h("td", {}, u.tokens_out.toLocaleString()), h("td", {}, `$${u.cost.toFixed(2)}`)))))) : null,
      h("button", { type: "submit" }, "Save"))),
    h("section", { class: "card" }, h("h2", {}, "Research"), form({ class: "stack" }, async (el) => {
      const v = values(el);
      await save({ timezone: v.timezone, ...Object.fromEntries(["work_from", "work_to", "generations", "recheck_days", "open_requests"].map((k) => [k, Number(v[k])])) });
      redraw();
    }, h("div", { class: "fields" },
      setting("Work from", "work_from", { value: s.work_from, options: [...Array(24).keys()].map((n) => [n, `${String(n).padStart(2, "0")}:00`]) }),
      setting("Work until", "work_to", { value: s.work_to, options: [...Array(24).keys()].map((n) => [n + 1, `${String(n + 1).padStart(2, "0")}:00`]) }),
      setting("Time zone", "timezone", { value: s.timezone, hint: `Yours is ${Intl.DateTimeFormat().resolvedOptions().timeZone}` }),
      setting("Generations to find", "generations", { value: s.generations, options: [1, 2, 3, 4, 5, 6].map((n) => [n, `${n} (${2 ** (n + 1) - 2} ancestors)`]) }),
      setting("Repeat old searches after, in days", "recheck_days", { type: "number", min: 1, max: 365, value: s.recheck_days }),
      setting("Most prepared searches open at once", "open_requests", { type: "number", min: 1, max: 50, value: s.open_requests })),
    h("button", { type: "submit" }, "Save"))),
    webSearch(s, web, setting, save),
    h("section", { class: "card" }, h("h2", {}, "Appearance"), field("Theme", "theme", { value: document.documentElement.dataset.theme, options: [["dark", "Dark"], ["light", "Light"]], onchange: (e) => {
      localStorage.setItem("theme", e.target.value);
      document.documentElement.dataset.theme = e.target.value;
    } })),
    h("section", { class: "card" }, h("h2", {}, "Backups"), h("p", { class: "soft" }, "Trees, research and original records are backed up daily to data/backups. That folder is on the same disk, so copy it to another drive now and then."),
      records.total ? h("p", {}, `${records.saved} of ${plural(records.total, "record")} backed up.`) : null,
      records.problem ? h("p", { class: "soft" }, records.problem) : null,
      act("Back up now", async () => { const { problem } = await api("backup", { method: "POST" }); toast(problem || "Backed up."); redraw(); }),
      backups.length ? h("details", { class: "gap" }, h("summary", {}, plural(backups.length, "backup")), h("ul", { class: "gap" }, backups.map((b) =>
        h("li", {}, h("a", { href: "/api/backup/" + encodeURIComponent(b.name) }, b.name), ` ${(b.size / 1e6).toFixed(1)} MB`)))) : null),
    h("section", { class: "card" }, h("h2", {}, "Login"), form({ class: "stack" }, async (el) => {
      await api("password", { method: "POST", json: values(el) });
      el.reset();
      toast("Password changed. Other devices are signed out.");
    }, field("New password", "password", { type: "password", minLength: 8, required: true, autocomplete: "new-password" }),
    h("div", { class: "row" }, h("button", { type: "submit" }, "Change password"), act("Sign out", async () => { await api("logout", { method: "POST" }); location.reload(); })))))];
}

function webSearch(s, web, setting, save) {
  const address = h("div", { class: "fields" }, setting("SearXNG address", "web_address", { value: s.web_address, wide: true, placeholder: "http://host.docker.internal:8888",
    hint: "Inside Docker, host.docker.internal means this computer. Its settings.yml must list json under search, formats." }));
  const key = h("div", { class: "fields" }, field("Brave Search API key", "brave_key", { type: "password", autocomplete: "off", wide: true, disabled: Boolean(web.key_fixed),
    placeholder: web.key ? "Saved. Enter a new one to replace it." : "", hint: web.key_fixed ? `Set by ${web.key_fixed} in .env.` : "Brave charges for searches beyond its free monthly credit." }));
  const show = (provider) => { address.classList.toggle("hide", provider !== "searxng"); key.classList.toggle("hide", provider !== "brave"); };
  show(s.web_provider);
  const store = async (el) => {
    const v = values(el);
    await save({ web_provider: v.web_provider ?? s.web_provider, web_address: v.web_address });
    await api("source/web-search", { method: "POST", json: { ...(web.fixed ? {} : { enabled: v.web_search }), ...(v.brave_key ? { credentials: { brave_key: v.brave_key } } : {}) } });
  };
  const el = form({ class: "stack" }, async (f) => { await store(f); redraw(); },
    web.fixed ? h("p", { class: "soft" }, `Web search is ${web.enabled ? "on" : "off"}. Set by ${web.fixed} in .env.`) : check("Search the web", "web_search", web.enabled),
    h("div", { class: "fields" }, setting("Search with", "web_provider", { value: s.web_provider, options: [["searxng", "SearXNG, your own or another"], ["brave", "Brave Search API"]], onchange: (e) => show(e.target.value) })),
    address, key,
    h("div", { class: "row" }, h("button", { type: "submit" }, "Save"), act("Save and test", async () => {
      await store(el);
      toast((await api("source/web-search/test", { method: "POST" })).message);
    }, { busy: "Testing…" })));
  return h("section", { class: "card" }, h("h2", {}, "Web search"),
    h("p", {}, "Lets the agent search the open web and read the pages it finds. A web page is a lead, never proof. Names, years and places go to the search engine."), el);
}

function endpointScreen(editing, s, keys, save) {
  const preset = editing.startsWith("new-") ? PRESETS[editing.slice(4)] : null;
  const e = preset || s.endpoints.find((x) => x.id === editing);
  if (!e) throw new Error("There is no such endpoint.");
  const others = s.endpoints.filter((x) => x.id !== e.id);
  const id = () => {
    const base = preset.name.toLowerCase().replaceAll(/[^a-z0-9]+/g, "-");
    let n = 1, name = base;
    while (s.endpoints.some((x) => x.id === name)) name = `${base}-${++n}`;
    return name;
  };
  return [h("p", {}, h("a", { href: "#/settings" }, "Back to settings")), h("h1", {}, preset ? `Add ${e.name}` : e.name),
    form({ class: "card stack steps" }, async (el) => {
      const { key, ...v } = values(el);
      const made = { ...(preset ? { id: id() } : e), ...v, provider: e.provider, price_in: Number(v.price_in), price_out: Number(v.price_out), max_tokens: Number(v.max_tokens), timeout: Number(v.timeout) };
      const first = !s.endpoints.length ? { reading_endpoint: made.id, reasoning_endpoint: made.id } : {};
      const list = preset ? [...s.endpoints, made] : s.endpoints.map((x) => (x.id === made.id ? made : x));
      await save({ endpoints: list, ...first }, key ? { [made.id]: key } : {});
      location.hash = "#/settings";
    }, h("div", { class: "fields" }, field("Name", "name", { value: e.name, required: true }), field("Model", "model", { value: e.model || "", required: true, hint: "Exactly as the provider writes it." }),
      field("Address", "base_url", { value: e.base_url, wide: true, required: e.provider === "openai", hint: e.provider === "anthropic" ? "Leave empty for Anthropic’s own service." : "Usually ends in /v1. Inside Docker, host.docker.internal means this computer." }),
      field("API key", "key", { type: "password", autocomplete: "off", wide: true, placeholder: keys[e.id] ? "Saved. Enter a new one to replace it." : "", hint: "Stored encrypted. Local models usually need none." })),
    check("This is a hosted service, so privacy and spending rules apply", "hosted", e.hosted),
    h("div", { class: "fields" }, field("Price per million tokens in, US dollars", "price_in", { type: "number", min: 0, step: "any", value: e.price_in || 0 }),
      field("Price per million tokens out, US dollars", "price_out", { type: "number", min: 0, step: "any", value: e.price_out || 0 }),
      field("Longest answer, in tokens", "max_tokens", { type: "number", min: 256, value: e.max_tokens || 16000 }), field("Give up after, in seconds", "timeout", { type: "number", min: 10, max: 3600, value: e.timeout || 600 })),
    h("div", { class: "row" }, h("button", { type: "submit", class: "main" }, "Save"), !preset && act("Remove", async () => {
      if (!confirm(`Remove ${e.name}?`)) return;
      await save({ endpoints: others, reading_endpoint: s.reading_endpoint === e.id ? "" : s.reading_endpoint, reasoning_endpoint: s.reasoning_endpoint === e.id ? "" : s.reasoning_endpoint, judge_endpoint: s.judge_endpoint === e.id ? "" : s.judge_endpoint });
      location.hash = "#/settings";
    }, { class: "danger" })))];
}
