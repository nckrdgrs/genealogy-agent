// The Sources page: what each source is, what it allows, how it is doing, and who it is used for.

import { act, api, check, chooser, field, form, h, heading, menu, meta, outside, plural, toast, values, when } from "./core.js";
import { dialog } from "./person-more.js";

const GROUPS = [["access", "Access"], ["good_for", "Kind of record"], ["where", "Country"], ["usage", "Usage policy"], ["status", "Status"], ["order", "Order they are tried in"]];
const HOURS = (from) => [["", "Any hour"], ...[...Array(24).keys()].map((n) => [n + from, `${String(n + from).padStart(2, "0")}:00`])];
const ANY = ["access", "status", "where"]; // one of the chosen tags is enough here; in the others a source needs them all

// What is chosen on the page, kept while it is open and when coming back to it.
const view = { q: "", group: "access", fits: false, on: false, access: new Set(), usage: new Set(), good_for: new Set(), where: new Set(), status: new Set() };
const unfolded = new Set();

export async function sources() {
  let [all, setup] = await Promise.all([api("sources"), api("sources/setup")]);
  let tree = null, treeFailed = false;
  const list = h("div", { "aria-live": "off" }), bar = h("div", { class: "source-bar" }), sets = h("div", {}), gaps = h("div", {});

  // The tags of a source under one heading, each as [id, label].
  const tags = (s, about) => ({
    access: () => [[s.access, setup.access[s.access]]],
    good_for: () => s.good_for.map((x) => [x, setup.good_for[x]]),
    where: () => s.where.map((x) => [x, x]),
    usage: () => s.usage.map((x) => [x.id, x.label]),
    status: () => [[s.status.id, s.status.label]],
  })[about]();
  const people = (s) => tree?.fit[s.id] || [];
  const shown = () => all.filter((s) => {
    const words = `${s.name} ${s.about} ${s.where.join(" ")}`.toLowerCase();
    return view.q.toLowerCase().split(/\s+/).every((w) => words.includes(w)) && (!view.fits || !tree || people(s).length) && (!view.on || s.enabled)
      && ["access", "usage", "good_for", "where", "status"].every((about) => {
        const has = new Set(tags(s, about).map(([id]) => id)), chosen = [...view[about]];
        return !chosen.length || (ANY.includes(about) ? chosen.some((x) => has.has(x) || (about === "where" && has.has("Anywhere"))) : chosen.every((x) => has.has(x)));
      });
  });

  const redraw = () => { drawBar(); drawList(); drawSets(); drawGaps(); };
  // Reads everything again after a change, and keeps the keyboard where it was.
  const refresh = async (focus = "") => {
    [all, setup] = await Promise.all([api("sources"), api("sources/setup")]);
    redraw();
    if (focus) list.querySelector(focus)?.focus();
    measure();
  };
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
    for (const s of all) for (const el of list.querySelectorAll(`[data-fit="${s.id}"]`)) el.replaceWith(fits(s));
    for (const s of all) for (const el of list.querySelectorAll(`[data-people="${s.id}"]`)) el.replaceWith(whom(s));
    if (view.fits) drawList();
    drawGaps();
  };
  const run = async (work, focus) => { try { await work(); } catch (error) { toast(error.message); } await refresh(focus).catch((error) => toast(error.message)); };

  const flip = (about, id) => { if (view[about].has(id)) view[about].delete(id); else view[about].add(id); drawBar(); drawList(); };
  const clear = () => { for (const x of ["access", "usage", "good_for", "where", "status"]) view[x].clear(); Object.assign(view, { q: "", fits: false, on: false }); drawBar(); drawList(); };

  // Choosing what to see ---------------------------------------------------------------------

  const search = h("input", { type: "search", placeholder: "Name or place", "aria-label": "Find a source", value: view.q, oninput: (e) => { view.q = e.target.value.trim(); drawList(); chips(); } });
  const chosen = h("div", { class: "row source-chosen" });
  function chips() {
    const picked = ["access", "usage", "good_for", "where", "status"].flatMap((about) => {
      const names = new Map(all.flatMap((s) => tags(s, about)));
      return [...view[about]].map((id) => h("button", { type: "button", class: "tag tag-button", "aria-label": `Stop filtering by ${names.get(id) || id}`, onclick: () => flip(about, id) }, names.get(id) || id, h("span", { "aria-hidden": "true" }, " ×")));
    });
    const n = shown().length;
    chosen.replaceChildren(h("span", { class: "soft", role: "status" }, n === all.length ? plural(n, "source") : `${n} of ${plural(all.length, "source")}`), ...picked,
      ...picked.length || view.q || view.fits || view.on ? [h("button", { type: "button", class: "link", onclick: () => { search.value = ""; clear(); } }, "Clear filters")] : []);
  }
  const open = new Set(); // menus left open, so several tags can be ticked in a row
  function drawBar() {
    const pick = (about, name) => {
      const count = new Map();
      for (const s of all) for (const [id, label] of tags(s, about)) count.set(id, [label, (count.get(id)?.[1] || 0) + 1]);
      const order = about === "access" ? Object.keys(setup.access) : about === "good_for" ? Object.keys(setup.good_for) : null;
      const entries = [...count].sort((a, b) => order ? order.indexOf(a[0]) - order.indexOf(b[0]) : a[1][0].localeCompare(b[1][0]));
      const box = menu(view[about].size ? `${name} (${view[about].size})` : name, h("div", { class: "options" }, entries.map(([id, [label, n]]) => check(`${label} (${n})`, `${about}-${id}`, view[about].has(id), () => {
        flip(about, id);
        bar.querySelector(`[name="${CSS.escape(`${about}-${id}`)}"]`)?.focus();
      }))));
      box.open = open.has(about);
      box.addEventListener("toggle", () => { if (!box.isConnected) return; if (box.open) open.add(about); else open.delete(about); });
      return box;
    };
    bar.replaceChildren(h("label", {}, "Find", search), h("label", {}, "Group by", h("select", { onchange: (e) => { view.group = e.target.value; drawList(); } }, GROUPS.map(([id, name]) => h("option", { value: id, selected: view.group === id }, name)))),
      pick("access", "Access"), pick("usage", "Usage policy"), pick("good_for", "Good for"), pick("where", "Country"), pick("status", "Status"),
      check("Fits my tree", "fits", view.fits, (e) => { view.fits = e.target.checked; chips(); drawList(); }), check("Turned on", "on", view.on, (e) => { view.on = e.target.checked; chips(); drawList(); }));
    chips();
  }

  // One source -------------------------------------------------------------------------------

  const fits = (s) => {
    const n = people(s).length;
    return h("span", { "data-fit": s.id }, treeFailed ? "Could not be compared with your tree" : !tree ? "Comparing with your tree…" : n ? `Fits ${plural(n, "person", "people")} in your tree` : "Fits nobody in your tree");
  };
  const track = (s) => !s.record.searches && !s.record.found ? "Nothing searched yet"
    : [plural(s.record.searches, "search", "searches"), `${plural(s.record.found, "record")} found`, `${s.record.accepted} accepted`].join(", ");
  const whom = (s) => {
    const ids = people(s);
    return h("div", { "data-people": s.id }, ids.length ? h("details", {}, h("summary", {}, `Who it fits (${ids.length})`), h("p", { class: "source-people" }, ids.slice(0, 40).map((id) =>
      h("a", { href: `#/person/${tree.names[id].personId}` }, tree.names[id].name || "No name")), ids.length > 40 && h("span", { class: "soft" }, `and ${ids.length - 40} more`))) : null);
  };
  const post = (s, json) => api("source/" + s.id, { method: "POST", json });

  function row(s) {
    const body = h("div", { class: "source-body", id: `about-${view.group}-${s.id}`, hidden: !unfolded.has(s.id) });
    if (unfolded.has(s.id)) body.append(...about(s));
    const name = h("button", { type: "button", class: "link source-title", "aria-expanded": String(unfolded.has(s.id)), "data-source": s.id, onclick: () => {
      const show = body.hidden;
      if (show) { unfolded.add(s.id); body.replaceChildren(...about(s)); } else unfolded.delete(s.id);
      body.hidden = !show;
      name.setAttribute("aria-expanded", String(show));
    } }, s.name);
    const tag = (about, id, label, tone = "") => h("button", { type: "button", class: `tag tag-button ${tone}`, "aria-pressed": String(view[about].has(id)), title: `Show only sources with this tag`, onclick: () => flip(about, id) }, label);
    return h("li", { class: `source ${s.enabled ? "" : "off"}` },
      h("input", { type: "checkbox", role: "switch", class: "switch", checked: s.enabled, disabled: Boolean(s.fixed), "aria-label": `Use ${s.name}`, "data-switch": s.id, title: s.fixed ? `${s.fixed} in .env decides this.` : "",
        onchange: (e) => { e.target.disabled = true; run(() => post(s, { enabled: e.target.checked }), `[data-switch="${s.id}"]`); } }),
      h("div", { class: "source-main" }, h("div", { class: "source-head" }, name,
        s.enabled && h("span", { class: `tag ${s.status.tone}`, title: s.status.why || null }, s.status.label), s.set_aside.length > 0 && h("span", { class: "tag warn" }, "Rules overridden")),
      h("p", { class: "soft small source-facts" }, meta([s.access !== "own" && fits(s), track(s), s.record.last && `Last worked ${when(s.record.last)}`, s.where[0] !== "Anywhere" && (s.where.length > 4 ? `${s.where.slice(0, 3).join(", ")} and ${s.where.length - 3} more` : s.where.join(", "))])),
      h("div", { class: "source-tags" }, view.group !== "access" && tag("access", s.access, setup.access[s.access]), s.usage.filter((x) => !x.quiet).map((x) => tag("usage", x.id, x.label, x.tone))),
      h("div", { class: "source-tags" }, s.good_for.map((x) => tag("good_for", x, setup.good_for[x], "plain"))), body));
  }

  const part = (title, ...content) => h("section", { class: "source-part" }, h("h4", {}, title), content);

  function about(s) {
    const quiet = s.usage.filter((x) => x.quiet).map((x) => x.label);
    return [h("p", {}, s.about, s.limits_note && ` ${s.limits_note}.`), s.fixed && h("p", { class: "soft small" }, `${s.fixed} in .env decides whether this is on.`),
      h("div", { class: "columns" }, h("div", {}, connection(s),
        part("Usage policy", s.usage.length ? h("p", {}, s.policy.note ? s.policy.note + "." : "Nobody has read its terms for this app yet, so nothing is claimed about them.") : h("p", {}, "These are yours, so nobody else’s rules apply."),
          quiet.length ? h("p", { class: "soft small" }, quiet.join(". ") + ".") : null,
          h("p", { class: "small" }, meta([outside(s.policy.url, "Read its terms"), s.policy.read && `Read on ${new Date(s.policy.read + "T12:00").toLocaleDateString([], { dateStyle: "medium" })}`])),
          usageRules(s)), whom(s)),
      part("Limits", limits(s)))].filter(Boolean);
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

  function drawList() {
    chips();
    const found = shown();
    if (!found.length) return list.replaceChildren(h("p", { class: "nothing" }, "No source has all of that. Clear a filter to see more."));
    if (view.group === "order") return list.replaceChildren(ordered(found));
    const groups = new Map();
    for (const s of found) for (const [id, label] of tags(s, view.group)) {
      if (!groups.has(id)) groups.set(id, [label, []]);
      groups.get(id)[1].push(s);
    }
    const order = view.group === "access" ? Object.keys(setup.access) : view.group === "good_for" ? Object.keys(setup.good_for) : null;
    // While filtering by a tag of this kind, only its own groups are of interest.
    const wanted = [...groups].filter(([id]) => !view[view.group].size || view[view.group].has(id));
    wanted.sort((a, b) => order ? order.indexOf(a[0]) - order.indexOf(b[0]) : a[1][0].localeCompare(b[1][0]));
    list.replaceChildren(...wanted.map(([, [label, here]]) => {
      const on = here.filter((s) => s.enabled).length;
      return h("section", { class: "block" }, h("div", { class: "row between source-group" }, h("h2", {}, label, h("span", { class: "soft small" }, ` ${on} of ${here.length} on`)),
        h("div", { class: "row" }, on < here.length && act("Turn all on", () => turn(here.map((s) => s.id), [], label), { "aria-label": `Turn on all under ${label}` }), on > 0 && act("Turn all off", () => turn([], here.map((s) => s.id), label), { "aria-label": `Turn off all under ${label}` }))),
      h("ul", { class: "list boxed sources" }, here.map(row)));
    }));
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
    sets.replaceChildren(h("div", { class: "row source-sets" }, h("span", { class: "soft" }, "Use a set:"), setup.profiles.map((p) => {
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
    const wasOpen = gaps.querySelector("[data-gaps]")?.open ?? true;
    gaps.replaceChildren(h("details", { class: "source-gaps", "data-gaps": "", open: wasOpen }, h("summary", {}, `Coverage gaps (${tree.gaps.length + tree.more_gaps})`),
      h("ul", { class: "list boxed gap-small" }, tree.gaps.map((g) => h("li", {}, h("div", {}, h("strong", {}, g.text + "."), " ", h("span", { class: "soft small" }, g.people.slice(0, 3).map((id) => tree.names[id].name).join(", ") + (g.people.length > 3 ? ` and ${g.people.length - 3} more` : ""))),
        g.could.length ? h("div", { class: "row gap-small" }, h("span", { class: "soft small" }, "Could fill it:"), g.could.map((id) => all.find((s) => s.id === id)).filter(Boolean).map((s) => s.enabled || s.fixed || s.missing.length
          ? h("button", { type: "button", onclick: () => reveal(s) }, `${s.name}${s.missing.length ? ", needs a key" : s.enabled ? ", limited to some people" : ""}`) : act(`Turn on ${s.name}`, () => turn([s.id], [], "to fill a gap"), { title: setup.access[s.access] })))
          : h("div", { class: "row gap-small" }, h("span", { class: "soft small" }, "None of the sources here holds these."), act("Add a source", () => ownSource()))))),
      tree.more_gaps ? h("p", { class: "soft small" }, `And ${tree.more_gaps} more.`) : null, note));
  }

  function reveal(s) {
    view.group = "access"; unfolded.add(s.id); search.value = ""; clear();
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
      unfolded.add(id);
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
  return [heading("Sources", { about: h("p", {}, "Where the agent looks. Select a source for its setup, terms and limits, or a tag to see only sources with it."), actions: act("Add a source", () => ownSource(), { class: "main" }) }),
    sets, gaps, bar, chosen, list];
}
