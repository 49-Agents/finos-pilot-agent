// What an element of the page is to a reader: can it be seen, what is written on it, what kind of
// control it is, is it a secret. Only HTML and ARIA are used here; what is special to their app comes
// from core/selectors.js.

import { find, openTabName, tabBar } from "../core/selectors.js";

export const tidy = (text) => (text ?? "").replace(/\s+/g, " ").trim();
/** Cuts a text at a word, with "…". */
export function short(text, most = 80) {
  if (text.length <= most) return text;
  const cut = text.slice(0, most - 1);
  const word = cut.lastIndexOf(" ");
  return `${cut.slice(0, word > most * 0.6 ? word : cut.length).trimEnd()}…`;
}

/** Is it drawn? A text for screen readers only is 1 px large and does not count. */
export function visible(el) {
  if (!el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) return false;
  const { width, height } = el.getBoundingClientRect();
  return width > 1 && height > 1;
}
export const inChat = (el) => Boolean(find("chat.panel")?.contains(el));
/** A tooltip repeats the label of what the mouse is on. */
const inTooltip = (el) => Boolean(el.closest('[role="tooltip"], :has(> [role="tooltip"])'));

const written = (el) => tidy(el.innerText);
/** The texts an attribute like aria-labelledby names. Their dialogs carry a hidden second title under
    the same id, so all that have it are looked at. */
const named = (el, attribute) => tidy((el.getAttribute(attribute) ?? "").split(/\s+/).filter(Boolean)
  .map((id) => [...document.querySelectorAll(`[id="${CSS.escape(id)}"]`)].filter(visible).map(written).join(" "))
  .join(" "));

// ---- kinds -------------------------------------------------------------------------------------

const CONTROLS = [
  "a[href]", "button", "input:not([type=hidden])", "textarea", "select", "summary",
  '[contenteditable=""]', '[contenteditable="true"]',
  ...["button", "link", "tab", "menuitem", "menuitemcheckbox", "menuitemradio", "option", "switch",
    "checkbox", "radio", "combobox", "treeitem", "textbox", "searchbox", "spinbutton", "slider"]
    .map((role) => `[role="${role}"]`),
].join(", ");

const KINDS = {
  button: "button", link: "link", treeitem: "link", tab: "tab", combobox: "menu",
  menuitem: "option", menuitemcheckbox: "option", menuitemradio: "option", option: "option",
  switch: "option", checkbox: "option", radio: "option",
  textbox: "field", searchbox: "field", spinbutton: "field", slider: "field",
};
const PRESSED_INPUTS = new Set(["button", "submit", "reset", "image"]);
const CHOSEN_INPUTS = new Set(["checkbox", "radio"]);

/** The kind of a control, in the protocol's words: button link tab field menu option. */
export function kindOf(el) {
  if (el.parentElement && el.parentElement === tabBar()) return "tab";
  const role = el.getAttribute("role");
  if (/^(menu|listbox|true)$/.test(el.getAttribute("aria-haspopup") ?? "")) return "menu";
  if (KINDS[role]) return KINDS[role];
  if (el.isContentEditable) return "field";
  switch (el.tagName) {
    case "A": return "link";
    case "SELECT": return "menu";
    case "TEXTAREA": return "field";
    case "INPUT": return PRESSED_INPUTS.has(el.type) ? "button" : CHOSEN_INPUTS.has(el.type) ? "option" : "field";
    default: return "button";
  }
}

/** Would someone call this control a `kind`? A button that opens a menu is a button too. */
export function isKind(el, kind) {
  const own = kindOf(el);
  return own === kind
    || (kind === "button" && (el.tagName === "BUTTON" || el.getAttribute("role") === "button"))
    || (kind === "field" && (el.tagName === "SELECT" || el.getAttribute("role") === "combobox"));
}

export const controlOf = (el) => el.closest(CONTROLS);
/** The controls in `scope` that can be seen, in the order of the page. Not those of the chat. */
export const controls = (scope = document.body) => [...scope.querySelectorAll(CONTROLS)]
  .filter((el) => !inChat(el) && visible(el) && !inTooltip(el));

// ---- names -------------------------------------------------------------------------------------

/** The word nearest before a field that has no label of its own. */
function before(el) {
  for (let up = el.parentElement, i = 0; up && i < 4; up = up.parentElement, i += 1) {
    const walker = document.createTreeWalker(up, NodeFilter.SHOW_TEXT);
    let last = "";
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (!(el.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_PRECEDING)) break;
      if (/\p{L}/u.test(node.data) && visible(node.parentElement)) last = tidy(node.data);
    }
    if (last) return last;
  }
  return "";
}

