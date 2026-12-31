"""Tables and readable text out of markdown and HTML."""

import re
from html.parser import HTMLParser

from .parts import TextPart
from .tables import Frame, from_matrix, looks_like_header

_DATA_IMAGE = re.compile(r"!\[([^\]\n]{0,200})\]\(\s*data:[^)]*\)")
_DATA_URI = re.compile(r"data:[\w.+-]+/[\w.+-]+(?:;[\w=.+-]+)*;base64,[A-Za-z0-9+/=]{40,}")
_SVG = re.compile(r"<svg\b.*?</svg\s*>", re.IGNORECASE | re.DOTALL)
_HTML_TABLE = re.compile(r"<table\b.*?</table\s*>", re.IGNORECASE | re.DOTALL)
_SEPARATOR = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
_BOLD_LINE = re.compile(r"^\s*(?:\*\*|__)([^*_\n]{1,80})(?:\*\*|__):?\s*$")
_FENCE = re.compile(r"^\s{0,3}(```|~~~)")


def strip_binary(text: str) -> str:
    """Embedded pictures say nothing to a model and are very long."""
    text = _SVG.sub("[svg image]", text)
    text = _DATA_IMAGE.sub(lambda m: f"[image: {m[1]}]" if m[1] else "[image]", text)
    return _DATA_URI.sub("[embedded data]", text)


def _plain(cell: str) -> str:
    """A table cell without its markdown dress."""
    cell = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", cell)
    cell = re.sub(r"<br\s*/?>", " ", cell, flags=re.IGNORECASE)
    cell = re.sub(r"</?[a-zA-Z][^>]*>", "", cell)
    cell = re.sub(r"(\*\*|__)(.+?)\1", r"\2", cell)
    cell = re.sub(r"(?<!\w)([*_])(?=\S)(.+?)(?<=\S)\1(?!\w)", r"\2", cell)
    cell = re.sub(r"`([^`]*)`", r"\1", cell)
    return cell.replace("\\|", "|").strip()


def _cells(line: str) -> list[str]:
    parts = re.split(r"(?<!\\)\|", line.strip())
    if parts and not parts[0].strip():
        parts = parts[1:]
    if parts and not parts[-1].strip():
        parts = parts[:-1]
    return [_plain(part) for part in parts]


def _says_something(text: str, frames: list) -> bool:
    """Is there text worth keeping beside the tables: more than their headings?"""
    if frames:
        text = re.sub(r"^\s*#{1,6}\s.*$", "", text, flags=re.MULTILINE)
    return bool(re.sub(r"\[table\]|\s", "", text))


def markdown_parts(source: str) -> list:
    """The pipe (and raw HTML) tables of a markdown text as frames, then the rest as text."""
    source = strip_binary(source.replace("\r\n", "\n").replace("\r", "\n"))
    frames: list[Frame] = []

    def take_html(match):
        found = [part for part in html_parts(match[0]) if isinstance(part, Frame)]
        frames.extend(found)
        return "\n[table]\n" if found else match[0]

    source = _HTML_TABLE.sub(take_html, source)

    lines = source.split("\n")
    kept: list[str] = []
    heading, fence, i = None, None, 0
    while i < len(lines):
        line = lines[i]
        if opened := _FENCE.match(line):
            fence = None if fence == opened[1] else fence or opened[1]
        if not fence:
            if match := (_HEADING.match(line) or _BOLD_LINE.match(line)):
                heading = _plain(match[1])
            if (
                "|" in line
                and i + 1 < len(lines)
                and "|" in lines[i + 1]
                and _SEPARATOR.match(lines[i + 1])
            ):
                header, body = _cells(line), []
                i += 2
                while i < len(lines) and "|" in lines[i] and lines[i].strip():
                    body.append(_cells(lines[i]))
                    i += 1
                if body:
                    frames.append(from_matrix(header, body, heading))
                    kept.append("[table]")
                else:
                    kept.append(" | ".join(header))
                continue
        kept.append(line)
        i += 1

    text = "\n".join(kept).strip()
    parts: list = list(frames)
    if _says_something(text, frames):
        parts.append(TextPart(text))
    return parts


# ---------------------------------------------------------------- HTML

_SKIPPED = frozenset({"script", "style", "noscript", "template", "svg", "canvas"})
# Tags that end a line, and those that also leave a blank one (a paragraph).
_LINES = frozenset(
    "address aside br caption dd details dialog div dl dt fieldset figure footer form header hr "
    "li main nav ol summary tbody tfoot thead tr ul".split()
)
_PARAGRAPHS = frozenset("article blockquote h1 h2 h3 h4 h5 h6 p pre section table".split())


