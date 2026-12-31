// Keeps the text of an answer over a reload. Their app has lost it then; the server sends it again,
// and until it has, the user sees what was there before.

import { memory, tabMemory } from "../core/memory.js";
import { tell } from "../core/channel.js";
import { aboutPage } from "../core/hello.js";
import { here } from "../core/router.js";
import { chatLoading } from "../core/selectors.js";
import { giveUp, isShown, restore, running, waits } from "./swap.js";

const KEY = "live";
const LONGEST = 200000;
/** As long as reattach.js looks for the chat, and a little more. */
const PATIENCE_MS = 25000;
const LOOK_EVERY_MS = 100;
const RETRY_MS = [1500, 4000];
const ENDED_FOR_GOOD = new Set(["stopped", "expired"]);

const wait = (ms) => new Promise((done) => setTimeout(done, ms));

/** Writes down what is running now; nothing when nothing is. */
export function keep() {
  const texts = running().filter(({ text }) => text.trim() && text.length <= LONGEST);
  tabMemory.set(KEY, texts.length ? texts : null);
}

/** Has the server a run of this chat that the user has not got yet? null when it does not say. */
async function hasRun(chat) {
  const agent = memory.get("relay");
  if (!agent) return false;
  for (let attempt = 0; attempt <= RETRY_MS.length; attempt += 1) {
    try {
      const { runs } = await tell({ ...agent, chat }, { type: "hello", page: here(), ...aboutPage() });
      return (runs ?? []).some((run) => run.chat === chat && !run.delivered && !ENDED_FOR_GOOD.has(run.state));
    } catch (error) {
      if (error.status === 403 || error.status === 404) return false;
      if (attempt < RETRY_MS.length) await wait(RETRY_MS[attempt]);
    }
  }
  return null;
}

/** Follows one kept text until its stream takes over, or it must go. */
async function attend({ chat }) {
  while (waits(chat) && !isShown(chat)) await wait(LOOK_EVERY_MS);
  if (!waits(chat)) return;
  if (await hasRun(chat) === false) return giveUp(chat);
  for (let left = PATIENCE_MS; waits(chat) && (left > 0 || chatLoading()); left -= LOOK_EVERY_MS) {
    await wait(LOOK_EVERY_MS);
  }
  giveUp(chat);
}

export function watchReload() {
  const kept = tabMemory.get(KEY, []);
  tabMemory.set(KEY, null);
  for (const each of kept) {
    restore(each);
    attend(each);
  }
  window.addEventListener("pagehide", keep);
  // A tab in the background can be thrown away without a word.
  document.addEventListener("visibilitychange", () => { if (document.hidden) keep(); });
}
