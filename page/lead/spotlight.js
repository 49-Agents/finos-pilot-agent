// The ring around the thing that is meant, the dark rest of the page, and the note beside it.
// The chat stays lit: it is where the user reads on.

import { ease, ms, play, reduced } from "../core/motion.js";
import { root } from "../core/root.js";
import { find } from "../core/selectors.js";
import { services } from "../core/services.js";
import { h } from "../core/ui.js";
import { rgb } from "../core/theme.js";
import { makeNote } from "./note.js";
import * as pointer from "./pointer.js";
import { again } from "./targets.js";
import { clock, everyFrame } from "./track.js";
import { bring, clippers, common, drop, grow, hold, same, shown } from "./view.js";

export const css = `
.spot { position: fixed; inset: 0; z-index: -2; pointer-events: none; transition: opacity 100ms ${ease.enter}; }
.spot[data-away] { opacity: 0; }
.dim, .dim-page { position: absolute; inset: 0; }
.dim-page { background: var(--oa-dim); }
.ring { position: absolute; left: 0; top: 0; will-change: transform; }
.ring > div { position: absolute; inset: 0; border: 2px solid var(--oa-brand); border-radius: inherit; }
.ring-line { box-shadow: 0 0 0 3px color-mix(in srgb, var(--oa-brand) 25%, transparent); }
.ring-pulse { opacity: 0; }
.spoken { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
@media (forced-colors: active) { .ring > div { border-color: Highlight; } }
`;

const GAP = 4;
const LOST_MS = 400;

/** What is lit: { el, boxes, view, ring, hole, chat, note, … }, or null. */
let lit = null;
let turn = 0;
let timer = null;
/** A number that changes with every show() and clear(), so its maker knows its own light. */
export const turnNow = () => turn;

/** A rounded rect as a hole in the whole window, for clip-path. radii: from the top left corner clockwise. */
function hole(rect, radii) {
  const page = `M0 0H${window.innerWidth}V${window.innerHeight}H0Z`;
  if (!rect) return `path("${page}")`;
  const { x, y, width, height } = rect;
  const [a, b, c, d] = radii.map((radius) => Math.min(radius, width / 2, height / 2));
  const corner = (r, right, down) => `a${r} ${r} 0 0 1 ${right * r} ${down * r}`;
  return `path(evenodd, "${page}M${x + a} ${y}H${x + width - b}${corner(b, 1, 1)}V${y + height - c}${corner(c, -1, 1)}`
    + `H${x + d}${corner(d, -1, -1)}V${y + a}${corner(a, 1, -1)}Z")`;
}
const allRound = (radius) => [radius, radius, radius, radius];

const whole = ({ x, y, width, height }) => {
  const left = Math.round(x);
  const top = Math.round(y);
  return { x: left, y: top, width: Math.round(x + width) - left, height: Math.round(y + height) - top };
};
/** The ring's place: a little larger than the element, and never cut by the window. */
const around = (part) => whole(common(grow(part, GAP), { x: 2, y: 2, width: window.innerWidth - 4, height: window.innerHeight - 4 }) ?? part);
const cornerOf = (el) => Math.min(16, Math.max(6, (Number.parseFloat(getComputedStyle(el).borderTopLeftRadius) || 0) + GAP));
/** The corners of the chat as they are now, whatever the firm's radius: round on all sides while it floats, on
    one side as the sheet of a narrow window, on none at the side of the page. */
function chatCorners() {
  const panel = find("chat.panel");
  if (!panel) return allRound(0);
  const style = getComputedStyle(panel);
  return ["TopLeft", "TopRight", "BottomRight", "BottomLeft"].map((at) => Number.parseFloat(style[`border${at}Radius`]) || 0);
}

const between = (a, b, part) => a + (b - a) * part;

/** Draws the ring and the holes where their things are now; runs before every frame. */
function follow(spot) {
  if (!spot.el.isConnected) {
    const el = again(spot.el);
    if (el) Object.assign(spot, { el, boxes: clippers(el), lost: 0 });
    else {
      spot.view.toggleAttribute("data-away", true);
      spot.lost ||= performance.now();
      if (performance.now() - spot.lost > LOST_MS && spot === lit) clear();
      return;
    }
  }
  const part = shown(spot.el, spot.boxes);
  spot.view.toggleAttribute("data-away", !part);
  if (!part) return;
  let rect = around(part);
  let radius = spot.radius;
  if (spot.from) {
    const done = spot.from.clock();
    if (done >= 1) {
      spot.from.there();
      spot.from = null;
    } else {
      rect = {
        x: between(spot.from.rect.x, rect.x, done), y: between(spot.from.rect.y, rect.y, done),
        width: between(spot.from.rect.width, rect.width, done), height: between(spot.from.rect.height, rect.height, done),
      };
      radius = between(spot.from.radius, radius, done);
    }
  }
  const size = `${window.innerWidth} ${window.innerHeight}`;
  const resized = size !== spot.size;
  spot.size = size;
  const chat = services.box.rect();
  const chatMoved = !same(chat, spot.chat);
  if (chatMoved || resized) {
    spot.chat = chat;
    spot.note?.recheck();
    if (spot.dim) spot.dim.style.clipPath = hole(chat && chat.width > 1 ? chat : null, chatCorners());
  }
  if (!same(rect, spot.rect) || resized) {
    spot.rect = rect;
    spot.drawnRadius = radius;
    Object.assign(spot.ring.style, {
      transform: `translate(${rect.x}px, ${rect.y}px)`, width: `${rect.width}px`, height: `${rect.height}px`, borderRadius: `${radius}px`,
    });
    if (spot.dim) spot.dim.firstChild.style.clipPath = hole(rect, allRound(radius));
  }
  spot.note?.follow(rect);
}