class _Table:
    def __init__(self, name: str | None):
        self.name = name
        self.rows: list[list[tuple[str, bool, int, int]]] = []  # (text, heads, colspan, rowspan)
        self.row: list | None = None
        self.cell: list[str] | None = None
        self.caption: list[str] | None = None
        self.meta = (False, 1, 1)

    def end_cell(self):
        if self.cell is not None and self.row is not None:
            self.row.append((" ".join("".join(self.cell).split()), *self.meta))
        self.cell = None

    def end_row(self):
        self.end_cell()
        if self.row:
            self.rows.append(self.row)
        self.row = None

    def grid(self) -> tuple[list[list[str]], list[bool]]:
        """Rows with spans written out, and which rows are all header cells."""
        grid, heads, carried = [], [], {}
        for row in self.rows:
            line, column, source = [], 0, list(row)
            while source or any(c >= column for c in carried):
                if column in carried:
                    text, left = carried[column]
                    line.append(text)
                    if left > 1:
                        carried[column] = (text, left - 1)
                    else:
                        del carried[column]
                    column += 1
                    continue
                if not source:
                    line.append("")
                    column += 1
                    continue
                text, _, across, down = source.pop(0)
                for _ in range(across):
                    line.append(text)
                    if down > 1:
                        carried[column] = (text, down - 1)
                    column += 1
            grid.append(line)
            heads.append(all(cell[1] for cell in row))
        return grid, heads

    def frame(self) -> Frame | None:
        """None when this table only lays the page out."""
        grid, heads = self.grid()
        if len(grid) < 2 or max(map(len, grid)) < 2:
            return None
        count = 0
        while count < len(grid) - 1 and heads[count]:
            count += 1
        if count:
            header = [
                " ".join(dict.fromkeys(row[i] for row in grid[:count] if i < len(row) and row[i]))
                for i in range(max(map(len, grid[:count])))
            ]
        elif looks_like_header(grid[0], grid[1:]):
            header, count = grid[0], 1
        else:
            header = []
        name = " ".join("".join(self.caption or []).split()) or self.name
        return from_matrix(header, grid[count:], name)


def _span(value: str | None) -> int:
    return max(1, min(int(value), 100)) if value and value.strip().isdigit() else 1


class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text: list[str] = []
        self.frames: list[Frame] = []
        self.tables: list[_Table] = []
        self.skipping: list[str] = []
        self.heading: list[str] | None = None
        self.last_heading: str | None = None
        self.title: list[str] | None = None
        self.titled = ""
        self.pending = 0  # line breaks owed before the next words

    def _write(self, data: str):
        if self.tables and self.tables[-1].cell is not None:
            self.tables[-1].cell.append(data)
        elif self.tables and self.tables[-1].caption is not None and self.tables[-1].row is None:
            self.tables[-1].caption.append(data)
        else:
            if self.pending and data.strip():
                self.text.append("\n" * self.pending)
                self.pending = 0
            self.text.append(data)

    def _break(self, tag: str):
        if self.tables and self.tables[-1].cell is not None:
            self.tables[-1].cell.append(" ")
        else:
            self.pending = max(self.pending, 2 if tag in _PARAGRAPHS else 1)

    def handle_starttag(self, tag, attrs):
        if tag in _SKIPPED:
            self.skipping.append(tag)
        if self.skipping:
            return
        attrs = dict(attrs)
        table = self.tables[-1] if self.tables else None
        if tag == "title":
            self.title = []
        elif tag == "table":
            self.tables.append(_Table(self.last_heading))
        elif table and tag == "caption":
            table.caption = []
        elif table and tag == "tr":
            table.end_row()
            table.row = []
        elif table and tag in ("td", "th"):
            if table.row is None:
                table.row = []
            table.end_cell()
            table.cell = []
            table.meta = (tag == "th", _span(attrs.get("colspan")), _span(attrs.get("rowspan")))
        elif tag == "img":
            if attrs.get("alt"):
                self._write(f"[image: {attrs['alt']}]")
        elif tag in _LINES or tag in _PARAGRAPHS:
            self._break(tag)
            if re.fullmatch("h[1-6]", tag):
                self._write("## ")
                self.heading = []
            elif tag == "li":
                self._write("- ")

    def handle_endtag(self, tag):
        if self.skipping:
            if tag == self.skipping[-1]:
                self.skipping.pop()
            return
        table = self.tables[-1] if self.tables else None
        if tag == "title" and self.title is not None:
            self.titled = " ".join("".join(self.title).split())
            self.title = None
        elif table and tag == "table":
            self._close_table()
        elif table and tag in ("td", "th"):
            table.end_cell()
        elif table and tag == "tr":
            table.end_row()
        elif tag in _LINES or tag in _PARAGRAPHS:
            if re.fullmatch("h[1-6]", tag) and self.heading is not None:
                self.last_heading = " ".join("".join(self.heading).split()) or None
                self.heading = None
            self._break(tag)

    def handle_data(self, data):
        if self.skipping:
            return
        if self.title is not None:
            self.title.append(data)
            return
        if self.heading is not None:
            self.heading.append(data)
        self._write(data if data.strip() else " ")

    def _close_table(self):
        table = self.tables.pop()
        table.end_row()
        self._break("table")
        if frame := table.frame():
            self.frames.append(frame)
            self._write("[table]")
        else:
            for row in table.rows:
                self._write("  ".join(cell[0] for cell in row if cell[0]))
                self._break("tr")
        self._break("table")

    def finish(self):
        self.close()
        while self.tables:
            self._close_table()


def html_parts(source: str) -> list:
    """The data tables of a page as frames, then its readable text."""
    page = _Page()
    page.feed(strip_binary(source))
    page.finish()
    lines = (" ".join(line.split()) for line in "".join(page.text).split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    parts: list = list(page.frames)
    if _says_something(text, page.frames):
        parts.append(TextPart(text, page.titled or None))
    return parts
