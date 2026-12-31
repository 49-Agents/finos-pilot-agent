// A clean end at the relay, but no end from the agent. Keep only counts, never the user's words.
// A step can fold or disappear on a reload. Count questions and answers, independent of step rows.
import { memory } from "../core/memory.js";
import { app, chatLoading, find, findAll } from "../core/selectors.js";
import { isAnswerText } from "./render.js";

const cuts = new Map(memory.get("cuts", []));
const LIMIT = 40;

function refresh() {
  cuts.clear();
  for (const [chat, cut] of memory.get("cuts", [])) cuts.set(chat, cut);
}
const line = document.createElement("div");
line.dataset.oaCut = "";
line.className = "text-xs";
line.setAttribute("role", "status");
line.textContent = "The answer broke off here. Ask again.";

function save() {
  memory.set("cuts", cuts.size ? [...cuts] : null);
}

/** The question and the partial answer may be in a chat that is not on screen. */
export function remember({ chat, mark, before, pieces }) {
  if (!mark || !pieces.some((part) => part.text)) return;
  const answers = before + pieces.filter((part) => part.text).length;
  refresh();
  cuts.delete(chat);
  cuts.set(chat, { questions: mark.count, answers });
  while (cuts.size > LIMIT) cuts.delete(cuts.keys().next().value);
  save();
  watch();
}

export function clear(chat) {
  refresh();
  if (!cuts.delete(chat)) return;
  save();
  if (!cuts.size) watcher.disconnect();
  show();
}

let last = null;
let box = null;
let loading = false;
function show(retry = true) {
  loading = chatLoading();
  box = find("chat.messages");
  last = box && findAll("chat.group", box).at(-1);
  const hide = () => { if (line.isConnected) line.remove(); };
  if (!last || !cuts.size || loading) return hide();
  const questions = findAll("chat.question", box).length;
  const answers = findAll("chat.answer", box).filter(isAnswerText).length;
  // Do not probe the input on unrelated pages or during typing.
  const fits = (cut) => cut?.questions === questions && cut.answers === answers;
  if (![...cuts.values()].some(fits)) return hide();
  const chat = app.openChat();
  // Their input listener may mount just after the list.
  if (!chat && retry) requestAnimationFrame(() => show(false));
  if (!fits(cuts.get(chat))) return hide();
  // Their own error can be a step instead of an answer, or a box appended to the last group.
  if (!isAnswerText(find("chat.answer", last)) || last.children.length > 2) return hide();
  if (last.nextSibling !== line) last.after(line);
}

// Look again only when their list or its last message changes. The input and our own line do not count.
const watcher = new MutationObserver((changes) => {
  const open = find("chat.messages");
  if (open !== box || loading !== chatLoading() || (last && !last.isConnected)
    || changes.some(({ target }) => target === last || target === last?.parentElement || (!last && box?.contains(target)))) show();
});
function watch() {
  watcher.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["aria-label"] });
  show();
}

export function start() {
  window.addEventListener("storage", (event) => {
    if (event.key !== "oa.cuts" && event.key !== null) return;
    refresh();
    if (cuts.size) watch();
    else { watcher.disconnect(); show(); }
  });
  if (cuts.size) watch();
}
