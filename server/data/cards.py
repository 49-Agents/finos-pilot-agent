"""What the model sees in place of the data: a short, bounded card."""

import re
from dataclasses import dataclass, field

from .numbers import format_number
from .tables import Column

CARD_CHARS = 1500
_SHOWN_VALUES = 8


def clip(value, width: int) -> str:
    """One line of at most `width` characters."""
    if value is None:
        return ""
    text = value if isinstance(value, str) else format_number(value)
    text = " ".join(text.split())
    return text if len(text) <= width else text[: width - 1] + "…"


def cut(text: str, budget: int) -> str:
    return text if len(text) <= budget else text[: max(0, budget - 1)] + "…"


def grid(names: list[str], rows: list[list], width: int) -> str:
    lines = [" | ".join(names)]
    lines += [" | ".join(clip(value, width) for value in row) for row in rows]
    return "\n".join(lines)


@dataclass
class ColumnStats:
    column: Column
    low: object = None
    high: object = None
    empty: int = 0
    distinct: int = 0
    values: list = field(default_factory=list)  # the values of a column with only a few

    def describe(self, listed: bool) -> str:
        column = self.column
        line = f"- {column.name}: {column.type}"
        if column.unit:
            line += f" ({column.unit})"
        if re.sub(r"[\W_]+", "", column.label.lower()) != re.sub(r"[\W_]+", "", column.name):
            line += f' "{clip(column.label, 40)}"'
        if self.low is not None:
            line += f", {clip(self.low, 25)}"
            if self.high != self.low:
                line += f" to {clip(self.high, 25)}"
        elif self.values and listed:
            line += ", one of: " + "; ".join(clip(v, 25) for v in self.values)
        elif self.distinct:
            line += f", {self.distinct} distinct"
        if self.empty:
            line += f", {self.empty} empty"
        return line


def column_stats(column: Column, values: list) -> ColumnStats:
    present = [v for v in values if v is not None]
    stats = ColumnStats(column, empty=len(values) - len(present))
    if not present:
        return stats
    if column.type in ("integer", "number", "date", "datetime"):
        try:
            stats.low, stats.high = min(present), max(present)
        except TypeError:
            pass
    elif column.type == "text":
        distinct = dict.fromkeys(present)
        stats.distinct = len(distinct)
        if len(distinct) <= _SHOWN_VALUES and len(distinct) < len(present):
            stats.values = list(distinct)
    return stats


@dataclass
class Card:
    """One table, text, note or error. `render` never passes its budget."""

    kind: str  # "table" | "text" | "note" | "error"
    name: str
    sid: str | None = None
    table: str | None = None  # the table's name in SQL, or the text's id for search
    rows: int | None = None
    columns: list[Column] = field(default_factory=list)
    stats: list[ColumnStats] = field(default_factory=list)
    sample: list[list] = field(default_factory=list)
    params: str = ""
    body: str = ""  # a text's opening lines, or the message of a note or error
    size: int = 0  # characters of a text
    pages: int = 0
    sections: list[str] = field(default_factory=list)
    dropped: int = 0  # columns of the source that were not loaded

    @property
    def ok(self) -> bool:
        return self.kind != "error"

    @property
    def text(self) -> str:
        return self.render()

    def render(self, budget: int = CARD_CHARS) -> str:
        if self.kind == "table":
            return self._table(budget)
        if self.kind == "text":
            return self._text(budget)
        source = f" ({self.sid})" if self.sid else ""
        lead = "could not be read: " if self.kind == "error" else ""
        return cut(f'"{clip(self.name, 80)}"{source} {lead}{self.body}', budget)

    def _head(self, label: str, amount: str) -> list[str]:
        source = f" (source {self.sid})" if self.sid else ""
        head = [f'{label} {self.table}{source} "{clip(self.name, 80)}": {amount}']
        if self.params:
            head.append(f"read with: {clip(self.params, 200)}")
        return head

    def _table(self, budget: int) -> str:
        amount = f"{self.rows} row{'s' * (self.rows != 1)}, {len(self.columns)} columns"
        if self.dropped:
            amount += f" ({self.dropped} more columns of the source were not loaded)"
        head = self._head("table", amount)
        names = [column.name for column in self.columns]

        def build(columns: list[str], shown: int, width: int) -> str:
            lines = head + columns
            if shown and self.sample:
                lines.append(f"first {min(shown, len(self.sample))} rows:" if self.rows > shown else "all rows:")
                lines.append(grid(names, self.sample[:shown], width))
            return "\n".join(lines)

        compact = ["columns: " + ", ".join(f"{c.name} {c.type}" for c in self.columns)]
        # From the fullest form to the barest; the first that fits wins.
        for columns, shown, width in (
            (["columns:"] + [s.describe(True) for s in self.stats], 5, 40),
            (["columns:"] + [s.describe(False) for s in self.stats], 5, 24),
            (compact, 3, 24),
            (compact, 2, 16),
            (compact, 0, 0),
        ):
            text = build(columns, shown, width)
            if len(text) <= budget:
                return text

        # A very wide table: name what fits and say how to get the rest.
        more = f"all of them: SELECT name, type FROM pragma_table_info('{self.table}')"
        room = budget - len("\n".join(head)) - len(more) - 40
        listed, used = [], 0
        for name in names:
            if used + len(name) + 2 > room:
                break
            listed.append(name)
            used += len(name) + 2
        rest = len(names) - len(listed)
        return cut("\n".join(head + [f"columns: {', '.join(listed)} and {rest} more", more]), budget)

    def _text(self, budget: int) -> str:
        amount = f"{self.size} characters" + (f", {self.pages} pages" if self.pages else "")
        head = self._head("text", amount)
        full = "\n".join(head + ["full text:", self.body])
        if self.size <= len(self.body) and len(full) <= budget:
            return full
        if self.sections:
            head.append("sections: " + clip("; ".join(self.sections), 300))
        more = "(search_text finds passages in the rest)"
        room = budget - len("\n".join(head)) - len(more) - 12
        return cut("\n".join(head + ["begins:", cut(self.body, max(0, room)), more]), budget)


def render_cards(cards: list[Card], budget: int = 6000) -> str:
    """Several cards in one tool result, sharing its budget."""
    if not cards:
        return ""
    texts = [card.render() for card in cards]
    if sum(map(len, texts)) + 2 * (len(texts) - 1) > budget:
        # Short cards keep their text; the long ones share what is left.
        remaining, open_ = budget - 2 * (len(cards) - 1), sorted(range(len(cards)), key=lambda i: len(texts[i]))
        while open_:
            share = remaining // len(open_)
            index = open_.pop(0)
            if len(texts[index]) > share:
                texts[index] = cards[index].render(max(0, share))
            remaining -= len(texts[index])
    return cut("\n\n".join(texts), budget)
