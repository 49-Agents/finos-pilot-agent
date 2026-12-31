// The joint between the packages: events, and the services one package offers to the others.
// Every service starts as a plain stand-in that works without its package; the package puts its
// own in place with provide(). Always call through `services.<name>.<method>()`; a copy kept from
// the start would still be the stand-in. The shapes are documented in ../README.md.

import { app, chatSize, find, findPlace, widgetCard } from "./selectors.js";

const listeners = new Map();

/** Calls `fn(value)` on every `event`. Returns the function that ends it. */
export function on(event, fn) {
  if (!listeners.has(event)) listeners.set(event, new Set());
  listeners.get(event).add(fn);
  return () => listeners.get(event).delete(fn);
}

/** Tells everyone. One listener's error does not reach the others or the caller. */
export function emit(event, value) {
  for (const fn of [...(listeners.get(event) ?? [])]) {
    try { fn(value); } catch (error) { console.error(`[our-agent] listener of "${event}":`, error); }
  }
}

const boxState = () => {
  const size = chatSize();
  if (size === 0) return "pill";
  return size >= 99 ? "full" : "docked";
};

const labelOf = (el) =>
  (el.getAttribute("aria-label") || el.innerText || el.getAttribute("placeholder") || el.title || "")
    .replace(/\s+/g, " ").trim();

const rectOf = (el) => {
  const { x, y, width, height } = el.getBoundingClientRect();
  return { x, y, width, height };
};

/** What was offered for the menu of the box. The stand-in has none, so nothing shows them. */
const offers = new Set();

export const services = {
  /** The chat box. Stand-in: their panel as it is, opened and closed with their own events. */
  box: {
    state: boxState,
    async set(state) {
      window.dispatchEvent(new CustomEvent(state === "pill" ? app.events.closeChat : app.events.openChat));
      for (let i = 0; i < 20 && (boxState() === "pill") !== (state === "pill"); i += 1) {
        await new Promise((done) => setTimeout(done, 50));
      }
      return boxState();
    },
    rect() {
      return boxState() === "pill" ? null : rectOf(find("chat.panel"));
    },
    async avoid() { return false; },
    release() {},
    offer(item) {
      offers.add(item);
      return () => offers.delete(item);
    },
  },

  /** From a target text to an element. Stand-in: widgets, named places and exact labels. */
  targets: {
    async resolve(target) {
      const text = String(target ?? "").trim();
      const [, uuid] = /^widget:(.+)$/.exec(text) ?? [];
      const el = uuid ? widgetCard(uuid)
        : text.startsWith("@") ? findPlace(text)
        : [...document.querySelectorAll("a[href], button, input, textarea, select, [role]")]
          .find((each) => !find("chat.panel")?.contains(each) && each.getClientRects().length
            && labelOf(each).toLowerCase() === text.replace(/^[a-z]+:/, "").toLowerCase());
      if (!el) return null;
      return { el, label: labelOf(el).slice(0, 80), kind: uuid ? "widget" : "control", moved_tab: false };
    },
    refs: new Map(),
  },

  /** The gliding pointer. Stand-in: none shown. */
  pointer: {
    async moveTo() {},
    hide() {},
  },

  /** Ring, dim and note. Stand-in: brings the element into view. */
  spotlight: {
    async show(el) { el.scrollIntoView({ block: "center" }); },
    clear() { return []; },
  },
};

/** Puts a package's implementation in place of a stand-in. It must have every member. */
export function provide(name, implementation) {
  if (!(name in services)) throw new Error(`There is no service "${name}".`);
  const missing = Object.keys(services[name]).filter((member) => !(member in implementation));
  if (missing.length) throw new Error(`Service "${name}" lacks ${missing.join(", ")}.`);
  services[name] = implementation;
}
