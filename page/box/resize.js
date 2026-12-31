// The edges the box is pulled by to make it larger or smaller: those that look into the page. The
// other two stay where they are. By mouse, by finger, or with the arrow keys.

import { LIMITS } from "./place.js";

const STEP_PX = 24;

const CSS = `
.grip {
  position: absolute; display: none; margin: 0; padding: 0; border: 0; background: none;
  pointer-events: auto; touch-action: none;
}
.frame[data-state="open"] .grip { display: block; }
.grip::after {
  content: ""; position: absolute; border-radius: 2px; background: var(--oa-brand);
  opacity: 0; transition: opacity 140ms cubic-bezier(.2,.8,.2,1);
}
.grip:hover::after, .grip[data-held]::after { opacity: 1; }
.grip:focus-visible { outline: none; }
.frame:has(.grip:focus-visible)::after {
  content: ""; position: absolute; inset: 0; pointer-events: none; border: 0 solid var(--oa-focus);
}
.frame[data-side="right"]:has(.grip:focus-visible:not([data-pulls="height"]))::after { border-left-width: 2px; }
.frame[data-side="left"]:has(.grip:focus-visible:not([data-pulls="height"]))::after { border-right-width: 2px; }
.frame[data-edge="top"]:has(.grip:focus-visible:not([data-pulls="width"]))::after { border-bottom-width: 2px; }
.frame[data-edge="bottom"]:has(.grip:focus-visible:not([data-pulls="width"]))::after { border-top-width: 2px; }
.grip[data-pulls="width"] { top: 18px; bottom: 18px; width: 9px; cursor: ew-resize; }
.grip[data-pulls="height"] { left: 18px; right: 18px; height: 9px; cursor: ns-resize; }
.grip[data-pulls="both"] { width: 20px; height: 20px; }
.grip[data-pulls="width"]::after { top: calc(50% - 18px); left: 3px; width: 3px; height: 36px; }
.grip[data-pulls="height"]::after { left: calc(50% - 18px); top: 3px; width: 36px; height: 3px; }
.frame[data-side="right"] .grip[data-pulls="width"], .frame[data-side="right"] .grip[data-pulls="both"] { left: -7px; }
.frame[data-side="left"] .grip[data-pulls="width"], .frame[data-side="left"] .grip[data-pulls="both"] { right: -7px; }
.frame[data-edge="top"] .grip[data-pulls="height"], .frame[data-edge="top"] .grip[data-pulls="both"] { bottom: -7px; }
.frame[data-edge="bottom"] .grip[data-pulls="height"], .frame[data-edge="bottom"] .grip[data-pulls="both"] { top: -7px; }
.frame:is([data-side="right"][data-edge="top"], [data-side="left"][data-edge="bottom"]) .grip[data-pulls="both"] { cursor: nesw-resize; }
.frame:is([data-side="left"][data-edge="top"], [data-side="right"][data-edge="bottom"]) .grip[data-pulls="both"] { cursor: nwse-resize; }
@media (prefers-reduced-motion: reduce) { .grip::after { transition: none; } }`;

/** Puts the grips on the frame. `box` is what they pull at:
      rect()                 the box now
      place()                { side, edge }: the corner that stays
      size(width, height)    shows it in this size while it is pulled; null leaves one as it is
      keep()                 the pull is over
      restore()              as it was before
      reset()                back to the size of the first day
    Returns { source, tell }: the source for watchDrags(), and tell(rect) for the size as it is now. */
export function createGrips({ root, ui }, frame, box) {
  root.styles(CSS, "low");
  const grip = (pulls, props) => ui.h("div", { class: "grip", "data-pulls": pulls, ondblclick: box.reset, ...props });
  const bar = (pulls, name, orientation) => grip(pulls, {
    role: "separator", tabindex: "0", "aria-label": name, "aria-orientation": orientation,
  });
  const width = bar("width", "Width of the chat", "vertical");
  const height = bar("height", "Height of the chat", "horizontal");
  const grips = [width, height, grip("both", { tabindex: "0", role: "group", "aria-label": "Resize the chat with the arrow keys" })];
  frame.el.append(...grips);

  /** The size after the pointer went dx, dy: away from the corner that stays is larger. */
  const pulled = (start, pulls, dx, dy) => {
    const { side, edge } = box.place();
    box.size(
      pulls === "height" ? null : start.width + (side === "right" ? -dx : dx),
      pulls === "width" ? null : start.height + (edge === "bottom" ? -dy : dy),
    );
  };

  for (const el of grips) {
    el.addEventListener("keydown", (event) => {
      const [dx, dy] = {
        ArrowLeft: [-STEP_PX, 0], ArrowRight: [STEP_PX, 0], ArrowUp: [0, -STEP_PX], ArrowDown: [0, STEP_PX],
      }[event.key] ?? [0, 0];
      const pulls = el.dataset.pulls;
      if (event.ctrlKey || event.metaKey || event.altKey || !(pulls === "width" ? dx : pulls === "height" ? dy : dx || dy)) return;
      event.preventDefault();
      event.stopPropagation();
      pulled(box.rect(), pulls, dx, dy);
      box.keep();
    });
  }

  const source = (event) => {
    const el = grips.find((each) => event.composedPath()[0] === each);
    if (!el) return null;
    const { pulls } = el.dataset;
    const start = box.rect();
    const done = (how) => () => {
      delete el.dataset.held;
      how();
    };
    return {
      cursor: getComputedStyle(el).cursor,
      begin() { el.dataset.held = ""; },
      move: (dx, dy) => pulled(start, pulls, dx, dy),
      drop: done(box.keep),
      cancel: done(box.restore),
    };
  };

  const tell = (rect) => {
    for (const [el, now, [min, max]] of [[width, rect.width, LIMITS.width], [height, rect.height, LIMITS.height]]) {
      el.setAttribute("aria-valuemin", min);
      el.setAttribute("aria-valuemax", max);
      el.setAttribute("aria-valuenow", now);
    }
  };
  return { source, tell };
}
