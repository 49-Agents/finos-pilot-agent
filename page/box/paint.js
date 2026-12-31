// Moves the box. Where it rests is written in one rule of a stylesheet of ours; how it gets there, and
// where it is while it is dragged, are animations (element.animate). So no attribute of their panel is
// ever changed, and a drag stays smooth: an animation costs 0.1 ms in each frame, where the rule costs
// 6 ms and a property on <html> 15 ms, because the browser then looks at the styles of the whole page.
// With the panel moves the frame: an empty element of our own layer that lies exactly over it and holds
// our header button, the handle and the grips.

import { reduced } from "../core/motion.js";
import { find, selectors } from "../core/selectors.js";

const CSS = `
.frame {
  position: fixed; top: 0; left: 0;
  width: var(--oa-w); height: var(--oa-h); translate: var(--oa-x) var(--oa-y);
  transform-origin: var(--oa-origin);
  visibility: hidden; opacity: 0; scale: .92;
  transition: opacity 160ms cubic-bezier(.4,0,1,1), scale 160ms cubic-bezier(.4,0,1,1), visibility 160ms;
}
.frame[data-state="open"] {
  visibility: visible; opacity: 1; scale: 1;
  transition: opacity 220ms cubic-bezier(.2,.8,.2,1), scale 220ms cubic-bezier(.2,.8,.2,1);
}
.frame[data-state="docked"] { visibility: visible; opacity: 1; scale: 1; transition: opacity 220ms cubic-bezier(.2,.8,.2,1) 120ms; }
/* Their full screen is there at once and has no place for our header button, so that goes at once too. */
.frame[data-state="full"] { transition: none; }
@media (prefers-reduced-motion: reduce) {
  .frame:not([data-state="full"]) { scale: 1; transition: opacity 100ms cubic-bezier(.2,.8,.2,1); }
}`;

const place = ({ x, y, width, height }, origin) =>
  `--oa-x:${x}px;--oa-y:${y}px;--oa-w:${width}px;--oa-h:${height}px;--oa-origin:${origin}`;

const drawing = ({ x, y, width, height }) =>
  ({ translate: `${x}px ${y}px`, width: `${width}px`, height: `${height}px` });

export function createFrame({ root, ui }) {
  root.styles(CSS, "low");
  const el = ui.h("div", { class: "frame" });
  const sheet = new CSSStyleSheet();
  sheet.replaceSync(`${selectors["chat.panel"]} {}`);
  document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet];

  /** What moves or holds the two at the moment. */
  let running = [];
  let lastText = "";
  const both = () => [find("chat.panel"), el].filter(Boolean);
  const replace = (start) => {
    const before = running;
    running = start();
    for (const each of before) each.cancel();
  };
  /** How it is drawn now, in the middle of a move too. */
  const drawn = (each) => {
    const { translate, width, height } = getComputedStyle(each);
    return { translate, width, height };
  };

  return {
    el,
    /** Capture an animation start before any writes in a measurement pass. */
    snapshot({ ms = 0 } = {}) {
      return ms > 0 && !reduced() && el.dataset.state === "open" ? both().map(drawn) : [];
    },
    /** Puts the box at a rect to rest there. ms: how long it takes to get there; 0, at once.
        from: the point in the window that the box grows from and shrinks into. */
    rest(rect, { ms = 0, ease = "linear", from, starts: captured }) {
      const moves = ms > 0 && !reduced() && el.dataset.state === "open";
      const starts = captured ?? (moves ? both().map(drawn) : []);
      const text = place(rect, `${Math.round(from.x - rect.x)}px ${Math.round(from.y - rect.y)}px`);
      if (text !== lastText) {
        sheet.cssRules[0].style.cssText = text;
        lastText = text;
      }
      if (el.dataset.state !== "docked") el.style.cssText = text;
      const end = drawing(rect);
      replace(() => (moves ? both().map((each, i) => {
        const start = starts[i];
        // A new size means a new layout of the chat, so it is left out where it stays the same.
        const same = start.width === end.width && start.height === end.height;
        const [a, b] = same ? [{ translate: start.translate }, { translate: end.translate }] : [start, end];
        return each.animate([a, b], { duration: ms, easing: ease });
      }) : []));
    },
    /** Shows the box at a rect while the user holds it. rest() lets go. */
    hold(rect) {
      const frames = [drawing(rect), drawing(rect)];
      if (running.length && running.every((each) => each.id === "held")) {
        for (const each of running) each.effect.setKeyframes(frames);
        return;
      }
      replace(() => both().map((each) => each.animate(frames, { id: "held", duration: 1, fill: "both" })));
    },
    /** Lays only the frame over their docked panel, which stands by itself. */
    follow(rect) {
      el.style.cssText = place(rect, "50% 50%");
    },
    show(state) { el.dataset.state = state; },
  };
}
