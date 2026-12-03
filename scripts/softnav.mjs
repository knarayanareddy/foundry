/* The client's own end-to-end check: soft navigation and the map, in a real DOM.
 *
 * `make e2e` drives the server over HTTP, which cannot see a click. This does.
 * jsdom loads the document this console actually serves, runs the app.js it
 * actually serves, and clicks the rail link while a stubbed fetch returns the
 * page this console actually serves for that URL. Then it asserts what a person
 * would see: a new page body, a new title, the rail mark moved, the address
 * moved, nothing reloaded. It also clicks a node on `/map`: the dialog fills, the
 * address follows, closing hands the address back, and a `?node=` link opens the
 * same panel with the script and without it.
 *
 * Deliberately not part of `make ci`: the build stays dependency-free, and this
 * needs jsdom. Run it when the client changes:
 *
 *     npm i --no-save jsdom
 *     node scripts/softnav.mjs http://127.0.0.1:8765
 */
let JSDOM, VirtualConsole;
try {
  ({ JSDOM, VirtualConsole } = await import("jsdom"));
} catch {
  console.log("jsdom is not installed — `npm i --no-save jsdom` to run this check");
  process.exit(0);
}

const BASE = (process.argv[2] || "http://127.0.0.1:8765").replace(/\/$/, "");
const FROM = "/deck";
const TO = "/runs";

const get = async (path) => {
  const res = await fetch(BASE + path);
  if (!res.ok) throw new Error(`${path} -> HTTP ${res.status}`);
  return res.text();
};

const DECK = await get(FROM);
const RUNS = await get(TO);
const APP = await get("/assets/app.js");

const results = [];
const check = (ok, what, detail = "") => {
  results.push({ ok, what, detail });
  console.log(`${ok ? "ok  " : "FAIL"}  ${what}${detail ? " :: " + detail : ""}`);
};

