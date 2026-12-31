// The answers that are being written, and the change from our text to their message.
//
// Their app collects the text unseen and draws it as a message at certain moments (`commit`). So an
// answer is a list of pieces, one for each message to come. Which of them their app has drawn is
// counted in their list; that also holds after the list was away, or built anew. When a message
// comes, ours goes in the same task: an observer hears of it before the browser draws.

import { afterLooks } from "../core/time.js";
import { config } from "../core/config.js";
import { chatHasQuestion, chatLoading, find, findAll, lastQuestion } from "../core/selectors.js";
import * as cut from "./cut.js";
import * as follow from "./follow.js";
import * as mirror from "./mirror.js";
import { newPiece } from "./mirror.js";
import { addArtifact, addCites } from "./parts.js";
import { isAnswerText } from "./render.js";

/** An ended piece whose message never comes goes after this time. */
const PATIENCE_MS = 2000;
/** Their dots stay away a little longer than ours at the end, so that ours turn into their buttons. */
const DOTS_MS = 300;

/** Answers by the id of their chat:
      pieces, at    what their app has not drawn yet begins with pieces[at]
      before        how many messages their list had before this answer, null until the list was seen
      mark          by what its chat is known again, see markOf()
      over          how it ended, null while it runs
      kept          { at, piece } from before a reload; shown until the new stream has caught up
      waits         only a kept text, no stream yet
      follows       did the list follow the answer when its chat was left?
      groups        how many groups their list had when the user pressed Stop */
const answers = new Map();
/** Their message list belongs to one chat as long as it is the same element. */
const chats = new WeakMap();

let box = null;
let list = null;
/** The answer in our message. */
let onStage = null;
/** Called with what is wrong when their page does not look as we expect. */
let complain = () => {};
export const onTrouble = (tell) => { complain = tell; };

// ---- which chat is this?

/** The question, how many there are, and the chat's title. */
const markOf = () => ({
  question: lastQuestion(),
  count: findAll("chat.question").length,
  title: find("chat.header")?.innerText.trim().split("\n")[0] ?? "",
});
/** The title can change while an answer runs, so it only decides between chats with the same question. */
const sameChat = (a, b) => a.question === b.question && a.count === b.count;

/** The answer that belongs to the open chat, or null. */
function answerHere() {
  if (chats.has(box)) return answers.get(chats.get(box)) ?? null;
  const here = markOf();
  if (!here.question) return null;
  const running = chatLoading();
  const candidates = [...answers.values()].filter((each) => !each.over && (each.waits || running));
  const same = candidates.filter(({ mark }) => mark && sameChat(mark, here));
  let found = same.length > 1 ? same.find(({ mark }) => mark.title === here.title) : same[0];
  if (!found) {
    // It has never been on the page: its question left while another chat, or none, was open.
    const unseen = candidates.filter(({ mark }) => !mark);
    if (unseen.length === 1) [found] = unseen;
  }
  if (found) chats.set(box, found.chat);
  return found ?? null;
}

// ---- their list

const isAnswer = (group) => isAnswerText(find("chat.answer", group));
const isSteps = (group) => !find("chat.question", group) && !isAnswer(group);

/** Looks at their list and brings our message into line with it. */
function look() {
  const open = find("chat.messages");
  if (open !== box) {
    if (onStage) onStage.follows = follow.following();
    onStage = null;
    box = open;
    follow.follow(box);
  }
  follow.noJump();
  wakeLast();
  list = box && (find("chat.group", box)?.parentElement ?? null);
  const answer = list && answerHere();
  if (!answer) return leaveStage();

  const groups = findAll("chat.group", box);
  const theirs = groups.filter(isAnswer);
  answer.before ??= theirs.length;
  if (!answer.mark) {
    answer.mark = markOf();
    // The question is in the list now. A continuation keeps the same answer and mark.
    if (answer.newQuestion) {
      follow.letFollow(true);
      follow.toEnd();
    }
  }
  const isBack = onStage !== answer;
  onStage = answer;
  if (isBack) follow.endOfText(false);
  let drawn = Math.min(theirs.length - answer.before, answer.pieces.length);
  // Stopped before their app had read a word: it says so in a message without text.
  if (answer.over === "stop" && groups.length > answer.groups) drawn = answer.pieces.length;
  if (drawn > answer.at) theyDrew(answer, drawn, theirs[answer.before + answer.at]);
  if (onStage !== answer) return;

  const piece = pieceNow(answer);
  if (!piece || !mirror.extent(piece)) return hide();
  if (isBack) follow.letFollow(answer.follows);
  const after = groups.at(-1);
  mirror.show(piece, { after, steps: isSteps(after), name: answer.name });
  dots(false);
  // Back in the chat: all that came meanwhile is there at once.
  if (isBack && piece.shown) { piece.shown = piece.size; mirror.grow(0); follow.toEnd(); }
  wake();
}

