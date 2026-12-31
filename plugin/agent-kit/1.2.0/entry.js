// Agent Kit for FINOS Workspace: a table, a chart and a row of headline figures.
// One module serves the three widgets; `meta.widgetId` says which one a frame draws.
// Every widget takes rows plus a short description of how to draw them. A chat component
// carries both in its data; a backend may return plain rows and put the description in
// widgets.json under data["kit-table"], data["kit-chart"] or data["kit-kpi"].

const SERIES_LIMIT = 6;
const FIGURE_LIMIT = 8;
const ROW_STEP = 200;
// Up to this content width a card is as narrow as a chat card. Keep in step with entry.css.
const NARROW = 440;
const SVG = "http://www.w3.org/2000/svg";
const CHART_TYPES = ["line", "bar", "area"];
const KINDS = ["text", "number", "percent", "money", "date"];
const DATE_STYLES = {
  full: { day: "numeric", month: "short", year: "numeric" },
  day: { day: "numeric", month: "short" },
  month: { month: "short", year: "numeric" },
};
const NUMERIC_KINDS = ["number", "percent", "money"];
const TONES = ["good", "bad", "warn"];
const BLANK = "\u2013";
const MINUS = "\u2212";
const CURRENCY = /^[A-Z]{3}$/;
const NUMBER_TEXT = /^\s*-?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?\s*$/i;
const ISO_DATE =
  /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$/;

// ---------- reading the data ----------

const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
const isBlank = (value) => value === null || value === undefined || value === "";
const textOf = (value) => (isObject(value) || Array.isArray(value) ? JSON.stringify(value) : String(value));

export function toNumber(value) {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value === "string" && NUMBER_TEXT.test(value)) return Number(value);
  return null;
}

// Returns the parts of an ISO date or date-time, or null when the text is neither.
function dateParts(value) {
  if (typeof value !== "string") return null;
  const match = ISO_DATE.exec(value);
  if (!match) return null;
  const [, year, month, day, hour, minute, zone] = match;
  const calendar = new Date(Date.UTC(+year, +month - 1, +day));
  if (calendar.getUTCMonth() !== +month - 1 || calendar.getUTCDate() !== +day) return null;
  if (hour === undefined) return { stamp: calendar.getTime(), timed: false, zoned: false };
  if (+hour > 23 || +minute > 59) return null;
  const stamp = zone ? Date.parse(value.replace(" ", "T")) : calendar.getTime() + (+hour * 60 + +minute) * 60000;
  return Number.isFinite(stamp) ? { stamp, timed: true, zoned: Boolean(zone) } : null;
}

export function readView(data, definition) {
  const defaults = isObject(definition) ? definition : {};
  if (isBlank(data)) return { state: "empty", rows: [], how: defaults };
  let rows = data;
  let how = defaults;
  if (isObject(data)) {
    const { rows: own, ...rest } = data;
    rows = own;
    how = { ...defaults, ...rest };
  }
  if (!Array.isArray(rows)) return { state: "bad", rows: [], how };
  const usable = rows.filter(isObject);
  if (rows.length && !usable.length) return { state: "bad", rows: [], how };
  // `whole`: the rows came with their description, as an agent sends them to a card of the chat.
  return { state: usable.length ? "ok" : "empty", rows: usable, how, whole: isObject(data) };
}

export function rowsForAgent(data, definition) {
  return readView(data, definition).rows.map((row) =>
    Object.fromEntries(
      Object.entries(row).map(([key, value]) => [
        key,
        isObject(value) || Array.isArray(value) ? JSON.stringify(value) : value,
      ]),
    ),
  );
}