/** A button with only a picture on it: the picture's own name ("refresh icon"). */
function pictured(el) {
  const use = el.querySelector("svg use");
  const id = (use?.getAttribute("href") ?? use?.getAttribute("xlink:href") ?? "").split("#")[1];
  const words = tidy((id ?? "").replace(/[-_]+/g, " ").replace(/\b(icon|ds|\d+)\b/g, ""));
  return words ? `${words} icon` : "";
}

/** Everything a control may be called, the best name first. What is written on it comes before its
    aria-label: every dashboard in their sidebar has the aria-label "dashboard". */
export function names(el) {
  const kind = kindOf(el);
  const said = [named(el, "aria-labelledby"), tidy(el.getAttribute("aria-label"))];
  const hints = [tidy(el.getAttribute("placeholder")), tidy(el.title)];
  const chooser = el.tagName === "SELECT" || el.getAttribute("role") === "combobox";
  let all;
  if (kind === "field" || chooser) {
    all = [...[...(el.labels ?? [])].map(written), ...said];
    if (!all.some(Boolean) && !(kind === "field" && hints[0])) all.push(before(el));
    all.push(...hints, chooser ? shownValue(el) : "");
  } else if (el.tagName === "INPUT") {
    all = [...[...(el.labels ?? [])].map(written), ...said, PRESSED_INPUTS.has(el.type) ? tidy(el.value) : "", ...hints];
  } else {
    all = [written(el), ...said, ...hints, tidy(el.querySelector("img[alt]")?.alt), pictured(el)];
  }
  all = all.filter(Boolean);
  // "31" in a table says nothing without the head of its column.
  if (all[0] && !/\p{L}/u.test(all[0])) {
    const column = headOf(el);
    if (column) all.unshift(`${all[0]} ${column}`);
  }
  return [...new Set(all)];
}
function headOf(el) {
  const cell = el.closest("td");
  const head = cell?.closest("table")?.tHead?.rows[0]?.cells[cell.cellIndex];
  return head ? written(head) : "";
}
export const label = (el) => short(names(el)[0] ?? "");

const shownValue = (el) => tidy(el.tagName === "SELECT" ? el.selectedOptions[0]?.text : el.innerText);

/** What tells two controls with the same label apart: the first words of the row, card or widget
    that holds only this one of them. */
export function surrounding(el, twins) {
  let own = el;
  while (own.parentElement && !twins.some((twin) => twin !== el && own.parentElement.contains(twin))) {
    own = own.parentElement;
    if (own === document.body) return "";
  }
  for (const each of texts(own)) {
    if (!el.contains(each)) return short(written(each), 40);
  }
  return "";
}

// ---- secrets -----------------------------------------------------------------------------------

const SECRET = /\b(passwords?|passwd|pwd|passphrase|passcode|secrets?|tokens?|keys?|credentials?)\b/i;
const words = (text) => (text ?? "").replace(/([a-z\d])([A-Z])/g, "$1 $2").replace(/[_\-.[\]]+/g, " ");
const calledSecret = (el) => el.type === "password" || SECRET.test(words(el.getAttribute("autocomplete")))
  || [el.name, el.id, ...names(el)].some((name) => SECRET.test(words(name)));

const REVEALS = /\b(show|hide|reveal|unmask|eye)\b/i;
const TYPED_INTO = "input:not([type=hidden]), textarea";

/** The buttons that show or hide what is in a field: they stand beside it, with no other field between, and
    are named show, hide, reveal, unmask or eye. A field with such a button is a secret whatever the browser
    calls it: after "Show password" it is a text field, and some of theirs are one from the start. */
export function revealers(field) {
  for (let up = field.parentElement, i = 0; up && i < 3; up = up.parentElement, i += 1) {
    if ([...up.querySelectorAll(TYPED_INTO)].some((each) => each !== field)) return [];
    const found = [...up.querySelectorAll("button")].filter((button) => names(button).some((name) => REVEALS.test(name)));
    if (found.length) return found;
  }
  return [];
}

/** Fields that have been password fields in this page and are something else now. */
const uncovered = new WeakSet();
new MutationObserver((changes) => {
  for (const { target, oldValue } of changes) if (/^password$/i.test(oldValue)) uncovered.add(target);
}).observe(document, { subtree: true, attributes: true, attributeFilter: ["type"], attributeOldValue: true });

