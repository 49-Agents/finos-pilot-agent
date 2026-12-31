// Pages: which one is open, and going to one without a reload.

import { CommandError } from "./errors.js";
import { app, find, notFoundPage, openTabName, tabBar } from "./selectors.js";
import { emit, on } from "./services.js";
import { afterLooks } from "./time.js";
import { settle } from "./settle.js";
import { state } from "./state.js";

export const PAGES = {
  apps: "/app",
  connections: "/app/connections",
  widgets: "/app/widgets",
  ai: "/app/ai",
  settings: "/app/settings",
  help: "/app/help-documentation",
  "admin.users": "/admin/users",
  "admin.entities": "/admin/entities",
  "admin.roles": "/admin/roles",
  "admin.widgets": "/admin/widgets",
  "admin.apps": "/admin/apps",
  "admin.theme": "/admin/theme-settings",
  "admin.account": "/admin/account",
};
const NAMES = new Map(Object.entries(PAGES).map(([name, path]) => [path, name]));
const INSIDE = /^\/(app|admin)(\/|$)/;

/** How long their app may take to begin showing another page. Less than the time a command has. */
const FOLLOW_MS = 8000;

const trim = (path) => path.replace(/(.)\/+$/, "$1");

/** Is this one of the pages behind the sign-in, where we work? */
export const inside = (path = window.location.pathname) => INSIDE.test(path);

/** What `path` is, in the names of the protocol. */
export function describe({ pathname, search } = window.location) {
  const path = trim(pathname);
  const page = { path: path + search, name: NAMES.get(path) ?? (path === "/admin" ? "admin" : "other") };
  const [, id] = /^\/app\/([^/]+)$/.exec(path) ?? [];
  if (id && !NAMES.has(path)) {
    page.name = "dashboard";
    page.dashboard_id = decodeURIComponent(id);
    const tab = new URLSearchParams(search).get("tab");
    if (tab) page.tab_id = tab;
  }
  return page;
}

/** The id of the open tab. On coming back to a dashboard their app shows the tab of last time and
    leaves the address as it is; then the tab bar tells its name and the map its id. */
function openTab() {
  const { dashboard_id: id, tab_id: tab } = describe();
  if (!id || tab) return tab;
  const name = openTabName();
  const known = name ? (state.map.get(id)?.tabs ?? []).filter((each) => each.name === name) : [];
  return known.length === 1 ? known[0].id : undefined;
}

/** The `page` block of every result: where the user is, and whether the chat is there too.
    On phones it has no panel, and it is in the page only while it is open. */
export function here() {
  const tab = openTab();
  const chat = find("chat.panel") ?? find("chat.messages");
  return { ...describe(), ...(tab ? { tab_id: tab } : {}), chat: chat ? "here" : "left" };
}

/** While open() works: whether the user pressed anything since it began. */
let leading = null;

/** Tells `route` { page, by: "agent" | "user" } whenever the address changes. */
export function watchRoute() {
  for (const press of ["pointerdown", "keydown"]) {
    window.addEventListener(press, (event) => {
      if (leading && event.isTrusted) leading.pressed = true;
    }, { capture: true, passive: true });
  }
  let last = window.location.pathname + window.location.search;
  const look = () => {
    const now = window.location.pathname + window.location.search;
    if (now === last) return;
    last = now;
    emit("route", { page: describe(), by: leading && !leading.pressed ? "agent" : "user" });
  };
  // Their router moves with these two, which tell nobody.
  for (const name of ["pushState", "replaceState"]) {
    const move = window.history[name];
    window.history[name] = function (...args) {
      const result = move.apply(this, args);
      queueMicrotask(look);
      return result;
    };
  }
  window.addEventListener("popstate", () => queueMicrotask(look));
}

