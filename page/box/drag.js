// A press that becomes a drag. The press itself stays what it was, a click on whatever is there,
// until the pointer has moved a little; from then on nothing below gets a press or a click any more.

const SLOP_PX = { mouse: 4, pen: 6, touch: 10 };

const CSS = `
.shield { position: fixed; inset: 0; pointer-events: auto; touch-action: none; cursor: grabbing; }`;

/** Watches for drags. Each of `sources` is asked at a press: (event) => null, or what to do with it:
      cursor              while it is dragged
      begin()             it moves for the first time
      move(dx, dy)        in px from the press
      drop(dx, dy)        let go
      cancel()            Escape, or the browser took the pointer away */
export function watchDrags({ root, ui }, sources) {
  root.styles(CSS, "low");
  // Over the whole window while dragging: gives the cursor, and takes the pointer before the frames of
  // widgets, which would swallow it.
  const shield = ui.h("div", { class: "shield" });
  let drag = null;
  let swallowClick = false;

  const finish = (how, event) => {
    const { id, handler, moving, x, y } = drag;
    drag = null;
    if (!moving) return;
    if (shield.hasPointerCapture(id)) shield.releasePointerCapture(id);
    shield.remove();
    // The browser still sends the click of this press.
    swallowClick = true;
    setTimeout(() => { swallowClick = false; }, 60);
    if (how === "drop") handler.drop(event.clientX - x, event.clientY - y);
    else handler.cancel();
  };

  const listen = (type, fn) => window.addEventListener(type, fn, true);
  listen("pointerdown", (event) => {
    if (drag || !event.isPrimary || event.button !== 0) return;
    for (const source of sources) {
      const handler = source(event);
      if (!handler) continue;
      drag = { id: event.pointerId, handler, moving: false, x: event.clientX, y: event.clientY };
      return;
    }
  });
  listen("pointermove", (event) => {
    if (!drag || event.pointerId !== drag.id) return;
    if (event.buttons === 0) { finish("drop", event); return; }
    const [dx, dy] = [event.clientX - drag.x, event.clientY - drag.y];
    if (!drag.moving) {
      if (Math.hypot(dx, dy) < (SLOP_PX[event.pointerType] ?? SLOP_PX.mouse)) return;
      drag.moving = true;
      shield.style.cursor = drag.handler.cursor ?? "";
      root.low.append(shield);
      shield.setPointerCapture(drag.id);
      window.getSelection()?.removeAllRanges();
      drag.handler.begin();
    }
    drag.handler.move(dx, dy);
  });
  listen("pointerup", (event) => { if (event.pointerId === drag?.id) finish("drop", event); });
  listen("pointercancel", (event) => { if (event.pointerId === drag?.id) finish("cancel"); });
  listen("keydown", (event) => {
    if (event.key !== "Escape" || !drag?.moving) return;
    event.stopImmediatePropagation();
    event.preventDefault();
    finish("cancel");
  });
  listen("click", (event) => {
    if (!swallowClick) return;
    swallowClick = false;
    event.stopImmediatePropagation();
    event.preventDefault();
  });

  return {
    /** Is something being dragged? */
    active: () => Boolean(drag?.moving),
  };
}
