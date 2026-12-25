import { searching } from "./paste.js";
import { act, api, check, field, form, h, outside, plural, toast, values, when } from "./core.js";
import { endpointScreen, modelSection } from "./models.js";
import { ocrSection } from "./ocr.js";

const redraw = () => window.dispatchEvent(new Event("redraw"));

// Research trail ------------------------------------------------------------------------------

const KINDS = [["", "Everything"], ["search", "Searches"], ["artifact", "Artifacts"], ["reading", "Depositions"], ["proposal", "New claims"],
  ["evidence", "More testimony"], ["ruling", "Rulings"], ["appeal", "Appeals"], ["different", "Ruled out"], ["weak", "Too vague"], ["unnamed", "No parent named"], ["unresolved", "Cold cases"],
  ["approve", "Approved"], ["deny", "Denied"], ["conflict", "Conflicts settled"], ["advice", "Advice on conflicts"], ["deduction", "Deductions"], ["edit", "Your edits"], ["error", "Problems"]];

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
        e.person && h("a", { href: `#/person/${e.personId}` }, e.person))),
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

export async function leads(which = "active", id = "") {
  if (which === "person") return personLeads(id);
  const people = await api("leads?trees=" + (which === "all" ? "all" : "active"));
  const yours = people.filter((p) => p.prepared || p.open);
  const rest = people.filter((p) => !p.prepared && !p.open);
  const group = (title, about, list) => list.length ? h("section", { class: "card" }, h("h2", {}, title), h("p", { class: "soft" }, about),
    h("ul", { class: "list" }, list.map((p) => h("li", {}, h("a", { class: "pick lead-person", href: `#/leads/person/${p.person_id}` },
      h("span", {}, h("span", { class: "name" }, p.name || "No name"), " ", h("span", { class: "soft" }, p.life),
        h("span", { class: "soft small lead-counts" }, [p.waiting && `${p.waiting} to investigate`, p.followed && `${p.followed} followed`, p.failed && plural(p.failed, "dead end"),
          p.dismissed && `${p.dismissed} dismissed`, p.finished && plural(p.finished, "finished search", "finished searches")].filter(Boolean).join(" · "))),
      h("span", { class: "row" }, p.prepared ? h("span", { class: "tag warn" }, plural(p.prepared, "search", "searches") + " for you") : null,
        p.open ? h("span", { class: "tag warn" }, `${p.open} to open`) : null)))))) : null;
  return [h("h1", {}, "Leads"),
    h("div", { class: "tabs" }, [["active", "Active tree"], ["all", "Every tree"]].map(([tab, name]) => h("a", { href: "#/leads/" + tab, "aria-current": (which === "all") === (tab === "all") ? "page" : null }, name))),
    group("Waiting for you", "Some sources do not let programs search them, or hold items the agent may not copy. Choose a person to see what to look up for them.", yours),
    group("With the agent", "Nothing for you to do. Choose a person to see what was found for them.", rest),
    people.length ? null : h("p", { class: "soft" }, "No leads yet. They appear as the agent searches.")];
}

