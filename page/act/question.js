// How the question looks and where it stands: at the foot of the chat, over the input, like a sheet that
// slides up; and beside the thing it is about when the chat is closed or the page has none.

import { config } from "../core/config.js";
import { ease, enter, leave, ms, play, reduced } from "../core/motion.js";
import { overlap } from "../core/place.js";
import { root } from "../core/root.js";
import { find } from "../core/selectors.js";
import { on, services } from "../core/services.js";
import { state } from "../core/state.js";
import { button, card, h, rich } from "../core/ui.js";
import { rect as pointerRect } from "../lead/pointer.js";
import { everyFrame } from "../lead/track.js";
import { openLayer, short } from "../lead/elements.js";
import { rectOf, same } from "../lead/view.js";
import { dialogOf } from "./classify.js";
import { keepBeside } from "./beside.js";

export const css = `
.ask-foot { position: fixed; display: flex; flex-direction: column; justify-content: flex-end; align-items: center;
  overflow: hidden; padding: 10px; pointer-events: none; }
/* What is left of the input fades out behind the card. On its own, so that the pointer stays in front of it. */
.ask-fade { position: fixed; z-index: -2; overflow: hidden; pointer-events: none; opacity: 0; transition: opacity 200ms ${ease.enter}; }
.ask-fade[data-on] { opacity: 1; }
.ask-fade::before { content: ""; position: absolute; inset: auto 0 0; height: min(100%, var(--ask-fade, 60%));
  background: linear-gradient(transparent, var(--oa-raised) 72px); }
.ask-foot > .card { position: relative; width: 100%; max-width: 460px; max-height: calc(100% - 44px); }
.ask-page > .card { width: 340px; max-height: calc(100vh - 32px); }

.ask { display: flex; flex-direction: column; padding: 14px 16px 16px; }
.ask-who { display: flex; align-items: flex-start; gap: 7px; margin: 0 0 6px; font-size: calc(12px * var(--oa-scale)); font-weight: 500; line-height: 1.5;
  /* Where it needs two lines they share the words, so that none stands alone. */
  text-wrap: balance; }
.ask-who::before { content: ""; flex: none; width: 7px; height: 7px; margin-top: calc(9px * var(--oa-scale) - 3.5px); border-radius: 50%; background: var(--oa-brand); }
.ask[data-tone="danger"] .ask-who { color: var(--oa-danger-text, var(--oa-danger)); }
.ask[data-tone="danger"] .ask-who::before { background: var(--oa-danger); }
.ask .card-title { font-size: calc(15px * var(--oa-scale)); font-weight: 500; }
.ask .card-body { flex: 0 1 auto; min-height: 0; overflow: auto; overscroll-behavior: contain; margin-top: 10px; scrollbar-width: thin; }
.ask .card-body:empty { display: none; }
.ask .card-actions { flex: none; }
.ask .button { min-width: 84px; min-height: 34px; }
/* Stop stands at the end of the first line and comes last for the keyboard, so it is not in that line. */
.ask .ask-stop { position: absolute; top: calc(14px + 9px * var(--oa-scale)); right: 8px; translate: 0 -50%;
  min-width: 0; min-height: 24px; padding: 0 8px; color: inherit; font-size: calc(12px * var(--oa-scale)); }
.ask:has(.ask-stop:not([hidden])) .ask-who { padding-right: 40px; }
.ask .button:focus { outline: 2px solid var(--oa-focus); outline-offset: 2px; }
.ask .button[aria-disabled="true"] { cursor: default; opacity: .75; }

.ask-rows { display: grid; grid-template-columns: fit-content(40%) minmax(0, 1fr); gap: 6px 14px; margin: 0;
  padding: 10px 12px; border: 1px solid var(--oa-line); border-radius: var(--oa-radius-button); background: var(--oa-raised); }
.ask-rows dt { overflow-wrap: anywhere; }
.ask-rows dd { margin: 0; color: var(--oa-heading); font-weight: 500; white-space: pre-wrap; overflow-wrap: anywhere; }
.ask-rows dd small { display: block; color: var(--oa-text); font-size: calc(12px * var(--oa-scale)); font-weight: 400; }
.ask-rows .ask-none { color: var(--oa-text); font-weight: 400; }
.ask-rows .button { display: block; min-width: 0; min-height: 0; margin: 4px 0 0; padding: 0; color: var(--oa-brand-text);
  font-size: calc(12px * var(--oa-scale)); text-decoration: underline; text-underline-offset: 3px; }
.ask-rows .button:hover { background: none; }
.ask .card-body[data-more] { mask-image: linear-gradient(#000 calc(100% - 32px), transparent); }
.ask-lines { display: grid; gap: 5px; margin: 0; padding: 0 0 0 17px; color: var(--oa-heading); }
.ask .ask-why { margin: 10px 0 0; }
.ask .ask-why:first-child { margin-top: 0; }
@media (prefers-reduced-motion: reduce) { .ask-fade { transition: none; } }
@media (forced-colors: active) { .ask[data-tone="danger"] { border-width: 2px; } }
`;

