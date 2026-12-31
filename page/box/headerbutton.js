// Our one button in the header of the chat: from the floating box to their side panel and back. It lies
// over the header, in the room box.css leaves beside their buttons, and looks like one of them.

import { find } from "../core/selectors.js";
import { icons } from "./icons.js";

const CSS = `
.dock {
  position: absolute; display: flex; align-items: center; justify-content: center;
  width: 20px; height: 20px; margin: 0; padding: 0; border: 0; border-radius: 2px;
  background: none; color: var(--oa-text); cursor: pointer; pointer-events: auto;
}
.dock svg { width: 14px; height: 14px; }
@media (hover: hover) { .dock:hover { background: var(--general-bg-primary-hover, var(--oa-hover)); } }
.dock:focus-visible { outline-offset: 0; }`;

const SINGLE_GAP = 1;

export const dockWords = (docked) => (docked ? "Float over the page" : "Dock to the side");

/** onpress() switches. Returns { show(docked), place() }. */
export function createHeaderButton({ root, ui }, frame, tip, onpress) {
  root.styles(CSS, "low");
  const el = ui.h("button", { type: "button", class: "dock", hidden: true, onclick: onpress });
  frame.el.append(el);
  let docked = false;
  tip(el, () => dockWords(docked));

  /** Read all geometry before changing the button. */
  const measure = () => {
    const [panel, buttons] = [find("chat.panel"), find("chat.buttons")];
    if (!panel || !buttons || !buttons.getClientRects().length) return null;
    const [first, second] = [...buttons.querySelectorAll("button")].map((button) => button.getBoundingClientRect())
      .filter((rect) => rect.width > 0).sort((a, b) => a.left - b.left);
    if (!first) return null;
    // Both the frame and the chat scale from the pill. Work in their unscaled coordinates.
    const outer = panel.getBoundingClientRect();
    const scale = outer.height / panel.offsetHeight || 1;
    const gap = second ? (second.left - first.right) / scale : SINGLE_GAP;
    return {
      right: `${(outer.right - first.left) / scale + gap}px`,
      top: `${(first.top - outer.top) / scale}px`,
      height: `${first.height / scale}px`,
      width: `${first.width / scale}px`,
    };
  };
  const apply = (position) => {
    el.hidden = !position;
    if (!position) return;
    Object.assign(el.style, position);
  };
  const place = () => apply(measure());

  return {
    place, measure, apply,
    show(isDocked) {
      docked = isDocked;
      el.replaceChildren(docked ? icons.float() : icons.dock());
      el.setAttribute("aria-label", dockWords(docked));
    },
  };
}
