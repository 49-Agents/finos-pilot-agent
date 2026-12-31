// An invitation to add our agent or pick it in the chat. It takes no keyboard,
// gives way to everything else, and "Not now" is for good. The menu keeps the offer.

import { config, configured } from "../core/config.js";
import { memory, tabMemory } from "../core/memory.js";
import { enter, leave } from "../core/motion.js";
import { root } from "../core/root.js";
import { inside } from "../core/router.js";
import { mayConnect } from "../core/selectors.js";
import { services } from "../core/services.js";
import { settle } from "../core/settle.js";
import { state } from "../core/state.js";
import { button, card, h } from "../core/ui.js";
import { openLayer } from "../lead/elements.js";
import { canPick, checkAccount, met } from "./account.js";
import { keepBeside } from "./beside.js";
import { startBuiltIn } from "./tour.js";
import { typedWithin } from "./typing.js";

export const css = `
.invite > .card { width: 280px; padding: 14px 16px; }
.invite .card-title { font-size: calc(14px * var(--oa-scale)); }
`;

/** Someone who lets it stand has seen it: after so many visits it stays away. */
const MOST_VISITS = 3;
const LOOK_MS = 500;
const TOUR = "connect-agent";

const open = () => config.agent_base !== null && !met();

/** The entry in the pill's menu, for every account that can add an agent. */
export const offer = {
  get label() { return canPick() ? `Show me where to pick ${config.name}` : `Show me how to add ${config.name}`; },
  when: () => open() && mayConnect() === true,
  run: () => startBuiltIn(TOUR, { fromMenu: true }),
};

/** Can the card still come in this page? Not where the firm does not want it (config.invite), nor for an
    account that cannot add an agent. While that is not known yet (null) it can. */
const possible = () => config.invite && open() && mayConnect() !== false && memory.get("invite") !== "no";
/** Nothing else is going on, and the chat it speaks of is in view, with room beside it. While the chat is
    closed the pill's menu is the way. */
const fits = () => mayConnect() === true && state.layout === "desktop" && inside() && !state.tour
  && state.run.state !== "running" && ["open", "docked"].includes(services.box.state()) && !openLayer();

const FOOT = 140;
/** The foot of the chat, where the agent is picked: up there are the buttons of their pages. */
function chatPlace() {
  const box = services.box.rect();
  return box && { ...box, y: box.y + Math.max(0, box.height - FOOT), height: Math.min(box.height, FOOT) };
}

function show(done, hasAgent) {
  const paper = card({
    title: hasAgent ? `${config.name} is not picked in this chat` : `${config.name} is not in this chat yet`,
    body: hasAgent ? "It is in your account already. Shall I show you where to pick it?" : "Adding it takes a minute. Shall I show you where?",
    actions: [
      button("Show me", { kind: "primary", onpress() { done(); startBuiltIn(TOUR); } }),
      button("Not now", { onpress() { memory.set("invite", "no"); done(); } }),
    ],
  });
  const holder = h("div", { class: "beside invite", "data-invite": true }, paper);
  root.low.append(holder);
  const stop = keepBeside(holder, paper, {
    anchor: chatPlace, avoid: () => [], order: ["left", "bottom", "right", "top"],
    home: (size) => ({ x: window.innerWidth - size.width - 16, y: window.innerHeight - size.height - 16 }),
  });
  enter(paper);
  return async () => {
    stop();
    paper.inert = true;
    await leave(paper);
    holder.remove();
  };
}

export async function invite() {
  await configured;
  if (!open() || mayConnect() === false) return;
  // The menu needs its wording even when the firm or the user declined the card.
  const list = checkAccount();
  if (!possible()) return;
  if (!tabMemory.get("invited")) {
    const visits = memory.get("invite", 0);
    if (visits >= MOST_VISITS) return;
  }
  const [known] = await Promise.all([list, settle({ first: 1500, max: 8000 })]);
  if (!known) return;
  let hide = null;
  let over = false;
  const done = () => { over = true; look(); };
  const look = () => {
    const wanted = !over && possible() && fits();
    if (wanted && !hide && !typedWithin(LOOK_MS * 2)) {
      if (!tabMemory.get("invited")) {
        tabMemory.set("invited", true);
        memory.set("invite", memory.get("invite", 0) + 1);
      }
      hide = show(done, canPick());
    } else if (!wanted && hide) {
      hide();
      hide = null;
    }
    if (over || !possible()) clearInterval(timer);
  };
  const timer = setInterval(look, LOOK_MS);
  look();
}
