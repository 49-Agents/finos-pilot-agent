// What the box and the pill need to know about the open page: the room it has, where its controls are
// and how far down its own row of buttons reaches. Reads only.

import { overlap } from "../core/place.js";
import { find, selectors, tabBar } from "../core/selectors.js";
import { PILL_REACH } from "./place.js";

const CONTROLS = [
  "a[href]", "button", "input:not([type=hidden])", "select", "textarea", "summary", "h1", "h2",
  ..."button link tab menuitem option checkbox radio switch combobox slider textbox".split(" ").map((role) => `[role=${role}]`),
].join();

const rectOf = (el) => {
  const { x, y, width, height } = el.getBoundingClientRect();
  return { x, y, width, height };
};

/** The page's part of the window. `rest` is filled in by restHeight(). */
export function pageView(rest) {
  // Docking narrows the work area. Keep the floating position relative to the
  // unsplit group so floating again cannot first open over the middle of the page.
  const area = document.documentElement.hasAttribute("data-oa-docked")
    ? document.getElementById("center-right-group") : find("page.workarea");
  const { x, width } = area?.getBoundingClientRect() ?? {};
  // In their full-screen view the page is one pixel wide.
  const room = width > 200 ? { x, width } : { x: 0, width: window.innerWidth };
  return { ...room, y: 0, height: window.innerHeight, rest };
}

/** Is a modal dialog of theirs open? Then the page under it cannot be pressed, and not be measured. */
// Their modal layer disables the body through its inline style; reading it needs no style calculation.
export const pageIsCovered = () => document.body.style.pointerEvents === "none";

/** The controls of the page that lie in `region` and can be seen there: { el, rect }. */
export function controlsIn(region) {
  const page = find("page.middle") ?? find("page.workarea");
  if (!page) return [];
  const found = [];
  for (const el of page.querySelectorAll(CONTROLS)) {
    const rect = rectOf(el);
    const { x, y, width, height } = rect;
    if (!overlap(rect, region) || !el.checkVisibility({ visibilityProperty: true })) continue;
    // One that is scrolled out of its list still has a rect. The stack at a point holds only what
    // is really there, also below our own box.
    const middle = [clamp(x + width / 2, window.innerWidth), clamp(y + height / 2, window.innerHeight)];
    const stack = document.elementsFromPoint(...middle);
    // Apps disables its refresh button while the list loads. It is already drawn, but
    // pointer-events: none leaves just its row in the hit stack until it is enabled.
    if (stack.includes(el) || (el.disabled && stack.includes(el.parentElement))) found.push({ el, rect });
  }
  return found;
}
const clamp = (value, end) => Math.max(1, Math.min(value, end - 1));

/** The controls around a corner of the page, for the pill. */
export function aroundCorner({ side, edge }, view) {
  const region = {
    x: side === "right" ? view.x + view.width - PILL_REACH * 1.5 : view.x,
    y: edge === "top" ? 0 : view.height - PILL_REACH,
    width: PILL_REACH * 1.5,
    height: PILL_REACH,
  };
  return controlsIn(region).map(({ rect }) => rect);
}

/** A row that begins lower than this is content, not the page's header. */
const HEADER_END = 160;
/** Where the box stands on a page that has no buttons over it. */
export const NO_BUTTONS = 112;

/** The header of a widget is lower than this; what is higher holds its content too. */
const HIGHEST_HEADER = 60;

/** On a dashboard without a tab row the first thing at the top is a widget, and the pill stands in its header
    line: { x, width, middle, taken }. middle: how far down its buttons have their middle. taken: the rects of what
    is in that line, and of the frame under it, whose own buttons nobody outside can see. Of several widgets at
    the top it is the one at that side. With tabs, use their row instead. */
