// Checks the browser code for names that do not exist or are not used. CI runs it; the app has no build step.

// What the browser provides. Add a name here when the code starts to use it.
const BROWSER = [
  "clearInterval", "clearTimeout", "confirm", "CSS", "document", "Event", "fetch", "FormData", "history", "isSecureContext",
  "localStorage", "location", "navigator", "prompt", "ResizeObserver", "scrollTo", "setInterval", "setTimeout", "URL",
  "URLSearchParams", "window",
];

export default [
  {
    files: ["genealogy_agent/static/*.js"],
    languageOptions: {
      ecmaVersion: "latest",
      sourceType: "module",
      globals: Object.fromEntries(BROWSER.map((name) => [name, "readonly"])),
    },
    rules: {
      "no-undef": "error",
      // `const { left_out, ...rest }` is how the forms leave a value out.
      "no-unused-vars": ["error", { ignoreRestSiblings: true }],
      "no-dupe-keys": "error",
      "no-unreachable": "error",
    },
  },
  // Loaded by a plain <script>, before the modules.
  { files: ["genealogy_agent/static/theme.js"], languageOptions: { sourceType: "script" } },
];