/** A field whose content is never read, shown to the agent or typed for the user (protocol sections 3 and 5):
    by its name, by a button beside it that uncovers it, or because it was a password field before.
    The "Value" beside a "Key" is one too: that is where their forms take a token. */
export function secret(el) {
  if (kindOf(el) !== "field") return false;
  if (calledSecret(el) || uncovered.has(el) || revealers(el).length) return true;
  if (!names(el).some((name) => /\bvalue\b/i.test(name))) return false;
  for (let up = el.parentElement, i = 0; up && i < 5; up = up.parentElement, i += 1) {
    if ([...up.querySelectorAll("input, textarea")].some((each) => each !== el && calledSecret(each))) return true;
  }
  return false;
}

/** Never a target: secrets and file pickers. */
export const forbidden = (el) => el.type === "file" || secret(el);

/** Long mixed runs of letters and digits in a page's text are keys, not words. */
export const withoutKeys = (text) => text.replace(
  /(?<![\w/-])(?=[\w-]*\d)(?=[\w-]*[a-z])(?=[\w-]*[A-Z])[\w-]{24,}(?:\.[\w-]+)*/g, "[hidden]");

/** The state of a control in a word or two, or "". Never the content of a secret. */
export function stateOf(el) {
  if (secret(el)) return "hidden";
  const off = el.matches(":disabled, [aria-disabled='true']") ? "disabled" : "";
  const kind = kindOf(el);
  if (kind === "field") return off || (el.type === "file" ? "file" : short(withoutKeys(tidy(el.value ?? el.innerText)), 60) || "empty");
  if (off) return off;
  const checked = el.getAttribute("aria-checked") ?? (CHOSEN_INPUTS.has(el.type) ? String(el.checked) : null);
  if (checked !== null && el.getAttribute("role") !== "option") return checked === "true" ? "on" : "off";
  if (el.tagName === "SELECT" || el.getAttribute("role") === "combobox") return short(shownValue(el), 60);
  if (el.getAttribute("aria-selected") === "true" || (el.getAttribute("aria-current") ?? "false") !== "false") return "selected";
  if (el.parentElement === tabBar() && tidy(el.textContent) === openTabName()) return "selected";
  return el.getAttribute("aria-expanded") === "true" ? "open" : "";
}

// ---- texts -------------------------------------------------------------------------------------

const NO_TEXT = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "svg"]);

/** The elements in `scope` that hold words of their own and can be seen, in the order of the page. */
export function* texts(scope = document.body, wanted = () => true) {
  const chat = find("chat.panel");
  const walker = document.createTreeWalker(scope, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, (node) => {
    if (node.nodeType === Node.TEXT_NODE) return tidy(node.data) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP;
    return node === chat || NO_TEXT.has(node.tagName) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_SKIP;
  });
  let last = null;
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const el = node.parentElement;
    if (el === last) continue;
    last = el;
    if (wanted(el) && visible(el) && !inTooltip(el)) yield el;
  }
}
export const textOf = written;

/** Is this text a heading? Their page titles are plain boxes, so size and weight count too. */
export function isHeading(el) {
  if (el.closest("h1, h2, h3, h4, h5, h6, [role='heading']")) return true;
  const { fontSize, fontWeight } = getComputedStyle(el);
  return Number.parseFloat(fontSize) >= 15.5 && Number(fontWeight) >= 600 && !controlOf(el);
}

/** What a text stands for: the name of a table row means the row, anything else itself. */
export function meant(el) {
  const row = el.closest("tr, [role='row']");
  if (!row || el.closest("th, thead, [role='columnheader']")) return el;
  const [first] = texts(row);
  return first && (first === el || first.contains(el)) ? row : el;
}

// ---- layers ------------------------------------------------------------------------------------

/** Their dialog or menu that is open on top: { el, kind: "dialog" | "menu", title }, or null. */
export function openLayer() {
  const el = [...document.querySelectorAll(
    '[role="dialog"], [role="alertdialog"], dialog[open], [role="menu"], [role="listbox"]')]
    .filter((each) => each.dataset.state !== "closed" && !find("page.workarea")?.contains(each)
      && !find("sidebar.nav")?.contains(each) && !inChat(each) && visible(each)).at(-1);
  if (!el) return null;
  const kind = /^(menu|listbox)$/.test(el.getAttribute("role")) ? "menu" : "dialog";
  let title = named(el, "aria-labelledby") || tidy(el.getAttribute("aria-label"));
  if (!title && kind === "dialog") title = [...texts(el)].map(written)[0] ?? "";
  return { el, kind, title: short(title, 60) };
}
