// The widgets of the open tab, as the page shows them.

import { locate } from "../core/state.js";
import { find, findAll, tabBar } from "../core/selectors.js";
import { controlOf, short, textOf, texts, tidy, visible } from "./elements.js";
import { shown } from "./view.js";

const UUID = /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i;
const EMPTY = /^(no (results|rows|data|records|entries|items|matches|filings|news)\b|nothing (to show|found|here)\b|empty\b)/i;

export const uuidOf = (card) => card.dataset.widgetId;

/** The cards of the open tab. The bar with the tabs is a card as well, but no widget. */
export function cards() {
  const bar = tabBar();
  return findAll("dashboard.widget")
    .filter((card) => !card.contains(bar) && (UUID.test(uuidOf(card)) || locate(uuidOf(card))));
}

/** Its name, null while neither the server's map nor the card itself tells it. */
export function nameOf(card) {
  const known = locate(uuidOf(card))?.widget.name;
  if (known) return known;
  for (const el of texts(card)) if (!controlOf(el)) return short(textOf(el));
  return null;
}

/** ok, loading, error or empty. A card that has not come near the window yet has not loaded. */
export function stateOf(card) {
  if (find("dashboard.loading", card)) return "loading";
  const notice = find("page.notfound", card);
  if (notice) return EMPTY.test(tidy(notice.innerText)) ? "empty" : "error";
  const drawn = [...card.querySelectorAll("iframe, canvas, img, video, table, [role='grid'], [role='treegrid']")].some(visible);
  const said = [...texts(card)].filter((el) => !controlOf(el)).map(textOf);
  if (said.slice(1).some((text) => EMPTY.test(text) && text.length < 60)) return "empty";
  // The first text is the title.
  return drawn || said.length > 1 || card.querySelector("svg path[d][stroke], svg rect") ? "ok" : "empty";
}

/** Does the user see it: a good part of the card, or enough of a large one? */
export function inView(card) {
  const part = shown(card);
  if (!part) return false;
  const { width, height } = card.getBoundingClientRect();
  return part.width >= width * 0.4 && part.height >= Math.min(height * 0.4, 160);
}
