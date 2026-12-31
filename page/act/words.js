// A deed in plain words, made from the real control and never from what the model says about it. The
// same words tell after the yes whether the control is still the one the user has agreed to.

import { controlOf, controls, kindOf, label, openLayer, surrounding, textOf, texts, short } from "../lead/elements.js";
import { cards, nameOf } from "../lead/widgets.js";
import { dialogOf } from "./classify.js";

/** A name inside a sentence with **bold** parts must not bring stars of its own. */
const plain = (text) => text.replaceAll("**", "");
export const bold = (text) => `**${plain(text)}**`;
const quoted = (text) => `“${plain(text)}”`;

const isOn = (el) => (el.getAttribute("aria-checked") ?? String(el.checked)) === "true";
const CHECKED = "input[type=checkbox], [role=checkbox], [role=switch], [role=menuitemcheckbox]";

function verb(el) {
  if (el.matches(CHECKED)) return isOn(el) ? "Turn off" : "Turn on";
  const kind = kindOf(el);
  if (kind === "option") return "Choose";
  return kind === "link" || kind === "tab" ? "Open" : "Press";
}

const MOST_IN_A_ROW = 8;
/** What the control belongs to when the page has several like it: the row, card or widget it is in.
    "Disconnect" alone does not say what will be disconnected. */
function owner(el) {
  const widget = cards().find((card) => card.contains(el));
  if (widget) return nameOf(widget) ?? "";
  const own = label(el);
  const scope = openLayer()?.el;
  const around = scope?.contains(el) ? scope : document.body;
  const all = controls(around);
  const twins = all.filter((each) => label(each) === own);
  if (twins.length > 1) return surrounding(el, twins);
  // Alone of its name: the first words of the row or card, as long as it is one.
  for (let up = el.parentElement; up && up !== around; up = up.parentElement) {
    if (all.filter((each) => up.contains(each)).length > MOST_IN_A_ROW) return "";
    for (const each of texts(up)) {
      if (!el.contains(each) && !controlOf(each)) return short(textOf(each), 40);
    }
  }
  return "";
}

/** "Press **Add** in “Connect backend”". Which one it is comes from the page itself. */
export function sentence(el) {
  const name = label(el) || "this";
  const dialog = dialogOf(el)?.title;
  const of = dialog ? "" : owner(el);
  const where = dialog && dialog !== name ? ` in ${quoted(dialog)}` : of && of !== name ? ` for ${quoted(of)}` : "";
  return `${verb(el)} ${bold(name)}${where}`;
}

/** Where a form stands: " in “Connect backend”", or "". */
export function place(el) {
  const dialog = dialogOf(el)?.title;
  return dialog ? ` in ${quoted(dialog)}` : "";
}
