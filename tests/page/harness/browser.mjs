// A real browser on a running FINOS Workspace, with our files from this worktree. What it needs and the
// variables it reads are in ../README.md. Nothing of the installed add-on is used: its script and sheet are
// answered here.

import { randomUUID } from "node:crypto";
import { createRequire } from "node:module";
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { startAgent } from "./agent.mjs";

export const SITE = process.env.OA_SITE || "http://localhost:3000";
export const PAGE_DIR = fileURLToPath(new URL("../../../page/", import.meta.url));
const SHOTS = process.env.OA_SHOTS || fileURLToPath(new URL("../out/shots", import.meta.url));
const PATIENCE_MS = Number(process.env.OA_PATIENCE_MS || 90000);
/** The account is always chosen by whoever runs the tests: Workspace allows an account one sign-in, so a run in
    somebody else's would disturb them. */
const STATE = process.env.OA_STATE;
const TYPES = { ".js": "text/javascript", ".css": "text/css", ".json": "application/json", ".svg": "image/svg+xml" };

/** The parts of the page in this worktree: every folder but the core's. */
export const PARTS = (await fs.readdir(PAGE_DIR, { withFileTypes: true }))
  .filter((entry) => entry.isDirectory() && entry.name !== "core").map(({ name }) => name);

/** Which parts of the page are not in this worktree. Their 404 is expected, any other is not. */
const absentParts = async () => {
  const absent = [];
  for (const file of ["box/index.js", "box/box.css", "lead/index.js", "act/index.js", "live/index.js"]) {
    await fs.access(path.join(PAGE_DIR, file)).catch(() => absent.push(`/our-agent/${file}`));
  }
  return absent;
};

/** Their code files carry a hash in the name and never change, so a test run fetches each one once.
    This is quicker, and the files no longer get lost when the network of this machine changes:
    Chrome then drops every request on its way (ERR_NETWORK_CHANGED), this process does not. */
const THEIR_CODE = /^https?:\/\/[^/]+\/(assets\/)?[\w.-]+\.[\w-]{8}\.(js|css)$/;
const theirCode = new Map();
const fetchOnce = (url) => {
  if (!theirCode.has(url)) {
    const loading = fetch(url).then(async (answer) => {
      if (!answer.ok) throw new Error(`HTTP ${answer.status}`);
      return { contentType: answer.headers.get("content-type"), body: Buffer.from(await answer.arrayBuffer()) };
    });
    loading.catch(() => theirCode.delete(url));
    theirCode.set(url, loading);
  }
  return theirCode.get(url);
};

/** Chrome repaints only the changed part of a tile when it can, and then draws rounded corners up to 1 of 255
    lighter or darker than in a tile painted whole. Which of the two a picture shows is chance, with and without
    us; painted whole, equal pages give equal pictures. */
const ARGS = ["--disable-partial-raster"];

/** Ends the run with one line that says what to set. */
const stop = (line) => {
  console.error(line);
  process.exit(1);
};

/** Playwright from the folder PLAYWRIGHT_FROM, or as any import from here would find it. */
const playwright = () => {
  const from = process.env.PLAYWRIGHT_FROM;
  try {
    return createRequire(from ? path.join(path.resolve(from), "/") : import.meta.url)("playwright");
  } catch (error) {
    if (error.code !== "MODULE_NOT_FOUND") throw error;
    return stop(`There is no Playwright ${from ? `in ${from}` : "here"}: install it, or set PLAYWRIGHT_FROM to a folder that has it.`);
  }
};

/** The browser of a test run: Chrome on this machine, or with OA_BROWSER the one of a Playwright server on
    another, which reaches the local addresses of this machine through the same connection. */
const startBrowser = () => {
  const { chromium } = playwright();
  const options = { channel: "chrome", headless: true, args: ARGS };
  if (!process.env.OA_BROWSER) return chromium.launch(options);
  return chromium.connect(process.env.OA_BROWSER, {
    exposeNetwork: "<loopback>",
    headers: { "x-playwright-launch-options": JSON.stringify({ ...options, channel: "chromium" }) },
  });
};

/** One browser for all contexts of a test run: starting one is what costs most. */
let shared = null;
let inUse = 0;
const takeBrowser = () => {
  inUse += 1;
  shared ??= startBrowser();
  return shared;
};
const giveBack = async (context) => {
  await context.close();
  inUse -= 1;
  if (inUse) return;
  const browser = shared;
  shared = null;
  await (await browser).close();
};

const readState = async () => JSON.parse(await fs.readFile(STATE, "utf8"));

/** Where the agent lives that the account has picked: the page obeys only this one. In the tests the
    relay is answered by agent.mjs, so nothing reaches it. */
