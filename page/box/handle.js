// The small bar at the top of the box that says "drag me". The whole header drags; this is what shows
// it, and what the keyboard moves the box with: the arrow keys put it into another corner.

const CSS = `
.handle {
  position: absolute; top: 0; left: calc(50% - 26px); width: 52px; height: 11px; margin: 0; padding: 0; border: 0;
  background: none; cursor: grab; pointer-events: auto; touch-action: none; display: none;
}
.frame[data-state="open"] .handle { display: block; }
.handle::after {
  content: ""; position: absolute; top: 5px; left: 11px; width: 30px; height: 3px; border-radius: 2px;
  background: var(--oa-text); opacity: .28; transition: opacity 140ms cubic-bezier(.2,.8,.2,1);
}
.handle:hover::after, .handle:focus-visible::after { opacity: .75; }
.handle:focus-visible { outline-offset: -1px; border-radius: 6px; }
@media (prefers-reduced-motion: reduce) { .handle::after { transition: none; } }`;

const KEYS = {
  ArrowLeft: { side: "left" }, ArrowRight: { side: "right" }, ArrowUp: { edge: "top" }, ArrowDown: { edge: "bottom" },
};

/** oncorner({ side } or { edge }): the arrow keys ask for it. Returns the element. */
export function createHandle({ root, ui }, frame, oncorner) {
  root.styles(CSS, "low");
  const el = ui.h("button", {
    type: "button", class: "handle", "aria-label": "Move the chat with the arrow keys",
    onkeydown: (event) => {
      const corner = !event.ctrlKey && !event.metaKey && !event.altKey && KEYS[event.key];
      if (!corner) return;
      event.preventDefault();
      event.stopPropagation();
      oncorner(corner);
    },
  });
  frame.el.append(el);
  return el;
}