export function headerLine({ side, edge }) {
  if (edge !== "top" || !find("dashboard.grid")) return null;
  const tabs = tabBar();
  if (tabs && tabs.getBoundingClientRect().top < HEADER_END) {
    const row = rectOf(tabs.closest(selectors["dashboard.widget"]) ?? tabs);
    const button = rectOf(tabs.querySelector("button"));
    return { ...row, middle: button.y + button.height / 2, taken: controlsIn(row).map(({ rect }) => rect) };
  }
  const cards = [...document.querySelectorAll(selectors["dashboard.widget"])]
    .map((card) => ({ card, rect: rectOf(card) })).filter(({ rect }) => rect.width > 0);
  const top = Math.min(...cards.map(({ rect }) => rect.y));
  const [first] = cards.filter(({ rect }) => rect.y < top + 20)
    .sort((a, b) => (side === "right" ? b.rect.x + b.rect.width - a.rect.x - a.rect.width : a.rect.x - b.rect.x));
  let header = first?.card.querySelector("button");
  if (!header) return null;
  while (header.parentElement !== first.card && header.parentElement.offsetHeight <= HIGHEST_HEADER) header = header.parentElement;
  const { x, y, width } = rectOf(header);
  if (y < 0 || y > first.rect.y + HIGHEST_HEADER / 2) return null;
  const said = (el) => el.matches("button, input, svg, img") || [...el.childNodes].some((node) => node.nodeType === Node.TEXT_NODE && node.data.trim());
  const taken = [...header.querySelectorAll("*")].filter((el) => said(el) && el.checkVisibility()).concat([...first.card.querySelectorAll("iframe")]);
  const last = rectOf([...header.querySelectorAll("button")].at(-1) ?? header);
  const frame = first.card.querySelector("iframe")?.getBoundingClientRect();
  const frameTop = frame?.top ?? rectOf(header).y + rectOf(header).height;
  const frameHead = { x: first.rect.x, y: frameTop, width: first.rect.width, height: 48 };
  return { x, width, middle: Math.round(last.y + last.height / 2), taken: taken.map(rectOf), frameHead };
}

/** How far down the box starts so that the page's own buttons over it stay free. `column` is the
    box's { x, width }. null when it cannot be told now: the page is scrolled or covered. */
export function restHeight(column, { dashboard, settled } = {}) {
  const page = find("page.workarea");
  if (!page || page.scrollTop > 0 || pageIsCovered()) return null;
  // An empty work area and a dashboard whose widgets are still mounting have no row yet.
  const grid = find("dashboard.grid");
  if ((dashboard && !grid) || !page.firstElementChild) return null;
  const over = controlsIn({ ...column, y: 0, height: HEADER_END })
    // Section headers and cards go over the whole width; they are no buttons of the page.
    .filter(({ rect }) => rect.y < HEADER_END && rect.width < page.clientWidth * 0.6);
  if (grid) {
    const tabs = tabBar()?.closest(selectors["dashboard.widget"])?.getBoundingClientRect();
    if (tabs && tabs.top < HEADER_END) return Math.round(tabs.bottom + 10);
    const first = find("dashboard.widget", grid);
    if (!first || !first.querySelector("button")) return null;
    // The tabs' outer buttons can precede the tab strip itself.
    if (!tabs && first.offsetHeight === HIGHEST_HEADER) return null;
    // Without tabs: under the buttons of the widget that is there.
    const top = Math.min(...over.map(({ rect }) => rect.y));
    const row = over.filter(({ rect }) => rect.y < top + 20);
    return row.length ? Math.round(Math.max(...row.map(({ rect }) => rect.y + rect.height)) + 12) : settled ? NO_BUTTONS : null;
  }
  if (!over.length) return settled && page.querySelector(CONTROLS) ? NO_BUTTONS : null;
  return Math.max(NO_BUTTONS, Math.round(Math.max(...over.map(({ rect }) => rect.y + rect.height)) + 12));
}

/** How wide the pill can be without extending over text or a control. Look only in the strip
    beside its round end. Prune whole cards and rows before reading individual text runs. */
export function freeWidth(spot, side, view, widest, taken) {
  const left = side === "right";
  const anchor = left ? spot.x + spot.width : spot.x;
  let room = Math.min(widest, left ? anchor - view.x - 8 : view.x + view.width - anchor - 8);
  const strip = { ...spot, x: left ? anchor - room : anchor, width: room };
  const block = (rect) => {
    if (!overlap(strip, rect)) return;
    const gap = left ? anchor - rect.x - rect.width : rect.x - anchor;
    room = Math.min(room, gap - 6);
  };
  taken.forEach(block);
  const range = document.createRange();
  const visit = (el) => {
    if (room <= spot.width) return;
    const rect = rectOf(el);
    if (rect.width && rect.height && !overlap(strip, rect)) return;
    if (el.matches("iframe, img, canvas, svg, button, input, select, textarea, a[href], [role=button]")) {
      if (el.checkVisibility({ visibilityProperty: true })) block(rect);
      return;
    }
    for (const child of el.childNodes) {
      if (child.nodeType === Node.ELEMENT_NODE) visit(child);
      else if (child.nodeType === Node.TEXT_NODE && child.data.trim() && el.checkVisibility({ visibilityProperty: true })) {
        range.selectNodeContents(child);
        for (const run of range.getClientRects()) block(run);
      }
    }
  };
  const page = find("page.middle") ?? find("page.workarea");
  if (page) visit(page);
  return Math.max(spot.width, Math.floor(room));
}
