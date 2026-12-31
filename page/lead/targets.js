// From a target text to the element it means (protocol section 3).

import { CommandError } from "../core/errors.js";
import { tabMemory } from "../core/memory.js";
import { here, open } from "../core/router.js";
import { app, find, findPlace, openTabName, placeNames, tabBar, widgetCard } from "../core/selectors.js";
import { services } from "../core/services.js";
import { settle } from "../core/settle.js";
import { state } from "../core/state.js";
import {
  controlOf, controls, forbidden, isHeading, isKind, kindOf, label, meant, names, openLayer, short,
  surrounding, textOf, texts, tidy, visible,
} from "./elements.js";
import { cards, nameOf } from "./widgets.js";
import { comes, young } from "./young.js";

const KINDS = ["button", "link", "tab", "field", "menu", "option", "heading", "text"];
const BY_KIND = new RegExp(`^(${KINDS.join("|")}):\\s*(.+)$`, "i");

// ---- refs --------------------------------------------------------------------------------------

/** What `read` listed last: ref to element. A number is never given twice in a tab, so an old ref
    is known as old and does not mean something new. */
export const refs = new Map();
let count = tabMemory.get("refs", 0);

export function giveRef(el) {
  for (const [ref, known] of refs) if (known === el) return ref;
  const ref = `e${count += 1}`;
  refs.set(ref, el);
  return ref;
}
export const keepCount = () => tabMemory.set("refs", count);

// ---- finding it again ----------------------------------------------------------------------------

const ways = new WeakMap();
/** Their app sometimes puts a new element in the place of one we found: the new one, or null. */
export const again = (el) => ways.get(el)?.() ?? null;
const found = (el, way, rest) => {
  ways.set(el, way);
  return { el, moved_tab: false, ...rest };
};

// ---- widgets -----------------------------------------------------------------------------------

const wait = (ms) => new Promise((done) => setTimeout(done, ms));

async function appears(uuid, ms, signal) {
  const end = performance.now() + ms;
  for (;;) {
    signal?.throwIfAborted();
    const card = widgetCard(uuid);
    if (card || performance.now() > end) return card;
    await wait(50);
  }
}

/** Asked at every look of settle(): has the card stood in one place for six of them? The other widgets of a
    dashboard may load for many seconds more. */
function standing(uuid) {
  let [place, looks] = ["", 0];
  return () => {
    const card = widgetCard(uuid);
    if (!card) return false;
    const { x, y, width, height } = card.getBoundingClientRect();
    const now = [x, y, width, height].join();
    looks = now === place ? looks + 1 : 0;
    place = now;
    return looks >= 6;
  };
}

/** Where a widget is: { dashboard_id, tab_id, tab }, the open dashboard first; from the server's map,
    else from an answer that cited it; null when nobody has said. */
function whereIs(uuid) {
  const { dashboard_id: current } = here();
  const dashboards = [...state.map.values()].sort((a, b) => (b.id === current) - (a.id === current));
  for (const dashboard of dashboards) for (const tab of dashboard.tabs ?? []) {
    if (tab.widgets?.some((each) => each.uuid === uuid)) return { dashboard_id: dashboard.id, tab_id: tab.id, tab: tab.name };
  }
  const cite = state.cites.findLast((each) => each.widget === uuid && each.dashboard_id);
  return cite ? { dashboard_id: cite.dashboard_id, tab_id: cite.tab_id ?? undefined, tab: "" } : null;
}

/** Looks through the tabs of the open dashboard, one by one. */
async function throughTabs(uuid, signal) {
  const first = openTabName();
  const tabs = () => [...(tabBar()?.querySelectorAll(":scope > button") ?? [])];
  for (const name of tabs().map((tab) => tab.textContent.trim()).filter((each) => each !== first)) {
    signal?.throwIfAborted();
    tabs().find((tab) => tab.textContent.trim() === name)?.click();
    const end = performance.now() + 2500;
    while (openTabName() !== name && performance.now() < end) await wait(50);
    const card = await appears(uuid, 400, signal);
    if (card) {
      await settle({ quiet: 250, max: 2500, signal });
      return widgetCard(uuid);
    }
  }
  return null;
}