const pickedAgent = async () => {
  for (const { localStorage } of (await readState()).origins) {
    const kept = localStorage.find(({ name }) => name === "copilot");
    const query = kept && JSON.parse(kept.value).state?.selectedCopilot?.endpoints?.query;
    if (query) return new URL(query).origin;
  }
  throw new Error(`the account of ${STATE} has no agent picked in its chat`);
};

/** The account's state as a browser that has never met us: signed in, their settings, nothing of ours. */
const freshState = async () => {
  const state = await readState();
  for (const origin of state.origins) {
    origin.localStorage = origin.localStorage.filter(({ name }) => !/^(oa\.|copilot-command:)/.test(name));
  }
  return state;
};

/** The sign-in moves on while it is used, so its cookies are kept. What a test did to the rest of
    the storage (theme, drafts, our own keys) is not. */
const keepSignIn = async (context) => {
  const state = { ...(await readState()), cookies: await context.cookies() };
  const next = `${STATE}.${randomUUID()}`;
  await fs.writeFile(next, JSON.stringify(state), { mode: 0o600 });
  await fs.rename(next, STATE);
};

/** Opens a browser window of its own (own storage, own sign-in state). Options:
      viewport, reducedMotion, theme ("dark" | "light")
      config     what /our-agent/config.json holds (default: the agent the account has picked)
      files      { "core/selectors.js": (text) => changed text } to break something on purpose
      without    ["box", …]: parts that are left out, as if they were not there; PARTS is all of them.
                 A part that builds on one of these does not start either.
      stock      true: the page without anything of ours
      signedIn   false: no account
      live       true: nothing is played; page, proxy and agent server are the real ones
                 "agent": the agent server is the real one, the page's files are still those of this worktree
    Returns { page, context, agent, errors, theirs, posts, runs, brokenBecause, open, reload, ask, shot, close }. */
