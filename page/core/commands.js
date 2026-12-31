// Commands from the server: one at a time, in the order they came, each answered once, and in time: a
// command that is over before its turn came is answered at that moment and never run. After the user's Stop
// nothing of that answer is begun any more.

import { fit, tell } from "./channel.js";
import { PROTOCOL_MAJOR } from "./config.js";
import { CommandError } from "./errors.js";
import { tabMemory } from "./memory.js";
import { here, inside } from "./router.js";
import { failedNames } from "./selfcheck.js";
import { state } from "./state.js";

const commands = new Map();
const DEFAULT_TIMEOUT_MS = 8000;
const REMEMBER_IDS = 300;

/** Makes a command known. `run(args, { signal, run, id, deadline })` returns the result's `data` or throws a
    CommandError. `signal` ends when time is up or the user presses Stop; its reason is the CommandError to
    throw. `run` and `id` are the server's names for the run and the command; `deadline` is the moment on the
    clock of performance.now() at which time is up. `needs`: the selector names it cannot do without, as in
    tools.json. */
export function registerCommand(name, run, { needs = [] } = {}) {
  if (commands.has(name)) throw new Error(`The command "${name}" is there already.`);
  commands.set(name, { run, needs });
}

/** Commands that were not obeyed: another agent's, another major version, or an id seen before. */
export let dropped = 0;

const seen = new Set(tabMemory.get("seen", []));
const fresh = (id) => {
  if (typeof id !== "string" || !id || seen.has(id)) return false;
  seen.add(id);
  tabMemory.set("seen", [...seen].slice(-REMEMBER_IDS));
  return true;
};

let ready;
/** Commands wait until every package has made its own known. */
const allKnown = new Promise((resolve) => { ready = resolve; });
export const commandsReady = () => ready();

/** Ends when every command that has come so far is over. */
let queue = Promise.resolve();
/** The commands that are not answered yet: { turn, control }. */
const open = new Set();
/** The turns the user has stopped. */
const stopped = new WeakSet();
const stop = ({ control }) => control.abort(new CommandError("declined", "The user pressed Stop."));

/** The user has stopped this turn: ends what runs and what waits for it, and lets nothing more of it begin.
    Until the server has heard of the stop it goes on, and what it sends then still arrives. */
export function stopCommands(turn) {
  stopped.add(turn);
  for (const command of open) if (command.turn === turn) stop(command);
}

/** Counts a command that came from an agent which is not ours. */
export const dropForeign = () => { dropped += 1; };

/** Takes one `screenCommand`. `turn.agent` says where it came from and so where the answer goes. */
export function obey(envelope, turn) {
  if (envelope?.v !== PROTOCOL_MAJOR || !fresh(envelope.id)) {
    dropped += 1;
    return;
  }
  const { id, name, args, run } = envelope;
  const started = performance.now();
  const time = Number(envelope.timeout_ms) > 0 ? Number(envelope.timeout_ms) : DEFAULT_TIMEOUT_MS;
  const command = { turn, control: new AbortController() };
  const { signal } = command.control;
  let begun = false;
  // From arrival, as the server counts it.
  const timer = setTimeout(() => {
    command.control.abort(new CommandError("timeout", begun
      ? "The page was not done in time. Try once more."
      : "The page was still busy with something else, so this was not begun. Try once more."));
  }, time);
  const ended = new Promise((_, reject) => {
    signal.addEventListener("abort", () => reject(signal.reason), { once: true });
  });
  const before = queue;
  const done = before.then(async () => {
    signal.throwIfAborted();
    await Promise.race([allKnown, ended]);
    begun = true;
    return perform(name, args, { signal, run, id, deadline: started + time });
  });

  open.add(command);
  const over = Promise.race([done, ended])
    .then((data) => ({ ok: true, data: data ?? {} }), (error) => ({ ok: false, error: explain(error, name) }))
    .then((outcome) => {
      clearTimeout(timer);
      open.delete(command);
      answer(envelope, turn.agent, { ...outcome, page: here(), took_ms: Math.round(performance.now() - started) });
    });
  // The next one waits for this one and for all before it, however this one ended.
  queue = over.catch((error) => console.error("[our-agent]", error)).then(() => before);
  if (stopped.has(turn)) stop(command);
}

async function perform(name, args, about) {
  const command = commands.get(name);
  if (!command) throw new CommandError("unknown_command", `This page has no command "${name}".`);
  if (state.layout === "phone" && name !== "where") {
    throw new CommandError("unsupported", "There are no screen tools in the phone layout.");
  }
  if (!inside()) throw new CommandError("unsupported", "The user is not signed in.");
  const missing = failedNames().filter((each) => command.needs.includes(each));
  if (missing.length) {
    throw new CommandError("unsupported", `This version of the workspace lacks ${missing.join(", ")}. Go on without it.`);
  }
  return command.run(args ?? {}, about);
}

function explain(error, name) {
  if (error instanceof CommandError) {
    const { code, message, candidates } = error;
    return { code, message, ...(candidates ? { candidates } : {}) };
  }
  console.error(`[our-agent] command "${name}":`, error);
  return { code: "unsupported", message: "The page could not do this. Go on without it." };
}

const RETRY_MS = 700;

async function answer({ id, run, reply_path: path }, agent, outcome) {
  const result = fit({ type: "result", id, run, ...outcome });
  // The server ignores a second answer to the same id, so a lost one is simply sent again.
  for (let attempt = 1; ; attempt += 1) {
    try {
      await tell(agent, result, path);
      return;
    } catch (error) {
      if (attempt === 2) {
        console.warn(`[our-agent] the answer to ${id} did not reach the server:`, error);
        return;
      }
      await new Promise((again) => setTimeout(again, RETRY_MS));
    }
  }
}
