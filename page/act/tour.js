// A tour: steps that light a place and say what it is for. The user goes through them with Next, Back
// and Stop, or by pressing the real control where a step waits for it. It lives in the tab: it goes on
// over page changes and after a reload.

import { tell } from "../core/channel.js";
import { config, configured, isOurs } from "../core/config.js";
import { CommandError } from "../core/errors.js";
import { memory, tabMemory } from "../core/memory.js";
import { root } from "../core/root.js";
import { inside, open } from "../core/router.js";
import { find } from "../core/selectors.js";
import { on, services } from "../core/services.js";
import { settle } from "../core/settle.js";
import { set, state } from "../core/state.js";
import { focus } from "../core/ui.js";
import { dismiss } from "../lead/dismiss.js";
import { inChat, openLayer, short, visible } from "../lead/elements.js";
import { coveredBy } from "../lead/view.js";
import { canPick, checkAccount } from "./account.js";
import { isOpener } from "./classify.js";
import { keepLit } from "./light.js";
import { idle } from "./never.js";
import { showStep } from "./tourcard.js";
import { writing } from "./typing.js";

const MOST = { steps: 12, title: 60, note: 220 };
const NOT_HERE = "I cannot find this place on the page right now.";
const NO_MORE = "This place is not on the page any more.";
const STANDS_WITHIN_MS = 20000;
/** On a page or in a dialog that has just come, its parts may take this long. */
const COMES_WITHIN_MS = 6000;
/** A place that is not there is looked for again this often. */
const LOOK_AGAIN_MS = 900;
const TYPING_MS = 1500;

/** The tour that runs, or null: { id, run, agent, title, steps, at, paths }. Kept in the tab as it is.
    paths: where each step stood, so that Back finds its page again. */
let tour = null;
/** The one light of the tour: it moves from step to step. Null while a step has no place. */
let light = null;
/** The card on the screen: { card, at, stop[] }, or null. */
let shown = null;
/** Ends the way to a step when another one is asked for. */
let way = null;

const keep = () => {
  tabMemory.set("tour", tour);
  set("tour", tour && { id: tour.id, at_step: tour.at + 1, of: tour.steps.length });
};

const bad = (message) => new CommandError("bad_args", message);
const text = (value, most) => short(String(value ?? "").replace(/\s+/g, " ").trim(), most);

/** Looks at the steps the server sent; the first fault is told so that the model can mend it. */
function readSteps(steps) {
  if (!Array.isArray(steps) || steps.length < 2 || steps.length > MOST.steps) throw bad(`\`steps\` must be a list of 2 to ${MOST.steps}.`);
  return steps.map((step, i) => {
    const at = `\`steps[${i}]`;
    if (typeof step?.note !== "string" || !step.note.trim()) throw bad(`${at}.note\` is missing.`);
    if (step.open !== undefined && (step.open === null || typeof step.open !== "object")) throw bad(`${at}.open\` must be an object like {"page":"ai"}.`);
    if (step.target !== undefined && (typeof step.target !== "string" || !step.target.trim())) throw bad(`${at}.target\` must be a text.`);
    if (![undefined, "next", "click"].includes(step.advance)) throw bad(`${at}.advance\` must be next or click.`);
    if (step.advance === "click" && !step.target) throw bad(`${at}\` waits for a press and needs a \`target\`.`);
    return {
      title: text(step.title, MOST.title), note: text(step.note, MOST.note),
      open: step.open, target: step.target?.trim(), advance: step.advance ?? "next",
    };
  });
}

// ---- one step on the screen --------------------------------------------------------------------

const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const addressNow = () => window.location.pathname + window.location.search;

function takeCard() {
  const old = shown;
  shown = null;
  if (!old) return;
  for (const stop of old.stop) stop();
  old.card.leave();
}
function lightsOut() {
  light?.end();
  light = null;
}

/** Their dialog or menu that lies between the user and the next place is closed, as Escape does. */
async function clearWay(el, signal) {
  for (let i = 0; i < 2 && openLayer() && coveredBy(el)?.startsWith("the open"); i += 1) await dismiss({}, { signal });
}

/** The place of a step. young: the page is still coming up, so it gets some time. */
async function findPlace(target, { signal, stay, young }) {
  for (const until = performance.now() + (young ? COMES_WITHIN_MS : 0); ; await wait(150)) {
    try {
      const found = await services.targets.resolve(target, { signal, stay });
      if (found) return found;
      throw new CommandError("not_found", `"${target}" is not on this page.`);
    } catch (error) {
      if (!["not_found", "not_visible"].includes(error.code) || performance.now() > until) throw error;
    }
    signal.throwIfAborted();
  }
}

/** Goes to the step's page and lights its place. Resolves with null, or with what was in the way.
    stay: the page is left as it is. */
