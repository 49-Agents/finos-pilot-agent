// Reads the text of an answer the way their chat reads it (markdown-to-jsx 9 with their settings), and
// gives the same tree of elements their chat will draw. Knows no page: text in, tree out.
//
// A tree is a list of nodes; a node is a text, or { tag, props, children }. Two tags are not HTML:
// `cite` and `artifact` stand for their markers, props.id says which.
//
// With `open`, more text is still to come. Then raw signs must never appear: hold() leaves out the end of
// the text whose meaning is not known yet (half a marker, a table without its second line), and a mark
// inside a line that has no partner yet (bold, code, a link) is drawn closed.

export const node = (tag, children = [], props = {}) => ({ tag, props, children });

const BLANK = /^[ \t]*$/;
const HEADING = /^ {0,3}(#{1,6})(?:[ \t]+(.*?))??(?:[ \t]+#+)?[ \t]*$/;
const RULE = /^ {0,3}([-*])[ \t]*(?:\1[ \t]*){2,}$/;
const FENCE = /^( {0,3})(`{3,}(?=[^`]*$)|~{3,})[ \t]*(.*?)[ \t]*$/;
const QUOTE = /^ {0,3}>[ \t]?/;
const ITEM = /^( {0,3})(?:([-+*])|(\d{1,9})([.)]))(?=[ \t]|$)/;
const UNDERLINE = /^ {0,3}(=+|-+)[ \t]*$/;
const DELIMITERS = /^[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$/;
/** What makes their reader look for blocks at all. A text without any of it is one line of inline text,
    which they draw without a paragraph around it. */
const HAS_BLOCKS = /\n|^[-*]\s|^#|^ {2,}|^-{2,}|^>\s/;
/** A first line that will become a list as soon as it ends. */
const LIST_BEGINS = /^(?:\+|\d{1,9}[.)])[ \t]/;

/** The tree of a whole text. */
export function read(text, { open = false } = {}) {
  text = (open ? hold(text) : text)
    .replace(/\r\n?/g, "\n")
    // They show no pictures, only what the picture is called.
    .replace(/<img\b[^>]*>/gi, (tag) => {
      const [, a, b, c] = /\balt\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))/i.exec(tag) ?? [];
      return (a ?? b ?? c ?? "").replace(/\n/g, " ");
    })
    .replace(/<latex>([\s\S]*?)<\/latex>/g, "\n```latex\n$1\n```\n");
  if (!HAS_BLOCKS.test(text) && !(open && LIST_BEGINS.test(text))) {
    const children = inline(text, { open });
    return children.length > 1 ? [node("span", children)] : children;
  }
  // After an empty line the last block is complete, whatever follows.
  const list = blocks(text.split("\n"), { open: open && !/\n[ \t]*\n[ \t]*$/.test(text) });
  // Several blocks stand in one more element, where also the first has its margin. A heading is never all that
  // comes, so it stands there from the start.
  return list.length > 1 || (open && /^h\d$/.test(list[0]?.tag)) ? [node("div", list)] : list;
}

// ---- a text that still grows

const BEGINS = ['<citation className="', '<artifact className="', "<img", "<latex>"];
/** What can stand before a block in the same line: signs of quotes and list items. */
const BEFORE = String.raw`^\s*(?:(?:>|[-+*]|\d{1,9}[.)])\s+|>)*`;
/** A line of nothing but signs: it may become a heading, an item, a rule, a table, a fence, bold text … */
const ONLY_SIGNS = new RegExp(String.raw`${BEFORE}(?:#{1,6}|[-+*=_~\`|:>\s]+|\d{1,9}[.)]?|\[[ xX]?\]?)?\s*$`);
const FENCE_BEGINS = new RegExp(String.raw`${BEFORE}(\`{3,}|~{3,})([^\`]*)$`);
const TABLE_LINE = new RegExp(String.raw`${BEFORE}\|`);

