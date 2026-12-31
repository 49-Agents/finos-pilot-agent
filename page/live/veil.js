// The last words of an answer often come together with its end, and then all of the text must stand at
// once, for their message is drawn with all of it. So that these words flow in like all the others,
// they are hidden for a moment with a text highlight: it colours text and changes no element, so it
// can go over from our message to theirs.

import { reduced } from "../core/motion.js";

const NAME = "oa-live-rest";
export const css = `::highlight(${NAME}) { color: transparent; }`;

let el = null;
/** How many signs of the text are seen. */
let seen = 0;

/** The text nodes of an element, in order. */
export function texts(within) {
  const walker = document.createTreeWalker(within, NodeFilter.SHOW_TEXT);
  const list = [];
  while (walker.nextNode()) list.push(walker.currentNode);
  return list;
}

/** The place in an element after so many signs of its text: [node, offset]. */
export function placeOf(within, offset) {
  for (const node of texts(within)) {
    if (offset <= node.length) return [node, offset];
    offset -= node.length;
  }
  return [within, within.childNodes.length];
}

// Highlights hide letters only. Hide the decoration that goes with the first letter too,
// using paths in our own sheet. Their elements and the space they occupy stay untouched.
const sheet = new CSSStyleSheet();
document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet];
let marks = [];
let hidden = 0;

function decorations(path) {
  const first = new Map();
  let offset = 0;
  for (const node of texts(el)) {
    const word = node.data.search(/\S/);
    if (word >= 0) {
      for (let up = node.parentElement; up && up !== el && !first.has(up); up = up.parentElement) {
        first.set(up, offset + word);
      }
    }
    offset += node.length;
  }
  const selector = (node) => {
    const steps = [];
    for (; node !== el; node = node.parentElement) {
      const index = Array.prototype.indexOf.call(node.parentElement.children, node);
      steps.unshift(`:nth-child(${index + 1})`);
    }
    return [path, ...steps].join(" > ");
  };
  marks = [];
  for (const node of el.querySelectorAll("a[data-state], li, tr, blockquote, pre, table")) {
    const table = node.localName === "table";
    const block = table ? node.parentElement.parentElement : node;
    const rule = selector(block);
    marks.push({ start: first.get(node), rule });
    if (table) {
      // Clip off the rows below the first unseen one, including the table frame and copy button.
      const top = block.getBoundingClientRect().top;
      for (const row of node.rows) {
        marks.push({ start: first.get(row), rule, edge: row.getBoundingClientRect().top - top });
      }
    }
  }
  hidden = -1;
}

function hideMarks() {
  const pending = marks.filter(({ start }) => start >= seen);
  if (hidden === pending.length) return;
  hidden = pending.length;
  const rules = new Map();
  for (const { rule, edge } of pending) {
    if (rules.has(rule)) continue;
    const how = edge === undefined ? "visibility: hidden" : `clip-path: inset(0 0 calc(100% - ${edge}px) 0)`;
    rules.set(rule, `${rule} { ${how}; }`);
  }
  sheet.replaceSync([...rules.values()].join("\n"));
}

function paint() {
  hideMarks();
  const range = document.createRange();
  range.selectNodeContents(el);
  range.setStart(...placeOf(el, seen));
  CSS.highlights.set(NAME, new Highlight(range));
}

export function lift() {
  if (el) CSS.highlights.delete(NAME);
  if (hidden) sheet.replaceSync("");
  hidden = 0;
  marks = [];
  el = null;
}

/** Hides the text of an element from `from` on. */
export function veil(within, from, path) {
  lift();
  if (!globalThis.Highlight || !CSS.highlights || reduced() || document.hidden || from >= within.textContent.length) return;
  el = within;
  seen = Math.floor(from);
  decorations(path);
  paint();
}

/** The same text is in another element now. */
export function veilOn(within, path) {
  if (!el) return;
  if (within.textContent === el.textContent) {
    el = within;
    decorations(path);
    paint();
  } else lift();
}

/** Shows more of it; true while there is more to show. `pace` says how many signs, from the rest. */
export function lifting(pace) {
  if (!el) return false;
  const rest = el.textContent.length - seen;
  seen = Math.ceil(seen + pace(rest));
  if (!el.isConnected || rest <= 0) {
    lift();
    return false;
  }
  // Whole words only.
  const text = el.textContent;
  while (seen < text.length && /\S/.test(text[seen])) seen += 1;
  if (seen >= text.length) { lift(); return false; }
  paint();
  return true;
}
