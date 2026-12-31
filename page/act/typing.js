// Is the user in the middle of writing something? Then a card does not take the keyboard from them, and
// a key that was meant for their text does not press a button of ours.

import { root } from "../core/root.js";
import { find } from "../core/selectors.js";

const NO_TEXT = new Set(["Tab", "Escape", "Shift", "Control", "Alt", "Meta", "CapsLock", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"]);
let last = -Infinity;

const isPress = ({ key, repeat, target }) => !repeat && (key === "Enter" || key === " ")
  && target instanceof HTMLButtonElement && (root.high.contains(target) || root.low.contains(target));

export function watchTyping() {
  window.addEventListener("keydown", (event) => {
    if (!event.isTrusted || NO_TEXT.has(event.key) || event.ctrlKey || event.metaKey) return;
    // One Enter or Space on a button of ours is a press. One held down since before is not.
    if (!isPress({ key: event.key, repeat: event.repeat, target: event.composedPath()[0] })) last = performance.now();
  }, { capture: true, passive: true });
}

/** Did the user write within the last `ms`? */
export const typedWithin = (ms) => performance.now() - last < ms;

/** Is the user in the middle of a text? Who has just sent a question is not: their chat's input is empty. */
export function writing(ms) {
  const input = find("chat.input");
  return typedWithin(ms) && !(input && document.activeElement === input && input.value === "");
}
