// Small helpers shared by every screen. Text is always set as text, never as HTML.

export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className = value;
    else if (key === "style") Object.assign(el.style, value);
    else if (key in el && key !== "list" && key !== "form") el[key] = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  el.append(...children.flat(4).filter((c) => c !== null && c !== undefined && c !== false && c !== ""));
  return el;
}

export class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

export async function api(path, { method = "GET", json, form } = {}) {
  const options = { method, headers: {} };
  if (method !== "GET") options.headers["X-Genealogy"] = "1";
  if (json !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(json);
  }
  if (form) options.body = form;
  let response;
  try {
    response = await fetch("/api/" + path, options);
  } catch {
    throw new ApiError(0, "The app is not answering. Check that its container is running.");
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    let message = body.detail;
    if (Array.isArray(message)) {
      const first = message[0] || {};
      message = `${String((first.loc || []).at(-1) || "").replaceAll("_", " ")}: ${first.msg || "not valid"}`;
    }
    if (response.status === 401 && path !== "login") window.dispatchEvent(new Event("signed-out"));
    throw new ApiError(response.status, message || `Something went wrong (error ${response.status}).`);
  }
  return body;
}

let timer;
export function toast(message) {
  const box = document.getElementById("toast");
  box.textContent = message;
  box.classList.add("show");
  clearTimeout(timer);
  timer = setTimeout(() => box.classList.remove("show"), 5000);
}

// Runs an action from a button: disables it meanwhile and shows any problem.
export function act(label, work, attrs = {}) {
  const button = h("button", {
    type: "button", ...attrs, onclick: async () => {
      if (button.disabled) return;
      button.disabled = true;
      if (attrs.busy) button.textContent = attrs.busy;
      try { await work(button); } catch (error) { toast(error.message); }
      button.disabled = false;
      button.textContent = label;
    },
  }, label);
  return button;
}

export function form(attrs, submit, ...children) {
  const problem = h("p", { class: "error hide", role: "alert" });
  const el = h("form", {
    ...attrs, onsubmit: async (event) => {
      event.preventDefault();
      const button = el.querySelector("button[type=submit]");
      if (button?.disabled) return;
      if (button) button.disabled = true;
      problem.classList.add("hide");
      try {
        await submit(el);
      } catch (error) {
        problem.textContent = error.message;
        problem.classList.remove("hide");
      }
      if (button) button.disabled = false;
    },
  }, children, problem);
  return el;
}

export function field(label, name, attrs = {}) {
  const { wide, options, hint, ...rest } = attrs;
  let input;
  if (options) {
    input = h("select", { name, ...rest }, options.map(([value, text]) =>
      h("option", { value, selected: String(value) === String(rest.value ?? "") }, text)));
  } else if (rest.type === "textarea") {
    input = h("textarea", { name, ...rest, type: undefined });
  } else {
    input = h("input", { name, type: "text", ...rest });
  }
  return h("label", { class: wide ? "wide" : "" }, label, input, hint && h("span", { class: "small" }, hint));
}

export function check(label, name, checked, onchange) {
  return h("label", { class: "check" }, h("input", { type: "checkbox", name, checked, onchange }), h("span", {}, label));
}

export const values = (el) => Object.fromEntries([...el.elements].filter((x) => x.name && x.type !== "file")
  .map((x) => [x.name, x.type === "checkbox" ? x.checked : x.value.trim()]));

export function when(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  const minutes = Math.round((Date.now() - date) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  if (minutes < 60 * 12) return `${Math.round(minutes / 60)} h ago`;
  return date.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}

const STRENGTH = { proven: ["Justified", "good"], probable: ["Probable", "warn"], possible: ["Possible", ""] };
export const strength = (word) => STRENGTH[word] && h("span", { class: `tag ${STRENGTH[word][1]}` }, STRENGTH[word][0]);

export const plural = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;

// Web addresses from records are only ever opened, in a new tab, when they really are web addresses.
export const outside = (url, text, attrs = {}) => /^https?:\/\//.test(url || "")
  ? h("a", { href: url, target: "_blank", rel: "noopener noreferrer", ...attrs }, text) : null;

// The transcription with some quoted words highlighted.
export function highlighted(text, quotes) {
  const box = h("div", { class: "words", tabIndex: 0 });
  const spans = [];
  for (const quote of quotes.filter(Boolean)) {
    const pattern = quote.trim().split(/\s+/).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("\\s+");
    const match = pattern && new RegExp(pattern, "i").exec(text);
    if (match) spans.push([match.index, match.index + match[0].length]);
  }
  spans.sort((a, b) => a[0] - b[0]);
  let at = 0;
  for (const [start, end] of spans) {
    if (end <= at) continue;
    box.append(text.slice(at, Math.max(start, at)), h("mark", {}, text.slice(Math.max(start, at), end)));
    at = end;
  }
  box.append(text.slice(at));
  return box;
}

export function scan(doc, first = 1, last = doc.pages) {
  if (doc.mime === "text/plain") return null;
  const box = h("div", { class: "scan", tabIndex: 0, "aria-label": "Record image" });
  for (let n = first; n <= last; n++) {
    box.append(h("img", {
      src: `/api/artifact/${doc.id}/page/${n}`, alt: `${doc.title}, page ${n}`, loading: "lazy",
      onclick: () => box.classList.toggle("zoomed"),
    }));
  }
  return h("div", {}, box, h("p", { class: "small soft" }, "Select the image to zoom. ",
    h("a", { href: `/api/artifact/${doc.id}/file` }, "Download the original")));
}