const boot = (fetchImpl, doc = DECK, from = FROM, withApp = true) => {
  const errors = [];
  const virtualConsole = new VirtualConsole();
  virtualConsole.on("jsdomError", (e) => errors.push(e.message));
  virtualConsole.on("error", (m) => errors.push(String(m)));
  const dom = new JSDOM(doc, {
    url: BASE + from,
    runScripts: "outside-only",
    pretendToBeVisual: true,
    virtualConsole,
  });
  const { window } = dom;
  window.matchMedia = window.matchMedia
    || (() => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
  window.fetch = fetchImpl;
  if (withApp) window.eval(APP);
  return { window, errors };
};

const stub = (calls, body, match = TO) => async (url) => {
  calls.push({ url: String(url), soft: true });
  if (String(url).includes(match)) return { ok: true, status: 200, text: async () => body };
  return { ok: false, status: 404, text: async () => "" };
};

const click = (window, el) =>
  el.dispatchEvent(new window.MouseEvent("click", { bubbles: true, button: 0, cancelable: true }));

/* ── 1. the happy path: a rail click swaps the body ─────────────────────── */
{
  const calls = [];
  const { window, errors } = boot(stub(calls, RUNS));
  const before = window.document.querySelector("main.content").innerHTML;
  const link = window.document.querySelector(`.nav a[href="${TO}"]`);
  check(!!link, "the rail has the destination");
  click(window, link);
  await new Promise((r) => setTimeout(r, 150));

  const main = window.document.querySelector("main.content");
  check(main.innerHTML !== before, "the page body was replaced");
  check(main.innerHTML.includes('data-select="runs"'), "the new body is the runs screen");
  check(window.document.title.startsWith("Runs"), "the title followed", window.document.title);
  check(window.document.body.dataset.screen === "runs", "body[data-screen] followed");
  check(window.document.body.dataset.group === "observe", "body[data-group] followed");
  const marked = window.document.querySelectorAll('.nav a[aria-current="page"]');
  check(marked.length === 1 && marked[0].getAttribute("href") === TO,
    "the rail marks the new destination", `${marked.length} marked`);
  check(window.location.pathname === TO, "the address bar moved", window.location.pathname);
  check(!!window.document.querySelector("#session"), "the session row is still in place");
  check(!!window.document.querySelector("#job-panel") === false, "no panel was opened");
  check(errors.length === 0, "no script errors", errors.join("; "));
  check(window.document.documentElement.dataset.loading === undefined, "the loading state cleared");

  /* the page-scoped hooks must have re-run: a row click marks the row */
  const row = window.document.querySelector('table[data-select="runs"] tbody tr[data-row]');
  check(!!row, "the swapped-in table is there");
  row.dispatchEvent(new window.MouseEvent("click", { bubbles: true, button: 0 }));
  check(row.dataset.selected === "true", "row bookmarks were re-bound after the swap");
}

/* ── 2. a warmed destination is not fetched twice ───────────────────────── */
{
  const calls = [];
  const { window } = boot(stub(calls, RUNS));
  const link = window.document.querySelector(`.nav a[href="${TO}"]`);
  link.dispatchEvent(new window.MouseEvent("pointerover", { bubbles: true }));
  await new Promise((r) => setTimeout(r, 80));
  const afterHover = calls.filter((c) => c.url.includes(TO)).length;
  click(window, link);
  await new Promise((r) => setTimeout(r, 150));
  const afterClick = calls.filter((c) => c.url.includes(TO)).length;
  check(afterHover === 1, "hovering a destination reads it once", `${afterHover} reads`);
  check(afterClick === 1, "clicking a warmed destination reads nothing", `${afterClick} reads`);
  check(window.document.querySelector("main.content").innerHTML.includes('data-select="runs"'),
    "the warmed document was applied");
}

/* ── 3. a filter form goes through the same path ────────────────────────── */
{
  const calls = [];
  const { window } = boot(stub(calls, RUNS));
  click(window, window.document.querySelector(`.nav a[href="${TO}"]`));
  await new Promise((r) => setTimeout(r, 150));
  const form = window.document.querySelector('form[action="/runs"]');
  check(!!form, "the runs screen has its filter form");
  if (form) {
    form.querySelector('input[name="q"]').value = "issue 9";
    form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
    await new Promise((r) => setTimeout(r, 150));
    check(calls.some((c) => c.url.includes("q=issue")), "a filter is a soft navigation",
      calls.map((c) => c.url).join(" "));
    check(window.location.search.includes("q=issue"), "the filter reached the address bar",
      window.location.search);
  }
}

/* ── 4. the fallback: a failed read becomes a real navigation ───────────── */
{
  const { window, errors } = boot(async () => ({ ok: false, status: 500, text: async () => "" }));
  const link = window.document.querySelector(`.nav a[href="${TO}"]`);
  click(window, link);
  await new Promise((r) => setTimeout(r, 150));
  check(errors.some((e) => /Not implemented: navigation/i.test(e)),
    "a failed read falls back to a real navigation", errors.join("; "));
  check(!window.document.querySelector("main.content").innerHTML.includes('data-select="runs"'),
    "the page was not half-swapped");
}

/* ── 5. a modified click is left to the browser ─────────────────────────── */
{
  const calls = [];
  const { window } = boot(stub(calls, RUNS));
  const link = window.document.querySelector(`.nav a[href="${TO}"]`);
  link.dispatchEvent(new window.MouseEvent("click", { bubbles: true, button: 0, cancelable: true, metaKey: true }));
  await new Promise((r) => setTimeout(r, 80));
  check(calls.length === 0, "cmd-click is not intercepted", `${calls.length} reads`);
}

/* ── 6. the map: a node is a dialog, not a page load ────────────────────── */
const MAP = await get("/map");
{
  const calls = [];
  const { window, errors } = boot(stub(calls, MAP), MAP, "/map");
  const node = window.document.querySelector('.map a.node[data-id="review"]');
  check(!!node, "the map draws the review node");
  click(window, node);
  await new Promise((r) => setTimeout(r, 60));
  const dialog = window.document.querySelector("#map-dialog");
  check(!!dialog && !!dialog.querySelector('[data-panel="review"]'),
    "clicking a node filled the dialog");
  check(!!dialog && (dialog.hasAttribute("open") || dialog.open), "the dialog is open");
  check(window.location.search === "?node=review", "the address followed the node",
    window.location.search);
  check(node.classList.contains("is-current"), "the node is marked as the one you opened");
  check(/Right now/.test(dialog.textContent),
    "the panel carries the number this request read", dialog.textContent.slice(0, 80));
  check(calls.length === 0, "reading a node fetched no page", `${calls.length} reads`);

  /* Escape is the dialog's own business; the listener must hand the URL back */
  dialog.dispatchEvent(new window.Event("close"));
  await new Promise((r) => setTimeout(r, 20));
  check(window.location.search === "", "closing the dialog clears ?node=",
    window.location.search);
  check(!node.classList.contains("is-current"), "closing the dialog unmarks the node");
  check(errors.length === 0, "no script errors on the map", errors.join("; "));
}

/* ── 7. a ?node= link opens the same panel on arrival ───────────────────── */
{
  const linked = await get("/map?node=sealed");
  const { window, errors } = boot(stub([], linked), linked, "/map?node=sealed");
  const dialog = window.document.querySelector("#map-dialog");
  check(!!dialog.querySelector('[data-panel="sealed"]'),
    "arriving on ?node= opens that node");
  check(window.document.querySelector("#map-detail").hidden,
    "the no-script copy is hidden once the dialog has it");
  check(!window.document.querySelector('[data-panel="sealed"]').hasAttribute("hidden"),
    "the panel itself is no longer hidden");
  check(errors.length === 0, "no script errors on a deep link", errors.join("; "));
}

/* ── 8. without a script the node is still a plain link ─────────────────── */
{
  const linked = await get("/map?node=sealed");
  const { window } = boot(async () => ({ ok: true, status: 200, text: async () => linked }),
    linked, "/map?node=sealed", false);
  const panel = window.document.querySelector("#map-detail");
  check(!panel.hidden, "the server rendered the node's panel under the map");
  check(panel.textContent.includes("Sealed acceptance"), "it is the right node's panel");
}

/* ── 9. the one write: a form, not a fetch ─────────────────────────────── */
{
  const intake = await get("/intake");
  const { window, errors } = boot(stub([], intake), intake, "/intake");
  const form = window.document.querySelector("form.intake");
  check(!!form, "the ticket form is on the page");
  check(form && form.getAttribute("method") === "post",
    "it posts, so it works with the script switched off");
  check(!!window.document.querySelector('form.intake input[name="ui"]'),
    "the form carries the marker the server asks for");
  check(!!window.document.querySelector('form.intake textarea[name="criteria"]'),
    "the criteria box is a textarea, not a one-line field");

  /* leaving the form by the rail is a soft navigation like any other */
  const tickets = await get("/tickets");
  const rail = [...window.document.querySelectorAll("a")].filter(
    (a) => a.getAttribute("href") === "/tickets");
  check(rail.length > 0, "the rail offers a way to the tickets screen");
  const calls = [];
  window.fetch = stub(calls, tickets, "/tickets");
  click(window, rail[0]);
  await new Promise((r) => setTimeout(r, 60));
  check(calls.length === 1, "clicking the rail from the form reads the next page",
    `${calls.length} reads`);
  check(window.document.title.toLowerCase().includes("tickets"),
    "the title followed", window.document.title);
  check(errors.length === 0, "no script errors on the form", errors.join("; "));
}

/* ── 10. /files: reading is a page, the inbox is a form ────────────────── */
{
  const [filesPage, listing, filePage] = [
    await get("/files"), await get("/files?path=tickets"), await get("/files?path=README.md")];
  const calls = [];
  const answer = async (url) => {
    const href = String(url);
    calls.push(href);
    const body = href.includes("path=tickets") ? listing
      : href.includes("path=README") ? filePage : filesPage;
    return { ok: true, status: 200, text: async () => body };
  };
  const { window, errors } = boot(answer);
  const rail = window.document.querySelector('.nav a[href="/files"]');
  check(!!rail, "the rail offers the file reader");
  click(window, rail);
  await new Promise((r) => setTimeout(r, 150));

  let main = window.document.querySelector("main.content");
  check(window.location.pathname === "/files", "the address moved to /files",
    window.location.pathname);
  check(!!main.querySelector('form[action="/files/upload"][enctype="multipart/form-data"]'),
    "the inbox form arrived with the swap");
  check(!!main.querySelector('input[type="file"]'),
    "and it is a real file input, not a text box");
  check(!!main.querySelector('form[action="/files/upload"] button[type="submit"]'),
    "with a button that sends it");
  check(errors.length === 0, "no script errors on the file screen", errors.join("; "));

  /* The path bar is a GET form. Submitting it reuses the soft path, so the page
     you were reading stays on screen while the next one arrives. */
  const listed = boot(answer, listing, "/files?path=tickets");
  main = listed.window.document.querySelector("main.content");
  const pathForm = main.querySelector('form[action="/files"]');
  check(!!pathForm, "the path bar is a form");
  check(pathForm && pathForm.getAttribute("method") === "get",
    "it gets, so the address carries the path");
  const field = pathForm && pathForm.querySelector('input[name="path"]');
  const before = calls.length;
  if (field) {
    field.value = "README.md";
    pathForm.dispatchEvent(new listed.window.Event("submit", {
      bubbles: true, cancelable: true }));
    await new Promise((r) => setTimeout(r, 150));
    check(calls.slice(before).some((u) => u.includes("/files?path=README.md")),
      "submitting reads the file over the soft path",
      calls.slice(before).join(" | "));
    main = listed.window.document.querySelector("main.content");
    check(main.textContent.includes("sha256"),
      "and the file page replaces the listing in place");
    check(listed.window.location.search.includes("path=README.md"),
      "with the address carrying what you asked for",
      listed.window.location.search);
  }
  check(listed.errors.length === 0, "no script errors on the path bar",
    listed.errors.join("; "));

  /* A download is the one thing on this screen that must leave the page alone:
     a soft visit would parse bytes as HTML and fall back to a reload. */
  const hard = [...filePage.matchAll(/<a[^>]*data-hard[^>]*href="([^"]+)"/g)]
    .map((m) => m[1].replace(/&amp;/g, "&"));
  check(hard.length > 0, "the download link is marked hard", `${hard.length} found`);
  check(hard.every((href) => href.startsWith("/files/raw")),
    "and it is the raw route", hard.join(", "));
}

const failed = results.filter((r) => !r.ok).length;
console.log(`\n${results.length - failed}/${results.length} checks passed`);
process.exit(failed ? 1 : 0);
