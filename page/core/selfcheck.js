// Does their app still look the way our selectors expect? Each name is looked for on a page where
// it must be. What is missing goes to the server in `hello`, and it offers no tool that needs it.

import { app, chatHasQuestion, chatSize, find, tabBar, widgetsLoad } from "./selectors.js";
import { inside } from "./router.js";
import { cited } from "./runs.js";
import { emit, on } from "./services.js";
import { afterLooks } from "./time.js";
import { settle } from "./settle.js";
import { state } from "./state.js";

const SECOND_LOOK_MS = 1200;

const path = () => window.location.pathname;
const onApp = () => /^\/app(\/|$)/.test(path()) && state.layout === "desktop";
const withChat = () => onApp() && chatSize() > 0;
const withGrid = () => onApp() && Boolean(find("dashboard.grid"));

/** name: is this a page where it must be? */
const expected = {
  "page.workarea": () => inside(),
  "page.router": () => inside(),
  "sidebar.nav": onApp,
  "chat.panel": onApp,
  "chat.header": withChat,
  "chat.fullscreen": withChat,
  "chat.input": withChat,
  "chat.send": withChat,
  "chat.citation": () => withChat() && cited(),
  // On phones too: the answer grows there as well.
  "chat.group": chatHasQuestion,
  "dashboard.widget": withGrid,
  // The tab bar is a widget too: it comes after the grid, and until then its card shows their logo.
  "dashboard.tabs": () => withGrid() && !widgetsLoad() && new URLSearchParams(window.location.search).has("tab"),
};

const failed = new Set();
const passed = new Set();

/** Their router keeps its position in history.state; ours to go on with. */
const there = (name) => {
  if (name === "page.router") return app.routerIsThere();
  if (name === "dashboard.tabs") return Boolean(tabBar());
  return Boolean(find(name));
};

function look() {
  const missing = [];
  for (const [name, must] of Object.entries(expected)) {
    if (there(name)) passed.add(name);
    // Their code sometimes clears history.state; a router that was there once is still there.
    else if (must() && !(name === "page.router" && passed.has(name))) missing.push(name);
  }
  return missing;
}

/** The names that do not match on this version of their app. */
export const failedNames = () => [...failed];

let round = 0;

/** Looks once the page has come to rest, and once more before it calls a name missing. */
export async function check() {
  const mine = ++round;
  if (!inside()) return;
  await settle({ max: 5000 });
  let missing = look();
  if (missing.length) {
    await new Promise((done) => afterLooks(SECOND_LOOK_MS, done));
    missing = look();
  }
  if (mine !== round) return;
  const before = failedNames().join();
  for (const name of Object.keys(expected)) {
    if (missing.includes(name)) failed.add(name);
    else if (there(name)) failed.delete(name);
  }
  if (failedNames().join() !== before) emit("selfcheck", failedNames());
}

export function watchSelfcheck() {
  on("route", check);
  on("layout", check);
  on("run", ({ state: now }) => { if (now === "done") check(); });
}