/** What our message shows of an answer: the oldest piece their app has not drawn. */
function pieceNow(answer) {
  const { kept, pieces, at } = answer;
  if (!kept || at > kept.at) return pieces[at];
  const again = pieces[kept.at];
  if (!again || (!again.closed && mirror.extent(again) < mirror.extent(kept.piece))) return kept.piece;
  // The stream has brought at least as much as was kept: it goes on from there.
  answer.kept = null;
  Object.assign(again, { goesOn: mirror.shows(kept.piece), shown: kept.piece.shown });
  return pieces[at];
}

/** Their list holds new messages of this answer: `drawn` in all, `message` is the first new one. */
function theyDrew(answer, drawn, message) {
  const piece = pieceNow(answer);
  // A kept text can be of a later message than the one that has come: then it stays.
  if ((!answer.kept || answer.kept.at < drawn) && piece && mirror.shows(piece)) {
    answer.kept = null;
    if (message) mirror.giveWayTo(find("chat.answer", message), message);
    else mirror.away();
  }
  answer.at = drawn;
  const last = answer.pieces.at(-1);
  // Drawn while we thought it was still growing: whatever comes now belongs to the next message.
  if (drawn === answer.pieces.length && !answer.over) { last.closed = true; answer.pieces.push(newPiece()); }
  if (answer.over) forget(answer);
  else dots(true);
  wake();
}

function hide() {
  mirror.away();
  dots(true);
}
function leaveStage() {
  onStage = null;
  hide();
}

/** Nothing more is to be done for this answer. */
function forget(answer) {
  answer.cancelWait?.();
  if (answers.get(answer.chat) === answer) answers.delete(answer.chat);
  if (onStage === answer) onStage = null;
  clearTimeout(ending);
  ending = setTimeout(() => {
    ending = 0;
    if (!onStage) dots(true);
    if (!answers.size) watch(false);
  }, DOTS_MS);
}

/** Runs for a moment after the end of an answer. */
let ending = 0;
/** Their three dots: away while ours are there. */
const dots = (theirs) => { if (!theirs || !ending) document.documentElement.toggleAttribute("data-oa-live", !theirs); };

const LATER_MS = 60;
let later = 0;
const watcher = new MutationObserver((records) => {
  const ofTheirs = (node) => !mirror.isOurs(node);
  const listChanged = ({ target, addedNodes, removedNodes }) =>
    target === list && [...addedNodes, ...removedNodes].some(ofTheirs);
  if (find("chat.messages") !== box || (list && !list.isConnected) || records.some(listChanged)) look();
  // A chat that is not known yet may show its question, or its Stop button, only now.
  else if (!onStage && box) later ||= setTimeout(() => { later = 0; look(); }, LATER_MS);
});
let watching = false;
function watch(on) {
  if (on === watching) return;
  watching = on;
  if (on) watcher.observe(document.body, { childList: true, subtree: true });
  else watcher.disconnect();
}

// ---- time

let frame = 0;
let last = 0;
function wake() {
  if (!frame) frame = requestAnimationFrame(tick);
}
/** Their app has just asked for a frame in which it jumps to the end once more. Ours comes after it. */
function wakeLast() {
  cancelAnimationFrame(frame);
  frame = 0;
  wake();
}
function tick(now) {
  frame = 0;
  const passed = last ? Math.min(now - last, 100) : 16;
  last = now;
  const growing = mirror.grow(passed);
  const moving = follow.step(passed, growing);
  mirror.noteWhere();
  if (growing || moving) wake();
  else last = 0;
}

// ---- what the stream tells

