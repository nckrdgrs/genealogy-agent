// The Sources page: what each source is, what it allows, how it is doing, and who it is used for.

import { act, api, check, chooser, field, form, h, heading, menu, meta, outside, plural, toast, values, when } from "./core.js";
import { dialog } from "./person-more.js";

const GROUPS = [["how", "How they are used"], ["access", "Access"], ["good_for", "Kind of record"], ["where", "Country"], ["usage", "Usage policy"], ["status", "Status"], ["order", "Order they are tried in"]];
const HOURS = (from) => [["", "Any hour"], ...[...Array(24).keys()].map((n) => [n + from, `${String(n + from).padStart(2, "0")}:00`])];
const ANY = ["access", "status", "where"]; // one of the chosen tags is enough here; in the others a source needs them all

const FILTERS = [["access", "Access"], ["usage", "Usage policy"], ["good_for", "Good for"], ["where", "Country"], ["status", "Status"]];
const LIVE = 20000; // how often the page looks for what the agent has done since

// What is chosen on the page, kept while it is open and when coming back to it. ``open`` is the source in the panel.
const view = { q: "", group: "how", fits: false, on: false, open: "", access: new Set(), usage: new Set(), good_for: new Set(), where: new Set(), status: new Set() };
// The groups that are folded, remembered by the browser. While a filter is on, groups start open and fold on their own.
const FOLDED = "sources-folded";
const folded = new Set((() => { try { return JSON.parse(localStorage.getItem(FOLDED)) || ["how:needed", "how:browse"]; } catch { return ["how:needed", "how:browse"]; } })());
const foldedNow = new Set();