function target({ page, path, dashboard_id: dashboard, tab_id: tab }) {
  if (path !== undefined) {
    let url;
    try { url = new URL(path, window.location.origin); } catch { url = null; }
    if (!url || url.origin !== window.location.origin || !inside(url.pathname)) {
      throw new CommandError("bad_args", "`path` must be an address of this site under /app or /admin.");
    }
    return url;
  }
  const url = new URL(window.location.origin);
  if (page === "dashboard" || (page === undefined && (dashboard || tab))) {
    const id = dashboard ?? describe().dashboard_id;
    if (!id) throw new CommandError("bad_args", "No dashboard is open: give `dashboard_id`.");
    url.pathname = `/app/${encodeURIComponent(id)}`;
    if (tab) url.searchParams.set("tab", tab);
    return url;
  }
  if (!Object.hasOwn(PAGES, page ?? "")) {
    throw new CommandError("bad_args", `\`page\` must be one of: dashboard, ${Object.keys(PAGES).join(", ")}.`);
  }
  url.pathname = PAGES[page];
  return url;
}

const isAt = (url) => trim(window.location.pathname) === trim(url.pathname)
  && [...url.searchParams].every(([key, value]) =>
    (new URLSearchParams(window.location.search).get(key) ?? (key === "tab" ? openTab() : null)) === value);

/** Did their app go along? `before` is the tab bar, its open tab and the first widget from before we moved.
    Their sidebar marks the page it shows, when it has an entry for it. The tab bar marks the tab it
    shows; until then the address may still name a tab that does not exist, which they correct. A dashboard
    with a single tab has no bar: there the widgets of another dashboard say it. */
function follows(url, before) {
  const marked = find("sidebar.current");
  if (marked && trim(new URL(marked.href).pathname) !== trim(url.pathname)) return false;
  if (!url.searchParams.has("tab") || !describe(url).dashboard_id) return true;
  const now = tabMark();
  if (!now.bar) return Boolean(now.widget) && now.widget !== before.widget;
  return now.name !== "" && (now.bar !== before.bar || now.name !== before.name);
}
const tabMark = () => ({ bar: tabBar(), name: openTabName(), widget: find("dashboard.widget")?.dataset.widgetId });

const tabNames = (id) => state.map.get(id)?.tabs?.map((tab) => tab.name) ?? [];

/** Takes the user to a page and resolves when it has come to rest.
    Takes the arguments of screen_open; resolves with { path, name, changed } or throws a CommandError. */
export async function open(args, { enough, signal } = {}) {
  const url = target(args);
  const done = (changed) => {
    const { path, name } = describe();
    return { path, name, changed };
  };
  if (isAt(url)) return done(false);

  // The user may go elsewhere while the page loads; their own step then wins.
  let userMoved = false;
  const stopWatching = on("route", ({ by }) => { if (by === "user") userMoved = true; });
  const mine = { pressed: false };
  leading = mine;
  const before = tabMark();
  let waiting = true;
  const cancel = afterLooks(FOLLOW_MS, () => { waiting = false; });
  try {
    app.go(url.pathname + url.search);
    let { changed } = await settle({ first: 2500, enough, signal });
    // A busy computer can take longer than that before their app has gone along.
    while (isAt(url) && !notFoundPage() && !follows(url, before) && waiting) {
      const more = await settle({ first: 500, enough, signal });
      changed ||= more.changed;
    }
    if (isAt(url)) {
      if (!changed && !follows(url, before)) {
        throw new CommandError("unsupported", "The address changed but the page did not follow.");
      }
      if (notFoundPage()) throw new CommandError("not_found", `There is no page at ${url.pathname}.`);
      return done(true);
    }
  } finally {
    cancel();
    if (leading === mine) leading = null;
    stopWatching();
  }
  const { path, dashboard_id: id } = describe();
  if (id && trim(window.location.pathname) === trim(url.pathname)) {
    throw new CommandError("not_found", `This dashboard has no tab "${url.searchParams.get("tab")}".`, tabNames(id));
  }
  if (userMoved) throw new CommandError("page_changed", `The user went to ${path} meanwhile.`);
  throw new CommandError("not_found", `The workspace went to ${path} instead: this account may not see ${url.pathname}.`);
}
