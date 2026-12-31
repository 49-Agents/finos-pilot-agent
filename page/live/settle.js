// A block that is already seen can have to stand elsewhere when more of the text comes. Their chat gives a plain
// paragraph a margin and one with a chip or bold words none, so a paragraph loses it when its first citation comes;
// one line alone has none and gets it with the second one. Such a block does not jump there, it goes there. This
// also happens in the moment in which their message takes the place of ours. So the way is a rule in a sheet of our
// own, for the place of a block in a message, theirs or ours, and no element is touched for it.

import { ease, ms, reduced } from "../core/motion.js";

/** Less than this nobody sees. */
const LEAST_PX = 0.25;

const sheet = new CSSStyleSheet();
document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet];
let over = 0;

const isInline = (el) => getComputedStyle(el).display.startsWith("inline");
/** Do the blocks of this text stand in one plain element more? A paragraph is such an element too, with words in it. */
const isWrapped = ({ firstChild: el }) => el?.localName === "div" && !el.attributes.length
  && el.firstChild?.nodeType === Node.ELEMENT_NODE && !isInline(el.firstChild);

/** Where the blocks of a text stand, from its top. One line without a block of its own stands at the top. */
export function places(prose) {
  const { top } = prose.getBoundingClientRect();
  const blocks = isWrapped(prose) ? [...prose.firstChild.children] : [prose.firstElementChild];
  if (!blocks[0] || prose.firstChild.nodeType !== Node.ELEMENT_NODE || isInline(blocks[0])) return [0];
  return blocks.map((el) => el.getBoundingClientRect().top - top);
}

/** The blocks of a text go to where they stand now from where they stood: `before`, see places(). `path` is a
    selector of the text's element. */
export function settle(prose, path, before) {
  clearTimeout(over);
  // Without a rule a block is where it belongs, also one that was still on its way.
  sheet.replaceSync("");
  if (reduced() || document.hidden) return;
  const now = places(prose);
  const off = before.map((y, i) => (now[i] === undefined ? 0 : y - now[i]));
  if (off.every((px) => Math.abs(px) < LEAST_PX)) return;
  const block = (i) => `${path} ${isWrapped(prose) ? "> div " : ""}> :nth-child(${i + 1})`;
  const rules = (how) => off.map((px, i) => (Math.abs(px) < LEAST_PX ? "" : `${block(i)} { ${how(px)} }`)).join("\n");
  // On its way the last block can stand below the end of the text, which must not get a scroll bar for that.
  const calm = `${path} { overflow-y: hidden; }\n`;
  sheet.replaceSync(calm + rules((px) => `translate: 0 ${px}px; transition: none;`));
  places(prose);
  sheet.replaceSync(calm + rules(() => `translate: 0 0; transition: translate ${ms.card}ms ${ease.enter};`));
  over = setTimeout(() => sheet.replaceSync(""), ms.card + 80);
}
