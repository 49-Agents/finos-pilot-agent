// Everything we know about their app, in one place. No other file holds a selector, a storage key,
// a header or an event name of theirs. After a new release of FINOS Workspace the self-check says
// which of these names no longer match. Seen in v0.1.0 unless a line says otherwise.

export const selectors = {
  "chat.panel": '[data-panel-id="right-panel"]',
  "chat.header": "#ws-copilot-header",
  "chat.buttons": "#ws-copilot-header-buttons",
  // Full screen and back: one button without a label or an id. Its picture says what it does; the address
  // of the picture carries their version, so only its end counts. Not there on phones.
  "chat.fullscreen": '#ws-copilot-header-buttons button:has(use[href$="#maximize-01"], use[href$="#minimize-01"])',
  "chat.messages": "#message-box",
  // One message, or some step rows; the message list is its parent.
  "chat.group": '#message-box [id^="group-"]',
  "chat.question": '#message-box [id^="group-"] .ml-auto.rounded',
  "chat.answer": '#message-box [id^="group-"] ._message-content .prose',
  // The three dots under the messages while an answer runs.
  "chat.dots": "#message-box .loading-ellipsis",
  "chat.footer": "#copilot-chat-footer",
  "chat.input": "#copilot-input",
  "chat.send": "#send-copilot-message",
  "chat.stop": '#send-copilot-message[aria-label="Stop response"]',
  "chat.agents": "#copilot-chat-footer button._manage-copilots",
  "chat.citation": "#message-box a[data-state].inline-flex",
  "chat.handle": "#center-right-group > [data-panel-resize-handle-id]",
  "page.workarea": "#workarea",
  "page.middle": '[data-panel-id="middle-panel"]',
  "page.notfound": '#workarea [data-testid="results-not-found"]',
  "sidebar.nav": "#sidebar",
  // The sidebar beside the page, not the one in the menu of their phone layout.
  "sidebar.beside": '[data-panel-id="left-panel"] #sidebar',
  "sidebar.current": '#sidebar a[aria-current="page"]',
  "dashboard.grid": "#workarea .react-grid-layout",
  "dashboard.widget": "[data-widget-id]",
  // Their logo in a card that waits for its data or its code; the second is a firm's own logo.
  "dashboard.loading": "[data-widget-id] .logo-stage, [data-widget-id] .logo-fade",
  "dashboard.toolbar": '[data-testid="dashboard-toolbar"]',
  "phone.chat": "#expand-copilot-mobile-btn",
};

/** The first element of that name, or null. */
export const find = (name, within = document) => within.querySelector(selectors[name]);
export const findAll = (name, within = document) => [...within.querySelectorAll(selectors[name])];
/** The sidebar entry of a dashboard. */
export const dashboardEntry = (id) => document.getElementById(`tab-${id}`);
/** The card of a widget on the open tab. */
export const widgetCard = (uuid) => document.querySelector(`[data-widget-id="${CSS.escape(uuid)}"]`);

/** The named places a target may use ("@sidebar.connections"); the list is in ../tools.json. */
const places = {
  "@sidebar.apps": () => document.querySelector('#sidebar a[href="/app"]:not(:has(img))'),
  "@sidebar.connections": () => document.querySelector("#sidebar #connections"),
  "@sidebar.widgets": () => document.querySelector("#sidebar #widgets"),
  "@sidebar.ai": () => document.querySelector("#sidebar #ai"),
  "@sidebar.search": () => shown("#sidebar button:has(#magnifying-glass-icon), #sidebar button:has(.h-4.min-w-4 + .truncate)"),
  "@sidebar.new_dashboard": () => shown('#sidebar [data-section="my-dashboards"] button.ws-icon-btn-v2'),
  "@sidebar.dashboards": () => shown('#sidebar [data-section="my-dashboards"]'),
  "@dashboard.tabs": () => tabBar(),
  "@dashboard.add_widget": () => document.querySelector('[data-testid="dashboard-toolbar-add-widget-button"]'),
  "@dashboard.toolbar": () => find("dashboard.toolbar"),
  "@chat.box": () => find("chat.panel"),
  "@chat.agent_picker": () => find("chat.agents"),
  "@chat.widget_picker": () =>
    [...(find("chat.panel")?.querySelectorAll("button") ?? [])].find((el) => el.textContent.trim() === "@") ?? null,
};
const shown = (selector) =>
  [...document.querySelectorAll(selector)].find((el) => el.getClientRects().length) ?? null;

