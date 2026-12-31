// What the user sees, in few words: the command `read` (protocol section 4).

import { CommandError } from "../core/errors.js";
import { here } from "../core/router.js";
import { dashboardEntry, find, findPlace, placeNames, widgetsLoad } from "../core/selectors.js";
import { settle } from "../core/settle.js";
import { state } from "../core/state.js";
import {
  controls, inChat, isHeading, kindOf, label, openLayer, short, stateOf as controlState, surrounding,
  textOf, texts, tidy, visible, withoutKeys,
} from "./elements.js";
import { giveRef, keepCount, refs, resolve } from "./targets.js";
import { cards, inView, nameOf, stateOf, uuidOf } from "./widgets.js";
import { shown } from "./view.js";
import { comes, young } from "./young.js";

const MOST = { text: 3000, controls: 120, headings: 15 };
/** A whole result may have 6,000 characters; this is what the envelope and `page` leave. */
const ROOM = 5500;

/** The controls as [ref, kind, label, state?]; same labels are told apart by what is beside them. */
function list(found) {
  const twins = new Map();
  const rows = found.map((el) => ({ el, kind: kindOf(el), name: label(el) }));
  for (const { el, name } of rows) twins.set(name, [...(twins.get(name) ?? []), el]);
  return rows.map(({ el, kind, name }) => {
    const others = twins.get(name);
    const beside = others.length > 1 ? surrounding(el, others) : "";
    const state = controlState(el);
    return [giveRef(el), kind, beside && beside !== name ? `${name || "no label"} (in ${beside})` : name || "no label", ...(state ? [state] : [])];
  });
}

/** The words of an element. On a long page that was scrolled they begin with what is in view. */
function words(el) {
  const all = withoutKeys((el.innerText ?? "").replace(/[ \t\u00a0]+/g, " ").replace(/ ?\n[\s]*/g, "\n").trim());
  if (all.length <= MOST.text) return { text: all, cut: false };
  let from = 0;
  for (const each of texts(el)) {
    if (!shown(each)) continue;
    from = Math.max(0, all.indexOf(withoutKeys(textOf(each)).slice(0, 60)));
    break;
  }
  from = Math.min(from, all.length - MOST.text);
  return { text: all.slice(from, from + MOST.text).trim(), cut: true };
}

/** On a dashboard the widgets in view come first; then the rest as far as there is room. */
function widgetWords(all) {
  const parts = [...all.filter(inView), ...all.filter((card) => !inView(card))].map((card) => words(card).text).filter(Boolean);
  const text = parts.join("\n\n");
  return { text: text.slice(0, MOST.text).trim(), cut: text.length > MOST.text };
}

/** Shortens text and controls in turn until the whole fits. */
function squeeze(data) {
  const size = () => JSON.stringify(data).length;
  while (size() > ROOM) {
    data.cut = true;
    const over = size() - ROOM;
    if ((data.text?.length ?? 0) > 1200) data.text = data.text.slice(0, Math.max(1200, data.text.length - over)).trim();
    else if (data.controls?.length > 10) data.controls.splice(-Math.max(1, Math.ceil(over / 60)));
    else if (data.widgets?.length > 10) data.widgets.pop();
    else if (data.text) data.text = data.text.slice(0, Math.max(0, data.text.length - over)).trim();
    else break;
  }
  return data;
}

/** The page's title: the dashboard's name, what their sidebar marks as open, else its first heading. */
function titleOf(headings) {
  const { dashboard_id: id } = here();
  const entry = id && dashboardEntry(id);
  const name = id && (state.map.get(id)?.name || (entry && short(textOf(entry))));
  if (name) return name;
  const current = find("sidebar.current");
  return (current && visible(current) && label(current)) || headings[0] || document.title;
}

export async function read({ detail = "summary", target, query } = {}, { signal } = {}) {
  if (!["summary", "full"].includes(detail)) throw new CommandError("bad_args", "`detail` must be summary or full.");
  if (young()) {
    await comes(() => { const area = find("page.workarea"); return area?.innerText.trim() && !widgetsLoad(); }, signal);
    await settle({ quiet: 250, max: 1500, signal });
  }
  // First the target: it may be a ref of the read before this one.
  const inside = target === undefined ? null : await resolve(target, { signal, stay: true });
  refs.clear();
  const layer = openLayer();
  const area = inside?.el ?? find("page.workarea");
  const all = cards();
  const within = inside ? all.filter((card) => inside.el.contains(card)) : all;

  const headings = [];
  for (const el of texts(area)) {
    if (headings.length === MOST.headings) break;
    if (!inside && all.some((card) => card.contains(el))) continue;
    const text = short(textOf(el), 100);
    if (isHeading(el) && !headings.includes(text)) headings.push(text);
  }
  const data = {
    title: inside ? inside.label : titleOf(headings),
    headings,
    widgets: within.map((card) => ({ uuid: uuidOf(card), name: nameOf(card), state: stateOf(card), visible: inView(card) })),
  };
  if (layer?.kind === "dialog") data.dialog = layer.title || "without a title";
  if (layer?.kind === "menu") data.menu = layer.title || "open";
  if (!inside) data.places = placeNames.filter((name) => { const el = findPlace(name); return el && visible(el); });

  // While a dialog or menu is open nothing behind it can be used.
  const scope = inside?.el ?? layer?.el ?? document.body;
  const wanted = tidy(query).toLowerCase();
  const found = controls(scope).filter((el) => el !== inside?.el && (!wanted || label(el).toLowerCase().includes(wanted)));
  data.counts = { widgets: within.length, controls: found.length };

  if (detail === "full") {
    const read = !inside && !layer && all.length ? widgetWords(all) : words(inside?.el ?? layer?.el ?? area);
    data.text = read.text;
    if (read.cut) data.cut = true;
  }
  if (detail === "full" || wanted) {
    // What can be seen now counts more, then the page before the sidebar.
    const bar = find("sidebar.nav");
    const weight = (el) => (shown(el) ? 0 : 2) + (bar?.contains(el) || inChat(el) ? 1 : 0);
    const order = found.map((el, i) => ({ el, i, w: weight(el) })).sort((a, b) => a.w - b.w || a.i - b.i);
    if (order.length > MOST.controls) data.cut = true;
    data.controls = list(order.slice(0, MOST.controls).map(({ el }) => el));
  }
  squeeze(data);
  if (data.controls) {
    const left = new Set(data.controls.map(([ref]) => ref));
    for (const ref of [...refs.keys()]) if (!left.has(ref)) refs.delete(ref);
    data.counts.listed = data.controls.length;
    keepCount();
  }
  return data;
}