/** So much of a value is shown at once. */
const LONG_VALUE = 240;
/** A value as the user reads it before the yes. A long one says how long it is and opens in full. */
function shownValue(value) {
  if (value === "") return h("span", { class: "ask-none" }, "empty");
  if (value.length <= LONG_VALUE) return value;
  const all = h("span", {}, `${value.slice(0, LONG_VALUE - 40)}… `);
  const more = button(`Show all ${value.length} characters`, {
    kind: "quiet",
    onpress() { all.textContent = value; more.closest(".card").focus({ preventScroll: true }); more.remove(); },
  });
  return [all, more];
}

/** Fields and their values, one below the other. */
const table = (rows) => h("dl", { class: "ask-rows" }, rows.flatMap(({ name, value, was }) => [
  h("dt", {}, name),
  h("dd", {}, shownValue(value),
    was && was !== value ? h("small", {}, `now: ${short(was, LONG_VALUE)}`) : null),
]));

const draw = ({ kind, title, rows = [], then, lines = [], why }, { yes, no, stop }) => {
  const danger = kind === "delete";
  const paper = card({
    title,
    body: h("div", {},
      rows.length > 0 && table(rows),
      lines.length > 0 && h("ul", { class: "ask-lines" }, lines.map((line) => h("li", {}, rich(line)))),
      then && h("p", { class: "ask-why" }, rich(then)),
      why && h("p", { class: "ask-why" }, `Why: ${why}`)),
    actions: [yes, no],
    tone: danger ? "danger" : undefined,
    role: "dialog",
  });
  const body = paper.querySelector(".card-body");
  if (!rows.length && !lines.length && !then && !why) body.remove();
  paper.classList.add("ask");
  paper.prepend(h("p", { class: "ask-who" }, `${config.name} asks before it ${danger ? "takes something away" : "changes something"}`));
  paper.append(stop);
  return paper;
};

/** The chat box as it stands on the screen now, also while it is moved; null when it is closed. */
function chatRect() {
  const chat = find("chat.panel");
  if (!chat || services.box.state() === "pill") return null;
  const rect = rectOf(chat);
  return rect.width > 200 && rect.height > 200 ? rect : null;
}

/** Makes the card and shows it. deed: { kind, title, rows, then, lines, why }; light: of keepLit(), or null.
    Returns { paper, yes, no, enter(), leave(), scroll(by), standsFor() }: standsFor is how many ms it has
    been in its place without moving. onyes, onno, onstop: a press on Do it, Don't and Stop. */