async function lightUp(step, path, { signal, stay, young }) {
  try {
    const where = step.open ?? (path && { path });
    if (where && !stay) {
      const { changed } = await open(where, { signal });
      if (changed && openLayer()) await dismiss({}, { signal });
      young ||= changed;
    }
    if (!step.target) {
      lightsOut();
      return null;
    }
    const found = await findPlace(step.target, { signal, stay, young });
    await clearWay(found.el, signal);
    signal.throwIfAborted();
    if (light) await light.to(found.el);
    else {
      light = keepLit(found.el, { lost });
      await light.ready;
    }
    return null;
  } catch (error) {
    signal.throwIfAborted();
    if (!(error instanceof CommandError)) throw error;
    lightsOut();
    return error;
  }
}

/** Keeps looking for a place that is not there. Once it is, the step stands as if nothing had been. */
function lookOut(mine) {
  const { target } = tour.steps[tour.at];
  let looking = false;
  const timer = setInterval(async () => {
    if (looking) return;
    looking = true;
    const found = await services.targets.resolve(target, { stay: true }).catch(() => null);
    looking = false;
    if (found && shown === mine && !way) go(tour.at, { stay: true }).catch(quiet);
  }, LOOK_AGAIN_MS);
  mine.stop.push(() => clearInterval(timer));
}

function lost() {
  if (!shown || way) return;
  shown.card.lose(NO_MORE, { again: true });
  lookOut(shown);
}

/** Look without moving the page or dismissing a dialog. A known dialog opener can
    also lead to a different page: the new dialog itself confirms that press. */
async function usable(step, signal) {
  if (!step.target) return true;
  const found = await services.targets.resolve(step.target, { stay: true, signal }).catch(() => null);
  if (!found?.el || !visible(found.el) || (step.advance === "click" && idle(found.el))) return false;
  const layer = openLayer();
  return !layer || layer.el.contains(found.el) || !coveredBy(found.el)?.startsWith("the open");
}

/** Until this returns true the old step owns the card, light, page and saved position.
    Back, Stop or a new attempt cancel the same way as any other journey to a step. */
async function canAdvance(step, pressed, signal) {
  const here = tour.steps[tour.at];
  const { card } = shown;
  if (!pressed) {
    if (step.open || await usable(step, signal)) return true;
    signal.throwIfAborted();
    card.lose(here.after_skip ?? "The next step needs this one. Press it first.", { again: false });
    return false;
  }

  card.wait();
  const opener = step.open && isOpener(light.element()) && !openLayer();
  const until = performance.now() + COMES_WITHIN_MS;
  const late = setTimeout(() => {
    if (!signal.aborted) card.lose(here.after_press ?? "That did not work yet. Try it again.", { again: false });
  }, COMES_WITHIN_MS);
  try {
    for (;;) {
      await wait(performance.now() < until ? 150 : LOOK_AGAIN_MS);
      signal.throwIfAborted();
      if (opener && openLayer()?.kind === "dialog") return true;
      if (await usable(step, signal)) return true;
    }
  } finally {
    clearTimeout(late);
  }
}

/** Goes to a step and resolves when it stands. first: the tour begins here, and a place that is not
    there is thrown; stay: the page is left as it is; young: it is still coming up. */
async function go(at, { first = false, stay = false, young = false, signal, pressed = false } = {}) {
  way?.abort(new CommandError("page_changed", "The tour went on."));
  const mine = way = new AbortController();
  const both = signal ? AbortSignal.any([signal, mine.signal]) : mine.signal;
  const { steps, title, paths } = tour;
  const step = steps[at];
  try {
    if (at === tour.at + 1 && shown?.at === tour.at && light && steps[tour.at].advance === "click") {
      if (!await canAdvance(step, pressed, both)) return;
      both.throwIfAborted();
      young ||= pressed;
    }
    tour.at = at;
    keep();
    const problem = await lightUp(step, paths[at], { signal: both, stay, young });
    both.throwIfAborted();
    if (first && problem) throw problem;
    if (!problem) paths[at] = addressNow();
    keep();
    const waits = step.advance === "click" && Boolean(light);
    takeCard();
    const card = showStep({
      step, name: title, at, of: steps.length, waits, light,
      do: { next: () => next(), back, stop: () => end({ finished: false }), again: () => go(at).catch(quiet) },
    });
    shown = { card, at, stop: [] };
    way = null;
    if (problem) {
      card.lose(step.missing || (stay ? NO_MORE : NOT_HERE), { again: !step.missing });
      lookOut(shown);
    } else if (light?.gone()) lost();
    if (waits) shown.stop.push(waitForPress(shown));
    const watch = setInterval(() => card.update(Boolean(light?.theirs())), 150);
    shown.stop.push(() => clearInterval(watch));
    // The keyboard goes where the step goes on: to Next, or to the real control that is to be pressed.
    if (!stay && !writing(TYPING_MS)) {
      if (waits) light.element().focus?.({ preventScroll: true });
      else focus(card.main);
    }
    await card.enter();
  } finally {
    if (way === mine) way = null;
  }
}
/** A step that was overtaken is no fault. Anything else is, and a tour without a card would hang there. */
const quiet = (error) => {
  if (error instanceof CommandError) return;
  console.error("[our-agent] the tour:", error);
  end({ finished: false });
};