async function personLeads(id) {
  const p = await api("leads/" + id);
  const open = p.requests.filter((r) => r.status === "open"), closed = p.requests.filter((r) => r.status !== "open");
  const close = (r, status, message) => async () => {
    await api("request/" + r.id, { method: "POST", json: { status } });
    toast(message);
    redraw();
  };
  const lead = (x) => h("li", { class: "row between" }, h("div", {},
    x.artifact_id ? h("a", { href: `#/artifacts/item/${x.artifact_id}` }, x.title) : outside(x.url, x.title) || x.title,
    x.detail && h("div", { class: "small" }, x.detail),
    h("div", { class: "soft small" }, [x.source_name, x.search && `found by searching for ${x.search}`].filter(Boolean).join(" · "))),
  x.status === "open" ? act("Dismiss", async () => { await api(`lead/${x.id}/dismiss`, { method: "POST" }); redraw(); }) : null);
  const group = (status, title, about, shut) => {
    const found = p.leads.filter((x) => x.status === status);
    if (!found.length) return null;
    const body = [about && h("p", { class: "soft" }, about), h("ul", { class: "list" }, found.map(lead))];
    return shut ? h("details", { class: "card" }, h("summary", {}, `${title} (${found.length})`), body) : h("section", { class: "card" }, h("h2", {}, `${title} (${found.length})`), body);
  };
  return [h("p", {}, h("a", { href: "#/leads" }, "Back to leads")), h("h1", {}, `Leads for ${p.name || "No name"}`),
    h("p", { class: "soft" }, p.life, " ", h("a", { href: `#/case/${id}` }, "Open the case"), " ", h("a", { href: `#/person/${p.personId}` }, "Open the person"), " ", h("a", { href: `#/artifacts/paste/person/${id}` }, "Paste a link or record")),
    open.length ? [h("h2", {}, "For you to search"),
      h("p", {}, "These sources do not let programs search them, or need papers only you have. Open the prepared search, then paste the record's link or the copied page. Saving it finishes the search."),
      open.map((r) => h("section", { class: "card" }, h("p", { class: "soft" }, r.source_name),
        h("h2", {}, r.title), h("p", {}, r.why), h("pre", { class: "terms" }, r.terms),
        r.limits && h("p", { class: "soft small" }, r.limits + "."),
        h("div", { class: "row" }, outside(r.url, "Open the search", { class: "button main", onclick: () => searching(r.id) }),
          h("a", { class: "button", href: `#/artifacts/paste/search/${r.id}` }, "Paste what I found"),
          r.source === "census-1940" ? h("a", { class: "button", href: "#/artifacts/add/1940" }, "Get the page") : h("a", { class: "button", href: r.ai_allowed ? "#/artifacts/add" : "#/artifacts/add/type" }, r.ai_allowed ? "Upload a file" : "Type it in"),
          act("I have added it", close(r, "done", "Thanks. The next search will be prepared.")),
          act("Found nothing", close(r, "nothing", "Noted. This search will not be asked for again.")))))] : null,
    group("open", "For you to open", "The agent found these but may not copy them, or could not open them."),
    group("new", "To investigate", "The agent opens these in turn."),
    group("fetched", "Followed"),
    group("failed", "Dead ends", "", true),
    group("dismissed", "Dismissed", "", true),
    closed.length ? h("details", { class: "card" }, h("summary", {}, `Finished searches (${closed.length})`), h("ul", { class: "list gap" }, closed.map((r) =>
      h("li", { class: "row between" }, h("span", {}, `${r.title}, ${r.source_name}`, h("span", { class: "soft small" }, r.status === "done" ? " · Added" : " · Nothing found")),
        act("Reopen", close(r, "open", "Reopened.")))))) : null,
    p.requests.length || p.leads.length ? null : h("p", { class: "soft" }, "No leads for this person yet.")];
}

// Sources -------------------------------------------------------------------------------------

const unfolded = new Set(); // sources whose details are open, kept while the list is redrawn

