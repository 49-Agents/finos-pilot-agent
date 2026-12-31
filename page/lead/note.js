// The short note beside the thing that is pointed at. It follows that thing while the page scrolls,
// and finds itself a new place when the old one no longer fits.

import { ease, enter, leave, ms, play } from "../core/motion.js";
import { overlap, place } from "../core/place.js";
import { services } from "../core/services.js";
import { card, h } from "../core/ui.js";
import { rect as pointerRect } from "./pointer.js";

export const css = `
.note { position: absolute; left: 0; top: 0; }
.note .card { position: absolute; left: 0; top: 0; max-width: min(300px, calc(100vw - 24px)); padding: 10px 14px; color: var(--oa-heading); }
`;

const LONGEST = 140;
/** Frames the anchor stands still before the note looks for a better place. */
const STILL = 8;

const cut = (text) => (text.length <= LONGEST ? text : `${text.slice(0, LONGEST - 1).replace(/\s+\S*$/, "")}…`);

/** Makes the note inside `holder`. `follow(anchor)` is called with the rect it belongs to, every frame.
    inList: above and below are its neighbours in a menu or the sidebar, so the note goes to the side. */
export function makeNote(holder, text, { inList = false } = {}) {
  const paper = card({ body: cut(text), role: "note" });
  const view = h("div", { class: "note" }, paper);
  view.style.visibility = "hidden";
  holder.append(view);
  let at = null;
  let anchor = null;
  let still = 0;
  let checked = false;

  /** What it must not lie on. The chat box only when the thing itself is not in it. */
  const avoid = () => {
    const box = services.box.rect();
    const isIn = box && overlap(box, anchor) > (anchor.width * anchor.height) / 2;
    return [isIn ? null : box, pointerRect()].filter(Boolean);
  };
  const size = () => ({ width: paper.offsetWidth, height: paper.offsetHeight });
  /** Beside the pointer, where the eye is: at the lower right end of a large thing. */
  const best = () => {
    const own = size();
    const width = Math.min(anchor.width, own.width);
    const height = Math.min(anchor.height, own.height);
    const end = pointerRect()
      ? { x: anchor.x + anchor.width - width, y: anchor.y + anchor.height - height, width, height } : anchor;
    const order = inList ? ["right", "left", "bottom", "top"] : ["bottom", "right", "left", "top"];
    const spot = place(end, own, [...avoid(), anchor], { order });
    return spot.free ? spot : place(anchor, own, avoid(), { order });
  };
  const put = (spot) => {
    at = { x: spot.x, y: spot.y };
    view.style.transform = `translate(${at.x}px, ${at.y}px)`;
  };
  const fits = () => {
    const own = { ...at, ...size() };
    return own.x >= 4 && own.y >= 4 && own.x + own.width <= window.innerWidth - 4 && own.y + own.height <= window.innerHeight - 4
      && !overlap(own, anchor) && avoid().every((rect) => !overlap(own, rect));
  };

  return {
    /** Shows it at its place; resolves when it stands. */
    async enter() {
      if (!anchor) return;
      put(best());
      view.style.visibility = "";
      await enter(paper);
    },
    follow(now) {
      const before = anchor;
      anchor = now;
      if (!at || !before) return;
      const dx = now.x - before.x;
      const dy = now.y - before.y;
      if (dx || dy || now.width !== before.width || now.height !== before.height) {
        put({ x: at.x + dx, y: at.y + dy });
        still = 0;
        checked = false;
        return;
      }
      if (checked || (still += 1) < STILL) return;
      checked = true;
      if (fits()) return;
      const old = at;
      const spot = best();
      if (spot.x === old.x && spot.y === old.y) return;
      put(spot);
      play(paper, [{ transform: `translate(${old.x - spot.x}px, ${old.y - spot.y}px)` }, { transform: "none" }],
        { duration: ms.rest, easing: ease.enter });
    },
    /** Something beside the anchor changed (window, chat box): look again. */
    recheck() { checked = false; },
    leave: () => leave(paper).then(() => view.remove()),
  };
}
