// The part that shows the answer while it is written. Their chat draws answer text only as finished
// messages; this part keeps one message of ours at the end of their list, lets it grow, and gives its
// place to theirs in the moment theirs is drawn.

import { selectors } from "../core/selectors.js";
import { failedNames } from "../core/selfcheck.js";
import { keep, watchReload } from "./keep.js";
import * as cut from "./cut.js";
import * as swap from "./swap.js";
import { css as veil } from "./veil.js";
// Named here so that the browser loads them all at once, not one after the other: after a reload the
// kept text must be there as early as their list.
import "./follow.js";
import "./markdown.js";
import "./mirror.js";
import "./parts.js";
import "./render.js";
import "./settle.js";

/** Their dots, alone and in the frame that a running step row puts around them. */
const theirDots = () => {
  const { "chat.dots": dots, "chat.group": group } = selectors;
  return `html[data-oa-live] :is(${dots}, ${group} > div:has(> .${dots.split(".").at(-1)})) { display: none; }`;
};

/** The commits after which nothing more of the answer comes. */
const ENDS = new Set(["end", "cut", "stop", "broken"]);

// What was kept over a reload does not wait for the other parts, which start before this one, nor for
// the styles: it is back as soon as this file is here.
watchReload();

async function style() {
  const answer = await fetch(new URL("live.css", import.meta.url), { cache: "no-cache" });
  if (!answer.ok) throw new Error(`live.css: HTTP ${answer.status}`);
  const sheet = new CSSStyleSheet();
  sheet.replaceSync(`${await answer.text()}\n${theirDots()}\n${veil}`);
  document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet];
}

export async function start({ on, set, state }) {
  /** Does their page look the way our message is built for? Once no, no until the next load. */
  let fits = true;
  const stop = (why) => {
    if (!fits) return;
    fits = false;
    console.info(`[our-agent] the answer is not shown while it is written: ${why}`);
    swap.stopAll();
    set("live_text", false);
  };
  swap.onTrouble(stop);
  const check = () => { if (failedNames().includes("chat.group")) stop("their messages are not found"); };

  on("selfcheck", check);
  on("answer", ({ chat, kind, data }) => {
    if (kind === "begin" && !data.again) cut.clear(chat);
    if (!state.live_text) return;
    if (kind === "begin") swap.begin(chat, data.again);
    else if (kind === "text") swap.text(chat, data.delta);
    else if (kind === "cites") swap.cites(chat, data.citations);
    else if (kind === "artifact") swap.artifact(chat, data.artifact);
    else {
      swap.commit(chat, data.why);
      if (ENDS.has(data.why)) keep();
    }
  });
  try { await style(); } catch (error) { return stop(error.message); }
  if (!fits) return;
  cut.start();
  set("live_text", true);
  check();
}
