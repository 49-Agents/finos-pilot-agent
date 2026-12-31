// To the agent server, through the same signed-in relay their chat uses. The browser never talks
// to the server directly: <API>/app/custom-copilot/<agent id>/relay?target=<address>.

import { isOurs } from "./config.js";
import { app } from "./selectors.js";

let send = null;
export const useFetch = (fetch) => { send = fetch; };

/** What a request to the relay says about its agent: { relay, target, chat }, or null.
    relay: the address without its query; target: the agent's own address; chat: the chat's id. */
export function readRelay(url, headers) {
  const parsed = new URL(url, window.location.href);
  const target = parsed.searchParams.get("target");
  if (!target || !URL.canParse(target)) return null;
  return {
    relay: parsed.origin + parsed.pathname,
    target,
    chat: new Headers(headers).get(app.chatHeader),
  };
}

/** Is this the address that takes the questions of our agent? */
export const isQuery = ({ target }) => isOurs(target) && /\/query\/?$/.test(new URL(target).pathname);

/** The agent's other addresses lie beside its query address: …/v1/query, …/v1/screen, …/v1/runs/… */
const beside = (target, name) => new URL(name, target.replace(/\/+$/, "")).href;

/** Where a command wants its answer. An address outside our agent is never used. */
function replyAddress(target, path) {
  if (path && URL.canParse(path, target)) {
    const url = new URL(path, target);
    if (url.origin === new URL(target).origin && isOurs(url.href)) return url.href;
  }
  return beside(target, "screen");
}

async function post(agent, address, body, options) {
  const answer = await send(`${agent.relay}?target=${encodeURIComponent(address)}`, {
    method: "POST",
    credentials: "include",
    headers: {
      "content-type": "application/json",
      [app.clientHeader]: app.client,
      ...(agent.chat ? { [app.chatHeader]: agent.chat } : {}),
    },
    body: JSON.stringify(body),
    ...options,
  });
  if (!answer.ok) throw Object.assign(new Error(`HTTP ${answer.status}`), { status: answer.status });
  return answer.json().catch(() => ({}));
}

/** One page message (result, hello, event) for the agent's screen address. */
export const tell = (agent, message, replyPath, options) =>
  post(agent, replyAddress(agent.target, replyPath), { v: 1, ...message }, options);

/** Asks the server to let the next request of this chat take the run up again. */
export const resume = (agent, run) => post(agent, beside(agent.target, `runs/${encodeURIComponent(run)}/resume`), {});

const LIMIT = 6000;

/** Cuts what a result carries to the protocol's 6,000 characters: the longest text or list in
    `data` is halved until it fits, and `data.cut` says so. */
export function fit(result) {
  const size = () => JSON.stringify(result).length;
  if (size() <= LIMIT || !result.data) return result;
  result = structuredClone(result);
  result.data.cut = true;
  while (size() > LIMIT) {
    let longest = null;
    const visit = (value, holder, key) => {
      if (value === null || typeof value !== "object") {
        if (typeof value !== "string" || value.length < 40) return;
      } else for (const [name, child] of Object.entries(value)) visit(child, value, name);
      if (typeof value !== "string" && !(Array.isArray(value) && value.length > 1)) return;
      const weight = JSON.stringify(value).length;
      if (!longest || weight > longest.weight) longest = { holder, key, value, weight };
    };
    for (const [key, value] of Object.entries(result.data)) visit(value, result.data, key);
    if (!longest) return { ...result, data: { cut: true } };
    longest.holder[longest.key] = longest.value.slice(0, Math.ceil(longest.value.length / 2));
  }
  return result;
}
