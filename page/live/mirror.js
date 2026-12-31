// The one message of ours in their list: the answer so far, as their app will draw it. Knows how to
// show a piece of the answer, to let it grow, and to give its place to their message.

import { play, reduced } from "../core/motion.js";
import { read } from "./markdown.js";
import { AFTER_STEPS, GROUP, cut, patch, pathOf, shell, sizeOf } from "./render.js";
import { following, putAt } from "./follow.js";
import { places, settle } from "./settle.js";
import { lifting, placeOf, veil, veilOn } from "./veil.js";

/** What has come but is not shown yet is shown within about this time, at least at the slowest pace
    (signs per ms). The server sends whole sentences; so they flow in and do not drop in. */
const CATCH_UP_MS = 220;
const SLOWEST = 0.06;
const pace = (passed) => (rest) => Math.max(rest * (passed / CATCH_UP_MS), passed * SLOWEST);
const FADE_MS = 160;

let ours = null;
/** The piece of the answer in our message, see newPiece(). */
let piece = null;
/** What our message holds now: the tree that was drawn last. */
let drawn = [];
/** Where the text stood when it was complete, in the window. */
let stood = null;

/** A stretch of the answer that their app draws as one message. shown: how much of it is seen. */
export const newPiece = (text = "", parts = new Map()) =>
  ({ text, parts, closed: false, shown: 0, tree: [], size: 0, known: null, rests: 0 });

const isKnown = (each) => each.known === `${each.closed} ${each.text.length}`;

/** Reads the text when there is more of it. A long one takes a while, so it is read less often: at most
    a fifth of the time goes into it. */
function understand(each) {
  const start = performance.now();
  if (isKnown(each) || (!each.closed && start < each.rests)) return;
  each.known = `${each.closed} ${each.text.length}`;
  each.tree = read(each.text, { open: !each.closed });
  each.size = sizeOf(each.tree);
  const end = performance.now();
  each.rests = end + 4 * (end - start);
}

/** How much there is to see of this piece. */
export const extent = (each) => {
  understand(each);
  return each.size;
};
export const shows = (each) => Boolean(ours?.node.isConnected) && piece === each;
export const isOurs = (el) => el === ours?.node;

function draw() {
  understand(piece);
  const next = piece.shown >= piece.size ? piece.tree : cut(piece.tree, piece.shown);
  if (next === drawn) return;
  const before = drawn.length ? places(ours.prose) : [];
  const replaced = patch(ours.prose, drawn, next, piece.parts);
  drawn = next;
  if (replaced) settle(ours.prose, pathOf(ours.node), before);
}

/** Shows a piece behind `after`, the last group of their list. steps: that group holds step rows. */
export function show(next, { after, steps, name }) {
  ours ??= shell();
  const { node } = ours;
  if (piece !== next) {
    if (!next.goesOn) {
      ours.prose.replaceChildren();
      drawn = [];
    }
    piece = next;
    stood = null;
  }
  ours.name.textContent = name;
  // Theirs has no name line under step rows, and moves up to them.
  ours.name.style.display = steps ? "none" : "";
  node.className = steps ? `${GROUP} ${AFTER_STEPS}` : GROUP;
  node.dataset.oaAnswer = "";
  if (after.nextSibling !== node) {
    const isNew = !node.isConnected && piece.shown === 0;
    after.after(node);
    if (isNew) play(node, [{ opacity: 0 }, { opacity: 1 }], { duration: FADE_MS });
  }
  draw();
}

/** Lets the text grow for the time that has passed; true while there is more to show. */
export function grow(passed) {
  const more = pace(passed);
  if (lifting(more)) return true;
  if (!ours?.node.isConnected) return false;
  understand(piece);
  const rest = piece.size - piece.shown;
  if (rest > 0) piece.shown += reduced() ? rest : more(rest);
  draw();
  return piece.shown < piece.size || !isKnown(piece);
}

/** The piece is complete: all of it is shown, exactly as their message will show it. */
export function finish() {
  piece.shown = Infinity;
  let seen = ours.prose.textContent.length;
  for (const row of ours.prose.querySelectorAll("[data-oa-folded]")) seen -= row.textContent.length;
  draw();
  veil(ours.prose, seen, pathOf(ours.node));
  stood = 0;
  noteWhere();
}

/** Keeps in mind where the complete text stands: their app may scroll before we hear of its message. */
export const noteWhere = () => { if (stood !== null) stood = ours.prose.getBoundingClientRect().top; };

export function away() { ours?.node.remove(); }

/** Fades out where it stands. */
export async function leave() {
  if (!ours) return;
  const { node } = ours;
  const gone = piece;
  if (node.isConnected) await play(node, [{ opacity: 1 }, { opacity: 0 }], { duration: FADE_MS });
  if (piece === gone) node.remove();
}

/** Their message is in the list: it takes the place of ours, in the same task, so before the browser
    draws again. `theirs` is the element with its text, `group` the whole message. */
export function giveWayTo(theirs, group) {
  const top = following() && stood !== null ? stood : ours.prose.getBoundingClientRect().top;
  const selected = selection(ours.prose);
  const blocks = places(ours.prose);
  ours.node.remove();
  stood = null;
  veilOn(theirs, pathOf(group));
  settle(theirs, pathOf(group), blocks);
  putAt(theirs, top);
  if (selected) select(theirs, selected);
}

// ---- what the user has selected in the text goes over to their message

/** { text, anchor, focus } as places in the element's text, or null. */
function selection(el) {
  const now = document.getSelection();
  if (!now || now.isCollapsed || !el.contains(now.anchorNode) || !el.contains(now.focusNode)) return null;
  const place = (node, offset) => {
    const range = document.createRange();
    range.setStart(el, 0);
    range.setEnd(node, offset);
    return range.toString().length;
  };
  return {
    text: el.textContent,
    anchor: place(now.anchorNode, now.anchorOffset),
    focus: place(now.focusNode, now.focusOffset),
  };
}

function select(el, { text, anchor, focus }) {
  if (el.textContent !== text) return;
  document.getSelection().setBaseAndExtent(...placeOf(el, anchor), ...placeOf(el, focus));
}
