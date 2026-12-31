// After a reload their app has lost the answer that was being written; the server still has it.
// When their chat holds the question of such a run as its last one and rests, the server is asked to go on,
// and their app is told to send the question again, without a second question in the chat. The chat need not
// be seen for that: closed, it holds its messages all the same.

import { resume } from "./channel.js";
import { sameAddress } from "./config.js";
import { tabMemory } from "./memory.js";
import { app, chatLoading, chatSize, lastQuestion } from "./selectors.js";
import { state, takesUp } from "./state.js";

/** The chat is looked at often while the page is young, for their app brings it back then. After that the
    user may come to it at any time (another chat was open, an admin page, the closed chat of a phone), so
    the look goes on for as long as the page is open, only calmer. */
const OFTEN_FOR_MS = 20000;
const OFTEN_MS = 250;
const CALM_MS = 1000;
/** After a try that led to nothing (no answer from the server, or their app did not send) the next one comes after
    these times, and from then on after the last one each time: a server that is away is asked ever more rarely. */
const AGAIN_MS = [10000, 20000, 40000, 80000, 160000, 300000];
/** How long their app may take to send the question when it is told to. */
const SEND_LOOKS = 12;
const ENDED_FOR_GOOD = new Set(["stopped", "expired"]);
/** The server knows no such run for this user. */
const REFUSED = new Set([403, 404]);

const wait = (ms) => new Promise((done) => setTimeout(done, ms));

/** The words of a question, however it was written down: the page draws each line in a box of its own, and
    their app sends the hyphens in the name of a widget as plain ones. */
const words = (text) => text.replace(/\s+/g, "").replace(/\u2011/g, "-");

/** Is this run's chat the open one? The words come first: they cost nothing. Two chats can end with the same
    ones; then the chat itself decides, where their app lets us know it. */
function isOpen(run) {
  const question = words(lastQuestion());
  if (!question || question !== words(run.question ?? "")) return false;
  const open = app.openChat();
  return !open || open === run.chat;
}
/** Can the open chat take this run up now? */
const fits = (run) => !chatLoading() && isOpen(run);

/** How often the user has come back to this tab. */
let returns = 0;
document.addEventListener("visibilitychange", () => { if (!document.hidden) returns += 1; });

/** When the next try may be: the first at once, and after each that led to nothing ever later, but not while the
    tab is hidden. What a try depends on can change meanwhile (`view`): then one more may be at once. */
function createPace() {
  let failed = 0;
  let due = 0;
  let last = null;
  let changed = false;
  return {
    /** Told at every look what is seen. Returns whether a try may be now. */
    allows(view) {
      changed ||= view !== last;
      last = view;
      return failed === 0 || (!document.hidden && (changed || Date.now() >= due));
    },
    /** A change while the try is on its way counts for the next one. */
    begins() { changed = false; },
    ledToNothing() {
      due = Date.now() + AGAIN_MS[Math.min(failed, AGAIN_MS.length - 1)];
      failed += 1;
    },
  };
}

/** Nothing was asked since the page was loaded, by the user or by us. */
const untouched = () => state.run.state === "idle";

/** Takes up the run of the open chat among `runs` (the server's answer to hello), if there is one. Ends when
    that is done, when the user asks something new, or when the server cannot go on with any of them. */
export async function takeUpAgain(runs, agent) {
  const lastChat = tabMemory.get("chat");
  let lost = runs.filter((run) => !run.delivered && !ENDED_FOR_GOOD.has(run.state)
    && (!lastChat || lastChat === run.chat));
  let often = OFTEN_FOR_MS;
  const untilNextLook = () => {
    if (often <= 0) return wait(CALM_MS);
    often -= OFTEN_MS;
    return wait(OFTEN_MS);
  };
  const pace = createPace();
  while (lost.length && untouched()) {
    if (chatLoading()) {
      await untilNextLook();
      continue;
    }
    // Their submit goes to the agent that is picked; another one would answer the question anew.
    const run = sameAddress(app.selectedAgent(), agent.target) ? lost.find(isOpen) : null;
    const view = [chatSize() > 0, run?.run, returns].join();
    if (!pace.allows(view) || !run) {
      await untilNextLook();
      continue;
    }
    pace.begins();
    // No answer at all (`ok` is null then) says nothing about the run: it is asked for again later.
    const answer = await resume({ ...agent, chat: run.chat }, run.run)
      .catch(({ status }) => ({ ok: REFUSED.has(status) ? false : null }));
    if (answer.ok === false) {
      lost = lost.filter((each) => each !== run);
      continue;
    }
    // While the server answered, the user may have asked something or gone to another chat.
    if (answer.ok && untouched() && fits(run)) {
      sendAgain(run);
      // Their bundle can occupy the whole thread after submit, before their request even gets a turn.
      for (let left = SEND_LOOKS; untouched() && left > 0; left -= 1) await wait(OFTEN_MS);
      if (untouched()) takesUp(false);
    }
    pace.ledToNothing();
  }
}

function sendAgain(run) {
  // Their submit empties the input; what the user has begun to type there is put back.
  const draft = app.draft(run.chat);
  const detail = { question: run.question, addHumanMessage: false };
  takesUp(true);
  window.dispatchEvent(new CustomEvent(app.events.submit, { detail }));
  if (draft) window.dispatchEvent(new CustomEvent(app.events.input, { detail: { command: draft } }));
}