/** A question leaves for this chat, or (again) the next request of the same answer. */
export function begin(chat, again) {
  const known = answers.get(chat);
  if (again && known && !known.waits) return;
  const goesOn = known?.waits && known.mark.question === lastQuestion();
  if (known?.waits && !goesOn) mirror.away();
  answers.set(chat, {
    chat, name: find("chat.agents")?.innerText.trim() || config.name || "Agent",
    pieces: [newPiece()], at: 0, before: null, mark: null, over: null, groups: 0,
    kept: goesOn ? known.kept : null, waits: false, follows: true, newQuestion: !again && !goesOn,
  });
  if (onStage === known) onStage = null;
  clearTimeout(ending);
  ending = 0;
  const here = find("chat.messages");
  if (here && chatLoading()) chats.set(here, chat);
  watch(true);
  look();
}

/** More of the answer: `add` puts it into the piece that grows. */
function more(chat, add) {
  const answer = answers.get(chat);
  // Of a stream that began before we listened only the rest would be here: the kept text stays.
  if (!answer || answer.over || answer.waits) return;
  if (chatHasQuestion() && !find("chat.group")) return complain("their messages are not found");
  const piece = answer.pieces.at(-1);
  add(piece);
  if (onStage === answer && mirror.shows(piece)) wake();
  else look();
}
export const text = (chat, delta) => more(chat, (piece) => { piece.text += delta; });
export const cites = (chat, citations) => more(chat, (piece) => addCites(piece, citations));
export const artifact = (chat, what) => more(chat, (piece) => addArtifact(piece, what));

/** Their app draws now what it has collected; why: see `answer` in page/README.md. */
export function commit(chat, why) {
  const answer = answers.get(chat);
  if (!answer || answer.over) return;
  // Their message takes the place of a kept text when it comes; after a broken stream none does.
  if (answer.waits) return why === "broken" ? giveUp(chat) : undefined;
  const piece = answer.pieces.at(-1);
  if (why === "cut") cut.remember(answer);
  const ends = why === "end" || why === "cut" || why === "stop" || why === "broken";
  if (ends) answer.over = why;
  if (piece.text && why !== "broken") {
    piece.closed = true;
    if (!ends) answer.pieces.push(newPiece());
    if (onStage === answer) look();
    if (mirror.shows(piece)) { mirror.finish(); wake(); }
  }
  if (!ends) return;
  if (onStage === answer && (why === "end" || why === "cut")) follow.endOfText(true);
  answer.groups = box ? findAll("chat.group", box).length : 0;
  // Their app shows its error in place of the text, or nothing of it is in the open chat.
  if (why === "broken" && onStage === answer) mirror.leave();
  if (why === "broken" || onStage !== answer || !piece.text) return forget(answer);
  answer.cancelWait = afterLooks(PATIENCE_MS, () => {
    if (answers.get(chat) !== answer) return;
    // The list is there and its message is not: this version of their app draws it otherwise.
    if (onStage === answer) {
      mirror.leave();
      if (why === "end") complain("their answer is not found");
    }
    forget(answer);
  });
}

// ---- over a reload

/** What the page has to keep of the answers that run: see keep.js. */
export const running = () => [...answers.values()].filter(({ over, mark }) => !over && mark).map((answer) => {
  const { piece, at } = answer.kept ?? { piece: answer.pieces.at(-1), at: answer.pieces.length - 1 };
  return { chat: answer.chat, name: answer.name, mark: answer.mark, at, text: piece.text, parts: [...piece.parts] };
});

/** Puts a kept text back; it is shown when its chat is. */
export function restore({ chat, name, mark, at, text: soFar, parts }) {
  const piece = Object.assign(newPiece(soFar, new Map(parts)), { shown: Infinity });
  answers.set(chat, {
    chat, name, mark, pieces: [newPiece()], at: 0, before: null, over: null, groups: 0,
    kept: { at, piece }, waits: true, follows: true,
  });
  watch(true);
  look();
}

/** Is a kept text of this chat still waiting for its stream? */
export const waits = (chat) => Boolean(answers.get(chat)?.waits);
export const isShown = (chat) => onStage?.chat === chat;

/** The kept text has no run any more: it fades out. */
export function giveUp(chat) {
  const answer = answers.get(chat);
  if (!answer?.waits) return;
  if (onStage === answer) mirror.leave();
  forget(answer);
}

/** Takes everything away: the live text is no longer shown. */
export function stopAll() {
  answers.clear();
  leaveStage();
  watch(false);
}