/** The element of a named place, or null when this page has none. */
export const findPlace = (name) => (Object.hasOwn(places, name) ? places[name]() : null);
export const placeNames = Object.keys(places);

/** May this account add an agent? In their app only the types Admin and Developer may, and only these have
    the entry Connections. `true`, `false`, or `null` while it is not known: no sidebar beside the page, as on
    phones and while their app loads. The account's type itself is kept nowhere that a page could read it.
    Never `false` too early: their sidebar is drawn when the account is known, and Apps and Connections come
    into it in one step. So "no" needs an Apps entry without Connections beside it. The admin area has a
    sidebar of its own without these two; only an Admin ever sees it. */
export function mayConnect() {
  const sidebar = find("sidebar.beside");
  if (!sidebar) return null;
  if (sidebar.querySelector('#connections, a[href^="/admin/"]')) return true;
  return sidebar.querySelector("#apps") ? false : null;
}

/** Does a widget in view still show their loading logo? Those out of view load when they are near. */
export const widgetsLoad = () => findAll("dashboard.loading").some((logo) => {
  const { top, bottom } = logo.getBoundingClientRect();
  return bottom > 0 && top < window.innerHeight;
});

/** The width of their chat panel in percent of the window: 0 when it is closed or not there. */
export const chatSize = () => Number.parseFloat(find("chat.panel")?.dataset.panelSize ?? 0) || 0;

/** The row of tab buttons on a dashboard, or null when it has no tabs. */
export function tabBar() {
  return document.querySelector("#workarea .group\\/widget.overflow-auto:has(> button)");
}

/** The name on the tab that is open, "" when there are no tabs. */
export const openTabName = () =>
  tabBar()?.querySelector(":scope > button.font-medium")?.textContent.trim() ?? "";

/** Buttons that only open a dialog and store nothing, so they need no question to the user. They
    carry no aria-haspopup, so they are listed by page (a name of router.js) and label. */
export const openers = [
  { page: "ai", label: "Add Agent" },
  { page: "connections", label: "Connect Backend" },
  { page: "widgets", label: "Add Data" },
];

/** Does the open page say that it does not exist? */
export const notFoundPage = () =>
  !find("dashboard.grid") && /^page not found/i.test(find("page.notfound")?.innerText.trim() ?? "");

/** Is their chat writing an answer? */
export const chatLoading = () => Boolean(find("chat.stop"));

/** Does the open chat show a question? Found without the groups, so that it can tell when those are gone. */
export const chatHasQuestion = () => Boolean(find("chat.messages")?.querySelector(".ml-auto.rounded"));

/** The text of the last question in the open chat, "" when there is none. Read from the nodes and not as it is
    seen: a closed chat still holds its messages, but it is hidden, and then `innerText` is empty. Their app
    draws each line of a question as a <div> of its own. */
export function lastQuestion() {
  const question = findAll("chat.question").at(-1);
  if (!question) return "";
  const lines = [...question.querySelectorAll("div:not(:has(div))")];
  return (lines.length ? lines : [question]).map((line) => line.textContent).join("\n").trim();
}

/** Where their app keeps what is typed but not sent: copilot-command:<account>:<chat>. */
const DRAFTS = "copilot-command:";

/** The source that a chip in an answer stands for, as the answer named it: `source_info` of their citation, or
    null for a chip that is not theirs. The page itself shows only its name; React keeps what a component was
    drawn with beside its element. */
