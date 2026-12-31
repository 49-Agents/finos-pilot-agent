// Closes their dialog or menu that is open on top, the way the user would: Escape.

import { CommandError } from "../core/errors.js";
import { settle } from "../core/settle.js";
import { openLayer } from "./elements.js";

export async function dismiss(_, { signal } = {}) {
  const layer = openLayer();
  if (!layer) return { closed: "nothing" };
  const { el, kind, title } = layer;
  const inside = el.contains(document.activeElement) ? document.activeElement : el;
  inside.dispatchEvent(new KeyboardEvent("keydown", {
    key: "Escape", code: "Escape", keyCode: 27, bubbles: true, cancelable: true, composed: true,
  }));
  await settle({ first: 300, max: 3000, signal });
  if (openLayer()?.el === el) {
    throw new CommandError("blocked", `The ${kind}${title ? ` "${title}"` : ""} does not close with Escape. Ask the user to close it.`);
  }
  return { closed: kind };
}
