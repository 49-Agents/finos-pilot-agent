// The menu of the pill.

const CSS = `
.menu {
  position: fixed; z-index: 2; min-width: 190px; max-width: 280px; padding: 5px;
  border: 1px solid var(--oa-line); border-radius: var(--oa-radius-card);
  background: var(--oa-card); box-shadow: var(--oa-shadow); pointer-events: auto;
}
.menu:focus { outline: none; }
.menu p { margin: 0; padding: 7px 10px 8px; line-height: 1.4; }
.menu button {
  display: flex; align-items: center; justify-content: space-between; gap: 18px;
  width: 100%; min-height: 32px; margin: 0; padding: 0 10px; border: 0;
  border-radius: var(--oa-radius-button); background: none; color: var(--oa-heading);
  font: inherit; font-weight: 500; text-align: start; cursor: pointer;
}
.menu button:hover, .menu button:focus { background: var(--oa-hover); outline: none; }
.menu button:focus-visible { outline: 2px solid var(--oa-focus); outline-offset: -2px; }`;

/** Returns { open(anchor, { note, items }), close(), isOpen() }.
    anchor: the pill's rect. note: a line above the items. items: [{ label, run }]. */
export function createMenu({ root, ui, place, motion, on }) {
  root.styles(CSS, "low");
  let shown = null;

  const close = () => {
    if (!shown) return;
    const { el, release } = shown;
    shown = null;
    window.removeEventListener("pointerdown", outside, true);
    release();
    // It is still seen while it fades, but it is gone for the mouse, the keyboard and a screen reader.
    el.inert = true;
    el.setAttribute("aria-hidden", "true");
    motion.leave(el).then(() => el.remove());
  };
  const outside = (event) => {
    if (!event.composedPath().some((each) => each === shown?.el || each === shown?.owner)) close();
  };
  on("route", close);

  return {
    close,
    isOpen: () => Boolean(shown),
    /** `owner` is the element whose press opens and closes the menu itself. */
    open(owner, anchor, { note, items }) {
      close();
      const buttons = items.map(({ label, run }) => ui.h("button", {
        type: "button", role: "menuitem",
        onclick: () => { close(); run(); },
      }, label));
      const el = ui.h("div", { class: "menu", role: "menu", tabindex: "-1" }, note && ui.h("p", {}, note), buttons);
      root.low.append(el);
      const spot = place(anchor, { width: el.offsetWidth, height: el.offsetHeight }, [], { gap: 8, order: ["bottom", "top", "left"] });
      el.style.left = `${spot.x}px`;
      el.style.top = `${spot.y}px`;
      const step = (by) => () => {
        const at = buttons.indexOf(root.low.activeElement);
        buttons[(at + by + buttons.length) % buttons.length].focus();
      };
      const release = ui.focusTrap(el, {
        initial: buttons[0],
        keys: {
          Escape: close, ArrowDown: step(1), ArrowUp: step(-1),
          Home: () => buttons[0].focus(), End: () => buttons.at(-1).focus(),
        },
      });
      shown = { el, owner, release };
      window.addEventListener("pointerdown", outside, true);
      motion.enter(el);
    },
  };
}
