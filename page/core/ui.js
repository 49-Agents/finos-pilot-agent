// The few pieces every package draws with. Elements go into a layer of root.js, where ui.css is.

import { root } from "./root.js";

/** An element: h("p", { class: "x", onclick: fn }, "text", child). Texts are never read as HTML. */
export function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith("on")) el.addEventListener(name.slice(2), value);
    else if (name in el && typeof value !== "string") el[name] = value;
    else el.setAttribute(name, value === true ? "" : value);
  }
  el.append(...children.flat().filter((child) => child !== null && child !== undefined && child !== false));
  return el;
}

/** A text with **bold** parts, as nodes. Everything else stays plain text. */
export const rich = (text) =>
  String(text).split(/\*\*(.+?)\*\*/g).map((part, i) => (i % 2 ? h("strong", {}, part) : part)).filter(Boolean);

/** A button. kind: "primary" | "plain" | "quiet" | "danger".
    onpress gets the event of a real press only: one made by a script does nothing. */
export function button(label, { kind = "plain", onpress, ...props } = {}) {
  return h("button", {
    type: "button", class: "button", "data-kind": kind, ...props,
    onclick: (event) => { if (event.isTrusted) onpress?.(event); },
  }, label);
}

let cards = 0;

/** A card: title, body (a text with **bold**, or nodes), actions (buttons).
    tone "danger" gives the red edge; role "dialog" is for a card that waits for an answer.
    Put it into a layer, place() it, then motion.enter(card). */
export function card({ title, body, actions = [], tone, role = "group" } = {}) {
  const id = `card-${++cards}`;
  const text = typeof body === "string" ? h("p", {}, rich(body)) : body;
  return h("section", {
    class: "card", role, tabindex: "-1", "data-tone": tone,
    "aria-labelledby": title ? `${id}-title` : undefined,
    "aria-describedby": body ? `${id}-body` : undefined,
  },
  title && h("h2", { class: "card-title", id: `${id}-title` }, rich(title)),
  text && h("div", { class: "card-body", id: `${id}-body` }, text),
  actions.length > 0 && h("div", { class: "card-actions" }, actions));
}

const FOCUSABLE = "button:not(:disabled), a[href], input:not(:disabled), textarea:not(:disabled), select:not(:disabled), [tabindex='0']";
const deepActive = () => {
  let el = document.activeElement;
  while (el?.shadowRoot?.activeElement) el = el.shadowRoot.activeElement;
  return el;
};

/** Focuses one of our elements. When a dialog of theirs is open it holds the focus and takes it
    back from anything outside, unless it was let go first. */
export function focus(el) {
  const holder = deepActive();
  if (holder && holder !== el && holder !== document.body && holder.getRootNode() === document) holder.blur();
  el.focus({ preventScroll: true });
}

/** Keeps the keyboard in `el` until the returned function is called; that gives the focus back.
    initial: the element that gets it first (default: the first one that can).
    keys: { Escape: fn, ArrowRight: fn, … } while the focus is inside; their page does not see those. */
export function focusTrap(el, { initial, keys = {} } = {}) {
  const before = deepActive();
  const stops = () => [...el.querySelectorAll(FOCUSABLE)].filter((stop) => stop.getClientRects().length);
  const onKey = (event) => {
    if (!event.composedPath().includes(el)) return;
    if (event.key === "Tab" && !event.altKey && !event.ctrlKey && !event.metaKey) {
      const all = stops();
      if (all.length === 0) return;
      const at = all.indexOf(deepActive());
      const next = event.shiftKey ? (at <= 0 ? all.length - 1 : at - 1) : (at + 1) % all.length;
      all[next].focus();
    } else if (Object.hasOwn(keys, event.key) && !event.ctrlKey && !event.metaKey && !event.altKey) {
      if (event.isTrusted) keys[event.key](event);
    } else return;
    event.preventDefault();
    event.stopImmediatePropagation();
  };
  // On window and in the capture phase: before every listener of theirs.
  window.addEventListener("keydown", onKey, true);
  focus(initial ?? stops()[0] ?? el);
  return () => {
    window.removeEventListener("keydown", onKey, true);
    const inside = el.contains(deepActive()) || !el.isConnected;
    if (inside && before?.isConnected && before !== document.body) before.focus({ preventScroll: true });
  };
}

export const ui = { h, rich, button, card, focus, focusTrap, layers: root };
