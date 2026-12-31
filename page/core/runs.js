// The run behind the chat: begins and ends it for the page, tells the parts what the answer brings
// (the event `answer`), and tells the server when the user stops it. A run can take several requests
// of their app (each time it fetched data for the agent); all of them carry the same abort signal,
// the one their Stop button ends. Their app can answer in several chats at the same time.

import { stopCommands, obey } from "./commands.js";
import { tell } from "./channel.js";
import { isOurs } from "./config.js";
import { tabMemory } from "./memory.js";
import { app, chatLoading, find } from "./selectors.js";
import { emit } from "./services.js";
import { apply, hasEnded, runBegins, runEnds, stepRow } from "./state.js";
import { leaving } from "./tap.js";

const STOP_CHECK_MS = 300;
const STOP_PATIENCE_MS = 1500;
/** How a stream ended, as tap.js says it, and as the event `answer` does. */
const WHY = { done: "end", aborted: "stop", broken: "broken" };

/** The turn that is open or was last. agent: where to answer; run: the server's id; reading: the
    request whose answer is told to the parts, null when none is; more: the answer asked their app
    for something and goes on with its next request; over, stopped, cited. */
let turn = null;
const turns = new WeakMap();

/** The last run the server told of, { relay, target, chat, run }: whom `sendEvent` speaks to. Kept in
    the tab, for after a reload there is no turn until the user asks something. */
let last = tabMemory.get("run");

function keepRun({ agent: { relay, target, chat }, run }) {
  last = { relay, target, chat, run };
  tabMemory.set("run", last);
}

/** Tells the parts one thing of an answer, in the task in which our copy of it is read: their app
    gets the same piece of the stream only after that task. */
const tellAnswer = (agent, kind, data) => emit("answer", { chat: agent.chat, kind, data });

/** What their app does with each event of an answer: it adds to the text it collects, or it draws
    that text as a message (`commit`). null: the event brings nothing. */
const answerParts = {
  copilotMessageChunk: (data) => (data?.delta ? ["text", { delta: data.delta }] : null),
  copilotCitationCollection: (data) =>
    (Array.isArray(data?.citations) ? ["cites", { citations: data.citations }] : null),
  copilotMessageArtifact: (data) => ["artifact", { artifact: data }],
  copilotStatusUpdate: () => ["commit", { why: "status" }],
  copilotFunctionCall: () => ["commit", { why: "call" }],
};

/** A question or the next leg of its run is about to leave. */
export function begin(agent) {
  const known = agent.signal && turns.get(agent.signal);
  if (known && !known.over) {
    known.agent = agent;
    known.more = false;
    if (known !== turn && known.run) keepRun(known);
    turn = known;
    runBegins(agent.chat, true);
    beginAnswer(known, true);
    return;
  }
  turn = { agent, run: null, reading: null, more: false, over: false, stopped: false, cited: false };
  const mine = turn;
  if (agent.signal) {
    turns.set(agent.signal, mine);
    agent.signal.addEventListener("abort", () => aborted(mine), { once: true });
  }
  tabMemory.set("chat", agent.chat);
  runBegins(agent.chat, false);
  beginAnswer(mine, false);
}

function beginAnswer(mine, again) {
  mine.reading = mine.agent;
  // Each request, even a continuation, has its own opening and closing run states.
  mine.sawRun = false;
  mine.sawEnd = false;
  tellAnswer(mine.agent, "begin", { again });
}

/** The answer to one request is over, and nothing more of it is told. An end that comes after the
    next request has begun is not told either: it would be taken for the end of that one. */
function endAnswer(mine, agent, why) {
  if (mine.reading !== agent) return;
  mine.reading = null;
  tellAnswer(agent, "commit", { why });
}

