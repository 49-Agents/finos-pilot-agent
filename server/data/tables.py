"""Rows of any shape into a table with clean column names and real types."""

import json
import math
import re
import unicodedata
from dataclasses import dataclass, field

from .numbers import day_first, is_missing, parse_date, parse_number

MAX_COLUMNS = 500
_MAX_DEPTH = 4
_INT64 = 2**63

# Words SQLite will not take as a bare column name.
_RESERVED = frozenset(
    "add all alter and as autoincrement between by case check collate commit constraint "
    "create cross default deferrable delete distinct drop else end escape except exists "
    "filter foreign from full group having if in index inner insert intersect into is "
    "isnull join left limit natural not notnull null nulls offset on or order outer over "
    "primary references returning right rowid select set table then to transaction union "
    "unique update using values view when where window with".split()
)
_SIGNS = {"%": " pct ", "&": " and ", "$": " usd ", "€": " eur ", "£": " gbp ", "¥": " jpy ", "#": " num "}
_IDENTIFIER = re.compile(
    r"(?:^|_)(id|uuid|isin|cusip|sedol|figi|lei|ticker|symbol|code|zip|postcode|phone|account|"
    r"account_number|acct|reference|ref)$"
)
_MAGNITUDES = {
    "k": 10**3, "000": 10**3, "000s": 10**3, "thousand": 10**3, "thousands": 10**3,
    "m": 10**6, "mm": 10**6, "mn": 10**6, "million": 10**6, "millions": 10**6,
    "b": 10**9, "bn": 10**9, "billion": 10**9, "billions": 10**9,
    "tn": 10**12, "trillion": 10**12, "trillions": 10**12,
}
_CURRENCY = r"(?:[$€£¥]|US\$|USD|EUR|GBP|CHF|JPY)"
_MAG = r"(000s?|thousands?|millions?|billions?|trillions?|mm|mn|bn|tn|k|m|b)"
_SCALE_PATTERNS = [
    # "Revenue ($M)", "AUM (in millions)", "Value (USD bn)"
    re.compile(rf"[(\[]\s*(?:in\s+)?({_CURRENCY})?\s*(?:in\s+)?{_MAG}\s*[)\]]", re.IGNORECASE),
    # "AUM in millions", "AUM, $ millions"
    re.compile(rf"(?:\bin|,)\s+({_CURRENCY})?\s*(thousands|millions|billions|trillions)\b", re.IGNORECASE),
    # "Revenue $M"
    re.compile(rf"([$€£¥]){_MAG}\b", re.IGNORECASE),
    # "total_usd_m", a column named by a query
    re.compile(rf"(?:^|_)(usd|eur|gbp|chf|jpy)_{_MAG}(?:$|_)", re.IGNORECASE),
]


@dataclass
class Column:
    name: str  # the SQL name
    label: str  # as the source wrote it
    type: str = "text"  # integer | number | text | date | datetime | boolean
    unit: str | None = None  # "%", "bps", "x" or a currency
    scale: int = 1  # what one unit of the column stands for, from the header: ($M) is 10**6

    @property
    def numeric(self) -> bool:
        return self.type in ("integer", "number")


@dataclass
class Frame:
    columns: list[Column]
    rows: list[list] = field(default_factory=list)
    name: str | None = None  # what tells this table apart from its neighbours
    dropped: int = 0  # columns past MAX_COLUMNS, not loaded


def clean_name(label: str, taken: set[str], fallback: str = "column") -> str:
    """A lowercase SQL name that is not yet in `taken`; adds it there."""
    text = unicodedata.normalize("NFKC", str(label))
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)  # camelCase
    for sign, word in _SIGNS.items():
        text = text.replace(sign, word)
    text = "".join(c if c.isalnum() else "_" for c in text.lower())
    text = re.sub(r"_+", "_", text).strip("_")[:60] or fallback
    if text[0].isdigit():
        text = "c_" + text
    if text in _RESERVED:
        text += "_col"
    name, n = text, 1
    while name in taken:
        n += 1
        name = f"{text}_{n}"
    taken.add(name)
    return name


def header_scale(label: str) -> tuple[str | None, int]:
    """(unit, scale) that a column header states, e.g. "($M)" is ("$", 10**6)."""
    for pattern in _SCALE_PATTERNS:
        if match := pattern.search(label):
            currency, magnitude = match[1], match[2].lower()
            if currency and currency.isalpha():
                currency = currency.upper()
            return currency, _MAGNITUDES[magnitude]
    if re.search(r"[(\[]\s*%\s*[)\]]|%\s*$", label):
        return "%", 1
    if re.search(r"[(\[]\s*(?:bps|basis points)\s*[)\]]", label, re.IGNORECASE):
        return "bps", 1
    if match := re.search(rf"[(\[]\s*({_CURRENCY})\s*[)\]]", label, re.IGNORECASE):
        return (match[1].upper() if match[1].isalpha() else match[1]), 1
    return None, 1