function humanize(key) {
  const words = String(key).replace(/[_]+/g, " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : String(key);
}

function keysOf(rows) {
  const keys = new Set();
  for (const row of rows) for (const key of Object.keys(row)) keys.add(key);
  return [...keys];
}

function inferKind(values) {
  const filled = values.filter((value) => !isBlank(value));
  if (!filled.length) return "text";
  if (filled.every((value) => typeof value === "number")) return "number";
  if (filled.every((value) => dateParts(value))) return "date";
  return "text";
}

// Decimals that suit a whole column: none when every number in it is whole.
function digitsFor(values, fallback) {
  const numbers = values.map(toNumber).filter((value) => value !== null);
  return numbers.length && numbers.every(Number.isInteger) ? 0 : fallback;
}

const validDigits = (value) => Number.isInteger(value) && value >= 0 && value <= 8;

export function columnsOf(rows, declared, decimals = 2) {
  const listed = Array.isArray(declared)
    ? declared.filter((column) => isObject(column) && typeof column.key === "string")
    : [];
  const specs = listed.length ? listed : keysOf(rows).map((key) => ({ key }));
  return specs.map((spec) => {
    const values = rows.map((row) => row[spec.key]);
    const kind = KINDS.includes(spec.kind) ? spec.kind : inferKind(values);
    return {
      key: spec.key,
      label: typeof spec.label === "string" && spec.label ? spec.label : humanize(spec.key),
      kind,
      numeric: NUMERIC_KINDS.includes(kind),
      currency: CURRENCY.test(spec.currency ?? "") ? spec.currency : undefined,
      digits: validDigits(spec.decimals) ? spec.decimals : digitsFor(values, decimals),
      signed: NUMERIC_KINDS.includes(kind) && spec.signed === true,
      tone: NUMERIC_KINDS.includes(kind) && spec.tone === true,
      tones: isObject(spec.tones) ? spec.tones : undefined,
      keep: spec.keep === true,
    };
  });
}

// -1, 0 or 1. A number that rounds to nothing at the decimals shown has no sign.
export const signOf = (value, digits) => (Math.abs(value) < 0.5 * 10 ** -digits ? 0 : Math.sign(value));

// ---------- writing numbers and dates ----------

export function formats(locale, decimals = 2) {
  let tag = "en-US";
  try {
    tag = Intl.getCanonicalLocales(locale || tag)[0] ?? tag;
    new Intl.NumberFormat(tag);
  } catch {
    tag = "en-US";
  }
  const cache = new Map();
  const cached = (make, options) => {
    const key = make.name + JSON.stringify(options);
    if (!cache.has(key)) cache.set(key, new make(tag, options));
    return cache.get(key);
  };

  function number(value, how = {}) {
    const { kind = "number", currency, digits = decimals, compact = false, figures, signed = false, trim = false } = how;
    const sign = signOf(value, digits);
    const size = sign ? Math.abs(kind === "percent" ? value / 100 : value) : 0;
    const options = compact
      ? { notation: "compact", ...(figures ? { maximumSignificantDigits: figures } : { minimumFractionDigits: 0, maximumFractionDigits: Math.max(1, Math.min(digits, 2)) }) }
      : { minimumFractionDigits: trim ? 0 : digits, maximumFractionDigits: digits };
    if (kind === "percent") options.style = "percent";
    if (kind === "money" && currency && CURRENCY.test(currency))
      Object.assign(options, { style: "currency", currency, currencyDisplay: "narrowSymbol" });
    const text = cached(Intl.NumberFormat, options).format(size);
    // As in a finance table: the sign goes first, ahead of the currency, and a loss gets a
    // true minus sign, which is as wide as the plus.
    if (sign < 0) return MINUS + text;
    return signed && sign > 0 ? `+${text}` : text;
  }

  // Always with the month as a word: 10/11/26 is another day on the other side of an ocean.
  // "brief" leaves out the year when it is this one, as mail programs do.
  function date(value, style = "full") {
    const parts = dateParts(value);
    if (!parts) return isBlank(value) ? BLANK : textOf(value);
    const brief = style === "brief" && new Date(parts.stamp).getUTCFullYear() === new Date().getFullYear();
    const options = { ...(DATE_STYLES[style] ?? (brief ? DATE_STYLES.day : DATE_STYLES.full)) };
    if (parts.timed && (style === "full" || style === "brief")) Object.assign(options, { hour: "2-digit", minute: "2-digit" });
    // A time written with its zone is shown in the reader's zone; anything else as written.
    if (!parts.zoned) options.timeZone = "UTC";
    return cached(Intl.DateTimeFormat, options).format(parts.stamp);
  }

  function cell(value, column, dateStyle) {
    if (isBlank(value)) return BLANK;
    if (column.kind === "date") return date(value, dateStyle);
    const amount = column.numeric ? toNumber(value) : null;
    if (amount === null) return textOf(value);
    return number(amount, column);
  }

  return { locale: tag, decimals, number, date, cell, collator: new Intl.Collator(tag, { numeric: true, sensitivity: "base" }) };
}

// ---------- sorting ----------

export function sortRows(rows, column, direction, collator) {
  if (!column) return rows;
  const sign = direction === "desc" ? -1 : 1;
  const read = (row) => {
    const value = row[column.key];
    if (isBlank(value)) return null;
    if (column.numeric) return toNumber(value) ?? textOf(value);
    if (column.kind === "date") return dateParts(value)?.stamp ?? textOf(value);
    return textOf(value);
  };
  return rows
    .map((row, index) => ({ row, index, value: read(row) }))
    .sort((a, b) => {
      if (a.value === null || b.value === null)
        return a.value === b.value ? a.index - b.index : a.value === null ? 1 : -1;
      const left = typeof a.value === "number";
      const right = typeof b.value === "number";
      if (left !== right) return left ? -1 : 1;
      const order = left ? a.value - b.value : collator.compare(a.value, b.value);
      return order * sign || a.index - b.index;
    })
    .map((item) => item.row);
}

// Numbers are most wanted largest first, names and dates smallest first; a third press
// gives the order the data came in.
export function nextSort(current, column) {
  const first = column.numeric ? "desc" : "asc";
  if (current?.key !== column.key) return { key: column.key, direction: first };
  if (current.direction === first) return { key: column.key, direction: first === "asc" ? "desc" : "asc" };
  return null;
}

// ---------- the chart's model ----------

// Two series on opposite sides of zero, such as long and short, share one line of bars.
export function facingOf(series) {
  if (series.length !== 2) return false;
  const side = ({ values }) => {
    const signs = new Set(values.map((value) => Math.sign(value ?? 0)));
    signs.delete(0);
    return signs.size === 1 ? [...signs][0] : 0;
  };
  return side(series[0]) * side(series[1]) === -1;
}

export function chartOf(view, decimals = 2) {
  const { rows, how } = view;
  const columns = columnsOf(rows, undefined, decimals);
  const has = (key) => columns.some((column) => column.key === key);
  const x = has(how.x)
    ? how.x
    : (columns.find((c) => c.kind === "date") ?? columns.find((c) => c.kind === "text") ?? columns[0])?.key;

  const numeric = (key) => rows.some((row) => toNumber(row[key]) !== null);
  const asked = Array.isArray(how.series)
    ? how.series.filter((series) => isObject(series) && typeof series.column === "string" && numeric(series.column))
    : columns.filter((c) => c.kind === "number" && c.key !== x).map((c) => ({ column: c.key }));
  if (!asked.length) return null;

  const series = asked.slice(0, SERIES_LIMIT).map((spec, slot) => ({
    slot,
    column: spec.column,
    name: typeof spec.name === "string" && spec.name ? spec.name : humanize(spec.column),
    values: rows.map((row) => toNumber(row[spec.column])),
  }));
  const kind = NUMERIC_KINDS.includes(how.kind) ? how.kind : "number";
  const labels = rows.map((row) => row[x]);
  const stamps = labels.map((label) => dateParts(label)?.stamp);
  const dated = labels.length > 0 && stamps.every((stamp) => stamp !== undefined);
  return {
    type: CHART_TYPES.includes(how.type) ? how.type : "line",
    x,
    xLabel: typeof how.x_label === "string" ? how.x_label : "",
    yLabel: typeof how.y_label === "string" ? how.y_label : "",
    labels,
    dated,
    days: dated ? (Math.max(...stamps) - Math.min(...stamps)) / 86400000 : 0,
    series,
    dropped: asked.length - series.length,
    facing: facingOf(series),
    horizontal: typeof how.horizontal === "boolean" ? how.horizontal : undefined,
    kind,
    currency: CURRENCY.test(how.currency ?? "") ? how.currency : undefined,
    digits: validDigits(how.decimals)
      ? how.decimals
      : digitsFor(
          series.flatMap((s) => s.values),
          decimals,
        ),
  };
}

// A scale from round numbers that holds min and max, with about `target` steps.
export function niceScale(min, max, target) {
  let low = min;
  let high = max;
  if (low === high && low === 0) high = 1;
  if (low === high) {
    const pad = Math.abs(low) * 0.1;
    low -= pad;
    high += pad;
  }
  const raw = (high - low) / Math.max(1, target);
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= raw * (1 - 1e-9));
  const first = Math.floor(low / step + 1e-9);
  const last = Math.ceil(high / step - 1e-9);
  const round = (value) => Number(value.toPrecision(12));
  const ticks = [];
  for (let i = first; i <= last; i += 1) ticks.push(round(i * step));
  let digits = 0;
  while (digits < 8 && Math.abs(step * 10 ** digits - Math.round(step * 10 ** digits)) > 1e-6) digits += 1;
  return { low: ticks[0], high: ticks[ticks.length - 1], step, digits, ticks };
}

export function figuresOf(view, decimals = 2) {
  const { rows, how } = view;
  const columns = columnsOf(rows, undefined, decimals);
  const present = new Set(columns.map((column) => column.key));
  const pick = (chosen, usual, fallback) =>
    typeof chosen === "string" && present.has(chosen) ? chosen : present.has(usual) ? usual : fallback?.key;
  const label = pick(how.label, "label", columns.find((c) => c.kind === "text"));
  const value = pick(how.value, "value", columns.find((c) => c.numeric));
  const change = pick(how.change, "change");
  if (!value) return [];
  return rows.map((row) => {
    const own = (key) => row[key] ?? how[key];
    const kind = own("kind");
    const amount = toNumber(row[value]);
    return {
      label: isBlank(row[label]) ? "" : textOf(row[label]),
      amount,
      text: isBlank(row[value]) ? BLANK : textOf(row[value]),
      change: change ? toNumber(row[change]) : null,
      kind: NUMERIC_KINDS.includes(kind) ? kind : "number",
      currency: CURRENCY.test(own("currency") ?? "") ? own("currency") : undefined,
      digits: validDigits(own("decimals")) ? own("decimals") : digitsFor([row[value]], decimals),
      signed: row.signed === true,
      tone: row.tone === true,
      changeKind: NUMERIC_KINDS.includes(own("change_kind")) ? own("change_kind") : "percent",
      good: own("good") === "down" ? "down" : "up",
      note: typeof row.note === "string" ? row.note : "",
    };
  });
}

// ---------- building elements ----------

function element(namespace, tag, attributes, children) {
  const node = namespace ? document.createElementNS(namespace, tag) : document.createElement(tag);
  for (const [name, value] of Object.entries(attributes ?? {})) {
    if (value === undefined || value === null || value === false || value === "") continue;
    if (name === "text") node.textContent = value;
    else node.setAttribute(name, value === true ? "" : String(value));
  }
  node.append(...children.filter(Boolean));
  return node;
}

const h = (tag, attributes, ...children) => element(null, tag, attributes, children);
const s = (tag, attributes, ...children) => element(SVG, tag, attributes, children);