function next(pressed = false) {
  if (!tour) return;
  const at = tour.at + 1;
  if (at === tour.steps.length) end({ finished: true });
  else go(at, { pressed }).catch(quiet);
}
const back = () => { if (tour?.at > 0) go(tour.at - 1).catch(quiet); };

/** A real press begins a fresh wait, even when an earlier press did not work. */
function waitForPress(mine) {
  const onIt = (event) => event.isTrusted && Boolean(light) && event.composedPath().includes(light.element());
  let down = false;
  let counted = false;
  const pressed = () => {
    if (shown === mine && tour.at === mine.at && light && !idle(light.element())) next(true);
  };
  const listeners = {
    pointerdown: (event) => { down = onIt(event); counted = false; },
    pointerup(event) {
      const rect = down && light?.rect();
      down = false;
      counted = rect && event.clientX >= rect.x && event.clientX <= rect.x + rect.width
        && event.clientY >= rect.y && event.clientY <= rect.y + rect.height;
      if (counted) pressed();
    },
    click: (event) => { if ((!counted || !event.detail) && onIt(event)) pressed(); },
  };
  for (const [type, fn] of Object.entries(listeners)) window.addEventListener(type, fn, { capture: true, passive: true });
  return () => { for (const [type, fn] of Object.entries(listeners)) window.removeEventListener(type, fn, { capture: true }); };
}

// ---- beginning and ending ----------------------------------------------------------------------

/** Where the word about the tour's end goes: to the run that began it, also after a reload. */
const sender = () => {
  const relay = memory.get("relay");
  return relay && { ...relay, chat: tabMemory.get("chat") };
};

/** Ends the tour. told: false when nobody is to hear that the user has ended it, because they have not. */
function end({ finished, told = true, returnFocus = true }) {
  if (!tour) return;
  const { run, agent, at, steps } = tour;
  const active = root.high.activeElement ?? document.activeElement;
  const restore = returnFocus && (!active || active === document.body || shown?.card.paper.contains(active) || active === light?.element());
  tour = null;
  way?.abort(new CommandError("page_changed", "The tour is over."));
  keep();
  takeCard();
  lightsOut();
  if (restore) {
    if (services.box.focus) services.box.focus?.();
    else if (services.box.state() !== "pill") find("chat.input")?.focus({ preventScroll: true });
  }
  if (told && run && agent) sayEnd(agent, run, { finished, at_step: at + 1, of: steps.length });
}

async function sayEnd(agent, run, data) {
  // Before the settings are read no address is ours.
  await configured;
  if (!isOurs(agent.target)) return;
  tell(agent, { type: "event", run, name: "tour_ended", data }, null, { keepalive: true })
    .catch((error) => console.warn("[our-agent] the end of the tour did not reach the server:", error));
}

async function begin({ title, steps }, { run = null, signal } = {}) {
  end({ finished: false, told: false, returnFocus: false });
  tour = { id: `t_${Math.random().toString(36).slice(2, 10)}`, run, agent: run && sender(), title, steps, at: 0, paths: [] };
  try {
    await go(0, { first: true, signal });
  } catch (error) {
    end({ finished: false, told: false });
    throw error;
  }
}

/** The command `tour`. Resolves when the first step stands; the tour then goes on by itself. */
export async function startTour({ title, steps }, { signal, run }) {
  if (typeof title !== "string" || !title.trim()) throw bad("`title` is missing.");
  const all = readSteps(steps);
  await begin({ title: text(title, MOST.title), steps: all }, { run, signal });
  return { started: true, steps: all.length };
}

/** A tour that comes with the page, from tours/<name>.json. {name} and {address} are filled in. */
export async function startBuiltIn(name, { fromMenu = false } = {}) {
  const answer = await fetch(new URL(`tours/${name}.json`, import.meta.url));
  if (!answer.ok) throw new Error(`tours/${name}.json: HTTP ${answer.status}`);
  const { title, pick_title, steps } = await answer.json();
  // Picking an existing agent is just the final step of the same tour.
  if (pick_title) await checkAccount(fromMenu);
  const pick = pick_title && canPick();
  const address = config.agent_base;
  const fill = (words) => words?.replaceAll("{name}", config.name).replaceAll("{address}", address);
  await begin({
    title: fill(pick ? pick_title : title),
    steps: (pick ? steps.slice(-1) : steps).map(({ note_without_address: other, ...step }) => ({
      ...step, title: fill(step.title), missing: fill(step.missing), note_selected: fill(step.note_selected),
      after_press: fill(step.after_press), after_skip: fill(step.after_skip),
      note: fill(address ? step.note : other ?? step.note), copy: address ? fill(step.copy) : undefined,
    })),
  }).catch(quiet);
}

