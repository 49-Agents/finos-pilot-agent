// Starts everything and hands the packages what they build on. boot.js calls start() and puts the
// function it returns between their app and the relay.

import { useFetch } from "./core/channel.js";
import { commandsReady, dropForeign, registerCommand } from "./core/commands.js";
import { config, configured, loadConfig } from "./core/config.js";
import { CommandError } from "./core/errors.js";
import { aboutPage, beforeQuestion, startHello } from "./core/hello.js";
import { memory, tabMemory } from "./core/memory.js";
import { motion } from "./core/motion.js";
import { place } from "./core/place.js";
import { mountRoot, root } from "./core/root.js";
import { here, open, watchRoute } from "./core/router.js";
import * as runs from "./core/runs.js";
import * as selectors from "./core/selectors.js";
import { watchSelfcheck } from "./core/selfcheck.js";
import { emit, on, provide, services } from "./core/services.js";
import { settle } from "./core/settle.js";
import { locate, set, state, watchSurroundings } from "./core/state.js";
import { createHook, watchLeaving } from "./core/tap.js";
import { ui } from "./core/ui.js";

const PARTS = ["box", "lead", "act", "live"];
const CONFIG_WAIT_MS = 1500;

/** What every part's start(core) gets. Described in README.md. */
const core = {
  config, configured, state, set, locate, on, emit, services, provide, registerCommand, CommandError,
  root, ui, place, motion, selectors, settle, here, open, memory, tabMemory,
  sendEvent: runs.sendEvent, stopRun: runs.stopRun,
};

async function startParts() {
  const parts = await Promise.all(PARTS.map((name) =>
    import(`./${name}/index.js`).catch((error) => {
      console.info(`[our-agent] the part "${name}" is not here:`, error.message);
      return null;
    })));
  for (const [i, part] of parts.entries()) {
    try { await part?.start(core); } catch (error) {
      console.error(`[our-agent] the part "${PARTS[i]}" did not start:`, error);
    }
  }
}

export function start({ fetch }) {
  useFetch(fetch);
  watchSurroundings();
  watchRoute();
  watchLeaving();
  watchSelfcheck();
  registerCommand("where", aboutPage);
  registerCommand("open", (args, { signal }) => open(args, { signal }), { needs: ["page.router"] });

  loadConfig(fetch);
  mountRoot(fetch).then(startParts)
    .catch((error) => console.error("[our-agent] the shared styles did not load:", error))
    .finally(commandsReady);
  configured.then(startHello);

  const hook = createHook({
    async before(question) {
      runs.begin(question);
      await beforeQuestion(question);
    },
    event: runs.event,
    ended: runs.ended,
    foreign(name) { if (name === "screenCommand") dropForeign(); },
  });
  // Nothing is judged before the installer's address is known; a slow file does not hold the chat.
  const known = Promise.race([configured, new Promise((go) => setTimeout(go, CONFIG_WAIT_MS))]);
  return async (request, send) => {
    await known;
    return hook(request, send);
  };
}