/** The text without the end that would show raw signs now and turn into something else later. */
function hold(text) {
  const sign = text.lastIndexOf("<");
  if (sign >= 0 && !text.includes(">", sign)) {
    const rest = text.slice(sign);
    const address = /^<[a-z][a-z0-9+.-]*(?::\S*)?$/i.test(rest);
    if (address || BEGINS.some((each) => each.startsWith(rest) || rest.startsWith(each))) text = text.slice(0, sign);
  }
  const formula = text.lastIndexOf("<latex>");
  if (formula >= 0 && !text.includes("</latex>", formula)) text = text.slice(0, formula);

  const lines = text.split("\n");
  const last = lines.pop();
  let fence = null;
  for (const line of lines) {
    const [, mark, info] = FENCE_BEGINS.exec(line) ?? [];
    if (!mark) continue;
    if (!fence) fence = mark;
    else if (mark.startsWith(fence) && !info.trim()) fence = null;
  }
  const before = lines.join("\n");
  if (fence) return new RegExp(`^[>\\s]*\\${fence[0]}*\\s*$`).test(last) ? before : text;

  let head = lines.length;
  while (head > 0 && TABLE_LINE.test(lines[head - 1])) head -= 1;
  const known = lines.slice(head);
  const inTable = known.length > 1 && DELIMITERS.test(known[1]);
  if (TABLE_LINE.test(last) || known.length) {
    // A complete final row is already available for column sizing, even before the next newline.
    if (inTable) return TABLE_LINE.test(last) && /\|\s*$/.test(last) ? text : before;
    // The head of a table looks like any line until the line under it is complete.
    if (known.length < 2 && (!known.length || ONLY_SIGNS.test(last))) return lines.slice(0, head).join("\n");
  }
  return ONLY_SIGNS.test(last) || FENCE_BEGINS.test(last) ? before : text;
}

const width = (line) => {
  let columns = 0;
  for (const sign of line) {
    if (sign === " ") columns += 1;
    else if (sign === "\t") columns += 4 - (columns % 4);
    else break;
  }
  return columns;
};
/** Takes up to `columns` of leading blanks away. */
const outdent = (line, columns) => {
  let done = 0;
  let i = 0;
  for (; i < line.length && done < columns; i += 1) {
    if (line[i] === " ") done += 1;
    else if (line[i] === "\t") done += 4 - (done % 4);
    else break;
  }
  return " ".repeat(Math.max(0, done - columns)) + line.slice(i);
};

/** The marker of a list item: { kind, start, indent, content, empty }; `content` is the column where
    its text begins. */
function itemOf(line) {
  const match = ITEM.exec(line);
  if (!match) return null;
  const [marker, indent, bullet, number, dot] = match;
  const rest = line.slice(marker.length);
  const gap = width(rest);
  const empty = BLANK.test(rest);
  return {
    kind: bullet ?? dot,
    start: number === undefined ? null : Number(number),
    indent: indent.length,
    content: marker.length + (empty || gap > 4 ? 1 : gap),
    empty,
  };
}

/** Can this line end a paragraph without an empty line between? */
function interrupts(line, next) {
  if (HEADING.test(line) || FENCE.test(line) || QUOTE.test(line) || RULE.test(line)) return true;
  const item = itemOf(line);
  if (item && !item.empty && (item.start === null || (item.start === 1 && /^ {0,3}1[.)]/.test(line)))) return true;
  return /^ {0,3}\|/.test(line) && next !== undefined && DELIMITERS.test(next);
}