async function aborted(mine) {
  if (mine.over || leaving()) return;
  mine.over = true;
  // Their app draws what it has by now. What is still on its way will not be in that message.
  mine.reading = null;
  tellAnswer(mine.agent, "commit", { why: "stop" });
  stopCommands(mine);
  await new Promise((done) => setTimeout(done, STOP_CHECK_MS));
  if (leaving()) return;
  if (mine === turn) runEnds("stopped");
  // Signing out aborts too, and takes the chat away with it. That is not the Stop button.
  // On phones the chat has no panel; there the button that opens it is always in the page.
  if (find("chat.panel") ?? find("phone.chat")) sendStop(mine);
}

function sendStop(mine) {
  if (mine.stopped) return;
  mine.stopped = true;
  const data = { chat: mine.agent.chat };
  tell(mine.agent, { type: "event", run: mine.run, name: "stop", data }, null, { keepalive: true })
    .catch((error) => console.warn("[our-agent] stop did not reach the server:", error));
}

/** One event of the answer. */
export function event(agent, name, data) {
  const mine = turns.get(agent.signal) ?? turn;
  if (mine.reading === agent) {
    mine.more = name === "copilotFunctionCall";
    if (name === "screenState" && data?.v === 1 && data.kind === "run") {
      mine.sawRun = true;
      mine.sawEnd ||= hasEnded(data.data?.state) || data.data?.moved === true;
    }
    const part = answerParts[name]?.(data);
    if (part) tellAnswer(agent, ...part);
  }
  if (name === "screenCommand" || name === "screenState") {
    if (data?.run && data.v === 1 && data.run !== mine.run) {
      mine.run = data.run;
      if (mine === turn) keepRun(mine);
    }
  }
  // What was on its way when the user pressed Stop does not start the pill again.
  if (mine.stopped && data?.kind === "run" && data.data?.state === "running") return;
  if (name === "screenCommand") obey(data, mine);
  else if (name === "screenState" && data?.v === 1 && (data.kind !== "run" || mine === turn)) apply(data);
  else if (name === "copilotStatusUpdate" && !data?.hidden) stepRow(data?.message);
  else if (name === "copilotCitationCollection") mine.cited = true;
}

/** One answer stream is over: "done", "aborted" or "broken". */
export function ended(agent, how) {
  const mine = turns.get(agent.signal) ?? turn;
  // The relay closes cleanly even if the server vanished in mid-answer.
  const cut = how === "done" && !mine.more && mine.sawRun && !mine.sawEnd;
  endAnswer(mine, agent, cut ? "cut" : WHY[how]);
  if (how === "aborted" || mine.over || mine.agent !== agent) return;
  if (how === "done" && mine.more) return;
  mine.over = true;
  if (mine !== turn) return;
  runEnds(how === "done" && !cut ? "done" : "failed");
}

/** The last answer brought citations, so their chat must show some. */
export const cited = () => Boolean(turn?.over && turn.cited);

/** Tells the server something it did not ask for, for the run that is open or was last, also when that was
    before a reload. A question whose run the server has not named yet does not count: without a run the
    server drops the event. Resolves with whether the server took it. */
export function sendEvent(name, data = {}) {
  if (!last || !isOurs(last.target)) return Promise.resolve(false);
  const { run, ...agent } = last;
  return tell(agent, { type: "event", run, name, data }).then(() => true, () => false);
}

/** Stop, from our own controls. The server ends the run and closes the answer properly; when it does not,
    their own Stop ends it for the chat, wherever that button is: on a desktop also with the chat closed, on
    phones while the chat is open. Theirs ends whatever the open chat is writing, and their app can write in
    several at the same time: so it is pressed only when the open chat is the one of this run. */
export async function stopRun() {
  const mine = turn;
  if (!mine || mine.over) return;
  stopCommands(mine);
  sendStop(mine);
  runEnds("stopped");
  await new Promise((done) => setTimeout(done, STOP_PATIENCE_MS));
  if (mine.over) return;
  if (mine === turn && chatLoading() && app.openChat() === mine.agent.chat) {
    window.dispatchEvent(new CustomEvent(app.events.stop));
  } else {
    console.info("[our-agent] the server was asked to stop and has not ended the answer yet. It is not what the open chat is writing, so their own Stop is left alone.");
  }
}
