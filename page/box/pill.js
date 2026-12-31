// The agent when its chat is closed: a round pill. While the agent works it grows to one line with
// what it does and how far it is; when the answer has landed it carries a dot.
//
// Its body is two round caps and a middle part between them, so that it grows and shrinks by moving and
// stretching only, without a new layout: smooth also while the page is busy.

import { icons } from "./icons.js";

export const ROUND = 40;
/** What a growing pill can need at most. Its spot is chosen for this, so a longer line does not move it. */
export const WIDEST = 316;
const LINE_MAX = 238;
const LINE_END = 36;
const CHROME = ROUND + LINE_END + 2;
const MIN_LINE = 96;

const CSS = `
.pill {
  position: fixed; top: 0; left: 0; width: ${ROUND}px; height: ${ROUND}px;
  translate: var(--x, 0) var(--y, 0);
  transition: translate var(--ms, 0ms) var(--ease, cubic-bezier(.2,.8,.2,1));
}
.pill-in {
  position: absolute; inset: 0; --to: calc(var(--len) * var(--dir) * 1px);
  visibility: hidden; opacity: 0; scale: .8;
  transition: opacity 120ms cubic-bezier(.4,0,1,1), scale 120ms cubic-bezier(.4,0,1,1), visibility 120ms;
}
.pill[data-shown] .pill-in {
  visibility: visible; opacity: 1; scale: 1;
  transition: opacity 200ms cubic-bezier(.2,.8,.2,1) 60ms, scale 200ms cubic-bezier(.2,.8,.2,1) 60ms;
}
.pill[data-side="right"] { --dir: -1; }
.pill[data-side="left"] { --dir: 1; }

.pill-body { position: absolute; inset: 0; filter: drop-shadow(0 1px 1px rgb(7 24 32 / .16)) drop-shadow(0 5px 12px rgb(7 24 32 / .24)); }
:host([data-theme="dark"]) .pill-body { filter: drop-shadow(0 1px 1px rgb(0 0 0 / .4)) drop-shadow(0 6px 14px rgb(0 0 0 / .45)); }
.pill-body i {
  position: absolute; top: 0; height: ${ROUND}px; background: var(--oa-card); border: 1px solid var(--oa-line);
  transition: transform 260ms cubic-bezier(.2,.8,.2,1), background-color 120ms;
}
.pill-body i:not(.mid) { left: 0; width: ${ROUND}px; border-radius: 50%; }
.pill-body .far { transform: translateX(var(--to)); }
.pill-body .mid { width: 100px; border-inline: 0; transform: scaleX(calc(var(--len) / 100)); }
.pill[data-side="right"] .mid { right: ${ROUND / 2}px; transform-origin: 100% 0; }
.pill[data-side="left"] .mid { left: ${ROUND / 2}px; transform-origin: 0 0; }
@media (hover: hover) { .pill-in:hover .pill-body i { background: var(--oa-hover); } }

.pill-main {
  position: absolute; top: 0; height: ${ROUND}px; width: calc(${ROUND}px + var(--len) * 1px);
  margin: 0; padding: 0; border: 0; border-radius: ${ROUND / 2}px; background: none; color: var(--oa-heading);
  font: inherit; text-align: start; cursor: pointer; pointer-events: auto; touch-action: none;
  -webkit-tap-highlight-color: transparent; user-select: none;
}
.pill[data-side="right"] .pill-main { right: 0; }
.pill[data-side="left"] .pill-main { left: 0; }

.pill-mark {
  position: absolute; top: 0; left: 0; width: ${ROUND}px; height: ${ROUND}px; color: var(--oa-brand-label);
  transition: transform 260ms cubic-bezier(.2,.8,.2,1);
}
.pill[data-side="right"] .pill-mark { left: auto; right: 0; transform: translateX(var(--to)); }
.pill-disc {
  position: absolute; inset: 7px; display: grid; place-items: center; border-radius: 50%;
  background: var(--oa-brand-fill); transition: scale 140ms cubic-bezier(.2,.8,.2,1);
}
.pill-main:active .pill-disc { scale: .92; }
/* The corners of the rotating SVG reach beyond the round button. */
.pill-ring { position: absolute; inset: 0; pointer-events: none; opacity: 0; transition: opacity 180ms cubic-bezier(.2,.8,.2,1); }
.pill-ring svg { display: block; }
.pill-ring circle { stroke-width: 2.5; }
.pill-ring .track { stroke: var(--oa-line); opacity: .7; }
.pill-ring .done { stroke: var(--oa-brand-text); stroke-dashoffset: var(--left); transition: stroke-dashoffset 320ms cubic-bezier(.2,.8,.2,1); }
.pill[data-works] .pill-ring { opacity: 1; }
.pill[data-works="open"] .pill-ring { animation: pill-turn 1.1s linear infinite; }
.pill[data-works="counted"] .done { animation: pill-breathe 1.6s ease-in-out infinite; }
@keyframes pill-breathe { 0%, 100% { opacity: 1; } 50% { opacity: .55; } }
@keyframes pill-turn { to { rotate: 360deg; } }

.pill-line {
  position: absolute; top: 0; display: flex; align-items: center; width: max-content; max-width: var(--line, ${LINE_MAX}px);
  height: ${ROUND}px; line-height: ${ROUND}px; font-weight: 500; white-space: nowrap;
  opacity: 0; transition: opacity 90ms cubic-bezier(.4,0,1,1); pointer-events: none;
}
.pill[data-side="right"] .pill-line { right: ${LINE_END}px; }
.pill[data-side="left"] .pill-line { left: ${ROUND + 2}px; }
.pill[data-compact] :is(.pill-line, .pill-more) { display: none; }
.pill[data-works] .pill-line { opacity: 1; transition: opacity 180ms cubic-bezier(.2,.8,.2,1) 100ms; }
/* A status row may be long. Wrap at word boundaries and show only its first line. */
.pill-what {
  display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 1;
  overflow: hidden; white-space: normal; overflow-wrap: normal; word-break: normal;
}
/* The natural width, outside the scaling animation. This is also the full spoken
   description when only a few words fit. */
.pill-measure { position: absolute; visibility: hidden; white-space: pre; width: max-content; font-weight: 500; }
.pill-step, .pill-count { flex: none; color: var(--oa-text); font-variant-numeric: tabular-nums; font-weight: 400; white-space: pre; }

.pill-more {
  position: absolute; top: 7px; display: grid; place-items: center; width: 26px; height: 26px; margin: 0; padding: 0;
  border: 0; border-radius: 50%; background: none; color: var(--oa-text); cursor: pointer; pointer-events: auto;
  visibility: hidden; opacity: 0; transition: opacity 90ms cubic-bezier(.4,0,1,1), visibility 90ms;
}
.pill[data-side="right"] .pill-more { right: 7px; }
.pill[data-side="left"] .pill-more { left: calc(var(--len) * 1px + ${ROUND - 33}px); }
.pill[data-shown][data-works] .pill-more { visibility: visible; opacity: 1; transition: opacity 180ms cubic-bezier(.2,.8,.2,1) 100ms; }
@media (hover: hover) { .pill-more:hover { background: var(--oa-raised); color: var(--oa-heading); } }

.pill-dot {
  position: absolute; top: -1px; left: ${ROUND - 13}px; width: 14px; height: 14px; border-radius: 50%;
  border: 2px solid var(--oa-card); background: var(--alert-success, #2fa866); scale: 0; opacity: 0;
  transition: scale 260ms cubic-bezier(.34,1.4,.64,1), opacity 120ms cubic-bezier(.2,.8,.2,1); pointer-events: none;
}
.pill[data-news="failed"] .pill-dot { background: var(--oa-danger); }
.pill[data-news]:not([data-works]) .pill-dot { scale: 1; opacity: 1; }

.unseen { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }

@media (prefers-reduced-motion: reduce) {
  .pill, .pill-body i, .pill-mark, .pill-disc, .pill-ring .done { transition: none; }
  .pill-in, .pill[data-shown] .pill-in { scale: 1; transition: opacity 100ms cubic-bezier(.2,.8,.2,1); }
  .pill-ring, .pill-line, .pill-more, .pill-dot, .pill[data-works] .pill-line, .pill[data-shown][data-works] .pill-more { transition: opacity 100ms cubic-bezier(.2,.8,.2,1); }
  .pill[data-works="open"] .pill-ring, .pill[data-works="counted"] .done { animation: none; }
}
@media (forced-colors: active) {
  .pill-body i { border-color: CanvasText; }
  .pill-ring .done { stroke: Highlight; }
}`;

