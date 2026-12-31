// `hello`: tells the server that this page is here and what it can do, and learns which answers
// the user has not got yet. Said at page load or before the first question, every ten minutes, when
// something in it changes, and when a question leaves in another chat than the last one named.

import { tell } from "./channel.js";
import { dropped } from "./commands.js";
import { BUILD, PROTOCOL, isOurs, sameAddress } from "./config.js";
import { memory, tabMemory } from "./memory.js";
import { reduced } from "./motion.js";
import { takeUpAgain } from "./reattach.js";
import { here, inside } from "./router.js";
import { check, failedNames } from "./selfcheck.js";
import { find } from "./selectors.js";
import { on, services } from "./services.js";
import { state } from "./state.js";

const HOLD_MS = 600;
const EVERY_MS = 10 * 60 * 1000;
const STALE_MS = 25 * 60 * 1000;
/** A hello at page load that did not get through is said again after these times, and from then on after the last
    one each time: without it nobody knows of an answer the user has not got. Ever more rarely, for every open
    tab asks through the firm's own API, also where our server is switched off for good. */
const RETRY_MS = [2000, 8000, 30000, 60000, 120000, 240000, 300000];

const wait = (ms) => new Promise((done) => setTimeout(done, ms));

/** The same, but it does not end while the tab is hidden: what has become due then comes when the tab is seen
    again. The time counts too, and not only the timer, for a browser lets the timers of a hidden tab wait. */
const waitUntilSeen = (ms) => new Promise((done) => {
  const due = Date.now() + ms;
  let over = false;
  const look = () => {
    if (document.hidden || !(over || Date.now() >= due)) return;
    clearTimeout(timer);
    document.removeEventListener("visibilitychange", look);
    done();
  };
  const timer = setTimeout(() => { over = true; look(); }, ms);
  document.addEventListener("visibilitychange", look);
});

/** The agent's address, { relay, target }, kept from the last question. */
let agent = null;
/** The last hello the server took: { target, chat, facts, at }. */
let taken = null;

/** What this page is and can do. `where` answers with it. */
export const aboutPage = () => ({
  protocol: PROTOCOL,
  build: BUILD,
  viewport: { w: window.innerWidth, h: window.innerHeight, dpr: window.devicePixelRatio },
  theme: state.theme,
  layout: state.layout,
  box: services.box.state(),
  reduced_motion: reduced(),
  live_text: state.live_text,
  selfcheck: { ok: failedNames().length === 0, failed: failedNames() },
  tour: state.tour,
  dropped,
});

/** The fields of `state` the server hears of at once when they change, and what the self-check found. */
const TOLD_AT_ONCE = ["layout", "tour", "live_text"];
const facts = () => JSON.stringify([failedNames(), ...TOLD_AT_ONCE.map((field) => state[field])]);

/** Says it once. Resolves with the server's runs, or throws with `status`. */
async function say(to) {
  const told = facts();
  const answer = await tell(to, { type: "hello", page: here(), ...aboutPage() });
  if (answer?.ok !== true) throw Object.assign(new Error("hello was not taken"), { status: 0 });
  taken = { target: to.target, chat: to.chat ?? null, facts: told, at: Date.now() };
  // Something changed while it was on its way.
  if (told !== facts()) sayAgain();
  return Array.isArray(answer.runs) ? answer.runs : [];
}

const known = (to) => taken !== null && sameAddress(taken.target, to.target) && Date.now() - taken.at < STALE_MS;
const quietly = (to) => say(to).catch(() => null);
/** For a hello that no question asks for: the agent, and the chat this tab last asked in. */
const fromThisTab = () => ({ ...agent, chat: tabMemory.get("chat") });
const sayAgain = () => { if (agent && taken && inside()) quietly(fromThisTab()); };

/** Just before a question leaves. When the server has not met this page yet, the question waits
    for hello, at most 600 ms, so that the first answer already has the screen tools. When it has,
    but from another chat or before a change it did not get, hello is said without a wait. */
export async function beforeQuestion(question) {
  const { relay, target, signal } = question;
  if (agent?.relay !== relay || agent.target !== target) {
    agent = { relay, target };
    memory.set("relay", agent);
  }
  if (known(question)) {
    if (taken.chat !== question.chat || taken.facts !== facts()) quietly(question);
    return;
  }
  const stopped = new Promise((done) => signal?.addEventListener("abort", done, { once: true }));
  await Promise.race([quietly(question), wait(HOLD_MS), stopped]);
}

/** At page load, for an agent this browser has met before. */
async function greet() {
  const kept = memory.get("relay");
  if (!kept?.relay || !kept.target || !isOurs(kept.target)) return;
  agent = kept;
  for (let attempt = 0; ; attempt += 1) {
    try {
      const runs = known(agent) ? [] : await say(fromThisTab());
      await takeUpAgain(runs, agent);
      return;
    } catch (error) {
      // 401: their app is still renewing the sign-in. 403 and 404: another user's agent, or gone.
      if (error.status === 403 || error.status === 404) {
        memory.set("relay", null);
        agent = null;
        return;
      }
      await waitUntilSeen(RETRY_MS[Math.min(attempt, RETRY_MS.length - 1)]);
    }
  }
}

/** Resolves when the user is signed in and their app stands. */
async function appStands() {
  while (!(inside() && find("page.workarea"))) {
    await new Promise((done) => {
      const stop = on("route", done);
      setTimeout(() => { stop(); done(); }, 500);
    });
  }
}

export async function startHello() {
  // First, for a question may have left while their app was still loading.
  for (const change of ["selfcheck", ...TOLD_AT_ONCE]) on(change, sayAgain);
  setInterval(sayAgain, EVERY_MS);
  await appStands();
  await check();
  await greet();
}
