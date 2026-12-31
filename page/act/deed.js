// What `click` and `fill` have in common: finding what is meant, making sure that it can be reached, and
// making sure after the yes that it is still what the user has agreed to.

import { CommandError } from "../core/errors.js";
import { root } from "../core/root.js";
import { inside } from "../core/router.js";
import { on, services } from "../core/services.js";
import { settle } from "../core/settle.js";
import { inChat, label, openLayer, visible } from "../lead/elements.js";
import { turnNow } from "../lead/spotlight.js";
import { again } from "../lead/targets.js";
import { bring, coveredBy, drop, hold } from "../lead/view.js";
import { allowed, idle } from "./never.js";

const LONGEST_WHY = 120;
const ASIDE_WITHIN_MS = 1000;
const wait = (ms) => new Promise((done) => setTimeout(done, ms));

/** Marks that turn the direction of a text and other characters nobody can see: with them a text reads
    differently on the card than what it is. */
const HIDDEN = /[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F\u202A-\u202E\u2066-\u2069]/;
export const misleads = (text) => HIDDEN.test(text);

/** Wraps a command that brings things into view, so that the chat box goes home after it however it ends. */
export const asDeed = (work) => async (args, how) => {
  hold("act");
  let done = false;
  try {
    const result = await work(args, how);
    done = true;
    return result;
  } finally {
    // The pointer stays at what was pressed, but not at what was left alone.
    if (!done && !root.high.querySelector("[data-ring]")) services.pointer.hide();
    drop("act");
  }
};

/** The core answers a command with the reason of its `signal` at the moment that ends, whatever the command
    throws later. What is to be told with it is written into the reason right then: `word(message)` returns
    the message to send. Returns the function that takes it back. */
export function wordAtEnd(signal, word) {
  const say = () => { signal.reason.message = word(signal.reason.message); };
  signal.addEventListener("abort", say, { once: true });
  return () => signal.removeEventListener("abort", say);
}

/** The one line of the agent on the card. */
export function reason(why) {
  if (why === undefined || why === null) return "";
  if (typeof why !== "string" || misleads(why)) throw new CommandError("bad_args", "`why` must be a plain text.");
  const text = why.replace(/\s+/g, " ").trim();
  return text.length > LONGEST_WHY ? `${text.slice(0, LONGEST_WHY - 1)}…` : text;
}

/** The control a target text means, after the never-rules. */
export async function seek(target, { typing = false, signal }) {
  const found = await services.targets.resolve(target, { signal });
  if (!found) throw new CommandError("not_found", `"${target}" is not on this page.`);
  return { ...found, el: allowed(found, { typing }) };
}

/** Brings a control into view and throws when it cannot be used. */
export async function reach(el, name, { signal, disabled = false }) {
  if (!disabled && idle(el)) throw new CommandError("not_visible", `"${name}" is disabled now. Something else has to be done first: read the page.`);
  await bring(el, { signal });
  let cover = coveredBy(el);
  // The chat box steps aside, on a busy machine a little later than it says.
  for (const until = performance.now() + ASIDE_WITHIN_MS; cover === "the chat" && performance.now() < until; cover = coveredBy(el)) {
    await wait(50);
    signal.throwIfAborted();
  }
  if (cover) {
    throw new CommandError("not_visible", `"${name}" is covered by ${cover}.${cover.startsWith("the open") ? " Dismiss it first." : ""}`);
  }
}

/** The control as it is on the page at this moment. */
export const current = (el) => (el.isConnected && visible(el) ? el : again(el));

/** The same, when it still says what it said before; else `page_changed`. Between the question and the
    yes a minute can pass, and a button may have become another one. The never-rules are asked again too. */
export function still(el, says, { typing = false } = {}) {
  const now = current(el);
  if (!now || !inside() || says(now) !== true) {
    throw new CommandError("page_changed", "The page is not as it was a moment ago, so this was left alone. Read the page again.");
  }
  return allowed({ el: now, label: label(now) }, { typing });
}

const LAYERS = '[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"]';
/** Is a dialog or menu of theirs there that has not faded in yet? */
const fadingIn = () => [...document.querySelectorAll(LAYERS)].some((el) => el.dataset.state === "open" && !inChat(el) && !visible(el));
const OPENS_WITHIN_MS = 2000;

/** Waits until their app has come to rest after a press. Resolves with what has opened. before: the layer
    that was open already; opener: the control is known to open one, which may still be loading. */
export async function rest(before, path, { signal, opener = false }) {
  await settle({ first: 400, signal });
  // Another page: what is on it comes after it.
  if (window.location.pathname !== path) await settle({ first: 1200, signal });
  const opened = () => {
    const layer = openLayer();
    return layer && layer.el !== before?.el ? { opened: layer.kind } : null;
  };
  for (const end = performance.now() + OPENS_WITHIN_MS; !opened() && (opener || fadingIn()) && performance.now() < end;) {
    signal.throwIfAborted();
    await wait(50);
  }
  return opened() ?? {};
}

/** After a press the pointer stays where it pressed, like a hand at rest, until the answer is over or the
    user goes on by themselves. */
let resting = null;
export const stay = () => { resting = turnNow(); };
export function watchPointer() {
  const away = () => {
    if (resting === null) return;
    const ours = resting === turnNow();
    resting = null;
    const moving = root.high.querySelector("[data-pointer] .pointer-body")?.getAnimations().length > 0;
    if (ours && !moving) services.pointer.hide();
  };
  on("run", ({ state }) => { if (state !== "running") away(); });
  window.addEventListener("pointerdown", (event) => { if (event.isTrusted) away(); }, { capture: true, passive: true });
}
