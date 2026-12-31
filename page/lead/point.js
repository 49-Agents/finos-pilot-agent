// "Show me": finds the place, clears the way to it, glides there, rings it and says why. Used by the
// agent's `point` and by a click on a citation. A later one takes over from an earlier one.

import { CommandError } from "../core/errors.js";
import { find } from "../core/selectors.js";
import { on, services } from "../core/services.js";
import { turnNow } from "./spotlight.js";
import { bring, coveredBy } from "./view.js";

/** The pointing that is on its way, or null. */
let newest = null;
/** What stands on the screen because of us: { untilPressed, turn }. `turn` tells it from what a tour
    or a question has put there since; that is theirs to take away. */
let standing = null;

/** Shows what `seek({ signal })` finds. Resolves with { found, box_moved } once it stands. */
export async function pointAt(seek, { note, dim, hold_ms: holdMs, signal }) {
  newest?.abort(new CommandError("page_changed", "The user opened something else meanwhile."));
  const mine = newest = new AbortController();
  const both = signal ? AbortSignal.any([signal, mine.signal]) : mine.signal;
  // Stop, or no time left: what is half there goes at once. A later one keeps it and moves on from it.
  const undo = () => { if (newest === mine) take(); };
  both.addEventListener("abort", undo, { once: true });
  try {
    const found = await seek({ signal: both });
    both.throwIfAborted();
    const moved = await bring(found.el, { signal: both });
    const cover = coveredBy(found.el);
    if (cover) {
      throw new CommandError("not_visible", `"${found.label}" is covered by ${cover}.${cover.startsWith("the open") ? " Dismiss it first." : ""}`);
    }
    const mark = standing = { untilPressed: holdMs === 0, turn: null };
    await services.pointer.moveTo(found.el);
    both.throwIfAborted();
    // A press of the user on the way has ended it: they have seen where it goes.
    if (standing === mark) {
      const done = services.spotlight.show(found.el, { note, dim, hold_ms: holdMs });
      mark.turn = turnNow();
      await done;
      both.throwIfAborted();
    }
    return { found, box_moved: moved };
  } catch (error) {
    undo();
    throw error;
  } finally {
    both.removeEventListener("abort", undo);
    if (newest === mine) newest = null;
  }
}

/** Is what can be seen now still what we pointed at? */
const isOurs = () => standing.turn === null || standing.turn === turnNow();

/** Takes what we pointed at away. Returns what was there. */
export function take() {
  standing = null;
  return services.spotlight.clear();
}

const BARE = new Set(["Shift", "Control", "Alt", "Meta", "CapsLock", "Tab"]);

/** The user goes on: a press on the page ends the pointing. In the chat only when it was to stand
    until the user does something; writing the next question should not cost them the answer to this. */
export function watchUser() {
  const press = (event) => {
    if (!standing || !event.isTrusted || BARE.has(event.key)) return;
    const chat = find("chat.panel");
    if (chat && event.composedPath().includes(chat) && !standing.untilPressed) return;
    if (isOurs()) take();
  };
  window.addEventListener("pointerdown", press, { capture: true, passive: true });
  window.addEventListener("keydown", press, { capture: true, passive: true });
  let path = window.location.pathname;
  on("route", () => {
    if (path === window.location.pathname) return;
    path = window.location.pathname;
    if (!standing || !isOurs()) return;
    if (newest) newest.abort(new CommandError("page_changed", `The user went to ${path} meanwhile.`));
    else take();
  });
}
