// Where an element is on the screen: which part of it can be seen, what lies on it, and how it is
// brought into view.

import { CommandError } from "../core/errors.js";
import { reduced } from "../core/motion.js";
import { services } from "../core/services.js";
import { inChat, openLayer } from "./elements.js";

const MARGIN = 24;
const SCROLL_MS = 1200;

export const rectOf = (el) => {
  const { x, y, width, height } = el.getBoundingClientRect();
  return { x, y, width, height };
};
export const grow = ({ x, y, width, height }, by) => ({ x: x - by, y: y - by, width: width + 2 * by, height: height + 2 * by });
export const same = (a, b) => a === b || Boolean(a && b
  && a.x === b.x && a.y === b.y && a.width === b.width && a.height === b.height);
export function common(a, b) {
  const x = Math.max(a.x, b.x);
  const y = Math.max(a.y, b.y);
  const width = Math.min(a.x + a.width, b.x + b.width) - x;
  const height = Math.min(a.y + a.height, b.y + b.height) - y;
  return width > 0 && height > 0 ? { x, y, width, height } : null;
}
const windowRect = () => ({ x: 0, y: 0, width: window.innerWidth, height: window.innerHeight });

/** The boxes around an element that cut off what does not fit into them, innermost first. */
export function clippers(el) {
  const found = [];
  let { position } = getComputedStyle(el);
  for (let up = el.parentElement; up && up !== document.body && position !== "fixed"; up = up.parentElement) {
    const style = getComputedStyle(up);
    // An absolute element is not cut by a box between it and the one it is placed in.
    if (position === "absolute" && style.position === "static" && style.transform === "none") continue;
    if (style.overflowX !== "visible" || style.overflowY !== "visible") found.push(up);
    position = style.position;
  }
  return found;
}

/** The part of an element that is inside the window and every scrolling box, or null. */
export function shown(el, boxes = clippers(el)) {
  let part = common(rectOf(el), windowRect());
  for (const box of boxes) part = part && common(part, rectOf(box));
  return part && part.width >= 2 && part.height >= 2 ? part : null;
}

const frame = () => new Promise((done) => {
  // A hidden tab draws no frames.
  const late = setTimeout(done, 100);
  requestAnimationFrame(() => { clearTimeout(late); done(); });
});

/** Resolves when the box has stopped scrolling. */
async function scrolled(box, signal) {
  const end = performance.now() + SCROLL_MS;
  let last = null;
  for (let still = 0; still < 4 && performance.now() < end;) {
    await frame();
    signal?.throwIfAborted();
    const now = `${box.scrollLeft} ${box.scrollTop}`;
    still = now === last ? still + 1 : 0;
    last = now;
  }
}

/** How far to scroll along one side so that [start, size] stands well inside [from, room]: not at
    all when it does already, else to the middle; what is larger than the room starts at its top. */
function distance(start, size, from, room) {
  const margin = Math.min(MARGIN, Math.max(0, (room - size) / 2));
  if (start >= from + margin - 1 && start + size <= from + room - margin + 1) return 0;
  return size > room - 2 * margin ? start - from - margin : start + size / 2 - (from + room / 2);
}

/** Scrolls until the element can be seen well. Moves only boxes that the user could scroll too. */
async function scrollTo(el, signal) {
  for (const box of clippers(el)) {
    const { overflowX, overflowY } = getComputedStyle(box);
    const can = (overflow, inner, outer) => /auto|scroll/.test(overflow) && inner > outer + 1;
    const [at, room] = [rectOf(el), rectOf(box)];
    const top = can(overflowY, box.scrollHeight, box.clientHeight) ? distance(at.y, at.height, room.y, box.clientHeight) : 0;
    const left = can(overflowX, box.scrollWidth, box.clientWidth) ? distance(at.x, at.width, room.x, box.clientWidth) : 0;
    if (Math.abs(top) < 1 && Math.abs(left) < 1) continue;
    box.scrollBy({ top, left, behavior: reduced() ? "instant" : "smooth" });
    await scrolled(box, signal);
    // A smooth scroll can be broken off by their code; the place counts more than the way there.
    if (!reduced() && !shown(el)) box.scrollBy({ top: rectOf(el).y - room.y - MARGIN, behavior: "instant" });
  }
}

/** Brings an element into view and the chat box off it. Resolves with whether the box moved. */
export async function bring(el, { signal } = {}) {
  let moved = false;
  if (!inChat(el) && services.box.state() === "full") {
    await services.box.set("open");
    moved = true;
  }
  await scrollTo(el, signal);
  signal?.throwIfAborted();
  const part = shown(el);
  if (!part) throw new CommandError("not_visible", "The place is there but cannot be brought into view.");
  if (!inChat(el)) moved = Boolean(await services.box.avoid(part)) || moved;
  signal?.throwIfAborted();
  return moved;
}

/** Who has something on the screen for the chat box to stay off. When nobody has, it goes home. */
const holders = new Set();
export const hold = (name) => { holders.add(name); };
export function drop(name) {
  holders.delete(name);
  if (!holders.size) services.box.release();
}

const isOurs = (el) => el.localName === "oa-layer";

/** What lies on an element so that none of it can be reached: words for the model, or null.
    Our own things do not count; the chat box is asked to step aside before. */
export function coveredBy(el) {
  const part = shown(el);
  if (!part) return "the edge of the page";
  let cover = null;
  for (const fx of [0.5, 0.1, 0.9]) for (const fy of [0.5, 0.15, 0.85]) {
    const top = document.elementsFromPoint(part.x + part.width * fx, part.y + part.height * fy).find((each) => !isOurs(each));
    if (!top || el.contains(top) || top.contains(el)) return null;
    cover ??= top;
  }
  if (inChat(cover)) return "the chat";
  const layer = openLayer();
  if (layer && !layer.el.contains(el)) return `the open ${layer.kind}${layer.title ? ` "${layer.title}"` : ""}`;
  return "something else on the page";
}