export async function sources() {
  const all = await api("sources");
  const row = (s) => {
    const refresh = async (focus = "") => {
      const fresh = row((await api("sources")).find((x) => x.id === s.id));
      el.replaceWith(fresh);
      if (focus) fresh.querySelector(focus)?.focus();
    };
    const set = (json) => api("source/" + s.id, { method: "POST", json });
    const state = !s.enabled ? null : s.missing.length ? ["Needs a key", "warn"] : s.error ? ["Having trouble", "bad"] : null;
    const facts = [{ open: "Free and open", free: "Free with an account or key", paid: "Paid" }[s.cost], s.kind === "clue" && "Hearsay only", !s.ai_allowed && "Kept away from models",
      (s.mode === "automatic" || s.overridden) && s.calls && `${plural(s.calls, "request")} this month`].filter(Boolean).join(" · ");
    const el = h("li", { class: `source ${s.enabled ? "" : "off"}` },
      h("input", { type: "checkbox", role: "switch", class: "switch", checked: s.enabled, disabled: Boolean(s.fixed), "aria-label": s.name, title: s.fixed ? `${s.fixed} in .env decides this.` : "", onchange: async (e) => {
        e.target.disabled = true;
        try { await set({ enabled: e.target.checked }); } catch (error) { toast(error.message); }
        await refresh(".switch").catch((error) => toast(error.message));
      } }),
      h("details", { open: unfolded.has(s.id), ontoggle: (e) => { if (e.target.open) unfolded.add(s.id); else unfolded.delete(s.id); } },
        h("summary", {}, h("span", { class: "source-name" }, h("span", { class: "name" }, s.name), h("span", { class: "soft small" }, facts)),
          s.overridden && h("span", { class: "tag warn" }, "Rules overridden"), state && h("span", { class: `tag ${state[1]}` }, state[0])),
        h("div", { class: "source-body stack" }, h("p", {}, s.about), s.limits && h("p", { class: "soft small" }, s.limits + "."),
          s.error && h("p", { class: "note" }, s.error),
          usageRules(s, set, refresh),
          s.id === "web-search" ? h("p", {}, h("a", { href: "#/settings" }, "Set it up in Settings")) : s.credentials.length ? form({ class: "stack" }, async (f) => { await set({ credentials: values(f) }); toast("Saved."); await refresh(); },
            s.credentials.map((c) => h("div", {}, field(c.label, c.name, { type: "password", required: true, disabled: Boolean(c.fixed), hint: c.fixed && `Set by ${c.fixed} in .env.`, autocomplete: "off", placeholder: c.saved ? "Saved. Enter a new one to replace it." : "" }),
              outside(c.help_url, "How to get one", { class: "small" }))), h("button", { type: "submit" }, "Save key")) : null,
          s.fixed && h("p", { class: "soft small" }, `${s.fixed} in .env decides whether this is on.`),
          h("div", { class: "row" }, s.mode === "automatic" && !s.missing.length ? act("Test", async () => {
            const r = await api(`source/${s.id}/test`, { method: "POST" });
            toast(r.message);
          }, { busy: "Testing…" }) : null, outside(s.website, "Website")))));
    return el;
  };
  // Off unless the user reads what the source asks and decides otherwise. Kept apart for each source.
  const usageRules = (s, set, refresh) => s.rules && h("div", { class: s.overridden ? "note" : "rules" },
    h("p", { class: "small" }, h("strong", {}, s.overridden ? "Usage rules overridden. " : "Usage rules. "), s.rules + "."),
    s.override_fixed ? h("p", { class: "soft small" }, `${s.override_fixed} in .env decides this.`)
      : check("Override this source’s usage rules", "override", s.overridden, async (e) => {
        const on = e.target.checked;
        if (on && !confirm(`${s.name}\n\n${s.rules}.\n\nIf you override this: ${s.unlocks}.\n\nAnything the site does about it falls on you. Continue?`)) { e.target.checked = false; return; }
        try { await set({ override: on }); } catch (error) { toast(error.message); }
        await refresh("[name=override]").catch((error) => toast(error.message));
      }));
  const group = (mode) => h("ul", { class: "list card sources" }, all.filter((s) => s.mode === mode).map(row));
  return [h("h1", {}, "Sources"), h("p", { class: "soft" }, "Switch a source on or off, or select its name for keys, usage rules and details. The most useful come first."),
    h("h2", {}, "Searched by the agent"), group("automatic"),
    h("h2", { class: "gap" }, "Searched by you, prepared by the agent"),
    h("p", { class: "soft" }, "These sites do not permit programs or offer no connection for them. Turn one on and the agent prepares searches for it under Leads. Sites for one country are only used for people with a place there."),
    group("assisted")];
}

// Settings ------------------------------------------------------------------------------------

export async function settings(editing) {
  const [data, ocr] = await Promise.all([api("settings"), editing ? null : api("ocr")]);
  const { settings: s, fixed, keys, web, usage, spent, backups, records } = data;
  const save = async (changes, newKeys = {}) => {
    await api("settings", { method: "PUT", json: { settings: changes, keys: newKeys } });
    toast("Saved.");
  };
  if (editing) return endpointScreen(editing, s, keys, save);
  // A setting that .env decides is shown but cannot be changed here.
  const setting = (label, name, attrs) => field(label, name, { ...attrs, disabled: Boolean(fixed[name]), hint: fixed[name] ? `Set by ${fixed[name]} in .env.` : attrs.hint });
  return [h("h1", {}, "Settings"), h("div", { class: "steps" },
    modelSection(data, setting, save),
    ocrSection(s, ocr),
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
