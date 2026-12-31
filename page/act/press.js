// The hands: presses a control and types into a field the way a user would, so that their app does
// what it does for a user. Nobody calls this without never.js, classify.js and, where it is needed, a yes.

import { CommandError } from "../core/errors.js";
import { motion } from "../core/motion.js";
import { root } from "../core/root.js";
import { h } from "../core/ui.js";
import { controls, kindOf, label, names, openLayer, tidy } from "../lead/elements.js";
import { shown } from "../lead/view.js";

export const css = `
.tap { position: fixed; z-index: -1; width: 28px; height: 28px; margin: -14px 0 0 -14px; border-radius: 50%;
  border: 2px solid var(--oa-brand); background: color-mix(in srgb, var(--oa-brand) 30%, transparent); pointer-events: none; opacity: 0; }
`;

const DOWN_MS = 70;
const wait = (ms) => new Promise((done) => setTimeout(done, ms));

const middle = (el) => {
  const { x, y, width, height } = shown(el) ?? el.getBoundingClientRect();
  return { x: x + width / 2, y: y + height / 2 };
};

/** A small ring that spreads where the press lands, so the user sees that something was pressed. */
function tap({ x, y }) {
  const ring = h("div", { class: "tap", style: `left:${x}px;top:${y}px` });
  root.high.append(ring);
  motion.play(ring, [{ opacity: 0.9, transform: "scale(.35)" }, { opacity: 0, transform: "scale(1.6)" }], { duration: motion.ms.ring * 1.6 })
    .then(() => ring.remove());
}

/** One press with the main mouse button. Their menus and lists open on pointerdown, their tabs on
    mousedown, everything else on click: a real press has all of them, in this order. */
export async function press(el) {
  const at = middle(el);
  tap(at);
  const common = { bubbles: true, cancelable: true, composed: true, view: window, clientX: at.x, clientY: at.y, button: 0 };
  const pointer = { ...common, pointerId: 1, pointerType: "mouse", isPrimary: true };
  el.dispatchEvent(new PointerEvent("pointerdown", { ...pointer, buttons: 1 }));
  const goesOn = el.dispatchEvent(new MouseEvent("mousedown", { ...common, buttons: 1, detail: 1 }));
  if (goesOn) el.focus?.({ preventScroll: true });
  await wait(DOWN_MS);
  if (!el.isConnected) return;
  el.dispatchEvent(new PointerEvent("pointerup", { ...pointer, buttons: 0 }));
  el.dispatchEvent(new MouseEvent("mouseup", { ...common, buttons: 0, detail: 1 }));
  if (el.isConnected) el.click();
}

// ---- fields ------------------------------------------------------------------------------------

const CHECKED = "input[type=checkbox], [role=checkbox], [role=switch]";
const ON = /^(on|true|yes|1|checked)$/i;
const OFF = /^(off|false|no|0|unchecked)$/i;
const isOn = (el) => (el.getAttribute("aria-checked") ?? String(el.checked)) === "true";
const isText = (el) => el.tagName === "INPUT" || el.tagName === "TEXTAREA";
const isChooser = (el) => el.getAttribute("role") === "combobox" && !isText(el);

/** Can something be put into this control? */
export const isField = (el) => kindOf(el) === "field" || el.tagName === "SELECT" || el.matches(CHECKED) || isChooser(el) || isText(el);

/** What is in a field now, as the user reads it. */
export function content(el) {
  if (el.matches(CHECKED)) return isOn(el) ? "on" : "off";
  if (el.tagName === "SELECT") return tidy(el.selectedOptions[0]?.text);
  if (isText(el)) return el.value;
  return tidy(el.innerText);
}

const same = (a, b) => tidy(a).toLowerCase() === tidy(b).toLowerCase();
/** Their lists carry a hidden <select> in a form, a step or two away from the button that opens them. */
function hiddenList(el) {
  for (let up = el.parentElement, i = 0; up && i < 3; up = up.parentElement, i += 1) {
    if (up.querySelectorAll("[role=combobox]").length > 1) return null;
    const list = up.querySelector("select[aria-hidden]");
    if (list) return list;
  }
  return null;
}
/** The choices of a list that are known without opening it, or null. */
function choices(el) {
  const list = el.tagName === "SELECT" ? el : isChooser(el) ? hiddenList(el) : null;
  return list ? [...list.options].filter((option) => !option.disabled) : null;
}
const noChoice = (el, value, offers) => new CommandError("not_found", `"${label(el)}" does not offer "${value}".`, offers.filter(Boolean));

/** Says before anybody is asked whether a value can go into a field; throws `bad_args` or `not_found`. */
export function check(el, value) {
  const name = label(el);
  if (el.matches(CHECKED)) {
    if (!ON.test(value) && !OFF.test(value)) throw new CommandError("bad_args", `"${name}" is a switch: the value is "on" or "off".`);
    return;
  }
  const offers = choices(el);
  if (offers?.length && !offers.some((option) => same(option.text, value) || same(option.value, value))) {
    throw noChoice(el, value, offers.map((option) => option.text));
  }
  if (!isText(el)) return;
  if (el.maxLength >= 0 && value.length > el.maxLength) {
    throw new CommandError("bad_args", `"${name}" takes at most ${el.maxLength} characters.`);
  }
  if (el.tagName === "INPUT" && value) {
    // A date or number field answers with nothing when a text is no date or number.
    const twin = document.createElement("input");
    twin.type = el.type;
    twin.value = value;
    if (!twin.value) throw new CommandError("bad_args", `"${name}" is a ${el.type} field and does not take "${value}".`);
  }
}

function write(el, value) {
  const { set } = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value");
  // Past the setter React has put on the element, so that it sees a change.
  set.call(el, value);
  el.dispatchEvent(new InputEvent("input", { bubbles: true, composed: true, inputType: "insertText", data: value }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
}

async function choose(el, value, signal) {
  if (el.getAttribute("aria-expanded") !== "true") await press(el);
  let options = [];
  for (const end = performance.now() + 2500; performance.now() < end; await wait(60)) {
    signal?.throwIfAborted();
    const list = openLayer()?.el;
    options = list && !list.contains(el) ? controls(list).filter((each) => kindOf(each) === "option") : [];
    const right = options.find((option) => names(option).some((name) => same(name, value)));
    if (right) {
      await press(right);
      // While their list fades out, everything else on the page is still switched off.
      for (const until = performance.now() + 1500; performance.now() < until && (list.isConnected || el.closest("[aria-hidden=true]"));) await wait(40);
      return;
    }
    if (options.length) break;
  }
  document.activeElement?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", code: "Escape", keyCode: 27, bubbles: true, cancelable: true }));
  throw noChoice(el, value, options.map(label));
}

/** Puts a value into a field. */
export async function put(el, value, signal) {
  if (el.matches(CHECKED)) {
    if (isOn(el) !== ON.test(value)) await press(el);
    return;
  }
  if (el.tagName === "SELECT") {
    const option = [...el.options].find((each) => same(each.text, value) || same(each.value, value));
    if (!option) throw noChoice(el, value, [...el.options].map((each) => each.text));
    write(el, option.value);
    return;
  }
  if (isChooser(el)) {
    await choose(el, value, signal);
    return;
  }
  el.focus({ preventScroll: true });
  if (isText(el)) {
    write(el, value);
    return;
  }
  const all = document.createRange();
  all.selectNodeContents(el);
  const selection = window.getSelection();
  selection.removeAllRanges();
  selection.addRange(all);
  document.execCommand("insertText", false, value);
}
