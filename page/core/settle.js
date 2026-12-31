// Waits until their app has stopped changing the page.

import { find, selectors } from "./selectors.js";

const wait = (ms) => new Promise((done) => setTimeout(done, ms));

/** A widget that never rests (live prices) counts for this long, then it is left out. */
const RESTLESS_MS = 1500;

/** Resolves once nothing changed for `quiet` ms, after at most `max` ms.
    `first`: how long to wait for a first change to come (a page that still loads its code shows
    none). `enough()`: is what is wanted there already? Then the rest need not come to rest.
    The chat is left out: it changes all the time while an answer is written.
    Returns { quiet: whether it came to rest, changed: whether anything changed }. */
export async function settle({ quiet = 400, max = 6000, first = 0, enough, signal } = {}) {
  // Count the looks that ran. A long task is neither a quiet page nor a restless widget.
  let elapsed = 0;
  let last = 0;
  let changed = false;
  const restless = new Map();

  const counts = (node) => {
    const el = node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement;
    if (!el || !el.isConnected || find("chat.panel")?.contains(el)) return false;
    const card = el.closest(selectors["dashboard.widget"]);
    if (!card) return true;
    if (!restless.has(card)) restless.set(card, elapsed);
    return elapsed - restless.get(card) < RESTLESS_MS;
  };
  const watcher = new MutationObserver((changes) => {
    if (changes.some((change) => counts(change.target))) {
      last = elapsed;
      changed = true;
    }
  });
  watcher.observe(document.body, { subtree: true, childList: true, characterData: true });
  try {
    for (;;) {
      signal?.throwIfAborted();
      if (elapsed >= max) return { quiet: false, changed };
      if (elapsed - last >= quiet && (changed || elapsed >= first)) return { quiet: true, changed };
      await wait(50);
      elapsed += 50;
      // Only after a wait: whoever asks again and again must never keep the page from drawing.
      if (enough?.()) return { quiet: false, changed: true };
    }
  } finally {
    watcher.disconnect();
  }
}