async function widget(uuid, { signal, stay, last }) {
  const done = (card, moved) => found(card, () => widgetCard(uuid), {
    label: nameOf(card) ?? "widget", kind: "widget", moved_tab: moved,
  });
  const card = widgetCard(uuid);
  if (card) return done(card, false);

  const page = here();
  const from = openTabName();
  const start = window.location.pathname + window.location.search;
  const place = whereIs(uuid) ?? (last ? { ...last, tab: "" } : null);
  if (stay) {
    throw new CommandError("not_found", place?.tab
      ? `This widget is on the tab "${place.tab}", which is not open. Open it first.`
      : "This widget is not on the open tab.");
  }
  if (place && (place.dashboard_id !== page.dashboard_id || (place.tab_id && place.tab_id !== page.tab_id))) {
    try {
      await open({ page: "dashboard", dashboard_id: place.dashboard_id, tab_id: place.tab_id || undefined }, { enough: standing(uuid), signal });
    } catch (error) {
      // The tab may have gone since; the widget can be on another one of that dashboard.
      if (error.code !== "not_found" || here().dashboard_id !== place.dashboard_id) throw error;
    }
  }
  if (here().dashboard_id) {
    // Where it is said to be, it may still be on its way; anywhere else there is nothing to wait for.
    const there = await appears(uuid, place ? 2000 : 0, signal) ?? await throughTabs(uuid, signal);
    if (there) return done(there, here().path !== page.path || openTabName() !== from);
  }
  const searched = Boolean(here().dashboard_id);
  // Nothing was found there, so the user is taken back to where they were.
  if (window.location.pathname + window.location.search !== start) {
    app.go(start);
    await settle({ signal });
  }
  throw new CommandError("not_found", searched
    ? (place ? "This widget is not where it was last seen. It may have been removed."
      : "This widget is not on the open dashboard, and I was not told which dashboard holds it. Open that dashboard first.")
    : "No dashboard is open and it is not known which one holds this widget. Open the dashboard first.");
}

// ---- named places ------------------------------------------------------------------------------

async function named(name, { stay }) {
  if (!placeNames.includes(name)) {
    throw new CommandError("not_found", `There is no place called ${name}.`, here().name === "dashboard"
      ? placeNames : placeNames.filter((each) => !each.startsWith("@dashboard")));
  }
  if (name.startsWith("@chat.") && !stay && find("chat.panel") && services.box.state() === "pill") {
    await services.box.set("open");
  }
  const el = findPlace(name);
  if (!el) throw new CommandError("not_found", `${name} is not on this page.`);
  if (!visible(el)) throw new CommandError("not_visible", `${name} is folded away on this page.`);
  const spoken = name.replace(/^@[a-z]+\./, "").replaceAll("_", " ");
  const own = controlOf(el) === el ? label(el) : "";
  return found(el, () => findPlace(name), { label: own || spoken, kind: "control" });
}

// ---- labels ------------------------------------------------------------------------------------

/** For comparing. A label that we have shortened still finds what it came from. */
const plain = (text) => tidy(text).replace(/…$/, "").toLowerCase();
/** How well a name fits: 0 the same, 1 it starts with it, 2 it holds it, 3 not at all. */
function fit(all, wanted) {
  let best = 3;
  for (const each of all) {
    const name = plain(each);
    if (name === wanted) return 0;
    if (name.startsWith(wanted)) best = Math.min(best, 1);
    else if (name.includes(wanted)) best = Math.min(best, 2);
  }
  return best;
}

/** Everything in `scope` that fits, in the order it counts: the same name before a similar one, and
    then a control before a widget before a text. Returns the first group that is not empty as `hits`,
    [element, label] each, and whether the name is `exact`; `secret` instead when it is a secret's. */
function search(wanted, kind, scope) {
  const groups = new Map();
  const add = (el, how, order, name) => {
    if (how > 2) return;
    const key = how * 3 + order;
    if (!groups.has(key)) groups.set(key, new Map());
    if (!groups.get(key).has(el)) groups.get(key).set(el, name);
  };
  const onlyTexts = kind === "text" || kind === "heading";
  const secrets = [];
  if (!onlyTexts) {
    for (const el of controls(scope)) {
      if (kind && !isKind(el, kind)) continue;
      const how = fit(names(el), wanted);
      if (how < 3 && forbidden(el)) secrets.push([how, el]);
      else add(el, how, 0, label(el));
    }
  }
  if (!kind) for (const card of cards()) if (scope.contains(card)) {
    const name = nameOf(card);
    if (name) add(card, fit([name], wanted), 1, name);
  }
  if (!kind || onlyTexts) {
    const holds = (el) => plain(el.textContent).includes(wanted);
    for (const el of texts(scope, holds)) {
      if (kind === "heading" && !isHeading(el)) continue;
      const control = controlOf(el);
      if (!kind && control && fit(names(control), wanted) < 3) continue;
      const text = textOf(el);
      add(kind ? el : meant(el), fit([text, tidy([...el.childNodes].filter((node) => node.nodeType === 3).map((node) => node.data).join(" "))], wanted), 2, short(text));
    }
  }
  const best = Math.min(...groups.keys());
  if (secrets.length && Math.min(...secrets.map(([how]) => how)) * 3 <= best) {
    return { secret: label(secrets[0][1]), hits: [], exact: true };
  }
  // Of two nested ones the outer is a frame around the inner; the control is the inner.
  const hits = [...(groups.get(best) ?? new Map())];
  return { hits: hits.filter(([el]) => !hits.some(([other]) => other !== el && el.contains(other))), exact: best < 3 };
}