/** onpress(): a press on the pill. onmenu(owner): its menu is asked for. words(): what a press does. */
export function createPill({ root, ui, motion }, tip, { onpress, onmenu, words }) {
  root.styles(CSS, "low");
  const { h } = ui;
  const what = h("span", { class: "pill-what" });
  const step = h("span", { class: "pill-step" });
  const line = h("span", { class: "pill-line" }, what, step);
  const full = h("span");
  const count = h("span", { class: "pill-count" });
  const measure = h("span", { class: "pill-measure", id: "pill-line" }, full, count);
  const dots = h("span", { class: "pill-measure" }, "…");
  const main = h("button", { type: "button", class: "pill-main", onclick: () => onpress() },
    h("span", { class: "pill-mark" },
      h("span", { class: "pill-ring" }, icons.ring()),
      h("span", { class: "pill-disc" }, icons.agent())),
    line);
  const more = h("button", {
    type: "button", class: "pill-more", "aria-label": "More", "aria-haspopup": "menu", onclick: () => onmenu(more),
  }, icons.more());
  const news = h("div", { class: "unseen", role: "status" });
  const el = h("div", { class: "pill", "data-side": "right" },
    h("div", { class: "pill-in" },
      h("div", { class: "pill-body" }, h("i", { class: "near" }), h("i", { class: "far" }), h("i", { class: "mid" })),
      main, more, h("span", { class: "pill-dot" })), measure, dots);
  el.style.setProperty("--len", 0);
  el.style.setProperty("--left", 100);
  let lineWidth = 0;
  let limit = LINE_MAX;
  const length = () => limit ? Math.min(limit, Math.ceil(lineWidth)) + LINE_END + 2 : 0;
  // A line clamp can still replace the last few letters of a word with dots.
  // Read the natural line and word ends after layout, then write just the visible prefix.
  const sizes = new ResizeObserver(() => {
    if (el.dataset.works === undefined || !limit) return;
    lineWidth = measure.getBoundingClientRect().width;
    let text = full.textContent;
    if (lineWidth > limit) {
      const available = limit - count.getBoundingClientRect().width - dots.getBoundingClientRect().width;
      const range = document.createRange();
      range.setStart(full.firstChild, 0);
      let end = 0;
      let width = 0;
      for (const word of text.matchAll(/\S+/g)) {
        const next = word.index + word[0].length;
        range.setEnd(full.firstChild, next);
        const candidate = range.getBoundingClientRect().width;
        if (candidate > available) break;
        width = candidate;
        end = next;
      }
      lineWidth = limit - available + width;
      text = text.slice(0, end) + "…";
    }
    if (what.textContent !== text) what.textContent = text;
    el.style.setProperty("--len", length());
  });
  // Recheck even when the new label has exactly the same natural width.
  const fit = () => { sizes.unobserve(measure); sizes.observe(measure); };

  tip(main, () => el.dataset.works === undefined ? words().tip : limit ? "" : measure.textContent);
  main.addEventListener("focus", () => pill.name());
  main.addEventListener("contextmenu", (event) => {
    event.preventDefault();
    onmenu(main);
  });
  main.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowDown") return;
    event.preventDefault();
    onmenu(main);
  });

  let rect = { x: 0, y: 0, width: ROUND, height: ROUND };
  const pill = {
    el, main, news,
    /** Place the round part first, even at work. */
    size: () => ({ width: ROUND, height: ROUND }),
    /** The middle of its round end, which stays where it is when the pill grows. */
    centre: () => ({
      x: el.dataset.side === "right" ? rect.x + rect.width - ROUND / 2 : rect.x + ROUND / 2,
      y: rect.y + ROUND / 2,
    }),
    /** The rect it is drawn in now. */
    drawn() {
      const width = ROUND + Number(el.style.getPropertyValue("--len"));
      return { ...rect, x: el.dataset.side === "right" ? rect.x + rect.width - width : rect.x, width };
    },
    /** Moves it to a rect, in ms. `side` is the side of the page it keeps to. */
    moveTo(next, side, { ms = 0, ease = motion.ease.enter } = {}) {
      rect = next;
      if (next.room !== undefined) {
        const available = next.room - CHROME;
        const nextLimit = available < MIN_LINE ? 0 : Math.min(available, LINE_MAX);
        if (nextLimit !== limit && el.dataset.works !== undefined) fit();
        limit = nextLimit;
        el.toggleAttribute("data-compact", !limit);
        el.style.setProperty("--line", `${limit}px`);
        if (el.dataset.works !== undefined) el.style.setProperty("--len", length());
      }
      el.dataset.side = side;
      const x = side === "right" ? next.x + next.width - ROUND : next.x;
      const values = { "--ms": `${ms}ms`, "--ease": ease, "--x": `${x}px`, "--y": `${next.y}px` };
      for (const [name, value] of Object.entries(values)) el.style.setProperty(name, value);
    },
    show(shown) {
      if (shown === el.hasAttribute("data-shown")) return;
      el.toggleAttribute("data-shown", shown);
      pill.name();
    },
    /** Its name for a screen reader: what a press does now. Nothing of it is seen, so it can be told anew
        whenever something it depends on may have changed. */
    name() { main.setAttribute("aria-label", words().press); },
    /** The run behind the chat, as in state.run. */
    run({ state, label, step: at, of }) {
      if (state !== "running") {
        delete el.dataset.works;
        main.removeAttribute("aria-describedby");
        el.style.setProperty("--len", 0);
        return;
      }
      const words = label || "Working";
      const counted = at > 0 && of > 0;
      if (full.textContent !== words) {
        if (el.dataset.works !== undefined) motion.play(what, [{ opacity: 0 }, { opacity: 1 }], { duration: 200 });
        full.textContent = what.textContent = words;
      }
      count.textContent = step.textContent = counted ? ` · ${Math.min(at, of)} of ${of}` : "";
      el.style.setProperty("--left", counted ? Math.round(100 - 100 * Math.min(1, at / of)) : 78);
      el.dataset.works = counted ? "counted" : "open";
      main.setAttribute("aria-describedby", measure.id);
      fit();
      el.style.setProperty("--len", length());
    },
    /** The dot: "done", "failed", or null when the user has seen the chat. */
    tell(kind, text = "") {
      if (kind) el.dataset.news = kind;
      else delete el.dataset.news;
      news.textContent = text;
    },
  };
  return pill;
}
