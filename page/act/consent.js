// The yes of the user. Whatever stores, changes or deletes something goes through ask(): it shows what
// will be done and waits for a real press on "Do it". No command, no script and no key that was meant
// for something else can give that yes. The server cannot switch it off.

import { CommandError } from "../core/errors.js";
import { root } from "../core/root.js";
import { sendEvent, stopRun } from "../core/runs.js";
import { on } from "../core/services.js";
import { focus, focusTrap } from "../core/ui.js";
import { everyFrame } from "../lead/track.js";
import { wordAtEnd } from "./deed.js";
import { keepLit } from "./light.js";
import { showQuestion } from "./question.js";
import { typedWithin } from "./typing.js";

/** THE RULE, and the only place that holds it: every change and every deletion asks, each time, also
    several times within one answer. It is called with { kind, run }; `run` is the answer the deed belongs
    to. Should one yes be good for the rest of an answer: remember the run here, never for "delete". */
export const mustAsk = ({ kind }) => kind !== "none";

export const limits = {
  /** How long a question stands without an answer, when the command has the time for it. */
  answer_ms: 60000,
};

/** What a question leaves of its command's time: to do the deed after a late yes, or only to say the word. */
export const spare = { deed_ms: 25000, word_ms: 5000 };
/** With less time than this nobody can read a question and answer it. */
const LEAST_MS = 10000;

/** A press on "Do it" does not count before the card has stood in its place this long, … */
const STAND_MS = 500;
/** … nor so soon after a key that was meant for a text. */
const TYPING_MS = 700;

const STOPPED = "The user stopped the answer.";

const typing = () => typedWithin(TYPING_MS);
const byKeyboard = (event) => event.detail === 0;

/** Asks the user. When they press "Do it" it resolves with the light on `el` (of light.js, null without an
    `el`), which the caller ends when the deed is done. Else it throws: `declined`, `consent_timeout`,
    `page_changed`, `timeout` when too little time is left to ask at all, or the reason of `signal`.
      deed    what the card says: { kind: "change" | "delete", title, rows, then, lines, why }
      el      what it is about; it is lit while the question stands. point: the part of it the pointer shows
      itself  () => the control the deed will press: when the user presses it themselves, that settles it
      signal, id, deadline   what the command got from the core; leave: how much of its time the question leaves */
export async function ask(deed, { el = null, point = null, itself = () => null, signal, id, deadline, leave = spare.deed_ms }) {
  signal.throwIfAborted();
  const timeLeft = () => deadline - leave - performance.now();
  if (timeLeft() < LEAST_MS) {
    throw new CommandError("timeout", "The time for this was used up before the user could be asked, so nothing was done. Try once more.");
  }
  const undo = [];
  const after = (fn) => undo.push(fn);
  const answer = {};
  answer.given = new Promise((yes, no) => Object.assign(answer, { yes, no }));
  answer.given.catch(() => {});
  const no = (code, message) => answer.no(new CommandError(code, message));

  // Stop on the card ends the whole answer, and with it this command, in the words that say where it was pressed.
  let stoppedHere = false;
  after(wordAtEnd(signal, (message) => (stoppedHere ? STOPPED : message)));
  const stopped = () => answer.no(signal.reason);
  signal.addEventListener("abort", stopped, { once: true });
  after(() => signal.removeEventListener("abort", stopped));
  const path = window.location.pathname;
  after(on("route", () => {
    if (window.location.pathname !== path) no("declined", "The user went to another page instead.");
  }));
  const pressed = (event) => {
    const control = itself();
    if (event.isTrusted && control && event.composedPath().includes(control)) {
      no("declined", "The user pressed it themselves. It is done: read the page to see what came of it.");
    }
  };
  window.addEventListener("click", pressed, { capture: true, passive: true });
  after(() => window.removeEventListener("click", pressed, { capture: true }));

  const light = el && keepLit(el, {
    point,
    lost: () => no("page_changed", "What the question was about is no longer on the page. Read the page again."),
  });
  let card = null;
  let granted = false;
  try {
    await Promise.race([light?.ready, answer.given]);

    /** Does a yes count now? The button looks it, before every frame that is drawn. */
    const counts = () => card.standsFor() >= STAND_MS && !typing();
    const meant = (event) => !(byKeyboard(event) && typing());
    card = showQuestion(deed, {
      light,
      onyes() { if (counts()) answer.yes(); },
      onno(event) { if (meant(event)) no("declined", "The user said no."); },
      onstop(event) {
        if (!meant(event)) return;
        stoppedHere = true;
        no("declined", STOPPED);
        stopRun();
      },
    });
    // The card has the keyboard at once, "Do it" only when nobody is in the middle of a word.
    after(focusTrap(card.paper, {
      initial: deed.kind === "delete" ? card.no : card.paper,
      keys: {
        Escape: () => no("declined", "The user said no."),
        ArrowDown: () => card.scroll(0.4), ArrowUp: () => card.scroll(-0.4),
        PageDown: () => card.scroll(0.9), PageUp: () => card.scroll(-0.9),
      },
    }));
    let offered = false;
    after(everyFrame(() => {
      const ready = counts();
      if (ready) card.yes.removeAttribute("aria-disabled");
      else card.yes.setAttribute("aria-disabled", "true");
      if (ready && !offered) {
        offered = true;
        if (deed.kind !== "delete" && root.high.activeElement === card.paper) focus(card.yes);
      }
      // Their app can drop the keyboard, for example with a dialog that closes. Then it is the card's again.
      if (!root.high.activeElement && [null, document.body].includes(document.activeElement)) {
        focus(deed.kind === "delete" ? card.no : offered ? card.yes : card.paper);
      }
    }));
    const late = setTimeout(() => no("consent_timeout", "The user has not answered the question. Ask in text whether to go on."),
      Math.min(limits.answer_ms, timeLeft()));
    after(() => clearTimeout(late));
    card.enter();

    await answer.given;
    // Stop in the same moment counts more than the yes.
    signal.throwIfAborted();
    granted = true;
    return light;
  } finally {
    for (const each of undo) each();
    if (!granted) light?.end();
    if (card) {
      card.leave();
      sendEvent("consent", { id, granted });
    }
  }
}
