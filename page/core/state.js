// What the page knows right now. Read `state.<field>`; every change is told with an event of the
// same name. The server writes run, map and cites through `screenState`; the page itself the rest.

import { tabMemory } from "./memory.js";
import { afterLooks } from "./time.js";
import { emit } from "./services.js";

const IDLE = { id: null, chat: null, state: "idle", label: "", step: null, of: null };
const ENDED = new Set(["done", "stopped", "failed"]);
export const hasEnded = (state) => ENDED.has(state);
const KEEP_CITES = 200;

export const state = {
  /** The latest run: { id, chat, state: idle|running|done|stopped|failed, label, step, of }. */
  run: IDLE,
  /** Dashboards by id: { id, name, tabs: [{ id, name, widgets: [{ uuid, name }] }] }. */
  map: new Map(tabMemory.get("map", [])),
  /** Citations of this tab's answers, newest last: { widget, dashboard_id, tab_id, label }. */
  cites: tabMemory.get("cites", []),
  /** "dark" | "light" */
  theme: "dark",
  /** "desktop" | "phone" */
  layout: "desktop",
  /** The running tour, { id, at_step, of }, or null. Written by the tour package. */
  tour: null,
  /** Does the page show the answer while it is written? Written by the package that shows it. */
  live_text: false,
};

/** Changes one field and tells everyone, unless it is the same. */
export function set(field, value) {
  if (JSON.stringify(state[field]) === JSON.stringify(value)) return;
  state[field] = value;
  emit(field, value);
}

/** Has the server sent a label of its own for this run? */
let serverLabels = false;

const setRun = (change) => {
  const run = { ...state.run, ...change };
  document.documentElement.dataset.oaRun = run.state;
  set("run", run);
};

/** An answer that is taken up again after a reload begins with a row that says so. It is the label for this
    long, although the server's own label and count come before it: they follow when it has been read. */
const ROW_STANDS_MS = 2500;
/** "sent": the next question that leaves takes a run up again; "begun": it has left, its row comes next. */
let takingUp = null;
/** While that row stands: what was said of the run since, and the timer that shows it. */
let held = null;
let cancelRow = null;

/** The question that leaves next takes up a run again (`true`), or none has left after all (`false`). */
export const takesUp = (yes) => { takingUp = yes ? "sent" : null; };

/** What is told of the run: seen at once, or after the row that stands. An end does not wait. */
function tellRun(change) {
  if (!held) return setRun(change);
  held = { ...held, ...change };
  if (hasEnded(change.state)) letGo();
}

function letGo() {
  const change = held;
  held = null;
  cancelRow?.();
  if (change) setRun(change);
}

/** Their app sent a request for this chat: a new question, or the next leg of the same run. */
export function runBegins(chat, sameRun) {
  if (sameRun) return tellRun({ state: "running" });
  serverLabels = false;
  takingUp = takingUp === "sent" ? "begun" : null;
  held = null;
  cancelRow?.();
  setRun({ ...IDLE, chat, state: "running" });
}

/** The answer is over for the page. What the server said about its end counts more. */
export function runEnds(how) {
  if (!hasEnded(state.run.state)) tellRun({ state: how });
}

/** A step row of their protocol. The label of the pill until the server sends its own. */
export function stepRow(message) {
  if (!message) return;
  if (takingUp === "begun") {
    takingUp = null;
    const { label, step, of } = state.run;
    setRun({ label: String(message), step: null, of: null });
    held = { label: label || String(message), step, of };
    cancelRow = afterLooks(ROW_STANDS_MS, letGo);
  } else if (!serverLabels) tellRun({ label: String(message) });
}

/** One `screenState` event. Unknown kinds are ignored. */
export function apply({ run, kind, data }) {
  if (run && run !== state.run.id) setRun({ id: run });
  if (kind === "run" && data) {
    if (data.label) serverLabels = true;
    tellRun({
      state: data.state ?? state.run.state,
      label: data.label ?? (held ?? state.run).label,
      step: data.step ?? null,
      of: data.of ?? null,
    });
  }
  if (kind === "map" && Array.isArray(data?.dashboards)) {
    const map = new Map(state.map);
    for (const dashboard of data.dashboards) if (dashboard?.id) map.set(dashboard.id, dashboard);
    state.map = map;
    tabMemory.set("map", [...map]);
    emit("map", map);
  }
  if (kind === "cites" && Array.isArray(data)) {
    const key = (cite) => `${cite.widget} ${cite.label}`;
    const fresh = data.filter((cite) => cite?.widget);
    const known = new Set(fresh.map(key));
    state.cites = [...state.cites.filter((cite) => !known.has(key(cite))), ...fresh].slice(-KEEP_CITES);
    tabMemory.set("cites", state.cites);
    emit("cites", state.cites);
  }
}

/** Where a widget is: { dashboard, tab, widget }, from the map; null when the map has no such widget. */
export function locate(uuid) {
  for (const dashboard of state.map.values()) {
    for (const tab of dashboard.tabs ?? []) {
      const widget = tab.widgets?.find((each) => each.uuid === uuid);
      if (widget) return { dashboard, tab, widget };
    }
  }
  return null;
}

/** Follows their theme switch and window width. */
export function watchSurroundings() {
  const html = document.documentElement;
  const theme = () => set("theme", html.classList.contains("dark") ? "dark" : "light");
  new MutationObserver(theme).observe(html, { attributes: true, attributeFilter: ["class"] });
  theme();

  // Their own rule for the phone layout: a phone's browser, or a window under 768 px.
  const phone = /Android|webOS|iPhone|iPod|BlackBerry|IEMobile|Opera Mini/i.test(navigator.userAgent);
  const wide = window.matchMedia("(min-width: 768px)");
  const layout = () => set("layout", phone || !wide.matches ? "phone" : "desktop");
  wide.addEventListener("change", layout);
  layout();
}