def _scalar(value):
    """A value SQLite can hold."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        return value if -_INT64 <= value < _INT64 else str(value)
    if isinstance(value, (float, str)):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def flatten(record: dict, prefix: str = "", depth: int = 0) -> dict:
    """Nested objects become "parent.child" keys; lists become text."""
    flat = {}
    for key, value in record.items():
        path = f"{prefix}{key}" if prefix or type(key) is not str else key
        kind = type(value)
        if kind is str or kind is float or value is None:
            flat[path] = value
        elif isinstance(value, dict) and value and depth < _MAX_DEPTH:
            flat.update(flatten(value, path + ".", depth + 1))
        elif isinstance(value, list) and all(not isinstance(v, (dict, list)) for v in value):
            flat[path] = ", ".join("" if v is None else str(v) for v in value)
        else:
            flat[path] = _scalar(value)
    return flat


def _typed(column: Column, values: list) -> list:
    """Decide the column's type and return its values in that type."""
    kinds = set(map(type, values)) - {type(None)}
    # Plain JSON numbers, the usual case, need no reading.
    if kinds == {int}:
        column.type = "integer"
        return values
    if float in kinds and kinds <= {int, float}:
        column.type = "number"
        return [None if v is None or not math.isfinite(v) else float(v) for v in values]

    def as_text():
        column.type = "text"
        return [v if v is None or type(v) is str else _scalar(v) for v in values]

    # Each distinct string is read once.
    strings = [v for v in dict.fromkeys(v for v in values if type(v) is str) if not is_missing(v)]
    others = [v for v in values if type(v) is not str and not is_missing(v)]
    if not strings and not others:
        return [None] * len(values)

    def convert(cast, read: dict):
        """Strings through `read`; what it does not hold is a missing value."""
        return [
            read.get(v) if type(v) is str else None if is_missing(v) else cast(v)
            for v in values
        ]

    if any(isinstance(v, bool) for v in others):
        if strings or not all(isinstance(v, bool) for v in others):
            return as_text()
        column.type = "boolean"
        return convert(int, {})

    if strings and _IDENTIFIER.search(column.name):
        return as_text()

    parsed = {}
    for text in strings:
        parsed[text] = parse_number(text)
        if parsed[text] is None:
            break
    if all(parsed.get(text) is not None for text in strings):
        # One unit for the whole column; a zero may stand without it.
        units = {number.unit for number in parsed.values() if number.unit}
        bare = any(not number.unit and number.value != 0 for number in parsed.values())
        bare = bare or any(value != 0 for value in others)
        if len(units) > 1 or (units and bare):
            return as_text()  # "$124,563" next to "42": a list of unlike things
        unit = units.pop() if units else None
        whole = not unit and kinds <= {int, str} and all(n.integer for n in parsed.values())
        column.type = "integer" if whole else "number"
        column.unit = unit or column.unit
        cast = int if whole else float
        return convert(cast, {text: cast(number.value) for text, number in parsed.items()})

    if not others:
        order = day_first(strings)
        dates = {}
        for text in strings:
            dates[text] = parse_date(text, order)
            if dates[text] is None:
                break
        if all(dates.get(text) for text in strings):
            column.type = "datetime" if any(timed for _, timed in dates.values()) else "date"
            return convert(str, {text: iso for text, (iso, _) in dates.items()})

    return as_text()


def _build(labels: list[str], cells: list[list], name: str | None, dropped: int = 0) -> Frame:
    """`cells` holds one list per column."""
    taken: set[str] = set()
    columns, typed = [], []
    for label, values in zip(labels, cells):
        unit, scale = header_scale(label)
        column = Column(clean_name(label, taken), label, unit=unit, scale=scale)
        typed.append(_typed(column, values))
        if not column.numeric:
            column.unit, column.scale = None, 1
        columns.append(column)
    rows = [list(row) for row in zip(*typed)] if typed else []
    return Frame(columns, rows, name, dropped)


def from_records(records: list[dict], name: str | None = None) -> Frame:
    flat = [flatten(record) for record in records]
    keys: dict[str, None] = {}
    for record in flat:
        for key in record:
            keys.setdefault(key)
    labels = list(keys)[:MAX_COLUMNS]
    cells = [[record.get(key) for record in flat] for key in labels]
    return _build(labels, cells, name, len(keys) - len(labels))


def from_matrix(header: list, rows: list[list], name: str | None = None) -> Frame:
    full = max([len(header)] + [len(row) for row in rows])
    width = min(full, MAX_COLUMNS)
    labels = [
        str(header[i]).strip() if i < len(header) and header[i] not in (None, "") else f"column_{i + 1}"
        for i in range(width)
    ]
    cells = [[_scalar(row[i]) if i < len(row) else None for row in rows] for i in range(width)]
    return _build(labels, cells, name, full - width)


def looks_like_header(row: list, body: list[list]) -> bool:
    """Is the first line of a grid the column names?"""
    cells = [str(c).strip() for c in row if c not in (None, "")]
    if not cells or not body:
        return False
    if any(parse_number(c) or parse_date(c, True) for c in cells):
        # Years head columns too: "Company | 2024 | 2025".
        if not all(parse_number(c) is None or re.fullmatch(r"(19|20)\d\d", c) for c in cells):
            return False
        return len(cells) > 1 and parse_number(cells[0]) is None
    return len(set(cells)) == len(cells)
