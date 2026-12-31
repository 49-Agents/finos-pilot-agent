// A click on a source in an answer shows the widget it came from, on whatever tab or dashboard that
// is. Their own little window for the source opens as before.

import { find, findAll, selectors, sourceOf } from "../core/selectors.js";
import { sendEvent } from "../core/runs.js";
import { locate, state } from "../core/state.js";
import { services } from "../core/services.js";
import { short, tidy } from "./elements.js";
import { homeOf } from "./home.js";
import { pointAt } from "./point.js";
import { resolve } from "./targets.js";

const HOLD_MS = 6000;

/** Their chip shows the widget's name, with a star when only the source is the same. */
const nameOn = (chip) => tidy(chip.textContent).replace(/\*$/, "").toLowerCase();

/** The one answer a chip is in: as far up as there is no question of the user beside it. */
function answerOf(chip) {
  let answer = chip;
  while (answer.parentElement && !find("chat.question", answer.parentElement)) answer = answer.parentElement;
  return answer;
}

/** The source a chip stands for: { widget, dashboard_id, tab_id, label }, or null. Their chip knows it, also in a
    chat from last week. One that we drew while the answer is still being written has only a name, so that decides;
    when several widgets have it, their order in the answer does. */
async function citeOf(chip) {
  const source = sourceOf(chip);
  const { widget_uuid: widget, dashboard_id, tab_id, sid } = source?.metadata ?? {};
  if (widget && dashboard_id) return { widget, dashboard_id, tab_id, label: source.name };
  // `sid` is ours: the sources of other agents stay as their app shows them.
  if (sid) return homeOf(source);
  const name = nameOn(chip);
  if (!name) return null;
  const same = state.cites.filter((cite) =>
    [cite.label, locate(cite.widget)?.widget.name].some((each) => tidy(each).toLowerCase() === name));
  if (same.length < 2) return same[0] ?? null;
  const chips = findAll("chat.citation", answerOf(chip)).filter((each) => nameOn(each) === name);
  // The newest answers are last in the list, and so are their chips.
  const widgets = [...new Map(same.map((cite) => [cite.widget, cite])).values()].slice(-chips.length);
  return widgets[Math.min(chips.indexOf(chip), widgets.length - 1)];
}

export function watchCites() {
  document.addEventListener("click", async (event) => {
    const chip = event.target instanceof Element ? event.target.closest(selectors["chat.citation"]) : null;
    if (!chip || state.layout === "phone") return;
    const cite = await citeOf(chip);
    if (!cite) return;
    const name = short(locate(cite.widget)?.widget.name ?? cite.label ?? "this widget", 90);
    try {
      await pointAt((options) => resolve(`widget:${cite.widget}`, { ...options, last: cite }), {
        note: `Source: **${name}**`, dim: true, hold_ms: HOLD_MS,
      });
      sendEvent("cite_shown", { widget: cite.widget });
    } catch (error) {
      if (error.code !== "not_found" || !chip.isConnected) return;
      services.spotlight.show(chip, { note: `**${name}** is no longer on a dashboard.`, hold_ms: 4000 });
    }
  });
}
