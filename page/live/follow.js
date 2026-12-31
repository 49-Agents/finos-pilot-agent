// Keeps their message list at its end while the answer grows, and lets go as soon as the user scrolls
// up. Their own chat has the same rule: within 10 px of the end counts as the end.

import { reduced } from "../core/motion.js";

const NEAR_PX = 10;
/** The rest of the way is halved about every 30 ms, so that a new line glides in. */
const PACE_MS = 45;
/** A long way begins gently: the speed grows by this much (px per ms) in a millisecond. */
const GAIN = 0.03;
/** px per ms: about 50 px in a frame, also when two cards come at once. */
const FASTEST = 3;
/** Once the last word is visible, bring up the buttons and follow-ups at reading speed.
    About a tenth of a second at either end is spent gathering speed or slowing down. */
const READING = 0.3;
const READING_GAIN = 0.003;
let ended = false;
let reading = false;
let fraction = 0;
export function endOfText(over) {
  ended = over;
  reading = false;
}
/** A frame that took longer counts as this long: the glide then takes a little more time, and never leaps. */
const LONGEST_FRAME_MS = 17;

let box = null;
let pinned = true;
/** Where the list stood when we last looked. */
let seen = 0;
/** Their app puts a list that is back where it was before; until this time that is not the user. */
let quietUntil = 0;
const QUIET_MS = 250;
/** On the way to the end: a jump there is their app's, not a new place to start from. */
let gliding = false;
let speed = 0;

const gap = () => box.scrollHeight - box.clientHeight - box.scrollTop;

function scrolled() {
  const { scrollTop } = box;
  if (gliding && pinned && scrollTop > seen + 1) return;
  const rest = gap();
  // Up, and not only because the list became shorter: that was the user.
  if (scrollTop < seen - 1 && rest > 1) pinned &&= performance.now() < quietUntil;
  else if (rest <= NEAR_PX && scrollTop >= seen) pinned = true;
  seen = scrollTop;
}
/** A wheel turned up says so before the first pixel has moved. */
function interrupt() {
  if (reading && gliding) pinned = false;
}
function wheel({ deltaY }) {
  interrupt();
  if (deltaY < 0 && box.scrollTop > 0) pinned = false;
}
function key({ key }) {
  if (["ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End", " "].includes(key)) interrupt();
}
function pointer(event) {
  if (event.pointerType === "touch" || event.target === box) interrupt();
}

const moveTo = (top) => {
  box.scrollTop = top;
  seen = box.scrollTop;
};

/** Watches this message list from now on (null: none). */
export function follow(next) {
  if (next === box) return;
  box?.removeEventListener("scroll", scrolled);
  box?.removeEventListener("wheel", wheel);
  box?.removeEventListener("keydown", key);
  box?.removeEventListener("pointerdown", pointer);
  endOfText(false);
  box = next;
  gliding = false;
  if (!box) return;
  box.addEventListener("scroll", scrolled, { passive: true });
  box.addEventListener("wheel", wheel, { passive: true });
  box.addEventListener("keydown", key);
  box.addEventListener("pointerdown", pointer);
  seen = box.scrollTop;
  quietUntil = performance.now() + QUIET_MS;
}

/** Does the list follow the answer? */
export const following = () => pinned;
export const letFollow = (on) => { pinned = on; };

/** Their app jumps to the end when a message or a step row comes. While we follow, that jump is taken
    back before it is seen, and step() glides there. */
export function noJump() {
  if (pinned && box?.isConnected && box.scrollTop > seen + 1) box.scrollTop = seen;
}

/** Goes a bit towards the end; true while there is a way to go. */
export function step(passed, growing) {
  const slow = ended;
  if (!gliding || slow !== reading) speed = fraction = 0;
  reading = slow;
  gliding = false;
  if (!pinned || !box?.isConnected) return false;
  noJump();
  const rest = gap();
  if (rest <= 0) return false;
  const time = Math.min(passed, LONGEST_FRAME_MS);
  if (reading && !reduced()) {
    speed = Math.min(READING, speed + READING_GAIN * time, Math.sqrt(2 * READING_GAIN * rest));
    fraction += Math.min(5, speed * time);
    const pixels = Math.round(fraction);
    fraction -= pixels;
    const from = box.scrollTop;
    if (pixels) moveTo(from + pixels);
    gliding = !pixels || box.scrollTop > from;
    return gliding;
  }
  const way = Math.min(rest * (1 - Math.exp(-time / PACE_MS)), Math.min(speed + GAIN * time, FASTEST) * time);
  speed = way / time;
  const from = box.scrollTop;
  moveTo(from + (reduced() ? rest : Math.max(1, way)));
  // The end can lie a part of a pixel before the height they report: when nothing moves, this is it.
  gliding = box.scrollTop > from;
  return gliding;
}

/** Goes to the end at once. */
export const toEnd = () => { if (box && pinned) moveTo(box.scrollHeight); };

/** Puts an element at a height in the window by scrolling. When the list is not at its end after that,
    their app hears of it at once: else it would jump there, and we would not glide. */
export function putAt(el, top) {
  const off = el.getBoundingClientRect().top - top;
  if (Math.abs(off) >= 0.5) moveTo(box.scrollTop + off);
  if (gap() > NEAR_PX) box.dispatchEvent(new Event("scroll"));
}
