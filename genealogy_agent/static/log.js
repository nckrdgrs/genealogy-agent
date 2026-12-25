// The live action log: each step the agent takes, with the requests it sent beneath it.
import { api, h } from "./core.js";

const WORD = { running: "Running", success: "Success", failed: "Failed" };
const clock = (iso) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });

function took(a) {
  const seconds = Math.max(0, Math.round((new Date(a.finished_at || Date.now()) - new Date(a.started_at)) / 1000));
  return seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
}

// Addresses are easier to read without their %20s.
function plain(text) {
  try { return decodeURIComponent(text.replaceAll("+", " ")); } catch { return text; }
}

const line = (a) => h("div", { class: "log-line" },
  h("span", { class: `status ${a.status}` }, WORD[a.status]),
  h("span", { class: "log-what" }, a.phase !== "Request" && h("strong", {}, a.phase + " "), a.phase === "Request" ? plain(a.label) : a.label,
    a.detail && h("span", { class: a.status === "failed" ? "log-why" : "soft" }, ` ${a.detail}`)),
  h("span", { class: "soft log-time" }, `${clock(a.started_at)} · ${took(a)}`));

let entries = [];
const views = new Set();
let timer;

async function poll() {
  clearTimeout(timer);
  for (const view of views) if (!view.el.isConnected && view.seen) views.delete(view);
  if (!views.size) return;
  if (!document.hidden) {
    try {
      entries = await api("actions?limit=150");
      for (const view of views) { view.seen ||= view.el.isConnected; view.show(); }
    } catch { /* the next try may work */ }
  }
  timer = setTimeout(poll, 1500);
}

function watch(el, show) {
  views.add({ el, show, seen: false });
  poll();
  return el;
}

export function actionLog() {
  let only = "";
  const list = h("div", { class: "log", role: "log", "aria-live": "off", tabIndex: 0, "aria-label": "Live action log" });
  const show = () => {
    const ids = new Set(entries.map((a) => a.id));
    const beneath = Map.groupBy(entries, (a) => a.parent_id);
    const steps = entries.filter((a) => !ids.has(a.parent_id));
    const shown = steps.filter((a) => !only || a.status === only || (beneath.get(a.id) || []).some((b) => b.status === only));
    list.replaceChildren(...shown.map((a) => h("div", { class: "log-step" }, line(a),
      (beneath.get(a.id) || []).toReversed().map((b) => h("div", { class: "log-request" }, line(b))))));
    if (!shown.length) list.replaceChildren(h("p", { class: "soft" }, only ? "None." : "Nothing yet. Each search, deposition, interrogation and ruling appears here as it happens."));
  };
  const filter = h("select", { "aria-label": "Show", onchange: (e) => { only = e.target.value; show(); } },
    [["", "Everything"], ["running", "Running"], ["failed", "Failed"], ["success", "Success"]].map(([v, t]) => h("option", { value: v }, t)));
  show();
  return watch(h("section", { class: "card log-card" }, h("div", { class: "row between" }, h("h2", {}, "Live action log"), h("div", { class: "log-filter" }, filter)), list), show);
}

// One line at the foot of every screen, which opens into the whole log.
export function logBar() {
  const now = h("span", { class: "log-now" });
  const box = h("div", { class: "log-bar" });
  let full = null;
  const button = h("button", { type: "button", class: "log-toggle", "aria-expanded": "false", onclick: () => {
    if (full) { full.remove(); full = null; } else { full = actionLog(); box.prepend(full); }
    button.setAttribute("aria-expanded", String(Boolean(full)));
  } }, now, h("span", { class: "log-open" }, "Action log"));
  box.append(button);
  return watch(box, () => {
    const a = entries.find((x) => x.status === "running" && x.phase !== "Request") || entries.find((x) => x.phase !== "Request");
    now.replaceChildren(...(a ? [h("span", { class: `status ${a.status}` }, WORD[a.status]), ` ${a.phase}: ${a.label}`] : ["No actions yet"]));
  });
}
