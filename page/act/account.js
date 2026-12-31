// The app writes the account's list to storage only after every agent has answered.
// An address there is evidence; an empty list there is not.

import { configured, isOurs } from "../core/config.js";
import { memory } from "../core/memory.js";
import { app } from "../core/selectors.js";

/** Has this browser ever talked to our agent, or picked it? */
export const met = () => [memory.get("relay")?.target, app.selectedAgent()].some((address) => address && isOurs(address));

let listed = null;
let first, retry;
let savedAtAnswer = null;
const savedOurs = () => {
  const saved = app.savedAgents();
  return Array.isArray(saved) ? saved.filter((entry) => isOurs(entry?.url)
    || (Array.isArray(entry?.copilots) && entry.copilots.some((agent) => isOurs(agent?.endpoints?.query)))) : [];
};

/** What is known now, also when the user has just added the agent. */
export function canPick() {
  if (listed === true) return true;
  const saved = savedOurs();
  if (listed === false) {
    if (!saved.length) savedAtAnswer = null;
    return saved.length > 0 && JSON.stringify(saved) !== savedAtAnswer;
  }
  return met() || saved.length > 0;
}

/** Only use the address their own client has just asked, once it has an answer. */
function listAddress() {
  return new Promise((done) => {
    const observer = new PerformanceObserver((records) => {
      const entry = records.getEntries().find((item) => item.name.endsWith("/app/custom-copilot") && item.responseEnd > 0);
      if (entry) finish(entry.name);
    });
    const timer = setTimeout(() => finish(null), 8000);
    function finish(address) {
      clearTimeout(timer);
      observer.disconnect();
      done(address);
    }
    observer.observe({ type: "resource", buffered: true });
  });
}

async function ask() {
  try {
    const address = await listAddress();
    if (!address || met()) return;
    const answer = await fetch(address, {
      method: "GET", credentials: "include", headers: { [app.clientHeader]: app.client },
      signal: AbortSignal.timeout(8000),
    });
    if (!answer.ok) return;
    const list = await answer.json();
    if (Array.isArray(list)) {
      listed = list.some((entry) => isOurs(entry?.url));
      savedAtAnswer = JSON.stringify(savedOurs());
    }
  } catch { /* An unavailable list is different from an empty one. */ }
}

/** One shared question per page, and one more from the menu only if the first failed.
    Only a known list permits an invitation. The menu can always use canPick(). */
export async function checkAccount(fromMenu = false) {
  await configured;
  if (!met()) await (first ??= ask());
  if (fromMenu && listed === null && !met()) await (retry ??= ask());
  return listed !== null;
}