export async function openBrowser({
  viewport = { width: 1500, height: 950 }, reducedMotion = "no-preference", theme,
  config, files = {}, without = [], stock = false, signedIn = true,
  live = false,
} = {}) {
  if (!STATE) stop("Set OA_STATE to the file with the saved sign-in of the account the tests may use (tests/page/README.md).");
  const agent = live ? null : await startAgent();
  if (config === undefined) {
    config = { name: "49 Pilot", agent_base: signedIn && live !== true ? await pickedAgent() : "" };
  }
  const browser = await takeBrowser();
  const context = await browser.newContext({
    viewport, reducedMotion, ...(signedIn ? { storageState: await freshState() } : {}),
  });
  const page = await context.newPage();
  // This machine can be very busy; a wait that fails should mean a fault, not a slow minute.
  page.setDefaultTimeout(PATIENCE_MS);
  const absent = await absentParts();
  const leftOut = (address) => without.some((part) => address.includes(`/our-agent/${part}/`));
  /** Errors that come from our files: { text, url }. */
  const errors = [];

  /** Errors of their app's own requests. With us they carry boot.js as their place, because its
      fetch passes them on; our own requests come from core/channel.js. */
  const theirs = [];
  /** What went wrong in their app while loading: script errors, refused and failed requests. */
  const trouble = [];
  page.on("pageerror", (error) => trouble.push(String(error.stack ?? error).slice(0, 400)));
  page.on("console", (message) => {
    if (message.type() === "error") trouble.push(`console: ${message.text().slice(0, 400)}`);
  });
  page.on("requestfailed", (request) => trouble.push(`${request.failure()?.errorText} ${request.url().split("?")[0]}`));
  page.on("response", (response) => {
    if (response.status() >= 400) trouble.push(`${response.status()} ${response.url().split("?")[0]}`);
  });

  page.on("console", (message) => {
    if (message.type() !== "error") return;
    const { url } = message.location();
    const text = message.text();
    if (/^(Connecting to|Fetch API cannot load|Access to fetch)/.test(text) && !/\/our-agent\/(?!screen\.js|boot\.js)/.test(url)) {
      theirs.push(text);
    } else if ((url.includes("/our-agent/") || text.includes("[our-agent]")) && !absent.some((file) => url.endsWith(file)) && !leftOut(url)) {
      errors.push({ text, url });
    }
  });
  page.on("pageerror", (error) => {
    if (String(error.stack).includes("/our-agent/")) errors.push({ text: String(error), url: "" });
  });

  /** What the page sent to the agent, in order: { kind: query | hello | result | event | resume, body, answer }. */
  const posts = [];
  page.on("request", (request) => {
    const target = /\/custom-copilot\/[^/]+\/relay\?/.test(request.url())
      && new URL(request.url()).searchParams.get("target");
    if (!target || request.method() !== "POST") return;
    const last = new URL(target).pathname.split("/").at(-1);
    const body = request.postDataJSON();
    const post = { kind: last === "screen" ? body.type : last, body: last === "query" ? null : body, answer: null };
    posts.push(post);
    if (last === "screen") {
      request.response().then((response) => response?.json()).then((answer) => { post.answer = answer; }).catch(() => {});
    }
  });
  /** Every value the page's run had. */
  const runs = [];
  await page.exposeFunction("oaTestRun", (run) => { runs.push(run); });
  await page.addInitScript(() => document.addEventListener("DOMContentLoaded", async () => {
    const services = await import("/our-agent/core/services.js").catch(() => null);
    services?.on?.("run", (run) => window.oaTestRun(run));
  }));

  await context.route(THEIR_CODE, (route) =>
    fetchOnce(route.request().url()).then((file) => route.fulfill(file), () => route.continue()));
  if (live !== true) await context.route("**/our-agent/**", async (route) => {
    let name = new URL(route.request().url()).pathname.replace(/^.*\/our-agent\//, "");
    if (name === "float.css") return route.fulfill({ contentType: "text/css", body: "" });
    if (stock) return route.fulfill({ contentType: "text/javascript", body: "" });
    if (leftOut(route.request().url())) return route.fulfill({ status: 404, body: "" });
    if (name === "screen.js") name = "boot.js";
    if (name === "config.json") {
      return config ? route.fulfill({ json: config }) : route.fulfill({ status: 404, body: "" });
    }
    try {
      let text = await fs.readFile(path.join(PAGE_DIR, name), "utf8");
      if (files[name]) text = files[name](text);
      return route.fulfill({ contentType: TYPES[path.extname(name)] ?? "text/plain", body: text });
    } catch {
      return route.fulfill({ status: 404, body: "" });
    }
  });
  if (!live) await context.route("**/custom-copilot/*/relay?*", (route) => {
    const target = new URL(new URL(route.request().url()).searchParams.get("target"));
    return route.continue({ url: `http://127.0.0.1:${agent.port}${target.pathname}` });
  });
  // The theme belongs to the account, not to the browser. A test gets the one it asked for in the
  // answers that carry it, and whatever a test switches is not saved to the account.
  await context.route("**/app/display-settings", (route) =>
    (route.request().method() === "POST" ? route.fulfill({ json: { success: true } }) : route.continue()));
  if (theme) {
    await context.addInitScript((value) => localStorage.setItem("theme", value), theme);
    await context.route(/\/app\/(session|dash\/validate-and-sync)$/, async (route) => {
      const response = await route.fetch();
      if (!response.ok()) return route.fulfill({ response });
      const json = await response.json();
      for (const holder of [json, json.user]) {
        if (holder && (holder === json.user || "display_settings" in holder)) {
          holder.display_settings = { ...holder.display_settings, theme };
        }
      }
      return route.fulfill({ response, json });
    });
  }

  /** Why their app shows its error page instead of itself, or "". */
  const brokenBecause = async () => {
    const broken = await page.getByText("An error occurred", { exact: true }).count().catch(() => 0);
    return broken ? `their app shows its error page: ${trouble.slice(-8).join(" | ")}` : "";
  };

  /** Loads and waits until their app stands. An error page that comes from a change of this machine's
      network says nothing about us, so it is loaded again; any other error page is a failure. */
  const load = async (go) => {
    for (let attempt = 1; ; attempt += 1) {
      trouble.length = 0;
      await go();
      if (!signedIn) return;
      await page.locator("#workarea").or(page.getByText("An error occurred", { exact: true })).first().waitFor();
      const broken = await brokenBecause();
      if (!broken) return;
      if (attempt === 3 || !trouble.some((each) => each.includes("ERR_NETWORK_CHANGED"))) throw new Error(broken);
    }
  };

  return {
    page, context, agent, errors, theirs, posts, runs,
    brokenBecause,
    /** Goes to an address of the app and waits until it stands. */
    open: (address) => load(() => page.goto(SITE + address, { waitUntil: "domcontentloaded" })),
    /** Reloads the page and waits until it stands again. */
    reload: () => load(() => page.reload({ waitUntil: "domcontentloaded" })),
    /** Types a question into their chat and sends it. */
    async ask(question) {
      const input = page.locator("#copilot-input");
      await input.click();
      await page.keyboard.insertText(question);
      await page.locator('#send-copilot-message:not([disabled])').waitFor();
      await page.keyboard.press("Enter");
    },
    async shot(name, options = {}) {
      await fs.mkdir(SHOTS, { recursive: true });
      const file = path.join(SHOTS, `${name}.png`);
      await page.screenshot({ path: file, ...options });
      return file;
    },
    async close() {
      if (signedIn && new URL(page.url()).pathname !== "/login") await keepSignIn(context);
      await giveBack(context);
      agent?.close();
    },
  };
}
