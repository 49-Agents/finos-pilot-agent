// What a deed does to the workspace, judged by the page from the real control (protocol section 5):
//   none    it only shows something
//   change  it stores something, or may
//   delete  it takes something away
// Whatever is not known to be harmless is a change.

import { here, inside } from "../core/router.js";
import { find, openers, tabBar } from "../core/selectors.js";
import { kindOf, names, openLayer, short, texts, textOf, tidy, visible } from "../lead/elements.js";

const DELETES = new RegExp(`\\b(${[
  "delet(e|es|ed|ing|ion)", "remov(e|es|ed|ing|al)", "revok(e|es|ed|ing)", "reset(s|ting)?", "disconnect(s|ed|ing)?",
  "discard(s|ed|ing)?", "sign(ing)?[ -]?out", "log(ging)?[ -]?(out|off)", "clear(ing)? all",
  "eras(e|es|ing)", "destroy(s|ing)?", "wip(e|es|ing)", "purg(e|es|ing)", "uninstall(s|ing)?", "unlink(s|ing)?", "trash",
].join("|")})\\b`, "i");
const CLOSES = /^(close|cancel)$/i;
const SEARCHES = /^(search|filter|find)\b(?!.*\b(name|title|description)\b)/i;
const TURNS_PAGES = /^((go to )?(next|previous|prev|first|last) page|(go to )?page \d+|(load|show) more|show less)$/i;
const IN_PAGER = /^(next|previous|prev|first|last|\d+)$/i;

const saysDelete = (words) => words.some((each) => DELETES.test(each));

/** The dialog an element is in: { el, title }, or null. */
export function dialogOf(el) {
  const layer = openLayer();
  if (layer?.kind === "dialog" && layer.el.contains(el)) return layer;
  const own = el.closest('[role="dialog"], [role="alertdialog"], dialog');
  if (!own) return null;
  const title = [...own.querySelectorAll("h1, h2, h3")].find(visible) ?? [...texts(own)][0];
  return { el: own, title: title ? short(textOf(title), 60) : "" };
}

/** A link to a page of this workspace. Not one that is a button in truth ("#") or saves a file. */
function toPage(el) {
  if (el.tagName !== "A" || !el.hasAttribute("href") || el.hasAttribute("download")) return false;
  const url = new URL(el.href, window.location.href);
  return url.origin === window.location.origin && inside(url.pathname) && !tidy(el.getAttribute("href")).startsWith("#");
}

/** What the user has named themselves says nothing about what a press does: a dashboard may be
    called "Reset plan". These places only ever open what they name. */
const onlyOpens = (el) => el.getAttribute("role") === "tab" || (tabBar() && el.parentElement === tabBar())
  || (toPage(el) && Boolean(find("sidebar.nav")?.contains(el)));

/** One of the buttons that are known to open a dialog of theirs and do nothing else. */
export const isOpener = (el) => {
  const page = here().name;
  const own = names(el).map((name) => name.toLowerCase());
  return openers.some((each) => each.page === page && own.includes(each.label.toLowerCase()));
};

const isPager = (el, own) => own.some((name) => TURNS_PAGES.test(name))
  || (own.some((name) => IN_PAGER.test(name)) && Boolean(el.closest('[aria-label*="paginat" i], [aria-label*="pager" i]')));

/** The class of a press on this control. */
export function classOfPress(el) {
  if (onlyOpens(el)) return "none";
  const own = names(el);
  if (own.some((name) => CLOSES.test(name)) && !saysDelete(own)) return "none";
  if (saysDelete([...own, dialogOf(el)?.title ?? ""])) return "delete";
  const popup = el.getAttribute("aria-haspopup");
  const unfolds = el.tagName === "SUMMARY" || el.hasAttribute("aria-expanded") || (popup !== null && popup !== "false");
  return unfolds || toPage(el) || isPager(el, own) || isOpener(el) ? "none" : "change";
}

/** The class of typing into this field, or choosing in it. */
export function classOfTyping(el) {
  const own = names(el);
  if (saysDelete([...own, dialogOf(el)?.title ?? ""])) return "delete";
  if (kindOf(el) !== "field") return "change";
  const searches = el.type === "search" || el.getAttribute("role") === "searchbox" || own.some((name) => SEARCHES.test(name));
  return searches ? "none" : "change";
}

const WEIGHT = ["none", "change", "delete"];
/** The class of several things done as one deed. */
export const heaviest = (classes) => WEIGHT[Math.max(0, ...classes.map((each) => WEIGHT.indexOf(each)))];
