// Keeps a card beside the thing it speaks about: it goes along when the page scrolls, and looks for a
// new place once things have come to rest and it no longer stands free.

import { ease, ms, play } from "../core/motion.js";
import { overlap, place } from "../core/place.js";
import { everyFrame } from "../lead/track.js";
import { same } from "../lead/view.js";

export const css = `
.beside { position: fixed; left: 0; top: 0; transition: opacity 120ms ${ease.enter}; }
.beside[data-away] { opacity: 0; }
.beside[data-away] .card { pointer-events: none; }
.beside > .card { position: absolute; left: 0; top: 0; }
`;

/** So many frames without a change, and it is looked whether the card still stands well. */
const STILL = 8;
const EDGE = 8;

/** holder: the `.beside` box around `paper`. anchor(): the rect it belongs to, null while that is out of
    sight. avoid(): rects it should not lie on. home(size): its place when it belongs to nothing.
    onmove(): the card has just got another place or size. Returns the function that ends it. */
export function keepBeside(holder, paper, { anchor, avoid, home, onmove, order = ["right", "bottom", "left", "top"] }) {
  let at = null;
  let last = null;
  let still = 0;
  let size = null;
  let changed = false;
  let view = "";

  const put = ({ x, y }) => {
    const from = at;
    at = {
      x: Math.max(EDGE, Math.min(x, window.innerWidth - size.width - EDGE)),
      y: Math.max(EDGE, Math.min(y, window.innerHeight - size.height - EDGE)),
    };
    holder.style.transform = `translate(${at.x}px, ${at.y}px)`;
    if (changed || from?.x !== at.x || from.y !== at.y) onmove?.();
  };
  const best = (to) => (to ? place(to, size, avoid(), { order }) : home(size));
  const stands = (to) => {
    const own = { ...at, ...size };
    return Boolean(to) && [to, ...avoid()].every((rect) => !overlap(own, rect));
  };

  return everyFrame(() => {
    const to = anchor();
    const now = { width: paper.offsetWidth, height: paper.offsetHeight };
    const frame = `${window.innerWidth} ${window.innerHeight}`;
    changed = !size || now.width !== size.width || now.height !== size.height || frame !== view;
    [size, view] = [now, frame];
    if (!at) {
      put(best(to));
      last = to;
      return;
    }
    if (to && last && !same(to, last)) {
      put({ x: at.x + to.x - last.x, y: at.y + to.y - last.y });
      still = 0;
    } else if (changed) {
      put(at);
      still = 0;
    }
    if (to) last = to;
    // The thing is out of sight: the card waits where it is.
    else if (last) return;
    still += 1;
    if (still % STILL || stands(to)) return;
    const from = at;
    put(best(to));
    if (from.x === at.x && from.y === at.y) return;
    play(paper, [{ transform: `translate(${from.x - at.x}px, ${from.y - at.y}px)` }, { transform: "none" }],
      { duration: ms.rest, easing: ease.enter });
  });
}