export function sourceOf(chip) {
  let fiber = chip[Object.keys(chip).find((name) => name.startsWith("__reactFiber$"))];
  for (let up = 0; fiber && up < 30; up += 1, fiber = fiber.return) {
    const source = fiber.memoizedProps?.content?.source_info;
    if (source) return source;
  }
  return null;
}

/** Closes their little card of a source. It goes when the mouse leaves the chip, and nobody tells it so when the
    chip leaves the mouse. */
export function closeSourceCard() {
  for (const chip of findAll("chat.citation")) {
    if (chip.dataset.state !== "open" && !chip.matches(":hover")) continue;
    chip.dispatchEvent(new PointerEvent("pointerout", { bubbles: true, pointerType: "mouse" }));
  }
}

const stored = (key) => {
  try { return JSON.parse(window.localStorage.getItem(key)); } catch { return null; }
};

export const app = {
  /** Their API answers a signed-in page only when it says it is their web app. */
  clientHeader: "X-Workspace-Client",
  client: "web",
  /** Where their API is: before the path of an agent's relay, or of what their page has asked it for itself. */
  api(relay) {
    const asked = relay ?? performance.getEntriesByType("resource").find(({ name }) => /\/app\/(dash|custom-copilot)(\/|$)/.test(name))?.name;
    return asked?.split(/\/app\/(?:dash|custom-copilot)(?:\/|$)/)[0] ?? null;
  },
  /** Every dashboard the user has or shares, with its widgets: { owned: { <id>: { content: { data } } }, shared, … }. */
  dashboards: "/app/dash/sync",
  /** Holds the chat's id on every request to an agent. */
  chatHeader: "X-Trace-Id",
  /** Window events their app listens to. */
  events: {
    submit: "copilotSubmit",
    stop: "copilotStopSubmit",
    input: "copilotCommand",
    openChat: "expandCopilotIfHidden",
    closeChat: "collapseCopilot",
  },
  /** React Router keeps { idx, key, usr } in history.state. */
  routerIsThere: () => Number.isInteger(window.history.state?.idx),
  /** Moves their router to a path without a reload, with a working Back button. */
  go(path) {
    const idx = (window.history.state?.idx ?? 0) + 1;
    window.history.pushState({ usr: null, key: Math.random().toString(36).slice(2, 10), idx }, "", path);
    window.dispatchEvent(new PopStateEvent("popstate", { state: window.history.state }));
  },
  /** The address the picked agent takes questions at, or null. */
  selectedAgent: () => stored("copilot")?.state?.selectedCopilot?.endpoints?.query ?? null,
  savedAgents: () => stored("copilot")?.state?.externalCopilotHolders ?? [],
  /** The id of the chat that is open, also while it is hidden; "" when there is none or it cannot be told.
      Their page shows the id nowhere. But a draft is written down at once, under the id of the open chat: so
      we type a mark, see under which id it lands, and put back what stood there. All of it happens within
      one task, so nothing of it is ever drawn. */
  openChat() {
    const type = (command) => window.dispatchEvent(new CustomEvent(app.events.input, { detail: { command } }));
    const mark = `oa-${Math.random().toString(36).slice(2)}`;
    let draft = null;
    type((now) => { draft = now; return mark; });
    if (draft === null) return ""; // Nobody listens: no chat is in the page, as on phones while it is closed.
    try {
      const key = Object.keys(window.localStorage).find((name) => window.localStorage.getItem(name) === mark);
      return key?.startsWith(DRAFTS) ? key.slice(key.lastIndexOf(":") + 1) : "";
    } catch { return ""; } finally { type(draft); }
  },
  /** What the user has typed but not sent in a chat. */
  draft(chat) {
    try {
      const key = Object.keys(window.localStorage)
        .find((name) => name.startsWith(DRAFTS) && name.endsWith(`:${chat}`));
      return key ? window.localStorage.getItem(key) : "";
    } catch { return ""; }
  },
};