export function showQuestion(deed, { light, onyes, onno, onstop }) {
  const yes = button("Do it", { kind: deed.kind === "delete" ? "danger" : "primary", onpress: onyes, "aria-disabled": "true" });
  const no = button("Don't", { onpress: onno });
  // For a question of our own, or one that outlives its answer, there is nothing to stop.
  const halt = button("Stop", { kind: "quiet", onpress: onstop, class: "button ask-stop", "aria-label": "Stop the answer" });
  const showHalt = () => { halt.hidden = state.run.state !== "running"; };
  showHalt();
  const unfollowRun = on("run", showHalt);
  const paper = draw(deed, { yes, no, stop: halt });
  const fade = h("div", { class: "ask-fade" });
  root.high.append(fade);
  let holder = null;
  let seat = null;
  let stop = null;
  let last = null;
  let placedAt = 0;

  const anchor = () => light?.rect() ?? null;
  const avoid = () => {
    const dialog = light && dialogOf(light.element())?.el;
    return [services.box.rect(), pointerRect(), dialog && rectOf(dialog)].filter(Boolean);
  };

  /** Puts the card where it belongs now. Returns whether that is a new place. */
  function sit() {
    const chat = chatRect();
    const next = chat ? "chat" : "page";
    if (next === seat) return false;
    seat = next;
    placedAt = performance.now();
    stop?.();
    const old = holder;
    last = null;
    holder = h("div", { class: chat ? "ask-foot" : "beside ask-page" }, paper);
    root.high.append(holder);
    old?.remove();
    if (chat) stop = everyFrame(follow);
    else {
      stop = keepBeside(holder, paper, {
        anchor, avoid, onmove: () => { placedAt = performance.now(); },
        home: (size) => ({ x: window.innerWidth - size.width - 16, y: window.innerHeight - size.height - 16 }),
      });
    }
    return true;
  }

  function follow() {
    const rect = chatRect();
    if (!rect) return;
    if (same(rect, last)) return;
    last = rect;
    placedAt = performance.now();
    const { borderRadius } = getComputedStyle(find("chat.panel"));
    for (const each of [holder, fade]) {
      Object.assign(each.style, { left: `${rect.x}px`, top: `${rect.y}px`, width: `${rect.width}px`, height: `${rect.height}px`, borderRadius });
    }
  }
  /** Not over a dialog of theirs that lies on the chat in a narrow window. */
  const setFade = () => {
    const layer = openLayer();
    fade.toggleAttribute("data-on", seat === "chat" && Boolean(last) && !(layer && overlap(rectOf(layer.el), last)));
  };

  const come = () => {
    if (seat === "chat") follow();
    setFade();
    return enter(paper);
  };

  // What does not fit fades out at the lower edge, so that it is seen that there is more.
  const body = paper.querySelector(".card-body");
  const mark = () => body?.toggleAttribute("data-more", body.scrollHeight - body.scrollTop - body.clientHeight > 4);
  body?.addEventListener("scroll", mark, { passive: true });
  const watch = new ResizeObserver(() => {
    mark();
    fade.style.setProperty("--ask-fade", `${paper.offsetHeight + 90}px`);
  });
  for (const each of [paper, body, body?.firstElementChild].filter(Boolean)) watch.observe(each);

  sit();
  // The chat box can be closed, opened or sent aside while the question stands. Moving the card takes
  // the focus from it, so it is given back.
  const timer = setInterval(() => {
    const focused = root.high.activeElement;
    if (!sit()) {
      setFade();
      return;
    }
    if (focused && paper.contains(focused)) focused.focus({ preventScroll: true });
    come();
  }, 120);

  return {
    paper, yes, no,
    enter: come,
    scroll: (by) => body?.scrollBy({ top: by * body.clientHeight, behavior: reduced() ? "instant" : "smooth" }),
    standsFor: () => performance.now() - placedAt,
    async leave() {
      clearInterval(timer);
      watch.disconnect();
      unfollowRun();
      paper.style.pointerEvents = "none";
      fade.removeAttribute("data-on");
      await (seat === "page" || reduced() ? leave(paper)
        : play(paper, [{ opacity: 1, transform: "none" }, { opacity: 0, transform: "translateY(24px)" }],
          { duration: ms.card, easing: ease.exit, fill: "forwards" }));
      stop();
      holder.remove();
      fade.remove();
    },
  };
}