const pairs = (text) => {
  const letters = plain(text);
  return new Set(Array.from({ length: Math.max(0, letters.length - 1) }, (_, i) => letters.slice(i, i + 2)));
};
/** Labels on this page that look like what was asked for. */
function alike(wanted, scope) {
  const mine = pairs(wanted);
  const near = new Map();
  for (const name of [...controls(scope).filter((el) => !forbidden(el)).map(label), ...cards().map(nameOf)]) {
    if (!name || near.has(name)) continue;
    const theirs = pairs(name);
    const both = [...mine].filter((pair) => theirs.has(pair)).length;
    const score = (2 * both) / (mine.size + theirs.size || 1);
    if (score >= 0.4) near.set(name, score);
  }
  return [...near].sort((a, b) => b[1] - a[1]).map(([name]) => name).slice(0, 5);
}

/** The widget of that name on a tab that is not open, for the message. */
function elsewhere(wanted) {
  for (const dashboard of state.map.values()) for (const tab of dashboard.tabs ?? []) {
    const known = tab.widgets?.find((each) => plain(each.name) === wanted);
    if (known) return `It is a widget on ${tab.name ? `the tab "${tab.name}"` : `the dashboard "${dashboard.name}"`}: use widget:${known.uuid}.`;
  }
  return "";
}

const blocked = (name) => new CommandError("blocked",
  `"${name}" is a password, key or file field. Only the user may fill it in: tell them to.`);

async function byLabel(text, kind, signal) {
  const wanted = plain(text);
  const look = () => {
    const layer = openLayer()?.el;
    const first = layer ? search(wanted, kind, layer) : { hits: [] };
    return first.hits.length || first.secret ? first : search(wanted, kind, document.body);
  };
  let result = look();
  // Only a similar label, or none: on a page that has just opened the right one may still be coming.
  if (!result.exact && young()) await comes(() => (result = look()).exact, signal);
  // A menu or dialog may be opening just now.
  else if (!result.exact) {
    await settle({ quiet: 200, max: 1000, signal });
    result = look();
  }
  const { hits, secret: hidden } = result;
  const layer = openLayer()?.el;
  if (hidden) throw blocked(hidden);
  if (hits.length > 1) {
    const elements = hits.map(([el]) => el);
    const candidates = hits.slice(0, 5).map(([el, name]) => {
      const beside = surrounding(el, elements);
      return { ref: giveRef(el), label: beside ? `${name} (in ${beside})` : name };
    });
    keepCount();
    throw new CommandError("ambiguous", `${hits.length} places are called "${text}". Take the ref of the right one.`, candidates);
  }
  if (!hits.length) {
    const other = kind && controls(layer ?? document.body).find((el) => !forbidden(el) && fit(names(el), wanted) === 0);
    const hint = other ? `There is a ${kindOf(other)}: use "${kindOf(other)}:${label(other)}".` : kind ? "" : elsewhere(wanted);
    const near = alike(wanted, layer ?? document.body);
    throw new CommandError("not_found", [
      `No ${kind ?? "control or text"} called "${text}" on this page.`, hint || (near.length ? "" : "Read the page to see what is there."),
    ].filter(Boolean).join(" "), near);
  }
  const [[el, name]] = hits;
  const once = () => {
    const now = look().hits;
    return now.length === 1 ? now[0][0] : null;
  };
  return found(el, once, { label: name, kind: cards().includes(el) ? "widget" : "control" });
}

function byRef(ref) {
  const el = refs.get(ref);
  if (!el?.isConnected) {
    throw new CommandError("stale_ref", `${ref} is from an earlier read or page. Read the page again.`);
  }
  if (forbidden(el)) throw blocked(label(el));
  const isCard = cards().includes(el);
  const name = isCard ? nameOf(el) : controlOf(el) === el ? label(el) : short(textOf(el));
  return found(el, () => null, { label: name || kindOf(el), kind: isCard ? "widget" : "control" });
}

/** The element a target text means: { el, label, kind: "widget" | "control", moved_tab }. Goes to the
    widget's tab when it is on another one; with `stay` it does not. `last`: where the widget was when an answer
    named it, { dashboard_id, tab_id }, for when nobody knows better. Throws a CommandError. */
export async function resolve(target, { signal, stay = false, last = null } = {}) {
  const text = typeof target === "string" ? target.trim() : "";
  if (!text) throw new CommandError("bad_args", "`target` is missing.");
  const [, uuid] = /^widget:\s*(\S+)$/i.exec(text) ?? [];
  if (uuid) return widget(uuid, { signal, stay, last });
  if (/^e\d+$/.test(text)) return byRef(text);
  if (text.startsWith("@")) return named(text, { stay });
  const [, kind, rest] = BY_KIND.exec(text) ?? [];
  return kind ? byLabel(rest, kind.toLowerCase(), signal) : byLabel(text, null, signal);
}
