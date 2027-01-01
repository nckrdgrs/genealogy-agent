// The Logs page: everything the app reports about itself, newest first. New lines arrive by themselves until the page is held still.
import { act, api, field, h, heading, toast } from "./core.js";

const LEVEL = { detail: "Detail", normal: "Normal", warning: "Warning", error: "Error" };
const MOST = 2000; // lines kept on the page while new ones arrive
const wanted = { level: "", area: "", q: "" }; // kept while the user looks at other screens

const time = (iso) => new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" });

const line = (x) => h("div", { class: `log-line level-${x.level}`, "data-id": x.id },
  h("time", { dateTime: x.at, title: `${x.at}${x.worker ? `, ${x.worker}` : ""}` }, time(x.at)), h("span", { class: "log-level" }, LEVEL[x.level] || x.level), h("span", { class: "soft" }, x.area),
  h("div", { class: "log-text" }, x.text, x.trace && h("details", {}, h("summary", {}, "Where it went wrong"), h("pre", { class: "log-trace", tabIndex: 0 }, x.trace))));

export async function logs() {
  let newest = 0, asked = 0, held = false, seen = false;
  const list = h("div", { class: "logs", role: "log", "aria-live": "off", "aria-label": "What the app reported" });
  const none = h("p", { class: "nothing" }, "No line matches.");
  const ask = (extra) => api("logs?" + new URLSearchParams({ ...wanted, ...extra }));
  const file = h("a", { class: "button" }, "Download");

  const older = act("Show older", async () => {
    const mine = asked, page = await ask({ before: list.lastChild.dataset.id });
    if (mine !== asked) return;
    list.append(...page.entries.map(line));
    older.classList.toggle("hide", !page.more);
  });

  function fill(page) {
    list.replaceChildren(...page.entries.map(line));
    older.classList.toggle("hide", !page.more);
  }

  async function refresh(afresh) {
    const mine = afresh ? ++asked : asked, after = afresh ? 0 : newest;
    const page = await ask({ after });
    if (mine !== asked || (held && !afresh)) return;
    if (page.latest < newest) { newest = 0; return refresh(true); } // the log was started over
    newest = Math.max(page.latest, page.entries[0]?.id || 0);
    // More may have come than fits one answer. Start again rather than leave a gap.
    if (!after || page.more) fill(page);
    else if (page.entries.length) {
      list.prepend(...page.entries.map(line));
      while (list.children.length > MOST) { list.lastChild.remove(); older.classList.remove("hide"); }
    }
    none.classList.toggle("hide", Boolean(list.firstChild));
    return page;
  }

  function change(what) {
    Object.assign(wanted, what);
    file.href = "/api/logs/file?" + new URLSearchParams(wanted);
    refresh(true).catch((error) => toast(error.message));
  }

  const hold = h("button", { type: "button", onclick: () => {
    held = !held;
    hold.textContent = held ? "Go on" : "Hold still";
    if (!held) refresh().catch((error) => toast(error.message));
  } }, "Hold still");

  async function poll() {
    if (list.isConnected) seen = true; else if (seen) return;
    if (!document.hidden && !held) try { await refresh(); } catch { /* the next try may work */ }
    setTimeout(poll, 2000);
  }

  const first = await refresh(true);
  file.href = "/api/logs/file?" + new URLSearchParams(wanted);
  setTimeout(poll, 2000);
  let typing;
  return [heading("Logs", { about: h("p", {}, "Everything the app does, as it happens. The newest is at the top."), actions: [hold, file] }),
    h("div", { class: "fields filters" },
      field("Show", "level", { value: wanted.level, options: [["", "Everything"], ["normal", "Without details"], ["warning", "Warnings and errors"], ["error", "Errors"]], onchange: (e) => change({ level: e.target.value }) }),
      field("Part of the app", "area", { value: wanted.area, options: [["", "Every part"], ...first.areas.map((x) => [x, x])], onchange: (e) => change({ area: e.target.value }) }),
      field("Search", "q", { type: "search", value: wanted.q, placeholder: "A name, a source, a word", oninput: (e) => {
        clearTimeout(typing);
        typing = setTimeout(() => change({ q: e.target.value }), 300);
      } })), none, list, older];
}
