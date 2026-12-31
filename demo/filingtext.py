"""Turns a filing's HTML into plain text with its tables, finds its headline, and makes text safe to
show as Markdown."""

from __future__ import annotations

import re
from collections import Counter
from html.parser import HTMLParser

BLOCKS = {"p", "div", "tr", "br", "li", "table", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "title"}
SKIPPED = {"script", "style", "head", "ix:header"}
VOID = {"br", "hr", "img", "meta", "link", "input", "area", "base", "col", "embed", "source", "wbr"}


# A line of a table starts with this mark until to_markdown takes it off; LEFT_OUT stands alone.
ROW = "\x01"
LEFT_OUT = "\x02"
# A footnote's number stays a small one: "2026" with a raised 1 is not 20261.
RAISED = str.maketrans("0123456789()", "⁰¹²³⁴⁵⁶⁷⁸⁹⁽⁾")


class _Text(HTMLParser):
    """The text line by line. A table of figures becomes one line for each row, marked with ROW."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden: list[str] = []
        self.tables: list[_Table] = []
        self.styled: list[tuple[str, str]] = []  # open elements that change how letters read

    def handle_starttag(self, tag, attrs):
        if self.hidden:
            if tag not in VOID:
                self.hidden.append(tag)
            return
        attrs = dict(attrs)
        style = (attrs.get("style") or "").replace(" ", "").lower()
        if tag in SKIPPED or "display:none" in style:
            if tag not in VOID:
                self.hidden.append(tag)
            return
        if tag == "table":
            if self.tables:
                self.tables[-1].holds_another = True
            self.tables.append(_Table(start=len(self.parts)))
        elif self.tables:
            self.tables[-1].open(tag, attrs)
        if tag not in VOID:
            raised = tag == "sup" or "vertical-align:super" in style or ("position:relative" in style and "top:-" in style)
            symbols = "wingdings" in style or "wingdings" in (attrs.get("face") or "").lower()
            self.styled.append((tag, "raised" if raised else "symbols" if symbols else ""))
        if tag in BLOCKS:
            self.parts.append("\n")
            if self.tables:
                self.tables[-1].add(" ")
        elif tag in ("td", "th"):
            self.parts.append(" \t ")

    def handle_startendtag(self, tag, attrs):
        if not self.hidden and tag in BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.hidden:
            # A filing may close tags it never opened; drop back to the matching one only.
            if tag in self.hidden:
                while self.hidden.pop() != tag:
                    pass
            return
        if any(name == tag for name, _ in self.styled):
            while self.styled.pop()[0] != tag:
                pass
        if tag == "table" and self.tables:
            table = self.tables.pop()
            lines = table.lines()
            if lines is not None:
                self.parts[table.start :] = ["\n", *(f"{line}\n" for line in lines)]
        if tag in BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.hidden:
            return
        data = data.replace("\n", " ")
        ways = {way for _, way in self.styled}
        if "symbols" in ways and data.strip():
            data = "•"  # a letter of a symbol font, which draws a bullet
        elif "raised" in ways:
            data = data.translate(RAISED)
        self.parts.append(data)
        if self.tables:
            self.tables[-1].add(data)


_AMOUNT = re.compile(r"^[~<>($€£¥+−–-]*\d[\d,]*(\.\d+)?(%|pts?|bps|x|[BMK])?\)?%?$")
_YEAR = re.compile(r"^(19|20)\d\d$")
_NO_AMOUNT = re.compile(r"^(—|–|-|—%|–%|n/?a|n/?m)$", re.IGNORECASE)
WIDEST_TABLE = 10


class _Table:
    """One table as it was written: rows of cells with the columns each of them spans."""

    def __init__(self, start: int) -> None:
        self.start = start
        self.rows: list[list[list]] = []  # cells as [first column, column after the last, text]
        self.holds_another = False
        self._below: dict[int, int] = {}  # columns a cell of an earlier row still covers: rows left

    def open(self, tag: str, attrs: dict) -> None:
        if tag == "tr":
            self._below = {at: left - 1 for at, left in self._below.items() if left > 1}
            self.rows.append([])
        elif tag in ("td", "th") and self.rows:
            def span(name: str) -> int:
                digits = re.sub(r"\D", "", attrs.get(name) or "")
                return max(1, int(digits or 1))

            row = self.rows[-1]
            first = row[-1][1] if row else 0
            while first in self._below:
                first += 1
            row.append([first, first + span("colspan"), ""])
            if span("rowspan") > 1:
                self._below.update({at: span("rowspan") for at in range(first, row[-1][1])})

    def add(self, text: str) -> None:
        if self.rows and self.rows[-1]:
            self.rows[-1][-1][2] += text

    def lines(self) -> list[str] | None:
        """The table's lines; LEFT_OUT in place of a part that holds figures but cannot be rebuilt truly;
        None when the table only lays out text, which is then read as text."""
        rows = [cells for cells in (_joined(row) for row in self.rows) if cells]
        if self.holds_another or sum(_has_figures(cells) for cells in rows) < 2:
            return None
        return [line for part in _parts(rows) for line in _rebuilt(part)]


def _is_amount(text: str) -> bool:
    """A figure, a range of figures or the sign for none; not a year, a day or words."""
    text = text.rstrip("⁰¹²³⁴⁵⁶⁷⁸⁹⁽⁾*").strip()
    if _NO_AMOUNT.match(text):
        return True
    words = [word for word in re.split(r"\s+|(?<=\d)[-–](?=[$\d])", text) if word not in ("to", "-", "–", "billion", "million", "%", ")")]
    return bool(words) and all(map(_AMOUNT.match, words)) and not all(map(_YEAR.match, words))


def _has_figures(cells: list[list]) -> bool:
    return len(cells) > 1 and any(_is_amount(cell[2]) for cell in cells[1:])


def _joined(row: list[list]) -> list[list]:
    """The cells that hold something. "$", ")", "%" and a footnote's number stand in cells of their own
    and belong to the figure they touch. A lone "(5)" is a figure itself: a loss of 5."""
    out: list[list] = []
    for first, last, text in row:
        text = re.sub(r"[\s\u2009\u200b\ufeff]+", " ", text).strip()
        if not text:
            continue
        touching = bool(out) and out[-1][1] == first
        a_figure = touching and re.search(r"[\d—–]\)?$", out[-1][2])
        if (a_figure and re.match(r"^(\)|%|\) ?%|pts?|x)$", text)) or (touching and re.match(r"^(\*+|[⁰¹²³⁴⁵⁶⁷⁸⁹⁽⁾]+)$", text)):
            out[-1] = [out[-1][0], last, out[-1][2] + text]
        elif out and out[-1][2] in ("$", "(", "($", "$(", "€", "£", "¥"):
            out[-1] = [out[-1][0], last, out[-1][2] + text]
        elif out and out[-1][2] in ("up", "down"):
            out[-1] = [out[-1][0], last, f"{out[-1][2]} {text}"]
        else:
            out.append([first, last, text])
    return out


_OVER_FIGURES = re.compile(r"(19|20)\d\d|quarter|months|year|ended|change|actual|reported|gaap|increase|[1-4]q|q[1-4]", re.IGNORECASE)


def _is_head(cells: list[list], left: int) -> bool:
    """Whether a row names the columns under it: words or years, over the figures and not beside a name."""
    if len(cells) < 2 or _has_figures(cells) or _is_amount(cells[0][2]):
        return False
    others = [cell for cell in cells if cell[0] > left]
    return len(others) == len(cells) or sum(bool(_OVER_FIGURES.search(c[2])) for c in others) * 2 >= len(others)


def _parts(rows: list[list[list]]) -> list[list[list[list]]]:
    """A table that starts over, with a second head for other columns, is as many tables."""
    left = min(cells[0][0] for cells in rows)
    parts: list[list] = [[]]
    figures = False
    for cells in rows:
        if figures and _is_head(cells, left):
            # The lines right above a head, such as the name of its section, belong to it.
            taken = []
            while parts[-1] and len(parts[-1][-1]) == 1:
                taken.insert(0, parts[-1].pop())
            parts.append(taken)
            figures = False
        parts[-1].append(cells)
        figures = figures or _has_figures(cells)
    return parts


def _rebuilt(rows: list[list[list]]) -> list[str]:
    start = next((i for i, cells in enumerate(rows) if _has_figures(cells)), None)
    if start is None:
        return [" ".join(cell[2] for cell in cells) for cells in rows]
    # A quotation set beside the figures is text, not a column of the table.
    long = [cell for cells in rows for cell in cells[1:] if len(cell[2]) > 160]
    if len(long) == 1:
        beside = [cell for cells in rows for cell in cells[1:] if cell[0] >= long[0][0]]
        kept = [[cell for cell in cells if cell not in beside] for cells in rows]
        return [*_rebuilt([cells for cells in kept if cells]), "", " ".join(cell[2] for cell in beside), ""]
    # A name may lie over the empty cells beside it, and a title that begins over the names is theirs.
    left = min(cells[0][0] for cells in rows[start:])
    names = min(cells[0][1] for cells in rows[start:] if cells[0][0] == left)
    whole = max(cells[-1][1] for cells in rows[start:] if len(cells) > 1)
    rows = [
        [[first, names, text] if first <= left < last < whole else [first, last, text] for first, last, text in cells]
        for cells in rows
    ]
    columns = _columns([cells for cells in rows[start:] if len(cells) > 1])
    if columns is None or len(columns) < 2:
        return [LEFT_OUT]

    above: list[str] = []
    lines: list[list[str]] = []
    head: list[list[str]] = [[] for _ in columns]
    for cells in rows[:start]:
        under = [[i for i, (_, _, middle) in enumerate(columns) if cell[0] <= middle < cell[1]] for cell in cells]
        if len(cells) == 1 and len(under[0]) in (0, len(columns)):
            above.append(cells[0][2])  # a title over the whole table
        elif len(cells) == 1 and under[0] == [0] and any(head[1:]):
            lines.append([cells[0][2]] + [""] * (len(columns) - 1))  # a section's name
        elif not all(under):
            return [LEFT_OUT]
        else:
            for cell, places in zip(cells, under):
                for i in places:
                    if cell[2] not in head[i]:
                        head[i].append(cell[2])
    below = []
    for cells in rows[start:]:
        if len(cells) == 1 and len(cells[0][2]) > 90:
            below.append(cells[0][2])  # a note under the table
            continue
        texts = [""] * len(columns)
        for first, last, text in cells:
            at = next(i for i, (a, b, _) in enumerate(columns) if len(cells) == 1 or (first < b and last > a))
            texts[at] = text
        lines.append(texts)
    # Without names over the figures nobody can tell what they are; a table of names and one figure
    # each says it in its title.
    if not all(head[1:]) and not (len(columns) == 2 and above):
        return [LEFT_OUT]
    if not any(head[1:]):
        head[0] = [*head[0], *above]
        above = []
    table = [[" ".join(words) for words in head], *lines]
    if len(columns) > WIDEST_TABLE:
        # Many columns and few rows read the other way round.
        if len(lines) > 4 or not all(line[1] for line in lines):
            return [LEFT_OUT]
        table = [list(cells) for cells in zip(*table)]
    # Two tables printed side by side, under the same names of columns: one after the other.
    half = len(table[0]) // 2
    if half > 2 and table[0][1:half] == table[0][half + 1 :]:
        parts = [[cells[:half] for cells in table], [cells[half:] for cells in table]]
    else:
        parts = [table]
    out = [*above]
    for part in parts:
        part.insert(1, ["---"] * len(part[0]))
        out += ["", *(ROW + " | ".join(c.replace("|", "/") for c in cells) for cells in part), ""]
    return [*out, *below]


def _columns(rows: list[list[list]]) -> list[tuple[int, int, float]] | None:
    """The columns the figures stand in: where each begins and ends, and the middle all its cells share.
    None when two cells of one row share a column."""
    spans: list[list] = []
    for first, last, _ in sorted(cell for cells in rows for cell in cells):
        if spans and first < spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], last)
            spans[-1][2].append((first, last))
        else:
            spans.append([first, last, [(first, last)]])
    for cells in rows:
        held = [next(i for i, span in enumerate(spans) if cell[0] < span[1] and cell[1] > span[0]) for cell in cells]
        if len(set(held)) < len(held):
            return None
    middles = []
    for _, _, cells in spans:
        inner = (max(first for first, _ in cells), min(last for _, last in cells))
        if inner[0] >= inner[1]:  # no place is shared by all: take the most common cell
            inner = Counter(cells).most_common(1)[0][0]
        middles.append((inner[0] + inner[1]) / 2)
    return [(first, last, middle) for (first, last, _), middle in zip(spans, middles)]


BULLET = "•⚫●■▪◦‣➢·"
LONG_LINE = 600


def _tidy_line(line: str) -> str:
    cells = [re.sub(r"[ \u00a0\u2009\u200b\ufeff]+", " ", c).strip() for c in line.split("\t")]
    cells = [c for c in cells if c]
    # A list laid out as a table has its bullets in cells of their own, some of them typed.
    if len(cells) > 1 and cells[0] in ("-", "–", "o", "¾"):
        cells[0] = "•"
    bulleted = len(cells) > 1 and all(c in BULLET for c in cells[0])
    cells = [c for c in cells if not (len(cells) > 1 and all(x in BULLET for x in c))]
    joined: list[str] = []
    for cell in cells:
        # A table puts "$", ")" and "%" in cells of their own; they belong to the figure beside them.
        if joined and (cell in (")", "%", ")%", "pts") or joined[-1] in ("$", "(", "($", "€", "£")):
            joined[-1] += cell
        else:
            joined.append(cell)
    return ("• " if bulleted else "") + " · ".join(joined)


# What a page carries besides its text: its number, "(more)", a rule, a line of a company and a page.
_FURNITURE = re.compile(r"^([-–—]?\s*\d{1,3}\s*[-–—]?|[-–—(]*\s*(more|end)\s*[-–—)]*|[_=*#\s–—-]{3,}|.{0,30}/\s*Page \d+)$", re.IGNORECASE)


def _unrun(line: str) -> list[str]:
    """A page laid out by position arrives as one endless line: break it at bullets and sentences."""
    if len(line) <= LONG_LINE:
        return [line]
    pieces: list[str] = []
    for part in re.split(rf"\s+(?=[{BULLET[:-1]}]\s)", line):
        chunk = ""
        for sentence in re.split(r"(?<=[a-z0-9)%”]\.)\s+(?=[A-Z“])", part):
            if chunk and len(chunk) + len(sentence) > LONG_LINE:
                pieces.append(chunk)
                chunk = ""
            chunk = f"{chunk} {sentence}".strip()
        pieces.append(chunk)
    return [x for piece in pieces for x in (piece, "")][:-1]


def to_text(html: str) -> str:
    parser = _Text()
    parser.feed(html)
    parser.close()
    lines: list[str] = []
    for raw in "".join(parser.parts).split("\n"):
        if raw.startswith((ROW, LEFT_OUT)):
            lines.append(raw)
            continue
        line = _tidy_line(raw)
        # Slide decks letter-space their section titles ("S U M M A R Y"); those runs carry nothing.
        line = re.sub(r"(?<!\S)(?:[A-Z&]{1,2} ){5,}[A-Z&]{1,2}(?!\S)", "", line).strip()
        if _FURNITURE.match(line):
            line = ""
        lines.extend(_unrun(line))
    out: list[str] = []
    bullet = False
    for line in lines:
        if line and len(line) == 1 and line in BULLET:
            bullet = True  # the bullet's text is on a later line
        elif line:
            if bullet:
                line = f"• {line.lstrip(BULLET + ' ')}"
                bullet = False
            out.append(line)
        elif out and out[-1]:
            out.append("")
    return "\n".join(out).strip()


def cut(text: str, limit: int) -> str:
    """The first `limit` characters, ending at a line end."""
    if len(text) <= limit:
        return text
    head = text[:limit]
    end = head.rfind("\n")
    if end < limit // 2:
        end = head.rfind(" ")
    lines = head[:end].rstrip().split("\n")
    # A table needs a row under its head to be one.
    while lines and lines[-1].startswith(ROW) and not (len(lines) > 2 and lines[-3].startswith(ROW)):
        lines.pop()
    return "\n".join(lines).rstrip() + "\n\n" + CUT


CUT = "Cut here. The full document is at the source."


def without_tables(text: str) -> str:
    kept = [line for line in text.split("\n") if not line.startswith((ROW, LEFT_OUT))]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()


def to_markdown(text: str, url: str = "") -> str:
    """The same text for a Markdown view: bullets become a list, tables become tables, and nothing else
    is read as markup."""
    out = []
    for line in text.split("\n"):
        if line.startswith(ROW):
            out.append(re.sub(r"([\\*_`\[\]~])", r"\\\1", line[1:]).replace("<", "&lt;"))
            continue
        if line == LEFT_OUT:
            out.append(f"*A table of figures is left out here. It is in the [source document]({url}).*")
            continue
        if line == CUT:
            out.append(f"*Cut here. The full document is at the [source]({url}).*")
            continue
        bullet = re.match(rf"^[{BULLET}–]\s*", line)
        body = line[bullet.end() :] if bullet else line
        # Addresses are left alone, so that they stay links that work.
        body = "".join(
            part if part.startswith("http") else re.sub(r"([\\*_`\[\]~])", r"\\\1", part)
            for part in re.split(r"(https?://[^\s<>|]+)", body)
        ).replace(" | ", " · ")
        body = body.replace("<", "&lt;")
        body = re.sub(r"^(#|\+|-|=|>)", r"\\\1", body)
        body = re.sub(r"^(\d{1,9})([.)])(\s|$)", r"\1\\\2\3", body)
        out.append(f"- {body}" if bullet else body)
    # Every line is a paragraph of its own: Markdown would run two that touch together.
    apart: list[str] = []
    for line, source in zip(out, text.split("\n")):
        if line and not source.startswith(ROW) and apart and apart[-1]:
            apart.append("")
        apart.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(apart))


_VERB = re.compile(
    r"\b(reports?|announces?|declares?|appoints?|elects?|elected|names|completes?|acquires?|to acquire|to divest|"
    r"prices|launches|raises|releases|delivers?|delivered|guarantees|cancels|expands?|agrees?|reaches|approves?|fuels|joins)\b",
    re.IGNORECASE,
)
_NOUN = re.compile(r"\b(results|earnings|dividend|redemption|offering|segments|update)\b", re.IGNORECASE)
_NOT_A_HEADLINE = re.compile(
    r"^(ex-?\d|exhibit\b|for immediate release|news release|press release|media\b|investor\b|contact)"
    r"|@|www\.|https?:|forward-looking|\bfax\b|\btel\b|\bphone\b|\bunaudited\b|\bpresentation\b"
    r"|\btoday\b|\((NYSE|Nasdaq)\b|\||\bsummari[sz]ed\b|\b(court|county|plaintiffs?|defendants?)\b|^(what|when|who|where)\s*:"
    # postal addresses
    r"|\b[A-Z]{2}\s+\d{5}\b|\b(Street|Avenue|Boulevard|Blvd|Road|Suite)\b",
    re.IGNORECASE,
)
_MONTH = r"(January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}, \d{4}"
_DANGLING = re.compile(r"\b(per|of|and|to|the|for|with|in|on|a|an|its|as)$", re.IGNORECASE)


def _reads_as_title(line: str) -> bool:
    words = [w for w in re.findall(r"[A-Za-z][\w’'.-]*", line) if len(w) > 3]
    return bool(words) and sum(w[0].isupper() for w in words) >= 0.7 * len(words)


def headline(text: str, *, longest: int = 140) -> str | None:
    """The first line near the top of a press release that reads like its headline, if one does."""
    lines = [line.strip() for line in without_tables(text).split("\n") if line.strip()][:30]
    found: list[str] = []
    for at, line in enumerate(lines):
        if line[0] in BULLET and at < len(lines) - 1 and lines[at + 1][0] in BULLET:
            continue  # one point of a list, not what the list is about
        line = re.split(rf"\s*[{BULLET[:-1]}]\s+", line.lstrip(BULLET + " "))[0]
        goes_on = at + 1 < len(lines) and len(lines[at + 1]) < 80
        if goes_on and (_DANGLING.search(line) or re.match(r"(and|of|for|to|with|in) ", lines[at + 1])):
            line = f"{line} {lines[at + 1]}"
        line = re.sub(r"\s*\bExhibit\s+99(\.\d+)?\s*$", "", line, flags=re.IGNORECASE)
        line = re.sub(rf"^{_MONTH}\s*[-—–]?\s*|^\d\s+(?=[A-Z])", "", line).strip(" –—-")
        if line[:1].islower() and not line[:2].isupper() and not re.match(r"[a-z]+[A-Z]", line):
            continue  # the rest of a sentence that began on the line before
        if 20 <= len(line) <= 220 and len(line.split()) >= 4 and not _NOT_A_HEADLINE.search(line):
            if not line.endswith((",", ";", ":")) and not (line.endswith(".") and len(line) > 90):
                found.append(line)
    titled = [x for x in found if _reads_as_title(x)]
    best = (
        next((x for x in found if _VERB.search(x)), None)
        or next((x for x in titled if _NOUN.search(x)), None)
        # A plain title with neither, but only right at the top of the page.
        or next((x for x in titled if len(x) <= 100 and x in lines[:6]), None)
    )
    if best and len(best) > longest:
        best = best[:longest].rsplit(" ", 1)[0].rstrip(" ,;") + "…"
    return best


def _bare(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower().rstrip("…")).strip()


# What stands above a release's headline or first sentence: which exhibit it is, the letterhead, the day,
# whom to call.
_LETTERHEAD = re.compile(
    r"^(ex-?\s?99|exhibit\s*99|news release|press release|earnings release|for (immediate )?release|(for )?immediate release"
    rf"|{_MONTH}$|[A-Z][a-z]{{2}}\. \d{{1,2}}, \d{{4}}$)",
    re.IGNORECASE,
)


def below_headline(text: str, title: str | None) -> str:
    """The text without its headline and without what stands above it."""
    lines = text.split("\n")
    wanted = _bare(title or "")
    if wanted:
        for at, line in enumerate(lines[:60]):
            part = _bare(re.sub(r"^\d\s+(?=[A-Z])", "", line))
            if part and (part.startswith(wanted) or (len(part) > 12 and wanted.startswith(part))):
                # Only a letterhead stands above: no sentence is lost.
                if any(len(above) > 160 or above.startswith(ROW) for above in lines[:at]):
                    break
                rest = wanted[len(part) :].strip()
                at += 1
                while at < len(lines) and rest and (not lines[at].strip() or rest.startswith(_bare(lines[at]))):
                    rest = rest[len(_bare(lines[at])) :].strip()
                    at += 1
                return "\n".join(lines[at:]).strip()
    while lines and (not lines[0].strip() or _LETTERHEAD.match(lines[0].strip())):
        lines.pop(0)
    return "\n".join(lines).strip()


_SMALL = {"a", "an", "and", "as", "at", "by", "for", "from", "in", "of", "on", "or", "per", "the", "to", "with"}


def calm(title: str, text: str) -> str:
    """A headline set in capitals, in the words of the source but not in capitals: each word as the text
    below spells it (P&G, NIKE, JPMorganChase), the others with a capital first letter."""
    letters = [c for c in title if c.isalpha()]
    if not letters or sum(c.isupper() for c in letters) < 0.5 * len(letters):
        return title
    spelled: dict[str, Counter] = {}
    for line in text.split("\n"):
        own = [c for c in line if c.isalpha()]
        if line.startswith(ROW) or sum(c.isupper() for c in own) > 0.5 * len(own):
            continue
        for word in re.findall(r"[A-Za-z][\w&.’'-]*[\w]|[A-Za-z]", line):
            spelled.setdefault(word.lower(), Counter())[word] += 1

    def word_of(match: re.Match) -> str:
        word = match[0]
        if not word.isupper():
            return word
        if match.start() and word.lower() in _SMALL:
            return word.lower()
        known = spelled.get(word.lower())
        own = known.most_common(1)[0][0] if known else ""
        if own and any(c.isupper() for c in own[1:]):
            return own
        return "-".join(part[:1].upper() + part[1:].lower() for part in word.split("-"))

    return re.sub(r"[A-Za-z][\w&.’'-]*[\w]|[A-Za-z]", word_of, title)