// ---- the rest of the page ----------------------------------------------------------------------

const OWN_ARROWS = "input, textarea, select, [contenteditable=''], [contenteditable='true'], iframe,"
  + " [role=menu], [role=listbox], [role=tablist], [role=grid], [role=tree], [role=radiogroup], [role=slider], [role=combobox], [role=toolbar]";

/** Are the arrow keys and Escape free for the tour? Not while the user writes, or is in a list of theirs. */
function keysAreOurs() {
  const inner = root.high.activeElement;
  if (inner) return Boolean(inner.closest("[data-tour]"));
  const active = document.activeElement;
  if (!active || active === document.body) return !openLayer();
  return !active.closest(OWN_ARROWS) && !inChat(active) && !openLayer();
}

// The card and their page live in different roots. Count the buttons even during the
// first transparent frame of enter(). Leave Tab inside their dialog to the browser.
function tourTab(event) {
  if (event.ctrlKey || event.metaKey || event.altKey || !shown || shown.card.paper.inert) return;
  const { paper } = shown.card;
  const active = root.high.activeElement ?? document.activeElement;
  if (root.high.activeElement && !paper.contains(active)) return;

  const buttons = [...paper.querySelectorAll("button:enabled")];
  const lit = light?.element();
  const layer = lit && openLayer();
  const inside = layer?.el.contains(lit);
  const places = inside ? [...layer.el.querySelectorAll("button, a[href], input, textarea, select, summary, [tabindex], [contenteditable]")]
    : lit ? [lit] : [];
  const stops = places.filter((el) => (el.tabIndex >= 0 || (el.isContentEditable && !el.hasAttribute("tabindex")))
    && !el.closest(":disabled, [inert]") && visible(el));
  // Menus with roving tabindex may have only the highlighted item, or no tab stop yet.
  if (inside && layer.kind === "menu" && !stops.length) stops.push(lit);
  const all = buttons.concat(stops);
  const at = all.indexOf(active);
  const to = event.shiftKey ? all[at - 1] ?? all.at(-1) : all[at + 1] ?? all[0];
  if (inside && layer.kind === "dialog" && stops.includes(active) && stops.includes(to)) return;
  event.preventDefault();
  event.stopImmediatePropagation();
  focus(to);
}

function onKey(event) {
  // Also while a step is on its way: who presses → three times is three steps on.
  if (!tour || !(shown || way) || !event.isTrusted) return;
  if (event.key === "Tab") return tourTab(event);
  const litEscape = event.key === "Escape" && !openLayer() && light?.element()?.contains(document.activeElement);
  if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey || (!litEscape && !keysAreOurs()) || shown?.card.paper.inert) return;
  if (event.key === "Escape" && openLayer()) return;
  const deed = { ArrowRight: () => next(), ArrowLeft: back, Escape: () => end({ finished: false }) }[event.key];
  if (!deed) return;
  event.preventDefault();
  event.stopImmediatePropagation();
  deed();
}

/** After a reload the tour is there again at its step, once their app stands. */
async function resume() {
  await configured;
  // Another one has begun meanwhile.
  if (tour) return;
  const kept = tabMemory.get("tour");
  if (!kept?.steps?.[kept.at] || (kept.agent && !isOurs(kept.agent.target))) {
    tabMemory.set("tour", null);
    return;
  }
  tour = kept;
  keep();
  const until = performance.now() + STANDS_WITHIN_MS;
  while (!(inside() && find("page.workarea") && visible(find("page.workarea")))) {
    if (tour !== kept) return;
    if (performance.now() > until) { end({ finished: false, told: false }); return; }
    await wait(100);
  }
  await settle({ first: 1200, max: 8000 });
  if (tour === kept && !shown && !way) await go(kept.at, { stay: true, young: true }).catch(quiet);
}

export function watchTours() {
  window.addEventListener("keydown", onKey, true);
  // The agent has taken everything away itself.
  on("clear", () => end({ finished: false, told: false }));
  on("route", () => { if (!inside()) end({ finished: false, told: false, returnFocus: false }); });
  on("layout", (layout) => {
    if (!tour) return;
    if (layout === "desktop") {
      go(tour.at, { stay: true }).catch(quiet);
      return;
    }
    way?.abort(new CommandError("page_changed", "The window is too narrow for a tour."));
    takeCard();
    lightsOut();
  });
  if (state.layout === "desktop") resume();
  else tour = tabMemory.get("tour");
}
