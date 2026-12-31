// The visible pointer: an arrow in the brand colour with the agent's name. It glides to its target on
// a slight arc and then stays on it. The glide is a plain transform animation, so it runs smoothly
// while their app is busy; a target that moves meanwhile takes the end of the way with it.

import { config } from "../core/config.js";
import { ease, glide, ms, play, reduced } from "../core/motion.js";
import { root } from "../core/root.js";
import { services } from "../core/services.js";
import { h } from "../core/ui.js";
import { again } from "./targets.js";
import { everyFrame } from "./track.js";
import { bring, clippers, drop, hold, shown } from "./view.js";

export const css = `
.pointer { position: fixed; left: 0; top: 0; z-index: -1; pointer-events: none; transition: opacity 100ms ${ease.enter}; }
.pointer[data-away] { opacity: 0; }
.pointer-body { position: absolute; left: 0; top: 0; will-change: transform; }
.pointer-body svg { position: absolute; left: -2px; top: -2px; width: 24px; height: 24px; overflow: visible;
  filter: drop-shadow(0 1px 2px rgb(0 0 0 / .35)); }
.pointer-body path { fill: var(--oa-brand-fill); stroke: #fff; stroke-width: 1.5; stroke-linejoin: round; }
.pointer-name { position: absolute; left: 15px; top: 17px; padding: 3px 9px; border-radius: var(--oa-radius-card);
  background: var(--oa-brand-fill); color: var(--oa-brand-label); box-shadow: 0 1px 2px rgb(0 0 0 / .25), 0 4px 12px rgb(0 0 0 / .2);
  font-size: calc(12px * var(--oa-scale)); font-weight: 600; line-height: 1.4; white-space: nowrap; }
.pointer[data-side="right"] .pointer-name { border-top-left-radius: calc(var(--oa-radius-card) * .4); }
.pointer[data-side="left"] .pointer-name { left: auto; right: 2px; top: 22px; border-top-right-radius: calc(var(--oa-radius-card) * .4); }
@media (forced-colors: active) { .pointer-name { border: 1px solid CanvasText; } }
`;

const EDGE = 8;
/** What the arrow and the name take up, right and below of the tip. */
const BODY = { width: 90, height: 42 };

/** The pointer that is up: { el, boxes, view, body, at, stop }, or null. */
let up = null;
/** Counts the ways, so that one that was overtaken knows it. */
let way = 0;

/** Where the tip goes: inside the lower right of what can be seen, with the name still in the window. */
function tipOn(part, width) {
  const right = part.x + part.width;
  const bottom = part.y + part.height;
  const x = right - Math.min(18, part.width * 0.3);
  const y = bottom - Math.min(14, part.height * 0.35);
  return {
    x: Math.round(Math.max(part.x + Math.min(6, part.width / 2), Math.min(x, window.innerWidth - EDGE - width))),
    y: Math.round(Math.max(part.y + Math.min(6, part.height / 2), Math.min(y, window.innerHeight - EDGE - BODY.height))),
  };
}

/** Where it comes from the first time: the chat box, or the corner its pill rests in. */
function home() {
  const box = services.box.rect();
  return box ? { x: box.x + 28, y: box.y + 28 } : { x: window.innerWidth - 48, y: 88 };
}

function build() {
  const body = h("div", { class: "pointer-body" });
  // A constant drawing of ours; the name is set as text.
  body.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 2 8.2 19.2 11.4 11.6 19 8.4Z"/></svg>';
  body.append(h("span", { class: "pointer-name" }, config.name));
  const view = h("div", { class: "pointer", "data-pointer": true, "aria-hidden": "true" }, body);
  root.high.append(view);
  return { view, body };
}

/** Keeps the pointer on its element; runs before every frame. */
function follow(mine) {
  if (!mine.el.isConnected) {
    const el = again(mine.el);
    if (!el) { mine.view.toggleAttribute("data-away", true); return; }
    mine.el = el;
    mine.boxes = clippers(el);
  }
  const part = shown(mine.el, mine.boxes);
  mine.view.toggleAttribute("data-away", !part);
  if (!part) return;
  const at = tipOn(part, mine.width);
  if (mine.at && at.x === mine.at.x && at.y === mine.at.y) return;
  mine.at = at;
  mine.view.style.transform = `translate(${at.x}px, ${at.y}px)`;
  mine.view.dataset.side = at.x + mine.width > window.innerWidth - EDGE ? "left" : "right";
}

/** The way as frames relative to its end, bent by a tenth of its length. */
function arc(dx, dy) {
  const far = Math.hypot(dx, dy) || 1;
  const bend = Math.min(64, far * 0.1) * (dx > 0 ? 1 : -1);
  const middle = { x: dx / 2 + (dy / far) * bend, y: dy / 2 - (dx / far) * bend };
  return Array.from({ length: 21 }, (_, i) => {
    const left = 1 - i / 20;
    const x = left * left * dx + 2 * left * (1 - left) * middle.x;
    const y = left * left * dy + 2 * left * (1 - left) * middle.y;
    return { transform: `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)` };
  });
}

/** Glides to the element; resolves when it has arrived, with false when another way began meanwhile. */
export async function moveTo(el) {
  const mine = ++way;
  await bring(el);
  if (mine !== way) return false;
  hold("pointer");
  const first = !up;
  let from = home();
  if (first) up = build();
  else {
    // From where it is seen now, also in the middle of a way.
    const { x, y } = up.body.getBoundingClientRect();
    from = { x, y };
    up.stop();
    for (const running of up.body.getAnimations()) running.cancel();
  }
  const { view, body } = up;
  const width = body.querySelector(".pointer-name").offsetWidth + 15 || BODY.width;
  Object.assign(up, { el, boxes: clippers(el), at: null, width });
  const now = up;
  up.stop = everyFrame(() => follow(now));
  const to = up.at ?? from;
  const dx = from.x - to.x;
  const dy = from.y - to.y;
  if (first) play(view, [{ opacity: 0 }, { opacity: 1 }], { duration: ms.card });
  if (!reduced()) await play(body, arc(dx, dy), { duration: glide(Math.hypot(dx, dy)), easing: ease.enter });
  else if (!first) await play(view, [{ opacity: 0 }, { opacity: 1 }], { duration: ms.reduced });
  return mine === way;
}

/** Takes it away. Returns whether it was there. */
export function hide() {
  way += 1;
  const gone = up;
  up = null;
  if (gone) {
    play(gone.view, [{ opacity: 1 }, { opacity: 0 }], { easing: ease.exit, fill: "forwards" }).then(() => {
      gone.stop();
      gone.view.remove();
    });
  }
  drop("pointer");
  return Boolean(gone);
}

/** The space the pointer takes, for the note to stay off; null when it is not there. */
export const rect = () => (up?.at
  ? { x: up.at.x - (up.view.dataset.side === "left" ? up.width : 2), y: up.at.y - 2, width: up.width + 4, height: BODY.height }
  : null);

export const pointer = { moveTo, hide };
