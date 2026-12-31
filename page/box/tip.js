// The small label that names a button without a text of its own, after the pointer has rested on it
// or the keyboard has reached it. Looks like theirs.

const REST_MS = 350;

const CSS = `
.tip {
  position: fixed; left: 0; top: 0; z-index: 3; max-width: 260px; padding: 5px 9px;
  border: 1px solid var(--oa-line); border-radius: var(--oa-radius-button);
  background: var(--oa-raised); color: var(--oa-heading); box-shadow: var(--oa-shadow);
  font-size: calc(12px * var(--oa-scale)); white-space: nowrap; pointer-events: none;
}`;

/** Returns tip(el, text): `text()` gives the label at that moment, "" for none. */
export function createTips({ root, ui, place, motion }) {
  root.styles(CSS, "low");
  const label = ui.h("div", { class: "tip", "aria-hidden": "true" });
  let timer = null;
  const hide = () => {
    clearTimeout(timer);
    label.remove();
  };
  const show = (el, text) => {
    const words = el.isConnected && text();
    if (!words) return;
    label.textContent = words;
    root.low.append(label);
    const spot = place(el.getBoundingClientRect(), { width: label.offsetWidth, height: label.offsetHeight }, [],
      { gap: 7, margin: 8, order: ["bottom", "top", "left", "right"] });
    label.style.translate = `${spot.x}px ${spot.y}px`;
    motion.play(label, [{ opacity: 0 }, { opacity: 1 }], { duration: 120 });
  };
  return (el, text) => {
    el.addEventListener("pointerenter", (event) => {
      if (event.pointerType === "touch") return;
      hide();
      timer = setTimeout(show, REST_MS, el, text);
    });
    el.addEventListener("focus", () => { if (el.matches(":focus-visible")) show(el, text); });
    for (const over of ["pointerleave", "pointerdown", "blur", "keydown"]) el.addEventListener(over, hide);
  };
}