export async function sources() {
  let [all, setup] = await Promise.all([api("sources"), api("sources/setup")]);
  let tree = null, treeFailed = false;
  const list = h("div", { class: "source-groups", "aria-live": "off" }), panel = h("aside", { class: "source-panel", "aria-label": "Source" }), layout = h("div", { class: "source-layout" }, list, panel);
  const filters = h("div", { class: "source-filters" }), sets = h("div", {}), gaps = h("div", {});

  // The tags of a source under one heading, each as [id, label].
  const tags = (s, about) => ({
    how: () => [[s.how, setup.how[s.how]]],
    access: () => [[s.access, setup.access[s.access]]],
    good_for: () => s.good_for.map((x) => [x, setup.good_for[x]]),
    where: () => s.where.map((x) => [x, x]),
    usage: () => s.usage.map((x) => [x.id, x.label]),
    status: () => [[s.status.id, s.status.label]],
  })[about]();
  const people = (s) => tree?.fit[s.id] || [];
  const shown = (leaveOut = "") => all.filter((s) => {
    const words = `${s.name} ${s.about} ${s.where.join(" ")}`.toLowerCase();
    return view.q.toLowerCase().split(/\s+/).every((w) => words.includes(w)) && (!view.fits || !tree || people(s).length) && (!view.on || s.enabled)
      && FILTERS.every(([about]) => {
        if (about === leaveOut) return true;
        const has = new Set(tags(s, about).map(([id]) => id)), chosen = [...view[about]];
        return !chosen.length || (ANY.includes(about) ? chosen.some((x) => has.has(x) || (about === "where" && has.has("Anywhere"))) : chosen.every((x) => has.has(x)));
      });
  });

  const redraw = () => { drawFilters(); drawList(); drawPanel(); drawSets(); drawGaps(); };
  // Reads everything again after a change, and keeps the keyboard where it was.
  const refresh = async (focus = "") => {
    const held = panel.contains(document.activeElement) && document.activeElement.name;
    [all, setup] = await Promise.all([api("sources"), api("sources/setup")]);
    redraw();
    if (held) panel.querySelector(`[name="${CSS.escape(held)}"]`)?.focus();
    else if (focus) layout.querySelector(focus)?.focus();
    measure();
  };
  // The agent works on meanwhile, so the list follows it. The panel and open menus are left alone, as someone may be using them.
  const follow = () => setTimeout(async () => {
    if (!layout.isConnected) return;
    if (!document.hidden && view.group !== "order") {
      const now = await api("sources").catch(() => null);
      if (now && layout.isConnected && JSON.stringify(now) !== JSON.stringify(all)) {
        const el = list.contains(document.activeElement) ? document.activeElement : null, key = el?.dataset.source ? `[data-source="${el.dataset.source}"]` : el?.dataset.switch ? `[data-switch="${el.dataset.switch}"]` : "";
        all = now;
        drawList();
        if (key) list.querySelector(key)?.focus({ preventScroll: true });
      }
    }
    follow();
  }, LIVE);
  let measuring = 0;
  const measure = async () => {
    const mine = ++measuring;
    try {
      const found = await api("sources/tree");
      if (mine !== measuring) return;
      tree = found; treeFailed = false;
    } catch { if (mine === measuring) treeFailed = true; }
    if (mine !== measuring) return;
    // Someone may be typing in a source, so only the parts about the tree are drawn again.
    for (const s of all) for (const el of list.querySelectorAll(`[data-fit="${s.id}"]`)) el.replaceWith(fit(s));
    for (const s of all) for (const el of panel.querySelectorAll(`[data-fits="${s.id}"]`)) el.replaceWith(fits(s));
    for (const s of all) for (const el of panel.querySelectorAll(`[data-people="${s.id}"]`)) el.replaceWith(whom(s));
    if (view.fits) drawList();
    drawGaps();
  };
  const run = async (work, focus) => { try { await work(); } catch (error) { toast(error.message); } await refresh(focus).catch((error) => toast(error.message)); };

  const flip = (about, id) => { if (view[about].has(id)) view[about].delete(id); else view[about].add(id); drawFilters(); drawList(); };
  const clear = () => { for (const [x] of FILTERS) view[x].clear(); Object.assign(view, { q: "", fits: false, on: false }); search.value = ""; drawFilters(); drawList(); };

  // Choosing what to see ---------------------------------------------------------------------

  const search = h("input", { type: "search", placeholder: "Find a name or place", "aria-label": "Find a source", value: view.q, oninput: (e) => { view.q = e.target.value.trim(); drawFilters(); drawList(); } });
  const chosen = h("div", { class: "row source-chosen" });
  function chips() {
    const picked = FILTERS.flatMap(([about]) => {
      const names = new Map(all.flatMap((s) => tags(s, about)));
      return [...view[about]].map((id) => h("button", { type: "button", class: "tag tag-button", "aria-label": `Stop filtering by ${names.get(id) || id}`, onclick: () => flip(about, id) }, names.get(id) || id, h("span", { "aria-hidden": "true" }, " ×")));
    });
    const found = shown(), on = found.filter((s) => s.enabled).length;
    chosen.replaceChildren(h("span", { class: "soft small", role: "status" }, `${found.length === all.length ? plural(all.length, "source") : `${found.length} of ${plural(all.length, "source")}`}, ${on} on`), ...picked,
      ...narrowed() ? [h("button", { type: "button", class: "link small", onclick: clear }, "Clear filters")] : []);
  }
  const folds = () => narrowed() ? foldedNow : folded;
  const fold = (keys, on) => {
    for (const key of keys) if (on) folds().add(key); else folds().delete(key);
    try { localStorage.setItem(FOLDED, JSON.stringify([...folded])); } catch { /* a browser that keeps nothing starts afresh */ }
  };
  const narrowed = () => Boolean(view.q || view.fits || view.on || FILTERS.some(([x]) => view[x].size));
  const open = new Set(); // menus left open, so several tags can be ticked in a row
  function drawFilters() {
    foldedNow.clear();
    const pick = ([about, name]) => {
      const count = new Map();
      // The numbers say what each choice would leave, given everything else that is chosen.
      for (const s of all) for (const [id, label] of tags(s, about)) if (!count.has(id)) count.set(id, [label, 0]);
      for (const s of shown(about)) for (const [id] of tags(s, about)) count.get(id)[1] += 1;
      const order = setup[about] ? Object.keys(setup[about]) : null;
      const entries = [...count].filter(([id, [, n]]) => n || view[about].has(id)).sort((a, b) => order ? order.indexOf(a[0]) - order.indexOf(b[0]) : a[1][0].localeCompare(b[1][0]));
      const box = menu(view[about].size ? `${name} (${view[about].size})` : name, h("div", { class: "options" }, entries.length ? entries.map(([id, [label, n]]) => check(`${label} (${n})`, `${about}-${id}`, view[about].has(id), () => {
        flip(about, id);
        filters.querySelector(`[name="${CSS.escape(`${about}-${id}`)}"]`)?.focus();
      })) : h("p", { class: "soft small" }, "Nothing left to choose")));
      box.open = open.has(about);
      box.classList.toggle("chosen", view[about].size > 0);
      box.addEventListener("toggle", () => { if (!box.isConnected) return; if (box.open) open.add(about); else open.delete(about); });
      return box;
    };
    const toggle = (label, key) => h("button", { type: "button", "aria-pressed": String(view[key]), "data-toggle": key, onclick: () => { view[key] = !view[key]; drawFilters(); drawList(); filters.querySelector(`[data-toggle="${key}"]`).focus(); } }, label);
    filters.replaceChildren(...FILTERS.map(pick), toggle("Fits my tree", "fits"), toggle("Turned on", "on"));
    chips();
  }
  const group = h("select", { "aria-label": "Group by", onchange: (e) => { view.group = e.target.value; drawList(); } }, GROUPS.map(([id, name]) => h("option", { value: id, selected: view.group === id }, name)));
  const bar = h("div", { class: "source-bar" }, h("div", { class: "source-tools" }, search, group, filters), chosen);

  // One source -------------------------------------------------------------------------------

  const fit = (s) => {
    const n = people(s).length;
    return h("span", { class: `source-fit ${n ? "" : "soft"}`, "data-fit": s.id, title: tree ? `Fits ${plural(n, "person", "people")} in your tree` : null }, !tree || s.access === "own" ? "" : n ? `Fits ${n}` : "Fits none");
  };
  const fits = (s) => {
    const n = people(s).length;
    return h("span", { "data-fits": s.id }, treeFailed ? "Could not be compared with your tree" : !tree ? "Comparing with your tree…" : n ? `Fits ${plural(n, "person", "people")} in your tree` : "Fits nobody in your tree");
  };
  const track = (s) => !s.record.searches && !s.record.found ? "Nothing searched yet"
    : [plural(s.record.searches, "search", "searches"), `${plural(s.record.found, "record")} found`, `${s.record.accepted} accepted`].join(", ");
  const whom = (s) => {
    const ids = people(s);
    return h("div", { "data-people": s.id }, ids.length ? h("details", {}, h("summary", {}, `Who it fits (${ids.length})`), h("p", { class: "source-people" }, ids.slice(0, 40).map((id) =>
      h("a", { href: `#/person/${tree.names[id].personId}` }, tree.names[id].name || "No name")), ids.length > 40 && h("span", { class: "soft" }, `and ${ids.length - 40} more`))) : null);
  };
  const post = (s, json) => api("source/" + s.id, { method: "POST", json });

  const say = (words, most = 3) => words.length > most + 1 ? `${words.slice(0, most).join(", ")} and ${words.length - most} more` : words.join(", ");
  const kinds = (s) => say(s.good_for.map((x, n) => { const word = setup.good_for[x].replace(/ records$/, ""); return n && !/^(Bible|DNA)/.test(word) ? word[0].toLowerCase() + word.slice(1) : word; }));
  const turnOne = (s, where) => h("input", { type: "checkbox", role: "switch", class: "switch", checked: s.enabled, disabled: Boolean(s.fixed), "aria-label": `Use ${s.name}`, [where]: s.id, title: s.fixed ? `${s.fixed} in .env decides this.` : null,
    onchange: (e) => { const on = e.target.checked; e.target.disabled = true; run(() => post(s, { enabled: on }), `[${where}="${s.id}"]`); } });
  const overridden = (s) => s.set_aside.length > 0 && h("span", { class: "tag warn" }, "Overridden");

  // One line of the list. Anywhere on it opens the panel, and the arrow keys go from name to name.
  function row(s) {
    const barred = Object.keys(s.unlocks).filter((x) => !s.set_aside.includes(x));
    return h("li", { class: `source ${s.enabled ? "" : "off"} ${view.open === s.id ? "here" : ""}`, onclick: (e) => { if (!e.target.closest("button, input")) choose(s.id); } },
      turnOne(s, "data-switch"),
      h("button", { type: "button", class: "link source-title", "aria-expanded": String(view.open === s.id), "data-source": s.id, title: s.about, onclick: () => choose(s.id), onkeydown: step }, s.name),
      h("span", { class: "source-kinds soft" }, kinds(s)), h("span", { class: "source-where soft" }, s.where[0] === "Anywhere" ? "" : say(s.where, 1)),
      h("span", { class: "source-rules" }, barred.length > 0 && !s.set_aside.length && h("span", { class: "soft", title: s.rules }, `No ${barred.map((x) => x === "ai" ? "AI" : x).join(" or ")}`), overridden(s)),
      fit(s), h("span", { class: "source-state" }, s.enabled && s.status.tone && s.status.tone !== "good" ? h("span", { class: `tag ${s.status.tone}`, title: s.status.why || null }, s.status.label)
        : h("span", { class: "soft" }, s.record.found ? `${s.record.found} found` : s.record.searches ? plural(s.record.searches, "search", "searches") : "")));
  }
  function step(e) {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const names = [...list.querySelectorAll(".source-title")], next = names[names.indexOf(e.target) + (e.key === "ArrowDown" ? 1 : -1)];
    if (!next) return;
    e.preventDefault();
    next.focus();
    if (view.open) choose(next.dataset.source, true);
  }

  // Open a source in the panel, or close it when it is the one already there.
  function choose(id, stay = false) {
    view.open = view.open === id && !stay ? "" : id;
    for (const el of list.querySelectorAll(".source")) {
      const name = el.querySelector(".source-title"), here = name.dataset.source === view.open;
      el.classList.toggle("here", here);
      name.setAttribute("aria-expanded", String(here));
    }
    drawPanel();
    panel.scrollTop = 0;
  }
  function drawPanel() {
    const s = all.find((x) => x.id === view.open);
    layout.classList.toggle("split", Boolean(s));
    panel.hidden = !s;
    if (!s) return panel.replaceChildren();
    const close = () => { const id = view.open; choose(id); list.querySelector(`[data-source="${id}"]`)?.focus(); };
    panel.onkeydown = (e) => { if (e.key === "Escape") close(); };
    const tag = (about, id, label, tone = "") => h("button", { type: "button", class: `tag tag-button ${tone}`, title: "Show only sources with this tag", onclick: () => { flip(about, id); drawPanel(); }, "aria-pressed": String(view[about].has(id)) }, label);
    panel.replaceChildren(h("div", { class: "source-panel-head" }, turnOne(s, "data-panel-switch"), h("h2", {}, s.name), h("button", { type: "button", class: "link", onclick: close }, "Close")),
      h("p", { class: "soft small source-facts" }, meta([setup.access[s.access], s.access !== "own" && fits(s), track(s), s.record.last && `Last worked ${when(s.record.last)}`, s.where[0] !== "Anywhere" && s.where.join(", ")])),
      h("div", { class: "source-tags" }, s.enabled && tag("status", s.status.id, s.status.label, s.status.tone), overridden(s), s.usage.filter((x) => !x.quiet).map((x) => tag("usage", x.id, x.label, x.tone)), s.good_for.map((x) => tag("good_for", x, setup.good_for[x], "plain"))),
      ...about(s));
  }

  const part = (title, ...content) => h("section", { class: "source-part" }, h("h4", {}, title), content);

  function about(s) {
    const quiet = s.usage.filter((x) => x.quiet).map((x) => x.label);
    return [h("p", {}, s.about, s.limits_note && ` ${s.limits_note}.`), s.fixed && h("p", { class: "soft small" }, `${s.fixed} in .env decides whether this is on.`),
      connection(s),
        part("Usage policy", s.usage.length ? h("p", {}, s.policy.note ? s.policy.note + "." : "Nobody has read its terms for this app yet, so nothing is claimed about them.") : h("p", {}, "These are yours, so nobody else’s rules apply."),
          quiet.length ? h("p", { class: "soft small" }, quiet.join(". ") + ".") : null,
          h("p", { class: "small" }, meta([outside(s.policy.url, "Read its terms"), s.policy.read && `Read on ${new Date(s.policy.read + "T12:00").toLocaleDateString([], { dateStyle: "medium" })}`])),
          usageRules(s)), whom(s),
      part("Limits", limits(s))].filter(Boolean);
  }

  // Keys, whether it works, and a way to find out.
  function connection(s) {
    const test = async () => {
      let said;
      try { said = (await api(`source/${s.id}/test`, { method: "POST" })).message; } finally { await refresh(`[data-source="${s.id}"]`); }
      toast(said);
    };
    const automatic = s.mode === "automatic";
    const keys = s.id === "web-search" ? h("p", {}, h("a", { href: "#/settings/web" }, "Choose the search engine and enter its address or key")) : s.credentials.length ? form({ class: "stack" }, async (el) => {
      await post(s, { credentials: values(el) });
      toast("Saved. Testing…");
      await test();
    }, s.credentials.map((c) => h("div", {}, field(c.label, c.name, { type: "password", required: true, disabled: Boolean(c.fixed), hint: c.fixed && `Set by ${c.fixed} in .env.`, autocomplete: "off", placeholder: c.saved ? "Saved. Enter a new one to replace it." : "" }),
      outside(c.help_url, "Get a key", { class: "small" }))), s.credentials.some((c) => !c.fixed) && h("button", { type: "submit" }, "Save and test")) : null;
    const paid = s.access === "paid" || s.access === "account";
    return part(automatic || s.set_aside.includes("programs") ? "Connection" : "Getting in", s.enabled && s.status.why && h("p", { class: ["bad", "warn"].includes(s.status.tone) ? "note" : "soft" }, s.status.why, s.status.until && ` It goes on ${new Date(s.status.until).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}.`),
      keys, paid && check(s.access === "paid" ? "I have a subscription or access through a library" : "I have an account there", "account", s.limits.account, (e) => run(() => post(s, { account: e.target.checked }), `[data-source="${s.id}"]`)),
      h("div", { class: "row gap-small" }, automatic && !s.missing.length && act("Test", test, { busy: "Testing…" }), outside(s.website, "Open the site"),
        s.own && [act("Edit", () => ownSource(s)), act("Remove", async () => {
          if (!confirm(`Remove ${s.name}?\n\nSearches prepared there are removed too. Records you brought from it stay.`)) return;
          await api("sources/own/" + s.id, { method: "DELETE" });
          toast("Removed.");
          await refresh();
        }, { class: "danger" })]));
  }

  // Off unless the user reads what the source asks and decides otherwise. Kept apart for each source.
  const USES = { ai: ["Let models read its records", "AI"], programs: ["Let the agent open it by itself", "programs"] };
  const usageRules = (s) => s.rules && h("div", { class: s.set_aside.length ? "note" : "" }, s.set_aside.length > 0 && h("p", { class: "small" }, h("strong", {}, `Its rule on ${s.set_aside.map((x) => USES[x][1]).join(" and on ")} is overridden. `), s.rules + "."),
    s.override_fixed ? h("p", { class: "soft small" }, `${s.override_fixed} in .env decides whether its rules are overridden.`)
      : [h("p", { class: "small" }, "Override its rules:"), Object.entries(s.unlocks).map(([use, does]) => check(USES[use][0], `override_${use}`, s.set_aside.includes(use), (e) => {
        const on = e.target.checked;
        if (on && !confirm(`${s.name}\n\n${s.rules}.\n\nIf you override this: ${does}.\n\nAnything the site does about it falls on you. Continue?`)) { e.target.checked = false; return; }
        run(() => post(s, { [`override_${use}`]: on }), `[data-source="${s.id}"]`);
      }))]);

  function limits(s) {
    const l = s.limits;
    let who = { id: l.who_id, name: l.who_name };
    const picked = h("p", { class: "small" });
    const say = (kind) => picked.replaceChildren(...kind === "everyone" ? [] : [who.name ? `${kind === "branch" ? "For the ancestors of " : "Only for "}${who.name}${kind === "branch" ? ", and for them" : ""}. ` : "Nobody chosen yet. ",
      h("button", { type: "button", class: "link", onclick: () => {
        const box = dialog("Who is this source for?", chooser((p) => { who = p; say(el.elements.who.value); box.close(); }));
      } }, "Choose someone")]);
    const el = form({ class: "stack" }, async (f) => {
      const v = values(f), hour = (x) => x === "" ? null : Number(x);
      await post(s, { limits: { per_day: Number(v.per_day) || 0, work_from: hour(v.work_from), work_to: hour(v.work_to), who: v.who, who_id: v.who === "everyone" ? 0 : who.id || 0 } });
      toast("Saved.");
      await refresh(`[data-source="${s.id}"]`);
    }, h("div", { class: "fields" }, field("Most searches a day", "per_day", { type: "number", min: 0, max: 100000, value: l.per_day || "", placeholder: "No limit", hint: `${s.today} today. Opening a record counts as one.` }),
      field("From", "work_from", { value: l.work_from ?? "", options: HOURS(0) }), field("Until", "work_to", { value: l.work_to ?? "", options: HOURS(1), hint: `Time zone ${setup.timezone}` }),
      field("Use it for", "who", { value: l.who, options: [["everyone", "Everyone"], ["branch", "One branch"], ["person", "One person"]], onchange: (e) => say(e.target.value) })), picked, h("button", { type: "submit" }, "Save limits"));
    say(l.who);
    return el;
  }

  // The list ---------------------------------------------------------------------------------

  async function turn(on, off, why) {
    const { changed, kept } = await api("sources/switch", { method: "POST", json: { on, off, why } });
    toast((changed ? `${plural(changed, "source")} changed.` : "Nothing to change.") + (kept.length ? ` .env decides about ${kept.join(", ")}.` : ""));
    await refresh();
  }

  let keys = [];
  const everyFold = h("button", { type: "button", class: "link small source-fold-all", onclick: () => { fold(keys, keys.some((k) => !folds().has(k))); drawList(); everyFold.focus(); } });
  function foldAll() {
    everyFold.textContent = keys.some((k) => !folds().has(k)) ? "Collapse all" : "Expand all";
    everyFold.hidden = view.group === "order" || keys.length < 2;
    if (!everyFold.isConnected || everyFold.parentElement !== chosen) chosen.append(everyFold);
  }

  function drawList() {
    const found = shown();
    chips();
    if (!found.length) return list.replaceChildren(h("p", { class: "nothing" }, "No source has all of that. Clear a filter to see more."));
    if (view.group === "order") { foldAll(); return list.replaceChildren(ordered(found)); }
    const groups = new Map();
    for (const s of found) for (const [id, label] of tags(s, view.group)) {
      if (!groups.has(id)) groups.set(id, [label, []]);
      groups.get(id)[1].push(s);
    }
    const order = setup[view.group] ? Object.keys(setup[view.group]) : null;
    // While filtering by a tag of this kind, only its own groups are of interest.
    const wanted = [...groups].filter(([id]) => !view[view.group]?.size || view[view.group].has(id));
    wanted.sort((a, b) => order ? order.indexOf(a[0]) - order.indexOf(b[0]) : a[1][0].localeCompare(b[1][0]));
    list.replaceChildren(...wanted.map(([id, [label, here]]) => {
      const key = `${view.group}:${id}`, on = here.filter((s) => s.enabled).length, show = !folds().has(key);
      const rows = h("ul", { class: "list source-rows", hidden: !show }, show && here.map(row));
      const title = h("button", { type: "button", class: "link source-fold", "aria-expanded": String(show), onclick: () => {
        const now = rows.hidden;
        fold([key], !now);
        if (now) rows.replaceChildren(...here.map(row));
        rows.hidden = !now;
        title.setAttribute("aria-expanded", String(now));
        foldAll();
      } }, label);
      return h("section", { class: "source-group" }, h("div", { class: "source-group-head" }, h("h2", {}, title), h("span", { class: "soft small" }, `${on} of ${here.length} on`),
        h("div", { class: "row" }, on < here.length && act("Turn all on", () => turn(here.map((s) => s.id), [], label), { class: "link small", "aria-label": `Turn on all under ${label}` }), on > 0 && act("Turn all off", () => turn([], here.map((s) => s.id), label), { class: "link small", "aria-label": `Turn off all under ${label}` }))), rows);
    }));
    keys = wanted.map(([id]) => `${view.group}:${id}`);
    foldAll();
  }

  // The order they are tried in: drag a source, or use its arrows.
  function ordered(found) {
    const mine = setup.order === "mine", ids = all.map((s) => s.id);
    const save = async (by, order = ids, focus = "") => { await run(() => api("sources/order", { method: "POST", json: { by, ids: by === "mine" ? order : [] } }), focus); };
    const move = (id, before, focus) => {
      const rest = ids.filter((x) => x !== id), at = before === null ? rest.length : rest.indexOf(before);
      rest.splice(at, 0, id);
      if (rest.join() !== ids.join()) save("mine", rest, focus);
    };
    let held = null;
    const items = found.map((s, n) => {
      const el = h("li", { class: `source-order ${s.enabled ? "" : "off"}`, draggable: mine }, mine && h("span", { class: "grip", "aria-hidden": "true" }, "⠿"), h("span", { class: "source-number" }, String(n + 1)),
        h("span", { class: "source-main" }, h("span", { class: "name" }, s.name), " ", h("span", { class: "soft small" }, meta([setup.access[s.access], track(s), !s.enabled && "Off"]))),
        mine && h("span", { class: "row nowrap" }, h("button", { type: "button", "aria-label": `Move ${s.name} up`, disabled: n === 0, "data-up": s.id, onclick: () => move(s.id, found[n - 1].id, `[data-up="${s.id}"]`) }, "↑"),
          h("button", { type: "button", "aria-label": `Move ${s.name} down`, disabled: n === found.length - 1, "data-down": s.id, onclick: () => move(s.id, found[n + 2]?.id ?? null, `[data-down="${s.id}"]`) }, "↓")));
      if (!mine) return el;
      el.addEventListener("dragstart", (e) => { held = s.id; e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", s.name); el.classList.add("held"); });
      el.addEventListener("dragend", () => { held = null; el.classList.remove("held"); for (const x of items) x.classList.remove("above", "below"); });
      const under = (e) => e.clientY > el.getBoundingClientRect().top + el.offsetHeight / 2;
      el.addEventListener("dragover", (e) => { if (!held) return; e.preventDefault(); for (const x of items) x.classList.remove("above", "below"); el.classList.add(under(e) ? "below" : "above"); });
      el.addEventListener("drop", (e) => { if (!held) return; e.preventDefault(); if (held !== s.id) move(held, under(e) ? found[n + 1]?.id ?? null : s.id); });
      return el;
    });
    return h("section", {}, h("div", { class: "fields source-order-by" }, field("Decided by", "order", { value: setup.order, options: [["track record", "Track record"], ["mine", "My own order"]], onchange: (e) => save(e.target.value) })),
      h("p", { class: "soft" }, mine ? "The agent goes from top to bottom. Drag a source, or use its arrows. What an answer asked for still comes first."
        : "For each person, sources that delivered for people of about the same place and time come first, and those that keep finding nothing come last. Paid sources come after free ones. This is the order it starts from."),
      h("ol", { class: "list boxed source-orders" }, items));
  }

  // Sets of sources, and what no source covers -------------------------------------------------

  function drawSets() {
    const names = (ids) => ids.map((id) => all.find((s) => s.id === id)?.name).join(", ");
    sets.replaceChildren(menu("Use a set", setup.profiles.map((p) => {
      const now = !p.on.length && !p.off.length;
      return act(now ? `${p.name} ✓` : p.name, async () => {
        if (now) return toast("Your sources are already set this way.");
        if (!confirm(`${p.name}\n\n${p.about}.\n${p.on.length ? `\nTurns on: ${names(p.on)}.` : ""}${p.off.length ? `\nTurns off: ${names(p.off)}.` : ""}\n\nWeb search stays as it is.`)) return;
        await turn(p.on, p.off, p.name);
      }, { title: p.about + "." });
    })));
  }

  function drawGaps() {
    if (treeFailed) return gaps.replaceChildren(h("p", { class: "error" }, "The sources could not be compared with your tree."));
    if (!tree) return gaps.replaceChildren(h("p", { class: "soft" }, "Looking for records none of your sources covers…"));
    const left = [tree.living && `${plural(tree.living, "person", "people")} who may be living`, tree.unknown && `${plural(tree.unknown, "person", "people")} with no place or year known, or nothing basic missing`].filter(Boolean);
    const note = left.length ? h("p", { class: "soft small" }, `Not counted: ${left.join(", and ")}.`) : null;
    if (!tree.gaps.length) return gaps.replaceChildren(h("details", { class: "source-gaps" }, h("summary", {}, "Coverage gaps: none found"),
      h("p", { class: "gap-small" }, "For everyone whose place and years are known, a source you have on can hold their missing birth, marriage, death or census records. It may still not have the one you need."), note));
    const wasOpen = gaps.querySelector("[data-gaps]")?.open ?? false;
    gaps.replaceChildren(h("details", { class: "source-gaps", "data-gaps": "", open: wasOpen }, h("summary", {}, `Coverage gaps (${tree.gaps.length + tree.more_gaps})`),
      h("ul", { class: "list boxed gap-small" }, tree.gaps.map((g) => h("li", {}, h("div", {}, h("strong", {}, g.text + "."), " ", h("span", { class: "soft small" }, g.people.slice(0, 3).map((id) => tree.names[id].name).join(", ") + (g.people.length > 3 ? ` and ${g.people.length - 3} more` : ""))),
        g.could.length ? h("div", { class: "row gap-small" }, h("span", { class: "soft small" }, "Could fill it:"), g.could.map((id) => all.find((s) => s.id === id)).filter(Boolean).map((s) => s.enabled || s.fixed || s.missing.length
          ? h("button", { type: "button", onclick: () => reveal(s) }, `${s.name}${s.missing.length ? ", needs a key" : s.enabled ? ", limited to some people" : ""}`) : act(`Turn on ${s.name}`, () => turn([s.id], [], "to fill a gap"), { title: setup.access[s.access] })))
          : h("div", { class: "row gap-small" }, h("span", { class: "soft small" }, "None of the sources here holds these."), act("Add a source", () => ownSource()))))),
      tree.more_gaps ? h("p", { class: "soft small" }, `And ${tree.more_gaps} more.`) : null, note));
  }

  function reveal(s) {
    view.open = s.id;
    for (const [id] of tags(s, view.group === "order" ? "how" : view.group)) folded.delete(`${view.group}:${id}`);
    clear();
    drawPanel();
    const el = list.querySelector(`[data-source="${s.id}"]`);
    el?.scrollIntoView({ block: "center" });
    el?.focus();
  }

  // A site of the user's own -------------------------------------------------------------------

  function ownSource(s) {
    const x = s?.entered || { records: [], places: [], cost: "open", ai: "unchecked", programs: "unchecked", bulk: "unchecked" };
    const kinds = setup.records.map((r) => check(setup.good_for[r], `kind-${r}`, x.records.includes(r)));
    const stand = (label, name, yes, no) => field(label, name, { value: x[name], options: [["unchecked", "Not checked"], ["allowed", yes], ["barred", no], ["silent", "Not mentioned"]] });
    const box = dialog(s ? `Edit ${s.name}` : "Add a source", form({ class: "stack" }, async (el) => {
      const v = values(el), year = (n) => n === "" ? null : Number(n);
      const { id } = await api("sources/own", { method: "POST", json: { id: s?.id || "", name: v.name, website: v.website, search: v.search, about: v.about, records: setup.records.filter((r) => v[`kind-${r}`]),
        places: v.places.split(",").map((p) => p.trim()).filter(Boolean), first: year(v.first), last: year(v.last), cost: v.cost, ai: v.ai, programs: v.programs, bulk: v.bulk, terms: v.terms } });
      box.close();
      toast(s ? "Saved." : "Added. The agent prepares searches there, and you open them.");
      view.open = id;
      await refresh(`[data-source="${id}"]`);
    }, h("p", { class: "soft" }, "The agent prepares searches here for the people it fits. It opens the site itself only if the site bars programs and you override that."),
    h("div", { class: "fields" }, field("Name", "name", { value: x.name || "", required: true, maxLength: 80, wide: true }), field("Address", "website", { value: x.website || "", required: true, type: "url", placeholder: "https://", wide: true }),
      field("Search address, if it has one", "search", { value: x.search || "", wide: true, placeholder: "https://records.example.org/?first={given}&last={surname}", hint: "The app fills in {given}, {surname}, {name}, {birth_year}, {death_year} and {place}." }),
      field("What it has", "about", { value: x.about || "", maxLength: 400, wide: true }), field("States or countries it covers", "places", { value: x.places.join(", "), placeholder: "Ohio, Ireland. Empty means anywhere", wide: true }),
      field("From year", "first", { type: "number", min: 1000, max: 2200, value: x.first ?? "" }), field("To year", "last", { type: "number", min: 1000, max: 2200, value: x.last ?? "" }),
      field("Access", "cost", { value: x.cost, options: [["open", "Free and open"], ["free", "Free, account needed"], ["paid", "Paid"]] })),
    h("fieldset", { class: "source-kinds" }, h("legend", {}, "Kinds of record"), kinds),
    h("div", { class: "fields" }, stand("May AI read its records?", "ai", "Allowed", "Not allowed"), stand("May programs use it?", "programs", "Allowed", "Not allowed"), stand("Bulk download?", "bulk", "Allowed", "Not allowed"),
      field("Address of its terms", "terms", { value: x.terms || "", type: "url", wide: true })),
    h("p", { class: "soft small" }, "If AI is not allowed, what you bring from it goes to no model unless you override that."), h("button", { type: "submit", class: "main" }, s ? "Save" : "Add")));
  }

  redraw();
  measure();
  follow();
  return [heading("Sources", { about: h("p", {}, "Where the agent looks. Select a source for its setup, terms and limits."), actions: [sets, act("Add a source", () => ownSource(), { class: "main" })] }),
    gaps, bar, layout];
}
