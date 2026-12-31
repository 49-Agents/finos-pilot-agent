// The card of a tour step: what is to be seen here, how far the tour is, and Back, Next and Stop.

import { isOurs } from "../core/config.js";
import { enter, leave } from "../core/motion.js";
import { overlap, place } from "../core/place.js";
import { root } from "../core/root.js";
import { app, find } from "../core/selectors.js";
import { services } from "../core/services.js";
import { button, card, h, rich } from "../core/ui.js";
import { rect as pointerRect } from "../lead/pointer.js";
import { openLayer } from "../lead/elements.js";
import { rectOf } from "../lead/view.js";
import { dialogOf } from "./classify.js";
import { keepBeside } from "./beside.js";

export const css = `
.tour > .card { width: 320px; max-width: calc(100vw - 24px); padding: 14px 16px; }
.tour-name { display: flex; justify-content: space-between; gap: 12px; margin: 0 0 6px; font-size: calc(12px * var(--oa-scale)); font-weight: 500; }
.tour-name span:first-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tour-name span:last-child { flex: none; font-variant-numeric: tabular-nums; }
.tour .card-title { font-size: calc(15px * var(--oa-scale)); }
.tour .tour-hint { display: flex; align-items: center; gap: 8px; color: var(--oa-heading); font-size: calc(12px * var(--oa-scale)); font-weight: 500; }
.tour-hint::before { content: ""; flex: none; width: 7px; height: 7px; border-radius: 50%; background: var(--oa-brand); animation: tour-wait 1.6s ease-in-out infinite; }
@keyframes tour-wait { 50% { opacity: .25; } }
.tour-lost { font-size: calc(12px * var(--oa-scale)); }
.tour-lost .button { min-height: 0; margin: 4px 0 0; padding: 0; color: var(--oa-brand-text); text-decoration: underline; text-underline-offset: 3px; }
.tour .tour-lost .button:hover { background: none; }
.tour-copy { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-top: 8px; padding: 5px 5px 5px 11px;
  border: 1px solid var(--oa-line); border-radius: var(--oa-radius-button); background: var(--oa-raised); color: var(--oa-heading); font-weight: 500; }
.tour-copy code { font: inherit; overflow-wrap: anywhere; user-select: all; }
.tour-copy .button { flex: none; min-height: 26px; padding: 0 10px; }
.tour-dots { display: flex; gap: 5px; margin-top: 12px; }
.tour-dots i { width: 6px; height: 6px; border-radius: 50%; background: var(--oa-brand); }
.tour-dots i:not([data-seen]) { background: var(--oa-text); mask: radial-gradient(circle, transparent 1px, black 2px); }
.tour .card-actions { align-items: center; margin-top: 12px; }
.tour .card-actions .tour-side { margin-left: auto; }
.tour .card-actions [data-kind="quiet"] { margin-left: -8px; padding: 0 8px; color: var(--oa-text); }
@media (prefers-reduced-motion: reduce) { .tour-hint::before { animation: none; } }
`;

/** Puts a text into the clipboard, also where the page has no https and so no clipboard of its own. */
async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const box = h("textarea", { style: "position:fixed;opacity:0;pointer-events:none" });
    box.value = text;
    root.high.append(box);
    box.select();
    const done = document.execCommand("copy");
    box.remove();
    return done;
  }
}

function copyLine(text) {
  const press = button("Copy", {
    async onpress() {
      press.textContent = await copy(text) ? "Copied" : "Select it";
      setTimeout(() => { press.textContent = "Copy"; }, 1800);
    },
  });
  return h("div", { class: "tour-copy" }, h("code", {}, text), press);
}

/** Shows the card of a step.
      step    { title, note, copy } with its texts filled in
      name    of the tour; at: which step, from 0; of: how many
      waits   the step goes on when the user presses the real control
      light   of keepLit(), or null when nothing is lit
      do      { next, back, stop, again }
    Returns { paper, main, enter(), leave(), wait(), lose(text, { again }), update(away) }. */
export function showStep({ step, name, at, of, waits, light, do: go }) {
  const lastOne = at === of - 1;
  // A step that waits can be passed over; the real control is what goes on.
  const next = button(lastOne ? "Done" : waits ? "Skip" : "Next", { kind: waits ? "plain" : "primary", onpress: go.next, "data-next": true });
  const back = at > 0 && button("Back", { onpress: go.back });
  const stop = !(lastOne && !waits) && button("Stop", { kind: "quiet", onpress: go.stop });
  (back || next).classList.add("tour-side");
  const hint = waits && h("p", { class: "tour-hint" }, "Press it to go on");
  const missing = h("div", { class: "tour-lost", role: "status" });
  const note = h("p");
  let lastNote = null;
  const updateNote = () => {
    const words = step.note_selected && isOurs(app.selectedAgent()) ? step.note_selected : step.note;
    if (words !== lastNote) { note.replaceChildren(...rich(words)); lastNote = words; }
  };
  updateNote();
  const paper = card({
    title: step.title || name,
    body: h("div", {}, note, step.copy && copyLine(step.copy), hint, missing),
    actions: [stop, back, next].filter(Boolean),
  });
  paper.prepend(h("p", { class: "tour-name" }, h("span", {}, step.title ? name : ""), h("span", {}, `${at + 1} of ${of}`)));
  paper.querySelector(".card-actions").before(
    h("div", { class: "tour-dots", "aria-hidden": "true" }, Array.from({ length: of }, (_, i) => h("i", { "data-seen": i <= at }))));
  // Whoever hears the page instead of seeing it hears the step when the button gets the focus.
  next.setAttribute("aria-describedby", paper.getAttribute("aria-describedby"));

  const holder = h("div", { class: "beside tour", "data-tour": true }, paper);
  root.high.append(holder);
  const end = keepBeside(holder, paper, {
    anchor: () => light?.rect() ?? null,
    avoid() {
      const el = light?.element();
      const dialog = el && dialogOf(el)?.el;
      return [services.box.rect(), pointerRect(), dialog && rectOf(dialog)].filter(Boolean);
    },
    /** Without a place of its own it stands in the middle of the page, a little above the centre, or
        beside a dialog of theirs that is open there. */
    home(size) {
      const box = [services.box.rect()].filter(Boolean);
      const layer = openLayer();
      if (layer?.kind === "dialog") return place(rectOf(layer.el), size, box);
      const page = find("page.workarea")?.getBoundingClientRect() ?? { x: 0, width: window.innerWidth };
      const spot = { x: Math.round(page.x + (page.width - size.width) / 2), y: Math.round((window.innerHeight - size.height) * 0.42) };
      return box.some((rect) => overlap({ ...spot, ...size }, rect)) ? place(box[0], size, [], { order: ["left", "right", "bottom", "top"] }) : spot;
    },
  });

  return {
    paper, main: next,
    enter: () => enter(paper),
    async leave() {
      // It fades where it stands; the light it stood beside is moving on.
      end();
      paper.style.pointerEvents = "none";
      await leave(paper);
      holder.remove();
    },
    /** A new press starts its own wait, without a message left over from Skip or a failed press. */
    wait() {
      if (hint) hint.hidden = false;
      missing.replaceChildren();
    },
    /** The place is not there: says so and, with `again`, offers to go back to it. */
    lose(text, { again }) {
      if (hint) hint.hidden = true;
      missing.replaceChildren(h("p", {}, rich(text)), ...(again ? [button("Show me again", { kind: "quiet", onpress: go.again })] : []));
    },
    update(away) {
      if (step.note_selected) updateNote();
      holder.toggleAttribute("data-away", away);
      paper.inert = away;
    },
  };
}