function luminance(color) {
  const match = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(color ?? "");
  if (!match) return null;
  const [r, g, b] = match.slice(1).map((pair) => {
    const channel = parseInt(pair, 16) / 255;
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

// A theme color that would not be legible on the surface is left to the built-in one.
function legible(color, surface, ratio) {
  const a = luminance(color);
  const b = luminance(surface);
  if (a === null || b === null) return color;
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05) >= ratio ? color : undefined;
}

function applyTheme(root, theme) {
  const mode = theme?.mode === "light" ? "light" : "dark";
  const tokens = theme?.tokens ?? {};
  const surface = tokens.background ?? tokens.card;
  const behind = surface ?? (mode === "light" ? "#ffffff" : "#0b2432");
  root.setAttribute("data-mode", mode);
  const values = {
    "--kit-bg": surface,
    "--kit-fg": legible(tokens.foreground ?? tokens["card-foreground"], behind, 4.5),
    "--kit-brand": legible(tokens[mode === "dark" ? "brand-lighter" : "brand-main"], behind, 3),
    "--kit-good": legible(tokens["alert-success"], behind, 4.5),
    "--kit-bad": legible(tokens["alert-error"], behind, 4.5),
    "--kit-warn": legible(tokens["alert-warning"], behind, 4.5),
  };
  for (const [name, value] of Object.entries(values)) {
    if (value) root.style.setProperty(name, value);
    else root.style.removeProperty(name);
  }
  root.style.fontFamily = tokens["font-family"] ?? "";
}

let ruler;
export function textWidth(text, font, face = "11px") {
  ruler ??= document.createElement("canvas").getContext("2d");
  ruler.font = `${face} ${font}`;
  return ruler.measureText(text).width;
}

// Widths are measured, so measure again when the card's font has arrived. Returns how to forget it.
function whenFontArrives(font, then) {
  const face = `11px ${font}`;
  let gone = false;
  if (!document.fonts.check(face))
    document.fonts.load(face).then(
      () => gone || then(),
      () => {}, // without the font, the fallback's widths already hold
    );
  return () => {
    gone = true;
  };
}

const message = (text) => h("p", { class: "kit-message", role: "status", text });

function heading(title, action) {
  if (!title && !action) return null;
  return h("header", { class: "kit-head" }, h("div", { class: "kit-title", text: title, title }), action);
}

// ---------- table ----------

// The width a text column is given before a further column finds room: the names of the rows, and the
// texts that stay, are worth more than the others, and a narrow card has less to give. A column that
// has to stay may take it down to SNUG. In the full table a text takes at most ROOMY.
const EASY = { names: 200, others: 176 };
const TIGHT = { names: 156, others: 116 };
const SNUG = 78;
const ROOMY = 260;
// The place at the right of the head for the button that shows the columns left out.
const REST = 36;
// A card in the chat is as high as its kind says, not as its content: rows there open up to this
// height before room is left over, and up to SPARE of it is an ordinary margin.
const OPEN_ROW = 42;
const SPARE = 28;

// Which columns a card of this width shows, whole, and how wide each of them is. `natural` is the
// width at which nothing in a column is cut. What names the row always stays: the first column, or
// the first two where a rank or a date stands before the words that name it. Then come the
// columns marked `keep`, then the others in their order; a narrow card takes its words last.
export function layoutOf(columns, natural, room, { narrow = false, all = false } = {}) {
  const every = columns.map((_, i) => i);
  const soft = (i) => columns[i].kind === "text" && natural[i] > SNUG;
  const least = (i, floor) => (soft(i) ? Math.min(natural[i], floor) : natural[i]);
  const total = (list, floor) => list.reduce((sum, i) => sum + least(i, floor), 0);
  const floor = narrow ? TIGHT : EASY;
  const read = (list) => list.reduce((sum, i) => sum + least(i, stays(i) ? floor.names : floor.others), 0);

  const lead = columns.findIndex((column) => column.kind === "text") === 1 ? 2 : 1;
  const stays = (i) => i < lead || columns[i].keep;
  const fits = (every.every(stays) ? total(every, SNUG) : read(every)) <= room;

  let shown = every;
  let space = room;
  if (!fits) {
    space = room - REST;
    if (!all) {
      shown = every.filter(stays);
      while (shown.length > 1 && total(shown, SNUG) > space) shown.pop();
      const others = every.filter((i) => !stays(i));
      const words = (i) => columns[i].kind === "text";
      if (narrow) others.sort((a, b) => words(a) - words(b));
      for (const i of others) {
        if (read([...shown, i]) > space) break;
        shown.push(i);
      }
      shown.sort((a, b) => a - b);
    }
  }
  const spread = all && !fits;

  // The texts share what the other columns leave; no text gets more than it needs.
  const texts = shown.filter(soft).sort((a, b) => natural[a] - natural[b]);
  let left = space - total(shown.filter((i) => !soft(i)), 0);
  const widths = new Map(shown.map((i) => [i, natural[i]]));
  texts.forEach((i, at) => {
    const width = spread ? ROOMY : Math.max(0, left / (texts.length - at));
    widths.set(i, Math.min(natural[i], width));
    left -= widths.get(i);
  });
  const used = shown.reduce((sum, i) => sum + widths.get(i), 0);
  const stretch = used < space ? space / used : 1;
  return {
    shown,
    widths: shown.map((i) => Math.floor(widths.get(i) * stretch * 100) / 100),
    out: every.filter((i) => !shown.includes(i)),
    more: shown.length < columns.length || spread,
  };
}

function toneOf(value, column) {
  const amount = column.tone ? toNumber(value) : null;
  const sign = amount === null ? 0 : signOf(amount, column.digits);
  return sign > 0 ? "kit-good" : sign < 0 ? "kit-bad" : "";
}

// The tone a word was given, such as {"breach": "bad"}.
function toneOfWord(value, column) {
  const tone = column.tones && !isBlank(value) && Object.hasOwn(column.tones, value) ? column.tones[value] : "";
  return TONES.includes(tone) ? tone : "";
}

const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

function tableBlock({ rows, columns, fmt, font, memory, initialSort, mark, caption, filling }) {
  let sort = memory.sort === undefined ? initialSort : memory.sort;
  if (sort && !columns.some((column) => column.key === sort.key)) sort = null;

  // Whether the card is as narrow as a chat card, and the columns it shows.
  let narrow = false;
  let layout = { shown: columns.map((_, i) => i), widths: [], out: [], more: false };
  const body = h("tbody", null);
  const headers = columns.map((column) => {
    const arrow = h("span", { class: "kit-arrow", "aria-hidden": "true" });
    const name = h("span", { text: column.label });
    const button = h("button", { type: "button", class: "kit-sort" }, name, arrow);
    const cell = h("th", { scope: "col", class: column.numeric && "kit-num" }, button);
    button.addEventListener("click", () => {
      sort = nextSort(sort, column);
      memory.sort = sort;
      memory.shown = 0;
      paint();
      scroller.scrollTop = 0;
      fit();
    });
    return { column, cell, name, arrow };
  });
  // The button that shows the columns left out keeps its place while the table scrolls sideways.
  const rest = h("button", { type: "button", class: "kit-columns" });
  const corner = h("th", { class: "kit-rest", hidden: true }, rest);
  rest.addEventListener("click", () => {
    memory.all = !memory.all;
    if (!memory.all) scroller.scrollLeft = 0;
    fit();
  });
  const cols = columns.map(() => h("col", null));
  const lastCol = h("col", { hidden: true });
  const headRow = h("tr", null, ...headers.map((header) => header.cell), corner);
  const table = h(
    "table",
    { class: `kit-table${mark ? " kit-marking" : ""}`, "aria-label": caption || "Table" },
    h("colgroup", null, ...cols, lastCol),
    h("thead", null, headRow),
    body,
  );
  const scroller = h("div", { class: "kit-scroll" }, table);
  const count = rows.length >= 8 && h("footer", { class: "kit-count" });
  const frame = h("div", { class: "kit-frame" }, scroller, count);
  const edge = () => {
    frame.classList.toggle("kit-more", scroller.scrollLeft + scroller.clientWidth < scroller.scrollWidth - 1);
    frame.classList.toggle("kit-scrolled", scroller.scrollLeft > 0);
  };

  let ordered = rows;
  let shown = 0;
  const marked = (row) => Boolean(mark) && row[mark] === true;
  function rowOf(row) {
    const cells = columns.map((column, i) => {
      const value = row[column.key];
      const text = fmt.cell(value, column, narrow ? "brief" : "full");
      const word = toneOfWord(value, column);
      const shade = column.numeric ? `kit-num ${toneOf(value, column)}`.trim() : text === BLANK && "kit-blank";
      // What the column may cut, and a date without its year, can be read on hover.
      const whole = column.kind === "date" ? fmt.cell(value, column) : text;
      const long = !column.numeric && text.length > 10;
      return h(
        "td",
        { class: shade, title: (long || whole !== text) && whole, text: word ? undefined : text, hidden: !layout.shown.includes(i) },
        word && h("span", { class: `kit-word kit-${word}`, text }),
      );
    });
    const own = marked(row);
    return h(
      "tr",
      { class: own && "kit-marked", "aria-current": own && "true" },
      ...cells,
      h("td", { class: "kit-rest", "aria-hidden": "true", hidden: !layout.more }),
    );
  }
  const more = (wanted = ROW_STEP) => {
    const next = ordered.slice(shown, shown + wanted);
    body.append(...next.map(rowOf));
    shown += next.length;
    memory.shown = shown;
  };
  function paint() {
    const column = columns.find((c) => c.key === sort?.key);
    ordered = sortRows(rows, column, sort?.direction, fmt.collator);
    const wanted = Math.max(ROW_STEP, memory.shown ?? 0);
    body.replaceChildren();
    shown = 0;
    more(wanted);
    headers.forEach(({ column: { key }, cell, arrow }) => {
      const active = sort?.key === key;
      cell.setAttribute("aria-sort", active ? (sort.direction === "asc" ? "ascending" : "descending") : "none");
      arrow.textContent = active ? (sort.direction === "asc" ? "\u25B2" : "\u25BC") : "";
    });
    natural = null;
  }

  // The width at which each column is whole, from the rows on the page. In a narrow card a header
  // may stand on two lines, so it asks for the width of the longer one.
  let natural = null;
  function measure() {
    const wide = (words) => textWidth(words.join(" "), font, "600 11.5px");
    for (const header of headers) {
      const words = header.column.label.split(" ");
      const breaks = words.map((_, i) => Math.max(wide(words.slice(0, i)), wide(words.slice(i))));
      header.line = wide(words);
      header.folded = Math.ceil(Math.min(...breaks)) + 1;
      header.name.style.width = narrow ? `${header.folded}px` : "";
    }
    table.classList.add("kit-measure");
    natural = headers.map(({ cell }) => Math.ceil(cell.getBoundingClientRect().width));
    table.classList.remove("kit-measure");
    for (const { name } of headers) name.style.width = "";
  }

  // The table follows its card: how dates are written, which columns there are and how wide, and
  // how many rows are in sight. The frame's size does not depend on any of it.
  function fit() {
    if (!frame.clientWidth) return;
    if (narrow !== frame.clientWidth <= NARROW) {
      narrow = !narrow;
      paint();
    }
    if (!natural) measure();
    layout = layoutOf(columns, natural, scroller.clientWidth, { narrow, all: memory.all });
    const place = new Map(layout.shown.map((i, at) => [i, layout.widths[at]]));
    const show = (row) => {
      columns.forEach((_, i) => (row.children[i].hidden = !place.has(i)));
      row.lastElementChild.hidden = !layout.more;
    };
    [headRow, ...body.children].forEach(show);
    cols.forEach((col, i) => {
      col.hidden = !place.has(i);
      col.style.width = place.has(i) ? `${place.get(i)}px` : "";
    });
    // A name on two lines is no wider than its words, so that the arrow stands beside them.
    headers.forEach(({ cell, name, line, folded }) => {
      name.style.width = "";
      if (narrow && !cell.hidden && name.getBoundingClientRect().width < line - 1) name.style.width = `${folded}px`;
    });
    lastCol.hidden = !layout.more;
    lastCol.style.width = `${REST}px`;
    table.style.width = `${layout.widths.reduce((sum, width) => sum + width, layout.more ? REST : 0)}px`;

    const spare = layout.out.length || (layout.more ? layoutOf(columns, natural, scroller.clientWidth, { narrow }).out.length : 0);
    rest.textContent = layout.more ? `${layout.out.length ? "+" : MINUS}${spare}` : "";
    const names = layout.out.map((i) => columns[i].label).join(", ");
    rest.title = layout.out.length ? `Show ${plural(spare, "more column")}: ${names}` : "Show fewer columns";
    rest.setAttribute("aria-label", rest.title);
    rest.setAttribute("aria-expanded", String(!layout.out.length));
    if (count) {
      const all = plural(fmt.number(rows.length, { digits: 0 }), "row");
      count.textContent = layout.out.length ? `${all}, ${layout.shown.length} of ${columns.length} columns` : all;
    }

    // Whole rows only: the last one in sight is not cut through its middle.
    scroller.style.height = "";
    table.style.removeProperty("--kit-row");
    if (count) count.hidden = false;
    if (!body.firstElementChild) return edge();
    const row = body.firstElementChild.getBoundingClientRect().height;
    const head = headRow.getBoundingClientRect().height + scroller.offsetHeight - scroller.clientHeight;
    const needed = head + rows.length * row;
    // The foot has nothing to say about rows that are all in sight, when it would push one out.
    if (count && !layout.more && needed <= frame.clientHeight && needed > frame.clientHeight - count.offsetHeight) count.hidden = true;
    const height = frame.clientHeight - (count && !count.hidden ? count.offsetHeight : 0);
    const whole = Math.min(rows.length, Math.max(1, Math.floor((height - head) / row + 0.01)));
    let used = needed;
    if (filling && height > head + whole * row) {
      const open = Math.min(Math.max(row, OPEN_ROW), Math.floor((height - head) / whole));
      table.style.setProperty("--kit-row", `${open}px`);
      used = head + rows.length * open;
      if (whole < rows.length) scroller.style.height = `${head + whole * open}px`;
    } else if (whole < rows.length) scroller.style.height = `${Math.min(height, head + whole * row)}px`;
    if (filling) settle(frame, height - used);
    edge();
  }
  paint();

  let pending = 0;
  const observer = new ResizeObserver(() => {
    pending ||= requestAnimationFrame(() => {
      pending = 0;
      fit();
      reveal();
    });
  });
  observer.observe(frame);
  const forget = whenFontArrives(font, () => {
    natural = null;
    fit();
  });
  scroller.addEventListener("scroll", () => {
    edge();
    memory.scroll = [scroller.scrollTop, scroller.scrollLeft];
    if (Math.abs(scroller.scrollTop - memory.goal) < 2) memory.goal = undefined;
    if (shown < ordered.length && scroller.scrollTop + scroller.clientHeight > scroller.scrollHeight - 240) {
      more();
      // The new rows may hold a longer number.
      natural = null;
      fit();
    }
  });

  // The marked row comes into sight when another one is marked, not at every redraw. A redraw on
  // the way there goes on to the same goal; a reader who takes over is left alone.
  for (const taken of ["wheel", "pointerdown", "keydown"])
    scroller.addEventListener(taken, () => (memory.goal = undefined), { passive: true });
  function reveal() {
    if (!mark || !scroller.clientHeight) return;
    const index = ordered.findIndex(marked);
    const name = index < 0 ? "" : textOf(ordered[index][columns[0]?.key]);
    if (memory.marked === name && memory.goal === undefined) return;
    memory.marked = name;
    memory.goal = undefined;
    if (index < 0) return;
    if (index >= shown) more(index + 1 - shown);
    const row = body.children[index];
    const step = row.offsetHeight;
    const head = headRow.offsetHeight;
    const top = row.offsetTop - head;
    if (top >= scroller.scrollTop && top + step <= scroller.scrollTop + scroller.clientHeight - head) return;
    const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const middle = Math.round((scroller.clientHeight - head) / step / 2 - 0.5);
    const first = Math.max(0, index - middle);
    const goal = Math.min(body.children[first].offsetTop - head, scroller.scrollHeight - scroller.clientHeight);
    memory.goal = goal;
    scroller.scrollTo({ top: goal, behavior: calm ? "instant" : "smooth" });
  }

  return {
    nodes: [frame],
    release() {
      observer.disconnect();
      forget();
      cancelAnimationFrame(pending);
    },
    // Called once the nodes are on the page. The frame may have been redrawn (a refresh, a
    // theme switch): stay where the reader was.
    restore() {
      fit();
      if (memory.scroll) [scroller.scrollTop, scroller.scrollLeft] = memory.scroll;
      reveal();
    },
  };
}

// A card of the chat with little in it holds that in its middle: the same room above and below.
function settle(node, rest) {
  const root = node.closest(".kit");
  root.classList.toggle("kit-settled", rest > SPARE);
  root.style.setProperty("--kit-drop", `${Math.floor(rest / 2)}px`);
}

function drawTable(root, { view, fmt, memory, font }) {
  const { how, rows } = view;
  const columns = columnsOf(rows, how.columns, fmt.decimals);
  const initialSort = isObject(how.sort) && typeof how.sort.key === "string"
    ? { key: how.sort.key, direction: how.sort.direction === "desc" ? "desc" : "asc" }
    : null;
  const mark = typeof how.mark === "string" ? how.mark : "";
  const block = tableBlock({ rows, columns, fmt, font, memory, initialSort, mark, caption: how.title, filling: view.whole });
  root.append(...[heading(how.title), ...block.nodes].filter(Boolean));
  block.restore();
  return block.release;
}

// ---------- chart ----------

const axisDate = (chart) => (chart.days > 400 ? "month" : "day");
const xText = (chart, fmt, index, style) => {
  const label = chart.labels[index];
  if (chart.dated) return fmt.date(label, style);
  return isBlank(label) ? BLANK : textOf(label);
};

// A bar with its free end rounded and its foot square on the baseline.
function barPath(x, width, base, end) {
  const height = Math.abs(end - base);
  const radius = Math.min(4, width / 2, height);
  const toward = end < base ? 1 : -1;
  return [
    `M${x},${base}`,
    `L${x},${end + toward * radius}`,
    `Q${x},${end} ${x + radius},${end}`,
    `L${x + width - radius},${end}`,
    `Q${x + width},${end} ${x + width},${end + toward * radius}`,
    `L${x + width},${base}`,
    "Z",
  ].join("");
}

// How thick each bar of a place is, and where in the place the bars of a series lie.
function lanesOf(chart, place, thickest = 24) {
  const lanes = chart.facing ? 1 : chart.series.length;
  const room = Math.min(place, lanes * thickest + (lanes - 1) * 2);
  const gap = room / lanes >= 5 ? 2 : 0;
  const each = Math.max(1, Math.min(thickest, (room - gap * (lanes - 1)) / lanes));
  const used = each * lanes + gap * (lanes - 1);
  return { each, offset: (slot) => (chart.facing ? 0 : slot * (each + gap)) - used / 2 };
}

// The same, lying: its foot on the line of zero, its free end to the left or the right.
function lyingBar(y, thickness, base, end) {
  const length = Math.abs(end - base);
  const radius = Math.min(4, thickness / 2, length);
  const toward = end < base ? 1 : -1;
  return [
    `M${base},${y}`,
    `L${end + toward * radius},${y}`,
    `Q${end},${y} ${end},${y + radius}`,
    `L${end},${y + thickness - radius}`,
    `Q${end},${y + thickness} ${end + toward * radius},${y + thickness}`,
    `L${base},${y + thickness}`,
    "Z",
  ].join("");
}

// The points of a series split where a value is missing.
function runsOf(values, xAt, yAt) {
  const runs = [[]];
  values.forEach((value, index) => {
    if (value === null) runs.push([]);
    else runs[runs.length - 1].push([xAt(index), yAt(value)]);
  });
  return runs.filter((run) => run.length);
}

// The text, cut with an ellipsis to the room it has.
function clipped(text, room, font) {
  if (textWidth(text, font) <= room) return text;
  const letters = [...text];
  let keep = letters.length - 1;
  const cut = () => `${letters.slice(0, keep).join("").trimEnd()}\u2026`;
  while (keep > 1 && textWidth(cut(), font) > room) keep -= 1;
  return cut();
}

const line = (points) => points.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(2)},${y.toFixed(2)}`).join("");

export function chartSummary(chart) {
  const names = chart.series.map((series) => series.name).join(", ");
  const count = chart.labels.length;
  return `${humanize(chart.type)} chart of ${names}, ${count} ${count === 1 ? "point" : "points"}.`;
}

function paintPlot(plot, chart, fmt, font) {
  const width = plot.clientWidth;
  const height = plot.clientHeight;
  const { type, series } = chart;
  const count = chart.labels.length;
  const bars = type === "bar";
  const present = series.flatMap((item) => item.values).filter((value) => value !== null);
  let min = present.reduce((a, b) => Math.min(a, b), Infinity);
  let max = present.reduce((a, b) => Math.max(a, b), -Infinity);
  if (type !== "line") {
    min = Math.min(0, min);
    max = Math.max(0, max);
  }
  const scale = niceScale(min, max, Math.max(2, Math.floor((height - 40) / 44)));
  const style = { kind: chart.kind, currency: chart.currency };
  // One way of writing numbers for the whole chart, on the axis and beside the marks: short
  // from six figures on, unless two short ticks would then read the same.
  const shortTicks = scale.ticks.map((tick) => fmt.number(tick, { ...style, digits: 2, compact: true }));
  const short =
    present.some((value) => Math.abs(value) >= 100000) && new Set(shortTicks).size === shortTicks.length;
  const tickText = short ? shortTicks : scale.ticks.map((tick) => fmt.number(tick, { ...style, digits: scale.digits }));
  const valueText = (value, exact) => fmt.number(value, { ...style, digits: chart.digits, compact: short && !exact });

  // Value labels sit at the ends of up to four lines, and only when they do not collide.
  const ends =
    !bars && series.length <= 4
      ? series
          .map((item) => {
            let index = item.values.length - 1;
            while (index >= 0 && item.values[index] === null) index -= 1;
            return index < 0 ? null : { item, index, text: valueText(item.values[index]) };
          })
          .filter(Boolean)
      : [];
  const endWidth = Math.max(0, ...ends.map((end) => textWidth(end.text, font)));

  const top = chart.yLabel ? 24 : 10;
  const left = Math.ceil(Math.max(...tickText.map((text) => textWidth(text, font)))) + 8;
  const labelled = ends.length > 0 && width - left - endWidth > 120;
  const right = labelled ? Math.ceil(endWidth) + 14 : 10;
  const plotWidth = Math.max(1, width - left - right);
  const band = plotWidth / count;
  if (bars && (chart.horizontal ?? (!chart.dated && !namesFit(chart, fmt, font, band, 10)))) return paintLying(plot, chart, fmt, font);
  plot.classList.remove("kit-tall");
  const inset = Math.min(8, plotWidth / 4);
  const stride = count > 1 ? (plotWidth - 2 * inset) / (count - 1) : 0;

  // As many x labels as fit without touching. A date left out can be told from its neighbors,
  // a name cannot: names that do not fit side by side take turns on two rows, each with the
  // room of two places.
  const xLabels = chart.labels.map((_, i) => xText(chart, fmt, i, axisDate(chart)));
  const widest = Math.min(120, Math.max(...xLabels.map((text) => textWidth(text, font))));
  const place = bars ? band : stride || plotWidth;
  const twoRows = !chart.dated && widest + 8 > place && place >= 24;
  const every = twoRows ? 1 : Math.max(1, Math.ceil((widest + (chart.dated ? 14 : 8)) / Math.max(1, place)));
  const room = twoRows ? Math.min(120, 2 * place - 6) : 120;

  const bottom = (chart.xLabel ? 36 : 20) + (twoRows ? 13 : 0);
  const plotHeight = Math.max(1, height - top - bottom);

  const yAt = (value) => top + ((scale.high - value) / (scale.high - scale.low)) * plotHeight;
  const xAt = bars
    ? (index) => left + band * (index + 0.5)
    : (index) => (count > 1 ? left + inset + stride * index : left + plotWidth / 2);
  const base = yAt(Math.max(scale.low, Math.min(0, scale.high)));

  const svg = s("svg", { width, height, viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": chartSummary(chart) });
  if (chart.yLabel) svg.append(s("text", { class: "kit-axis-name", x: 0, y: 11, text: chart.yLabel }));
  scale.ticks.forEach((tick, i) => {
    const y = Math.round(yAt(tick)) + 0.5;
    svg.append(
      s("line", { class: "kit-grid", x1: left, x2: left + plotWidth, y1: y, y2: y }),
      s("text", { class: "kit-tick", x: left - 6, y: y + 3.5, "text-anchor": "end", text: tickText[i] }),
    );
  });
  const foot = Math.round(base) + 0.5;
  svg.append(s("line", { class: "kit-base", x1: left, x2: left + plotWidth, y1: foot, y2: foot }));

  // Centered under their place, but kept inside the drawing. A name on one of two rows is
  // cut rather than moved, so that it cannot run into the next one on its row.
  for (let i = 0; i < count; i += every) {
    const text = clipped(xLabels[i], twoRows ? Math.min(room, 2 * Math.min(xAt(i), width - xAt(i))) : room, font);
    const half = textWidth(text, font) / 2;
    const x = Math.max(half, Math.min(width - half, xAt(i)));
    const y = top + plotHeight + 15 + (twoRows && i % 2 ? 13 : 0);
    svg.append(s("text", { class: "kit-tick kit-x", x, y, "text-anchor": "middle", text }));
  }
  if (chart.xLabel)
    svg.append(
      s("text", { class: "kit-axis-name", x: left + plotWidth / 2, y: height - 3, "text-anchor": "middle", text: chart.xLabel }),
    );

  const hoverBand = s("rect", { class: "kit-band", y: top, height: plotHeight, width: band, visibility: "hidden" });
  const cross = s("line", { class: "kit-cross", y1: top, y2: top + plotHeight, visibility: "hidden" });
  svg.append(bars ? hoverBand : cross);

  const columns = [];
  const groups = series.map((item) => {
    const group = s("g", { class: `kit-series kit-s${item.slot + 1}` });
    if (bars) {
      const { each, offset } = lanesOf(chart, band * 0.76);
      item.values.forEach((value, i) => {
        if (value === null) return;
        const x = xAt(i) + offset(item.slot);
        const bar = s("path", { class: "kit-bar", d: barPath(x, each, base, yAt(value)) });
        (columns[i] ??= []).push(bar);
        group.append(bar);
      });
    } else {
      for (const run of runsOf(item.values, xAt, yAt)) {
        if (type === "area" && run.length > 1)
          group.append(
            s("path", { class: "kit-area", d: `${line(run)}L${run[run.length - 1][0]},${base}L${run[0][0]},${base}Z` }),
          );
        if (run.length === 1) group.append(s("circle", { class: "kit-dot", cx: run[0][0], cy: run[0][1], r: 4 }));
        else group.append(s("path", { class: "kit-line", d: line(run) }));
      }
    }
    svg.append(group);
    return group;
  });

  if (bars && (series.length === 1 || chart.facing) && count <= 12) {
    const ends = series.flatMap((item) =>
      item.values.flatMap((value, i) => (value === null || (chart.facing && value === 0) ? [] : { value, i, text: valueText(value) })),
    );
    if (ends.every(({ text }) => textWidth(text, font) <= band - 4))
      for (const { value, i, text } of ends) {
        const y = value < 0 ? yAt(value) + 13 : yAt(value) - 5;
        svg.append(s("text", { class: "kit-value", x: xAt(i), y: Math.min(y, top + plotHeight - 2), "text-anchor": "middle", text }));
      }
  }

  if (!bars) {
    for (const end of ends) {
      const group = groups[end.item.slot];
      group.append(s("circle", { class: "kit-dot", cx: xAt(end.index), cy: yAt(end.item.values[end.index]), r: 4 }));
    }
    if (labelled) {
      const placed = ends.map((end) => ({ ...end, y: yAt(end.item.values[end.index]) })).sort((a, b) => a.y - b.y);
      if (placed.every((end, i) => i === 0 || end.y - placed[i - 1].y >= 13))
        for (const end of placed)
          groups[end.item.slot].append(
            s("text", { class: "kit-value", x: xAt(end.index) + 8, y: end.y + 3.5, text: end.text }),
          );
    }
  }

  const marks = bars ? [] : series.map((item) => s("circle", { class: `kit-dot kit-focus kit-s${item.slot + 1}`, r: 4, visibility: "hidden" }));
  svg.append(...marks);
  const reading = addReading(plot, chart, svg, {
    fmt,
    valueText,
    light(index) {
      (bars ? hoverBand : cross).setAttribute("visibility", index === null ? "hidden" : "visible");
      columns.forEach((list, i) => list?.forEach((bar) => bar.classList.toggle("kit-faded", index !== null && i !== index)));
      marks.forEach((mark, slot) => {
        const value = index === null ? null : series[slot].values[index];
        mark.setAttribute("visibility", value === null ? "hidden" : "visible");
        if (value === null) return;
        mark.setAttribute("cx", xAt(index));
        mark.setAttribute("cy", yAt(value));
      });
      if (index === null) return;
      if (bars) hoverBand.setAttribute("x", left + band * index);
      else for (const end of ["x1", "x2"]) cross.setAttribute(end, xAt(index));
    },
    beside: (index, tip) => {
      const x = xAt(index);
      return [x + 12 + tip.offsetWidth <= width ? x + 12 : x - 12 - tip.offsetWidth, Math.min(top, height - tip.offsetHeight)];
    },
    nearest({ x }) {
      return bars ? Math.floor((x - left) / band) : stride ? Math.round((x - left - inset) / stride) : 0;
    },
  });
  plot.replaceChildren(svg, ...reading);
  return { groups };
}

// Reading a value: the pointer anywhere over the plot, or the arrow keys. `light` marks a place,
// `beside` says where its box goes and `nearest` which place a point of the drawing belongs to.
function addReading(plot, chart, svg, { fmt, valueText, light, beside, nearest }) {
  const count = chart.labels.length;
  const tip = h("div", { class: "kit-tip", hidden: true });
  const spoken = h("div", { class: "kit-spoken", "aria-live": "polite" });
  let active = null;
  function show(index) {
    active = index;
    light(index);
    tip.hidden = index === null;
    if (index === null) {
      spoken.textContent = "";
      return;
    }
    const title = xText(chart, fmt, index, "full");
    const readings = chart.series.map((item) => ({
      item,
      text: item.values[index] === null ? BLANK : valueText(item.values[index], true),
    }));
    tip.replaceChildren(
      h("div", { class: "kit-tip-title", text: title }),
      ...readings.map(({ item, text }) =>
        h(
          "div",
          { class: "kit-tip-row" },
          h("span", { class: `kit-key kit-s${item.slot + 1}` }),
          h("strong", { text }),
          h("span", { class: "kit-tip-name", text: item.name }),
        ),
      ),
    );
    spoken.textContent = `${title}: ${readings.map(({ item, text }) => `${item.name} ${text}`).join(", ")}`;
    const [x, y] = beside(index, tip);
    tip.style.left = `${Math.max(0, x)}px`;
    tip.style.top = `${Math.max(0, y)}px`;
  }
  const point = (event) => {
    const box = svg.getBoundingClientRect();
    const index = nearest({ x: event.clientX - box.left, y: event.clientY - box.top });
    show(Math.max(0, Math.min(count - 1, index)));
  };
  svg.addEventListener("pointermove", point);
  svg.addEventListener("pointerdown", point);
  // A finger that lifts has "left" too; its reading stays until the next touch or blur.
  svg.addEventListener("pointerleave", (event) => event.pointerType === "touch" || show(null));
  const next = () => Math.min(count - 1, (active ?? -1) + 1);
  const previous = () => Math.max(0, (active ?? count) - 1);
  plot.onkeydown = (event) => {
    const moves = {
      ArrowRight: next,
      ArrowDown: next,
      ArrowLeft: previous,
      ArrowUp: previous,
      Home: () => 0,
      End: () => count - 1,
      Escape: () => null,
    };
    if (!moves[event.key]) return;
    event.preventDefault();
    show(moves[event.key]());
  };
  plot.onblur = () => show(null);
  return [tip, spoken];
}

// Names need more room than a bar is wide: then the bars lie down, with the names in full on the
// left and each value at the end of its bar, which needs no axis.
function paintLying(plot, chart, fmt, font) {
  const width = plot.clientWidth;
  const { series } = chart;
  const count = chart.labels.length;
  const lanes = chart.facing ? 1 : series.length;
  const present = series.flatMap((item) => item.values).filter((value) => value !== null);
  const min = Math.min(0, ...present);
  const max = Math.max(0, ...present);
  const compact = present.some((value) => Math.abs(value) >= 100000);
  const valueText = (value, exact) =>
    fmt.number(value, { kind: chart.kind, currency: chart.currency, digits: chart.digits, compact: compact && !exact });

  const top = chart.xLabel || chart.yLabel ? 22 : 2;
  // Every place takes its share of the height. When there are more than fit, the drawing is
  // taller than its card and scrolls, with whole places in sight.
  const least = Math.max(18, lanes * 13 + 5);
  const height = plot.clientHeight;
  const inSight = Math.max(1, Math.floor((height - top) / least));
  const band = Math.min(lanes * 26 + 18, (height - top) / Math.min(count, inSight));
  const tall = Math.max(height, Math.floor(top + band * count));

  const names = chart.labels.map((_, i) => xText(chart, fmt, i, "full"));
  const left = Math.ceil(Math.min(width * 0.5, Math.max(...names.map((name) => textWidth(name, font))))) + 10;
  const ends = series.map((item) =>
    item.values.map((value) => (value === null || (chart.facing && value === 0) ? "" : valueText(value))),
  );
  const widest = (keep) =>
    Math.max(0, ...series.flatMap((item, k) => item.values.map((value, i) => (ends[k][i] && keep(value) ? textWidth(ends[k][i], font) + 6 : 0))));
  const from = left + widest((value) => value < 0);
  const to = Math.max(from + 1, width - (tall > height ? 12 : 4) - widest((value) => value >= 0));
  const xOf = (value) => from + ((value - min) / (max - min || 1)) * (to - from);
  const yOf = (index) => top + band * (index + 0.5);
  const zero = xOf(0);

  const svg = s("svg", { width, height: tall, viewBox: `0 0 ${width} ${tall}`, role: "img", "aria-label": chartSummary(chart) });
  if (chart.xLabel) svg.append(s("text", { class: "kit-axis-name", x: 0, y: 11, text: chart.xLabel }));
  if (chart.yLabel) svg.append(s("text", { class: "kit-axis-name", x: left, y: 11, text: chart.yLabel }));
  const hoverBand = s("rect", { class: "kit-band", x: 0, width, height: band, rx: 4, visibility: "hidden" });
  svg.append(hoverBand);

  const rows = [];
  const { each, offset } = lanesOf(chart, band * 0.72, 22);
  const groups = series.map((item, k) => {
    const group = s("g", { class: `kit-series kit-s${item.slot + 1}` });
    item.values.forEach((value, i) => {
      if (value === null) return;
      const y = yOf(i) + offset(item.slot);
      const bar = s("path", { class: "kit-bar", d: lyingBar(y, each, zero, xOf(value)) });
      (rows[i] ??= []).push(bar);
      group.append(bar);
      if (!ends[k][i]) return;
      const side = value < 0 ? { x: xOf(value) - 5, "text-anchor": "end" } : { x: xOf(value) + 5 };
      group.append(s("text", { class: "kit-value", ...side, y: y + each / 2 + 3.5, text: ends[k][i] }));
    });
    svg.append(group);
    return group;
  });
  svg.append(s("line", { class: "kit-base", x1: Math.round(zero) + 0.5, x2: Math.round(zero) + 0.5, y1: top, y2: top + band * count }));
  names.forEach((name, i) => {
    const text = clipped(name, left - 10, font);
    svg.append(s("text", { class: "kit-tick kit-x", x: 0, y: yOf(i) + 3.5, text }, text !== name && s("title", { text: name })));
  });

  const reading = addReading(plot, chart, svg, {
    fmt,
    valueText,
    light(index) {
      hoverBand.setAttribute("visibility", index === null ? "hidden" : "visible");
      rows.forEach((list, i) => list?.forEach((bar) => bar.classList.toggle("kit-faded", index !== null && i !== index)));
      if (index !== null) hoverBand.setAttribute("y", yOf(index) - band / 2);
    },
    beside(index, tip) {
      const under = yOf(index) + band / 2 + 4;
      const y = under + tip.offsetHeight <= plot.scrollTop + height ? under : yOf(index) - band / 2 - 4 - tip.offsetHeight;
      return [Math.min(left, width - tip.offsetWidth - 4), y];
    },
    nearest: ({ y }) => Math.floor((y - top) / band),
  });
  plot.classList.toggle("kit-tall", tall > height);
  plot.replaceChildren(svg, ...reading);
  return { groups };
}

// Whether the names stand under their bars in one row, none of them cut.
function namesFit(chart, fmt, font, place, edge) {
  const widths = chart.labels.map((_, i) => textWidth(xText(chart, fmt, i, "full"), font));
  const last = widths.length - 1;
  if (Math.max(widths[0], widths[last]) / 2 > place / 2 + edge) return false;
  return widths.every((width, i) => i === 0 || (widths[i - 1] + width) / 2 + 8 <= place);
}

function drawChart(root, { view, fmt, memory, redraw, font }) {
  const chart = chartOf(view, fmt.decimals);
  if (!chart) {
    root.append(...[heading(view.how.title), message("There are no numbers in this data to draw.")].filter(Boolean));
    return undefined;
  }

  // The button says where it leads.
  const toggle = h("button", {
    type: "button",
    class: "kit-toggle",
    title: memory.asTable ? "Show the chart" : "Show the numbers as a table",
    text: memory.asTable ? "Chart" : "Table",
  });
  toggle.addEventListener("click", () => {
    memory.asTable = !memory.asTable;
    memory.refocus = true;
    redraw();
  });
  if (view.how.title || memory.asTable) root.append(heading(view.how.title, toggle));

  if (memory.asTable) {
    const columns = columnsOf(
      view.rows,
      [
        { key: chart.x, label: chart.xLabel || humanize(chart.x), kind: chart.dated ? "date" : "text" },
        ...chart.series.map((item) => ({
          key: item.column,
          label: item.name,
          kind: chart.kind,
          currency: chart.currency,
          decimals: chart.digits,
        })),
      ],
      fmt.decimals,
    );
    const block = tableBlock({ rows: view.rows, columns, fmt, font, memory, initialSort: null, caption: view.how.title });
    root.append(...block.nodes.filter(Boolean));
    block.restore();
    if (memory.refocus) toggle.focus();
    memory.refocus = false;
    return block.release;
  }

  const plot = h("div", { class: "kit-plot", tabindex: "0", "aria-label": `${chartSummary(chart)} Use the arrow keys to read values.` });
  let groups = [];
  let legend;
  if (chart.series.length > 1) {
    const emphasize = (slot) => groups.forEach((group, i) => group.classList.toggle("kit-faded", slot !== null && i !== slot));
    const keys = chart.series.map((item) => {
      const key = h(
        "li",
        { tabindex: "0" },
        h("span", { class: `kit-key kit-s${item.slot + 1} ${chart.type === "line" ? "" : "kit-key-block"}` }),
        h("span", { text: item.name }),
      );
      for (const on of ["pointerenter", "focus"]) key.addEventListener(on, () => emphasize(item.slot));
      for (const off of ["pointerleave", "blur"]) key.addEventListener(off, () => emphasize(null));
      return key;
    });
    legend = h("ul", { class: "kit-legend" }, ...keys);
  }
  // Without a title the switch stands beside the legend, or else in the corner of the plot,
  // where it shows when the reader is there. It takes no row from the drawing.
  if (view.how.title) root.append(...[legend].filter(Boolean));
  else if (legend) root.append(h("header", { class: "kit-head" }, legend, toggle));
  else {
    toggle.classList.add(chart.yLabel ? "kit-corner" : "kit-corner-quiet");
    root.append(toggle);
  }
  root.append(plot);
  if (chart.dropped > 0)
    root.append(h("footer", { class: "kit-count", text: `${chart.dropped} more series are in the table view only.` }));
  if (memory.refocus) toggle.focus();
  memory.refocus = false;

  // The frame may have no size yet, and it changes size with its card: draw at each new one.
  let drawn = "";
  let frame = 0;
  const paint = () => {
    frame = 0;
    const size = `${plot.clientWidth}x${plot.clientHeight}`;
    if (size === drawn || !plot.clientWidth || !plot.clientHeight) return;
    drawn = size;
    ({ groups } = paintPlot(plot, chart, fmt, font));
  };
  const observer = new ResizeObserver(() => {
    frame ||= requestAnimationFrame(paint);
  });
  observer.observe(plot);
  paint();
  const forget = whenFontArrives(font, () => {
    drawn = "";
    paint();
  });
  return () => {
    forget();
    observer.disconnect();
    cancelAnimationFrame(frame);
  };
}

// ---------- headline figures ----------

export function figureText(figure, fmt) {
  const { amount, kind, currency, digits } = figure;
  if (amount === null) return { short: figure.text, full: figure.text };
  const style = { kind, currency, signed: figure.signed };
  const full = fmt.number(amount, { ...style, digits });
  const short = kind !== "percent" && Math.abs(amount) >= 100000 ? fmt.number(amount, { ...style, compact: true, figures: 3 }) : full;
  return { short, full };
}

export function changeOf(figure, fmt) {
  const { change, changeKind } = figure;
  if (change === null) return null;
  const money = changeKind === "money";
  const text = fmt.number(change, {
    kind: changeKind,
    currency: figure.currency,
    digits: money ? digitsFor([change], fmt.decimals) : 2,
    trim: !money,
    compact: changeKind !== "percent" && Math.abs(change) >= 100000,
    signed: true,
  });
  if (!/[1-9]/.test(text)) return { text: "No change", arrow: "", tone: "flat" };
  const up = change > 0;
  return {
    text,
    arrow: up ? "\u25B2" : "\u25BC",
    tone: up === (figure.good === "up") ? "good" : "bad",
    spoken: `${up ? "up" : "down"} ${text}`,
  };
}

// The most rooms a figure may take before a wide card looks empty, and how much of a figure is
// shown as the room gets short: everything; the change and the note on one line; the change
// beside the number and no note; the same, smaller.
const WIDEST = 400;
const TIGHTEST = 3;

// The numbers of columns that put `count` figures in equal rows: 8 as 8, 4 + 4 or 2 + 2 + 2 + 2,
// never 5 + 3. Where a count has no such division, one place at the end stays free.
export function shapesOf(count) {
  const all = Array.from({ length: count }, (_, i) => count - i);
  const equal = all.filter((columns) => count % columns === 0);
  if (equal.length > 2) return equal;
  return all.filter((columns) => count % columns === 0 || (columns > 2 && (count + 1) % columns === 0));
}

// Chooses the columns and the tightness that show the most: rather a level tighter than rows of
// different heights, and rather no notes than cut ones. Of equals, the shape that fills the card.
function arrange(list, tiles) {
  const cut = (selector) =>
    tiles.reduce((sum, tile) => sum + [...tile.querySelectorAll(selector)].filter((part) => part.scrollWidth > part.clientWidth).length, 0);
  const set = (columns, level) => {
    list.style.gridTemplateColumns = `repeat(${columns}, minmax(0, 1fr))`;
    list.style.setProperty("--rows", Math.ceil(tiles.length / columns));
    list.dataset.level = level;
  };
  let best;
  for (let level = 0; level <= TIGHTEST && !(best?.cost <= level); level += 1)
    for (const columns of shapesOf(tiles.length)) {
      set(columns, level);
      if (columns < tiles.length && tiles[0].offsetWidth > WIDEST) continue;
      if (list.scrollHeight > list.clientHeight || cut(".kit-number")) continue;
      const last = tiles[tiles.length - 1];
      const uneven = Math.abs(tiles[0].offsetHeight - last.offsetHeight) > 1;
      const cost = level + (uneven ? 1.1 : 0) + (cut(".kit-label, .kit-note") ? 2.1 : 0);
      const found = { columns, level, cost, used: last.offsetTop + last.offsetHeight };
      if (!best || cost < best.cost || (cost === best.cost && found.used > best.used + 1)) best = found;
    }
  // Not even the tightest fits: two beside each other, and the list scrolls.
  set(best?.columns ?? Math.min(tiles.length, 2), best?.level ?? TIGHTEST);
}

function drawFigures(root, { view, fmt, font }) {
  const figures = figuresOf(view, fmt.decimals);
  root.append(...[heading(view.how.title)].filter(Boolean));
  if (!figures.length) {
    root.append(message("There are no figures in this data to show."));
    return undefined;
  }
  // A figure or a note that is a day is written like every other day.
  const words = (text) => (dateParts(text) ? fmt.date(text) : text);
  const tiles = figures.slice(0, FIGURE_LIMIT).map((figure) => {
    const value = figureText(figure, fmt);
    const change = changeOf(figure, fmt);
    const note = words(figure.note);
    return h(
      "li",
      { class: "kit-figure" },
      h("div", { class: "kit-label", text: figure.label, title: figure.label }),
      h(
        "div",
        { class: "kit-main" },
        h("div", { class: `kit-number ${toneOf(figure.amount, figure)}`.trim(), text: words(value.short), title: words(value.full) }),
        (change || note) &&
          h(
            "div",
            { class: "kit-facts" },
            change &&
              h(
                "div",
                { class: `kit-change kit-${change.tone}`, title: note },
                h("span", { "aria-hidden": change.spoken && "true", text: `${change.arrow} ${change.text}`.trim() }),
                change.spoken && h("span", { class: "kit-spoken", text: change.spoken }),
              ),
            note && h("div", { class: "kit-note", text: note, title: note }),
          ),
      ),
    );
  });
  const list = h("ul", { class: "kit-figures" }, ...tiles);
  root.append(list);
  if (figures.length > FIGURE_LIMIT)
    root.append(h("footer", { class: "kit-count", text: `${figures.length - FIGURE_LIMIT} more figures are not shown.` }));

  let frame = 0;
  let drawn = "";
  const fit = () => {
    frame = 0;
    const size = `${root.clientWidth}x${root.clientHeight}`;
    if (size === drawn || !list.clientWidth) return;
    drawn = size;
    arrange(list, tiles);
    // Rows of figures do not grow without end: the last of them stands above the card's edge.
    root.classList.remove("kit-settled");
    const edge = root.getBoundingClientRect().bottom - parseFloat(getComputedStyle(root).paddingBottom);
    if (view.whole) settle(list, edge - list.getBoundingClientRect().bottom);
  };
  const observer = new ResizeObserver(() => {
    frame ||= requestAnimationFrame(fit);
  });
  observer.observe(root);
  fit();
  const forget = whenFontArrives(font, () => {
    drawn = "";
    fit();
  });
  return () => {
    forget();
    observer.disconnect();
    cancelAnimationFrame(frame);
  };
}

// ---------- the widget ----------

const WIDGETS = { table: drawTable, chart: drawChart, kpi: drawFigures };

function widgetOf(model, view) {
  const id = model.get("meta")?.widgetId;
  if (Object.hasOwn(WIDGETS, id ?? "")) return id;
  if (view.how.series || view.how.x) return "chart";
  return "table";
}

export default {
  initialize({ model }) {
    return {
      // The agent reads every row of the widget, as a table it can query.
      async copilotRows() {
        return rowsForAgent(model.get("data"), model.get("definition"));
      },
    };
  },

  render({ model, el, signal }) {
    const root = h("div", { class: "kit" });
    el.replaceChildren(root);
    const memory = {};
    let release;

    function draw() {
      release?.();
      release = undefined;
      const theme = model.get("theme");
      applyTheme(root, theme);
      const fmt = formats(theme?.locale, validDigits(theme?.decimals) ? theme.decimals : 2);
      const view = readView(model.get("data"), model.get("definition"));
      const widget = widgetOf(model, view);
      root.setAttribute("data-widget", widget);
      root.replaceChildren();
      if (view.state === "bad") {
        root.append(message("This data cannot be shown: it is not a list of rows."));
        return;
      }
      if (view.state === "empty") {
        root.append(...[heading(view.how.title), message("No data to show.")].filter(Boolean));
        return;
      }
      release = WIDGETS[widget](root, {
        view,
        fmt,
        memory,
        redraw: draw,
        font: getComputedStyle(root).fontFamily,
      });
    }

    const events = ["change:data", "change:theme", "change:definition"];
    for (const event of events) model.on(event, draw);
    draw();

    const dispose = () => {
      for (const event of events) model.off(event, draw);
      release?.();
      release = undefined;
      root.remove();
    };
    signal?.addEventListener("abort", dispose, { once: true });
    return dispose;
  },
};