function blocks(lines, { open = false } = {}) {
  const out = [];
  let i = 0;
  /** The block that holds the last line of an open text may still grow. */
  const grows = (end) => open && lines.slice(end).every((line) => BLANK.test(line));

  while (i < lines.length) {
    const line = lines[i];
    if (BLANK.test(line)) { i += 1; continue; }

    if (width(line) >= 4) {
      let end = i;
      for (let j = i; j < lines.length && (BLANK.test(lines[j]) || width(lines[j]) >= 4); j += 1) {
        if (!BLANK.test(lines[j])) end = j + 1;
      }
      // They put a backslash before each underscore outside fenced code; here it stays to be seen.
      out.push(codeBlock(lines.slice(i, end).map((each) => outdent(each, 4)).join("\n").replace(/(?<!\\)_/g, "\\_")));
      i = end;
      continue;
    }

    const heading = HEADING.exec(line);
    if (heading) {
      out.push(node(`h${heading[1].length}`, inline(heading[2] ?? "", { open: open && i === lines.length - 1 })));
      i += 1;
      continue;
    }

    const fence = FENCE.exec(line);
    if (fence) {
      const [, indent, mark, info] = fence;
      const closing = new RegExp(`^ {0,3}\\${mark[0]}{${mark.length},}[ \\t]*$`);
      let end = i + 1;
      while (end < lines.length && !closing.test(lines[end])) end += 1;
      const code = lines.slice(i + 1, end).map((each) => outdent(each, indent.length)).join("\n");
      out.push(...fenced(code, info));
      i = end + 1;
      continue;
    }

    if (RULE.test(line)) { out.push(node("hr")); i += 1; continue; }

    if (QUOTE.test(line)) {
      const inside = [];
      let code = false;
      while (i < lines.length) {
        if (QUOTE.test(lines[i])) {
          const own = lines[i].replace(QUOTE, "");
          if (/^\s*(?:`{3}|~{3})/.test(own)) code = !code;
          else if (/^(?: {4}|\t)/.test(own)) code = true;
          inside.push(own);
        } else if (!code && !BLANK.test(inside.at(-1)) && goesOn(lines[i])) {
          inside.push(UNDERLINE.test(lines[i]) ? asText(lines[i]) : lines[i]);
        } else break;
        i += 1;
      }
      out.push(node("blockquote", blocks(inside, { open: grows(i) })));
      continue;
    }

    if (itemOf(line)) { i = listAt(lines, i, out, grows); continue; }

    const table = tableAt(lines, i);
    if (table) { out.push(table.node); i = table.end; continue; }

    let end = i + 1;
    let level = 0;
    while (end < lines.length && !BLANK.test(lines[end])) {
      const underline = UNDERLINE.exec(lines[end]);
      if (underline) { level = underline[1][0] === "=" ? 1 : 2; break; }
      if (interrupts(lines[end], lines[end + 1])) break;
      end += 1;
    }
    const text = lines.slice(i, end).join("\n").trim();
    if (level) {
      out.push(node(`h${level}`, inline(text)));
      i = end + 1;
    } else {
      out.push(paragraph(inline(text, { open: grows(end) })));
      i = end;
    }
  }
  return out;
}

/** Does a line without the mark (or the indent) of the quote or the list item above still belong to it? */
const goesOn = (line) =>
  !BLANK.test(line) && !RULE.test(line) && (width(line) >= 4 || !/^ *(?:[#>`~<]|[-*+][ \t]|\d+[.)])/.test(line));
/** Such a line cannot underline a heading (nor, in a list, begin a table): it is text. */
const asText = (line) => line.replace(/\S/, "\\$&");

/** They draw a paragraph that holds more than plain text as a `div`. */
const paragraph = (children) =>
  node(children.some((child) => typeof child !== "string") ? "div" : "p", children);

/** Does the last block of these lines end in a paragraph, which a line without a mark may go on with? */
function endsInText(lines) {
  let last = lines.at(-1);
  if (last === undefined || BLANK.test(last)) return false;
  let fenceOpen = null;
  for (const line of lines) {
    const fence = FENCE.exec(line);
    if (fenceOpen) { if (fence && fence[2].startsWith(fenceOpen) && !fence[3]) fenceOpen = null; } else if (fence) fenceOpen = fence[2];
  }
  if (fenceOpen) return false;
  for (;;) {
    if (QUOTE.test(last)) last = last.replace(QUOTE, "");
    else if (itemOf(last)) last = last.slice(itemOf(last).content);
    else break;
  }
  return !BLANK.test(last) && !HEADING.test(last) && !FENCE.test(last) && !RULE.test(last);
}

function listAt(lines, from, out, grows) {
  const first = itemOf(lines[from]);
  const items = [];
  let item = null;
  let loose = false;
  let i = from;
  let blankBefore = false;

  const begin = (marker) => {
    const content = marker.empty ? "" : outdent(blankMarker(lines[i], marker), marker.content);
    item = { lines: [content], content: marker.content, empty: marker.empty };
    items.push(item);
  };
  begin(first);
  i += 1;

  while (i < lines.length) {
    const line = lines[i];
    if (BLANK.test(line)) {
      // An item that begins with an empty line ends there.
      if (item.empty && item.lines.every((each) => BLANK.test(each))) {
        const next = lines[i + 1];
        const marker = next !== undefined && itemOf(next);
        if (!marker || marker.kind !== first.kind) break;
      }
      item.lines.push(outdent(line, item.content));
      blankBefore = true;
      i += 1;
      continue;
    }
    const marker = itemOf(line);
    if (width(line) >= item.content) {
      item.lines.push(outdent(line, item.content));
    } else if (RULE.test(line)) {
      break;
    } else if (marker && marker.kind === first.kind) {
      if (blankBefore) loose = true;
      begin(marker);
    } else if (!blankBefore && !marker && endsInText(item.lines) && goesOn(line)) {
      item.lines.push(UNDERLINE.test(line) || DELIMITERS.test(line) ? asText(line) : line.trimStart());
    } else {
      break;
    }
    blankBefore = false;
    i += 1;
  }

  loose ||= items.some(({ lines: own }) => hasGap(own));
  const children = items.map(({ lines: own }, at) => {
    const last = at === items.length - 1;
    while (own.length && BLANK.test(own.at(-1))) own.pop();
    const task = /^\[([ xX])\](?=[ \t])/.exec(own[0] ?? "");
    if (task) own[0] = own[0].slice(3);
    let inside = blocks(own, { open: last && grows(i) });
    if (!loose) inside = inside.flatMap((each) => (each.tag === "p" || isParagraph(each) ? each.children : [each]));
    if (task) {
      const box = node("input", [], { type: "checkbox", readonly: "", ...(task[1] === " " ? {} : { checked: "" }) });
      inside = [box, " ", ...inside];
    }
    return node("li", joined(inside));
  });
  out.push(first.start === null
    ? node("ul", children)
    : node("ol", children, { start: String(first.start) }));
  return i;
}

/** Only paragraph() makes a `div` inside a list item, a quote or a text. */
const isParagraph = ({ tag, props }) => tag === "div" && !Object.keys(props).length;

const blankMarker = (line, marker) => {
  const [mark] = ITEM.exec(line);
  return " ".repeat(mark.length) + line.slice(mark.length).replace(/^\t/, " ".repeat(4 - (mark.length % 4)));
};

/** Is there an empty line between two blocks of this item itself, not inside one of them? */
function hasGap(lines) {
  let blank = false;
  let seen = false;
  let fence = null;
  let nested = null;
  for (const line of lines) {
    if (fence) {
      if (new RegExp(`^ {0,3}\\${fence[0]}{${fence.length},}[ \\t]*$`).test(line)) fence = null;
      continue;
    }
    if (BLANK.test(line)) { blank = seen; continue; }
    if (nested !== null) {
      if (width(line) >= nested || itemOf(line)) { blank = false; continue; }
      nested = null;
    }
    if (blank) return true;
    seen = true;
    const begins = FENCE.exec(line);
    if (begins) fence = begins[2];
    else if (itemOf(line)) nested = itemOf(line).content;
  }
  return false;
}

/** The cells of a table row, as texts. A bar inside code or behind a backslash belongs to the cell. */
function cellsOf(line) {
  let row = line.trim();
  if (row.startsWith("|")) row = row.slice(1);
  if (row.endsWith("|") && !row.endsWith("\\|")) row = row.slice(0, -1);
  const cells = [];
  let cell = "";
  for (let i = 0; i < row.length; i += 1) {
    if (row[i] === "\\" && row[i + 1] === "|") { cell += "|"; i += 1; continue; }
    if (row[i] === "\\") { cell += row.slice(i, i + 2); i += 1; continue; }
    if (row[i] === "`") {
      const run = /^`+/.exec(row.slice(i))[0];
      const end = closingTicks(row, i + run.length, run.length);
      const stop = end < 0 ? row.length : end + run.length;
      cell += row.slice(i, stop);
      i = stop - 1;
      continue;
    }
    if (row[i] === "|") { cells.push(cell.trim()); cell = ""; continue; }
    cell += row[i];
  }
  cells.push(cell.trim());
  return cells;
}

const ALIGN = (cell) => {
  const left = cell.startsWith(":");
  const right = cell.endsWith(":");
  return left && right ? "center" : right ? "right" : left ? "left" : null;
};

function tableAt(lines, i) {
  if (!lines[i].includes("|") || lines[i + 1] === undefined || !DELIMITERS.test(lines[i + 1])) return null;
  const head = cellsOf(lines[i]);
  const align = cellsOf(lines[i + 1]).map(ALIGN);
  if (align.length !== head.length) return null;
  const rows = [];
  let end = i + 2;
  for (; end < lines.length && !BLANK.test(lines[end]); end += 1) {
    const line = lines[end];
    if (width(line) < 4 && (/^ {0,3}[>#]/.test(line) || RULE.test(line) || /^ {0,3}(?:`{3}|~{3})/.test(line))) break;
    rows.push(cellsOf(line));
  }
  const row = (cells, tag) => node("tr", head.map((_, column) =>
    node(tag, inline(cells[column] ?? ""), align[column] ? { style: `text-align: ${align[column]};` } : {})));
  return {
    node: node("table", [
      node("thead", [row(head, "th")]),
      node("tbody", rows.map((cells) => row(cells, "td"))),
    ]),
    end,
  };
}

const codeBlock = (text, lang = "") => node("pre", [node("code", [text], lang ? { lang } : {})]);

/** They draw two kinds of fenced text otherwise: markdown as text, and formulas. */
function fenced(code, info) {
  const lang = info.split(/\s/)[0];
  if (lang === "markdown") return read(code);
  if (lang === "latex") return [node("span", [code])];
  return [codeBlock(code, lang)];
}

// ---- inside a line

const PUNCTUATION = /[!"#$%&'()*+,\-./:;<=>?@[\]^_`{|}~\\]/;
const SIGNS = /[\p{P}\p{S}]/u;
const NAMED = {
  amp: "&", lt: "<", gt: ">", quot: "\"", apos: "'", nbsp: "\u00a0", copy: "©", reg: "®", trade: "™",
  hellip: "…", ndash: "–", mdash: "—", lsquo: "‘", rsquo: "’", ldquo: "“", rdquo: "”", bull: "•", middot: "·",
  euro: "€", pound: "£", yen: "¥", cent: "¢", sect: "§", deg: "°", plusmn: "±", times: "×", divide: "÷",
  larr: "←", uarr: "↑", rarr: "→", darr: "↓", le: "≤", ge: "≥", ne: "≠", asymp: "≈", minus: "−", sum: "∑",
};
const decode = (text) => text.replace(/&(?:#(\d{1,7})|#[xX]([0-9a-fA-F]{1,6})|([A-Za-z][A-Za-z0-9]*));/g, (all, number, hex, name) => {
  if (name) return NAMED[name] ?? all;
  const code = number ? Number(number) : Number.parseInt(hex, 16);
  return code > 0 && code <= 0x10ffff ? String.fromCodePoint(code) : "\ufffd";
});
const unescape = (text) => text.replace(/\\([!"#$%&'()*+,\-./:;<=>?@[\]^_`{|}~\\])/g, "$1");
const MARKER = /^<(artifact|citation)\s+className="([^"]+)"\s*\/>/;
const ADDRESS = /^<([a-zA-Z][a-zA-Z0-9+.-]{1,31}:[^\s<>]*)>/;
const MAIL = /^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+/;
const PLAIN_ADDRESS = /^(?:https?:\/\/|ftp:\/\/|www\.)[^\s<>]+/i;

const closingTicks = (text, from, length) => {
  for (const { index, 0: run } of text.slice(from).matchAll(/`+/g)) if (run.length === length) return from + index;
  return -1;
};

/** Their own rule for links: these three go anywhere, all others are drawn as plain text. */
const safe = (address) => {
  const href = decode(unescape(address)).trim();
  if (!href || /[\u0000-\u001f\u007f]/.test(href)) return null;
  const scheme = /^([a-zA-Z][a-zA-Z0-9+.-]*):/.exec(href)?.[1].toLowerCase();
  return !scheme || ["http", "https", "mailto"].includes(scheme) ? href : null;
};
const link = (address, children, title) => {
  const href = safe(address);
  return href === null
    ? node("span", children)
    : node("a", children, { href, ...(title === undefined ? {} : { title }), target: "_blank", rel: "noopener noreferrer" });
};

/** One list of nodes without empty texts and without two texts side by side. */
const joined = (list) => list.reduce((out, each) => {
  if (each === "") return out;
  if (typeof each === "string" && typeof out.at(-1) === "string") out[out.length - 1] += each;
  else out.push(each);
  return out;
}, []);

/** The nodes of a run of text. `open`: it is the end of a text that still grows. `inLink`: no link in a link. */
export function inline(text, { open = false, inLink = false } = {}) {
  /** Nodes, and runs of stars that wait for a partner: { stars, size, opens, closes }. */
  const parts = [];
  const add = (part) => parts.push(part);
  let i = 0;

  while (i < text.length) {
    const rest = text.slice(i);
    const sign = text[i];

    if (sign === "\\") {
      if (rest.length === 1) { if (!open) add("\\"); i += 1; continue; }
      if (text[i + 1] === "\n") { add(node("br")); i += 2; while (text[i] === " ") i += 1; continue; }
      if (PUNCTUATION.test(text[i + 1])) { add(text[i + 1]); i += 2; continue; }
      add("\\"); i += 1; continue;
    }

    if (sign === "\n") {
      const before = /( *)$/.exec(typeof parts.at(-1) === "string" ? parts.at(-1) : "")[1].length;
      if (before) parts[parts.length - 1] = parts.at(-1).slice(0, -before);
      add(before >= 2 ? node("br") : "\n");
      i += 1;
      while (text[i] === " ") i += 1;
      continue;
    }

    if (sign === "`") {
      const run = /^`+/.exec(rest)[0];
      const end = closingTicks(text, i + run.length, run.length);
      if (end >= 0) {
        let code = text.slice(i + run.length, end).replace(/\n/g, " ");
        if (/^ .*[^ ].* $/.test(code)) code = code.slice(1, -1);
        add(node("code", [code]));
        i = end + run.length;
      } else if (open) {
        const code = text.slice(i + run.length).replace(/`+$/, "");
        if (code.trim()) add(node("code", [code.trimStart()]));
        return finish(parts, open);
      } else { add(run); i += run.length; }
      continue;
    }

    if (sign === "<") {
      const marker = MARKER.exec(rest);
      if (marker) {
        add(node(marker[1] === "citation" ? "cite" : "artifact", [], { id: marker[2] }));
        i += marker[0].length;
        continue;
      }
      const address = ADDRESS.exec(rest);
      const mail = !address && MAIL.exec(rest.slice(1));
      if (address) { add(link(address[1], [address[1]])); i += address[0].length; continue; }
      if (mail && rest[mail[0].length + 1] === ">") {
        add(link(`mailto:${mail[0]}`, [mail[0]]));
        i += mail[0].length + 2;
        continue;
      }
    }

    if (sign === "[" || (sign === "!" && text[i + 1] === "[")) {
      const found = linkAt(text, i, { open, inLink });
      if (found === "wait") return finish(parts, open);
      if (found) { found.nodes.forEach(add); i = found.end; continue; }
    }

    if ((sign === "~" || sign === "=") && text[i + 1] === sign) {
      const mark = sign + sign;
      const end = text.indexOf(mark, i + 2);
      const tag = sign === "~" ? "del" : "mark";
      if (open && i + 2 === text.length) return finish(parts, open);
      if (end > i + 2) {
        add(node(tag, inline(text.slice(i + 2, end), { inLink })));
        i = end + 2;
        continue;
      }
      if (open && end < 0 && /^\S/.test(text.slice(i + 2)) && !/\w/.test(text[i - 1] ?? "")) {
        const inside = text.slice(i + 2);
        add(node(tag, inline(inside.endsWith(sign) ? inside.slice(0, -1) : inside, { open, inLink })));
        return finish(parts, open);
      }
    }

    if (sign === "*") {
      const run = /^\*+/.exec(rest)[0];
      const before = i ? [...text.slice(Math.max(0, i - 2), i)].at(-1) : " ";
      const after = [...text.slice(i + run.length, i + run.length + 2)][0] ?? " ";
      const [spaceBefore, spaceAfter] = [before, after].map((each) => /\s/.test(each));
      const [signBefore, signAfter] = [before, after].map((each) => SIGNS.test(each));
      add({
        stars: run,
        size: run.length,
        opens: !spaceAfter && (!signAfter || spaceBefore || signBefore),
        closes: !spaceBefore && (!signBefore || spaceAfter || signAfter),
        inWord: /[\p{L}\p{N}]/u.test(before),
        last: i + run.length === text.length,
      });
      i += run.length;
      continue;
    }

    if (sign === "&") {
      const entity = /^&(?:#\d{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]*);/.exec(rest);
      if (entity) { add(decode(entity[0])); i += entity[0].length; continue; }
      if (open && /^&#?\w{0,8}$/.test(rest)) return finish(parts, open);
    }

    if (!inLink && /[hfwHFW]/.test(sign)) {
      const plain = PLAIN_ADDRESS.exec(rest);
      const address = plain && trimAddress(plain[0]);
      if (address) {
        add(link(/^www\./i.test(address) ? `http://${address}` : address, [address]));
        i += address.length;
        continue;
      }
    }

    if (!inLink && /[\w.+-]/.test(sign) && !/[\w.+-]/.test(text[i - 1] ?? "")) {
      const mail = MAIL.exec(rest);
      if (mail) { add(link(`mailto:${mail[0]}`, [mail[0]])); i += mail[0].length; continue; }
    }

    const plain = /^[^\\\n`<![~=*&hfwHFW]+/.exec(rest)?.[0] ?? sign;
    const word = !inLink && /[\w.+-]*@/.test(plain) ? /^[\w.+-]*[^\w.+-]?/.exec(plain)[0] || plain[0] : plain;
    add(word);
    i += word.length;
  }
  return finish(parts, open);
}

/** Signs at the end of an address that belong to the sentence around it. */
function trimAddress(address) {
  for (;;) {
    const last = address.at(-1);
    if (last === ")" && address.split("(").length >= address.split(")").length) break;
    if (/[.,:!?)*_~"';]/.test(last)) address = address.slice(0, -1);
    else break;
  }
  const host = address.replace(/^(?:\w+:\/\/|www\.)/i, "");
  return host && (!/^www\./i.test(address) || host.includes(".")) ? address : null;
}

/** A link or picture that begins at `i`: { nodes, end }, null when it is none, "wait" when the end of an
    open text does not tell yet. */
function linkAt(text, i, { open, inLink }) {
  const picture = text[i] === "!";
  const from = i + (picture ? 2 : 1);
  let depth = 1;
  let end = from;
  for (; end < text.length && depth; end += 1) {
    if (text[end] === "\\") { end += 1; continue; }
    if (text[end] === "`") {
      const run = /^`+/.exec(text.slice(end))[0].length;
      const close = closingTicks(text, end + run, run);
      end = (close < 0 ? end : close) + run - 1;
      continue;
    }
    if (text[end] === "[") depth += 1;
    if (text[end] === "]") depth -= 1;
  }
  if (depth) return open && text.length - i <= 120 ? "wait" : null;
  const label = text.slice(from, end - 1);
  if (end === text.length && open) return "wait";
  if (text[end] !== "(") return null;

  const target = /^\(\s*(?:<([^<>\n]*)>|((?:\\.|[^\s()\\]|\((?:\\.|[^\s()\\])*\))*))(?:\s+(?:"((?:\\.|[^"\\])*)"|'((?:\\.|[^'\\])*)'|\(((?:\\.|[^)\\])*)\)))?\s*\)/
    .exec(text.slice(end));
  const words = () => (picture ? [node("span", [plainText(inline(label, { inLink: true }))])] : inline(label, { inLink: true }));
  if (!target) {
    // The address is still being written: the words of the link are there already.
    if (!open || !/^\((?:[^\s()]|\([^\s()]*\)?)*(?:\s*|\s+["'(][^\n]*)$/.test(text.slice(end))) return null;
    return { nodes: picture ? words() : [node("a", words())], end: text.length };
  }
  const stop = end + target[0].length;
  if (picture) return { nodes: plainText(inline(label, { inLink: true })) ? words() : [], end: stop };
  if (inLink) return null;
  const title = target[3] ?? target[4] ?? target[5];
  return { nodes: [link(target[1] ?? target[2] ?? "", words(), title === undefined ? undefined : decode(unescape(title)))], end: stop };
}

export const plainText = (list) =>
  list.map((each) => (typeof each === "string" ? each : each.tag === "br" ? " " : plainText(each.children))).join("");

/** Pairs the stars (the rule of CommonMark) and gives the finished list. */
function finish(parts, open) {
  const list = parts.map((part) => part);
  const isRun = (part) => typeof part === "object" && "stars" in part;

  for (let c = 0; c < list.length; c += 1) {
    const closer = list[c];
    if (!isRun(closer) || !closer.closes) continue;
    let o = c - 1;
    for (; o >= 0; o -= 1) {
      const opener = list[o];
      if (!isRun(opener) || !opener.opens || opener.dead) continue;
      // Half of the closing mark is there, the other half is on its way.
      if (open && closer.last && closer.stars.length === 1 && opener.stars.length === 2) { o = -1; break; }
      const odd = (opener.closes || closer.opens) && (opener.size + closer.size) % 3 === 0
        && !(opener.size % 3 === 0 && closer.size % 3 === 0);
      if (!odd) break;
    }
    if (o < 0) { if (!closer.opens) closer.dead = true; continue; }
    const opener = list[o];
    const size = Math.min(opener.stars.length, closer.stars.length) >= 2 ? 2 : 1;
    const inside = list.slice(o + 1, c).map((part) => (isRun(part) ? part.stars : part));
    opener.stars = opener.stars.slice(size);
    closer.stars = closer.stars.slice(size);
    const wrapped = node(size === 2 ? "strong" : "em", joined(inside));
    const keepOpener = opener.stars ? [opener] : [];
    const keepCloser = closer.stars ? [closer] : [];
    list.splice(o, c - o + 1, ...keepOpener, wrapped, ...keepCloser);
    c = o + keepOpener.length;
  }

  if (open) closeStars(list, isRun);
  return joined(list.map((part) => (isRun(part) ? part.stars : part)));
}

/** What is bold or italic but not closed yet reaches to the end of the text so far. */
function closeStars(list, isRun) {
  if (isRun(list.at(-1) ?? "") && list.at(-1).last) list.pop();
  for (let o = list.length - 1; o >= 0; o -= 1) {
    const opener = list[o];
    if (!isRun(opener) || !opener.opens || opener.inWord || opener.stars.length > 3) continue;
    let inside = joined(list.slice(o + 1).map((part) => (isRun(part) ? part.stars : part)));
    if (!inside.length) { list.splice(o); continue; }
    if (opener.stars.length !== 1) inside = [node("strong", inside)];
    if (opener.stars.length !== 2) inside = [node("em", inside)];
    list.splice(o, list.length - o, ...inside);
  }
}