/** The colour of the rest: the firm's own, but never so light that the lit part does not stand out. */
function dimColour() {
  const own = getComputedStyle(root.high.host).getPropertyValue("--surface-layer").trim();
  const alpha = Number(/[,/]\s*([\d.]+)(%?)\s*\)$/.exec(own)?.[1] ?? 0);
  const part = alpha > 1 ? alpha / 100 : alpha;
  if (!own || !rgb(own) || part >= 0.45) return "";
  return "rgb(0 0 0 / .5)";
}

function addDim(spot) {
  const page = h("div", { class: "dim-page" });
  const colour = dimColour();
  if (colour) page.style.background = colour;
  spot.dim = h("div", { class: "dim" }, page);
  spot.chat = undefined;
  spot.rect = null;
  spot.view.prepend(spot.dim);
  play(spot.dim, [{ opacity: 0 }, { opacity: 1 }], { duration: ms.dim });
}

function build() {
  const ring = h("div", { class: "ring", "data-ring": true }, h("div", { class: "ring-pulse" }), h("div", { class: "ring-line" }));
  const view = h("div", { class: "spot" }, ring);
  root.high.append(view);
  return { view, ring, dim: null, note: null, chat: undefined, rect: null, from: null, lost: 0 };
}

/** Frames that draw the ring `px` larger on every side, so it closes evenly around any shape. */
const wider = ({ width, height }, px) => `scale(${1 + (2 * px) / width}, ${1 + (2 * px) / height})`;

async function close(spot) {
  const [pulse, line] = spot.ring.children;
  const rect = spot.rect ?? { width: 100, height: 40 };
  await play(line, [{ opacity: 0, transform: wider(rect, 12) }, { opacity: 1, transform: "none" }], { duration: ms.ring });
  if (!reduced()) play(pulse, [{ opacity: 0.7, transform: "none" }, { opacity: 0, transform: wider(rect, 10) }], { duration: ms.ring * 2 });
}

/** The words of the note for a screen reader, which sees neither ring nor place. */
let spoken = null;
function speak(text) {
  if (!spoken) root.high.append(spoken = h("div", { class: "spoken", "aria-live": "polite" }));
  spoken.textContent = text;
}

/** Rings an element, with the note beside it and, with `dim`, the rest of the page dark. When one is
    lit already the light moves over. Resolves when it stands: true, or false when something else came.
    hold_ms: how long it stays after that; 0 until clear(). */
export async function show(el, { dim = false, note = "", hold_ms: holdMs = 0 } = {}) {
  const mine = ++turn;
  clearTimeout(timer);
  await bring(el);
  if (mine !== turn) return false;
  hold("spotlight");
  const moves = Boolean(lit?.rect);
  if (!lit) lit = build();
  const spot = lit;
  spot.stop?.();
  spot.note?.leave();
  spot.note = null;
  let arrival = null;
  if (moves && !reduced()) {
    arrival = new Promise((there) => {
      spot.from = { rect: spot.rect, radius: spot.drawnRadius, clock: clock(ms.morph, ease.enter), there };
      // A hidden tab draws no frames.
      setTimeout(there, ms.morph * 3);
    });
  }
  Object.assign(spot, { el, boxes: clippers(el), radius: cornerOf(el), lost: 0 });
  if (dim && !spot.dim) addDim(spot);
  if (!dim && spot.dim) {
    const old = spot.dim;
    spot.dim = null;
    play(old, [{ opacity: 1 }, { opacity: 0 }], { duration: ms.dim, easing: ease.exit, fill: "forwards" }).then(() => old.remove());
  }
  spot.stop = everyFrame(() => follow(spot));
  if (moves) await arrival;
  else await close(spot);
  if (mine !== turn) return false;
  if (note) {
    const inList = el.matches("[role='option'], [role^='menuitem'], [role='treeitem']") || find("sidebar.nav")?.contains(el);
    spot.note = makeNote(spot.view, note, { inList });
    speak(note);
    follow(spot);
    await spot.note.enter();
    if (mine !== turn) return false;
  }
  if (holdMs > 0) timer = setTimeout(clear, holdMs);
  return true;
}

/** Takes ring, note, dark and pointer away. Returns what was there. */
export function clear() {
  turn += 1;
  clearTimeout(timer);
  const cleared = pointer.hide() ? ["pointer"] : [];
  const gone = lit;
  lit = null;
  if (gone) {
    cleared.push("spotlight");
    if (spoken) spoken.textContent = "";
    play(gone.view, [{ opacity: 1 }, { opacity: 0 }], { duration: ms.dim, easing: ease.exit, fill: "forwards" }).then(() => {
      gone.stop?.();
      gone.view.remove();
    });
  }
  drop("spotlight");
  return cleared;
}

export const spotlight = { show, clear };
