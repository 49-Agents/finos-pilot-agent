"""Tables, charts and headline figures for the chat, drawn from rows of the data engine.

Three forms, best first: a component of a plugin that the user's workspace offers (`plugin_artifacts` of the
request), an HTML document with a table or an inline SVG chart, and markdown for a small table. Their chat
shows HTML in a frame that loads nothing and runs no script of ours, so hover values are SVG titles and every
chart carries its values as a table that folds out.

That frame is 150 pixels high while their setting allows scripts in it: the script that should fit it to its
content stops before there is any. So a chart is drawn twice, small enough to stand whole in such a frame and at
its full height, and the style sheet shows the one that fits: the high one where no script may run, because that
frame grows with its content, and where the frame is high anyway, as in their full-screen view.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from html import escape
from typing import Any

import jsonschema

from server.data import Column

log = logging.getLogger("agent.render")

CHART_KINDS = ("line", "bar", "area")
MAX_SERIES = 6
# A card in the chat is some 340 pixels wide: more columns or figures than this do not fit side by side.
FIT_COLUMNS, FIT_FIGURES = 5, 4
MAX_FIGURES = 8
MARKDOWN_ROWS = 20
LINES = 2  # so few rows are text even beside a component, whose card is never lower than 200 pixels
HTML_ROWS, HTML_CHARS = 200, 50_000
MOST_ROWS = 1000  # that any form takes
MAX_BARS = 30  # with names; more cannot be read
VALUE_ROWS = 60  # in the table under a chart
COMPONENT_CHARS = 250_000  # of the data of one component; its frame takes 256 KiB

# Which plugin component shows what: "<plugin id>/<widget name>".
COMPONENTS = {"chart": "agent-kit/chart", "table": "agent-kit/table", "figures": "agent-kit/kpi"}

# Numbers that are names: ids, codes and years. By the name of their column, and a year by its values too.
_IS_NAME = re.compile(r"(?:^|_)(?:id|code|no|number)$")
_IS_YEAR = re.compile(r"(?:^|_)year$")
_MAY_BE_YEAR = re.compile(r"(?:^|_)(?:years?|yr|fy)(?:_|$)")

# What a column of `show` can be told to look like, and the words of a verdict, as `tones` of the component wants them.
GAIN, KEEP, MARK = LOOKS = ("gain", "keep", "mark")
_VERDICTS = {
    **dict.fromkeys(("breach", "breached", "exceeded", "fail", "failed", "violation"), "bad"),
    **dict.fromkeys(("near", "warning", "watch", "at risk"), "warn"),
    **dict.fromkeys(("ok", "pass", "passed", "within", "clear", "fine"), ""),  # colour only where the eye should go
}

_ISO_CODES = {"$": "USD", "US$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY"}
_PERCENT = {"pct", "percent"}
_MAGNITUDES = {10**3: "thousand", 10**6: "million", 10**9: "billion", 10**12: "trillion"}
_MAGNITUDE_WORDS = re.compile(
    r"(?:\b|[$€£¥])(?:000s?|k|mm?|mn|bn?|tn|thousands?|millions?|billions?|trillions?)\b", re.IGNORECASE
)


@dataclass(frozen=True)
class Table:
    title: str
    columns: list[Column]
    rows: list[list]
    total: int  # rows there are; `rows` may hold fewer
    look: Mapping[int, str] = field(default_factory=dict)  # by column: one of LOOKS

    @property
    def mark(self) -> int | None:
        """The true/false column that says which rows stand out. It is not shown itself."""
        return next((at for at, look in self.look.items() if look == MARK), None)

    @property
    def visible(self) -> list[int]:
        return [at for at in range(len(self.columns)) if at != self.mark]


@dataclass(frozen=True)
class Chart:
    title: str
    kind: str
    x: int  # the column along the bottom
    series: list[int]
    data: Table


@dataclass(frozen=True)
class Figure:
    label: str
    value: float
    column: Column  # says the unit of the value
    change: float | None = None
    change_column: Column | None = None


@dataclass(frozen=True)
class Figures:
    title: str
    items: list[Figure]


Shown = Table | Chart | Figures


# ---- the user's own components ----


def components(env: Mapping[str, str] = os.environ) -> dict[str, str]:
    """The setting CHAT_COMPONENTS, a JSON object like COMPONENTS. A form it leaves out gets no component. One
    that cannot be read counts as not set, so that a slip in a setting does not cost the user every chart."""
    given = env.get("CHAT_COMPONENTS", "").strip()
    if not given:
        return COMPONENTS
    try:
        chosen = json.loads(given)
    except ValueError:
        chosen = None
    if not isinstance(chosen, dict):
        log.error('CHAT_COMPONENTS is not a JSON object like {"chart": "agent-kit/chart"}, so it is not used')
        return COMPONENTS
    return chosen


def plugin_artifact(request: dict[str, Any], shown: Shown) -> dict[str, Any] | None:
    """The artifact for the user's own component, or None when there is none that takes these rows."""
    form, data_of = {
        Chart: ("chart", _chart_data), Table: ("table", _table_data), Figures: ("figures", _figures_data)
    }[type(shown)]
    if isinstance(shown, Figures) and any(_are_names(item.column, [item.value]) for item in shown.items):
        return None  # the component takes "2024" for a number too, and writes it 2,024
    wanted = components().get(form, "")
    for entry in request.get("plugin_artifacts") or ():
        if not isinstance(entry, dict) or f"{entry.get('plugin')}/{entry.get('widget')}" != wanted:
            continue
        schema = entry.get("data_schema") or {}
        takes = schema.get("properties", {})
        most = takes.get("rows", {}).get("maxItems") or HTML_ROWS
        data = data_of(shown, most)
        while len(json.dumps(data, ensure_ascii=False).encode()) > COMPONENT_CHARS and most > 1:
            most = min(most, len(data["rows"])) // 2
            data = data_of(shown, most)
        if isinstance(shown, Table):
            _leave_out_unknown_looks(data, takes)
        try:
            jsonschema.validate(data, schema)
        except (jsonschema.ValidationError, jsonschema.SchemaError) as error:
            log.warning("the component %s does not take the data: %s", wanted, error.message)
            return None
        return {"type": "plugin", "plugin": {"id": entry["plugin"], "widget": entry["widget"]}, "data": data}
    return None


def html_artifact(shown: Table | Chart, footer: str = "") -> dict[str, Any]:
    """`footer` is a line of text under it."""
    title, head = escape(shown.title, quote=True), f'<head><meta charset="utf-8"><style>{_STYLE}</style></head>'
    if isinstance(shown, Chart):
        heading = f'<h1 title="{title}">{title}</h1>' if title else ""
        look, drawn = "card chart", heading + _chart_html(shown)
    else:
        heading = f"<h1>{title}</h1>" if title else ""
        look, drawn = "card", heading + _table_html(shown)
    line = f'<p class="foot">{escape(footer)}</p>' if footer else ""
    card = f'<div class="{look}">{drawn}{line}</div>'
    return {"type": "html", "content": f"<!doctype html><html>{head}<body>{card}</body></html>"}


def finished(item: dict[str, Any], name: str, description: str, metadata: dict[str, Any]) -> dict[str, Any]:
    return {"uuid": str(uuid.uuid4()), "name": name, "description": description, **item, "metadata": metadata}


def _table_data(table: Table, most: int) -> dict[str, Any]:
    table = _with_names(table)
    keys, rows = _keys(table.columns), table.rows[:most]
    columns = []
    for at in table.visible:
        column, look = table.columns[at], table.look.get(at)
        entry: dict[str, Any] = {"key": keys[at], "label": heading(column)[:80], "kind": kind_of(column)}
        if code := currency_code(column):
            entry["currency"] = code
        if look == GAIN and column.numeric:
            entry |= {"signed": True, "tone": True}
        if tones := _tones(column, [row[at] for row in rows]):
            entry["tones"] = tones
        if tones or look == KEEP:
            entry["keep"] = True
        columns.append(entry)
    title = table.title[:120]
    if table.total > len(rows):
        count = f"first {len(rows):,} of {table.total:,} rows"
        title = f"{title[:80]} ({count})" if title else count.capitalize()
    mark = table.mark
    data = {"title": title, "columns": columns, "rows": []}
    for row in rows:
        shown = {keys[at]: _plain(row[at]) for at in table.visible}
        for at in table.visible:
            if table.columns[at].type == "boolean":
                shown[keys[at]] = written(row[at], table.columns[at])  # the engine keeps 1 and 0
        if mark is not None:
            shown[keys[mark]] = bool(row[mark])  # the component wants a real `true`
        data["rows"].append(shown)
    if mark is not None:
        data["mark"] = keys[mark]
    return data


def _tones(column: Column, values: list[Any]) -> dict[str, str]:
    """The colours of a column of verdicts, by the words as the rows write them. None for a column that holds
    anything else, and none when all is well."""
    if column.type != "text":
        return {}
    words = [value for value in values if value is not None and str(value).strip()]
    found = {word: _VERDICTS.get(" ".join(str(word).split()).lower()) for word in words}
    if None in found.values():
        return {}
    return {word: tone for word, tone in found.items() if tone}


def _leave_out_unknown_looks(data: dict[str, Any], takes: Mapping[str, Any]) -> None:
    """An older component refuses a key it does not know, and the firm would lose its table for a colour."""
    known = takes.get("columns", {}).get("items", {}).get("properties", {})
    for column in data["columns"]:
        for key in ("signed", "tone", "tones", "keep"):
            if key not in known:
                column.pop(key, None)
    if "mark" not in takes:
        data.pop("mark", None)


def _chart_data(chart: Chart, most: int) -> dict[str, Any]:
    chart = replace(chart, data=_with_names(chart.data, chart.series))
    columns = chart.data.columns
    keys = _keys(columns)
    used = [chart.x, *chart.series]
    first = columns[chart.series[0]]
    rows = chart.data.rows if chart.kind == "bar" else _thinned(chart, most)
    data: dict[str, Any] = {
        "title": chart.title[:120],
        "type": chart.kind,
        "x": keys[chart.x],
        "series": [{"column": keys[at], "name": heading(columns[at], scale=False)[:80]} for at in chart.series],
        "kind": kind_of(first),
        "rows": [{keys[at]: _plain(row[at]) for at in used} for row in rows[:most]],
    }
    if code := currency_code(first):
        data["currency"] = code
    if first.scale in _MAGNITUDES:
        data["y_label"] = " ".join(filter(None, [currency_code(first) or "", _MAGNITUDES[first.scale]]))
    return data


def _figures_data(figures: Figures, most: int) -> dict[str, Any]:
    rows = []
    for item in figures.items[:most]:
        row: dict[str, Any] = {"label": item.label[:60], "value": item.value, "kind": kind_of(item.column)}
        if code := currency_code(item.column):
            row["currency"] = code
        if item.column.scale in _MAGNITUDES:
            row["note"] = f"in {_MAGNITUDES[item.column.scale]}s"
        if item.change is not None:
            row |= {"change": item.change, "change_kind": kind_of(item.change_column)}
        rows.append(row)
    return {"title": figures.title[:120], "rows": rows}


def _keys(columns: list[Column]) -> list[str]:
    """Column names, cut to what a component takes, each once."""
    keys: list[str] = []
    for column in columns:
        key, number = column.name[:60], 2
        while key in keys:
            key, number = f"{column.name[:56]}_{number}", number + 1
        keys.append(key)
    return keys


def _plain(value: Any) -> Any:
    if isinstance(value, str):
        return value if len(value) <= 1000 else value[:999] + "…"
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


# ---- words and numbers ----


def kind_of(column: Column) -> str:
    if not column.numeric:
        return "date" if column.type in ("date", "datetime") else "text"
    if column.unit == "%":
        return "percent"
    return "money" if currency_code(column) else "number"


def currency_code(column: Column) -> str | None:
    unit = column.unit or ""
    return _ISO_CODES.get(unit) or (unit if re.fullmatch(r"[A-Z]{3}", unit) else None)


def heading(column: Column, *, scale: bool = True) -> str:
    """A column's title: as its source or the query wrote it, with the scale when the title does not say it. A
    plain name is made readable, and no more than that: `VaR_95_pct` is "VaR 95 %"."""
    label = " ".join(column.label.split())
    if re.fullmatch(r"\w+", label):
        words = ("%" if word.lower() in _PERCENT else word for word in label.split("_") if word)
        label = " ".join(words) or column.name
        label = label[0].upper() + label[1:]
    if scale and column.scale in _MAGNITUDES and not _MAGNITUDE_WORDS.search(label):
        label += f" ({_MAGNITUDES[column.scale]}s)"
    return label


def digits_of(values: list[Any]) -> int:
    """How many decimals a column needs: those its numbers have, at most two, or four digits of small ones."""
    numbers = [abs(value) for value in values if isinstance(value, int | float) and math.isfinite(value)]
    if all(float(number).is_integer() for number in numbers):
        return 0
    largest = max(numbers)
    most = 2 if largest >= 1 else min(10, 3 - math.floor(math.log10(largest)))
    return max(len(f"{number:.{most}f}".rstrip("0").partition(".")[2]) for number in numbers)


def _are_names(column: Column, values: list[Any]) -> bool:
    """Whether the whole numbers of a column are names, like 2024 or 1001: they take no separators and no unit.
    A sum of money may be called after a year, so a year has no unit, and four digits at most."""
    numbers = [value for value in values if value is not None]
    if not column.numeric or not numbers or not all(_whole(value) for value in numbers):
        return False
    if _IS_NAME.search(column.name):
        return True
    if column.unit or column.scale != 1:
        return False
    if _IS_YEAR.search(column.name):
        return all(0 <= value <= 9999 for value in numbers)
    return bool(_MAY_BE_YEAR.search(column.name)) and all(1900 <= value <= 2100 for value in numbers)


def _whole(value: Any) -> bool:
    return isinstance(value, int) or (isinstance(value, float) and value.is_integer())


def _with_names(table: Table, amounts: list[int] | tuple[int, ...] = ()) -> Table:
    """The table with its ids, codes and years as text. The columns at `amounts` are drawn as numbers whatever
    they are called."""
    names = [
        at for at, column in enumerate(table.columns)
        if at not in amounts and _are_names(column, [row[at] for row in table.rows])
    ]
    if not names:
        return table
    columns, rows = list(table.columns), [list(row) for row in table.rows]
    for at in names:
        columns[at] = replace(columns[at], type="text", unit=None, scale=1)
        for row in rows:
            row[at] = None if row[at] is None else str(int(row[at]))
    return replace(table, columns=columns, rows=rows)


def written(value: Any, column: Column, digits: int | None = None) -> str:
    """A value as a reader wants it: 1,234,567.8, 12.9%, $48.20, and 2024 for a year. With `digits` it is one
    of a column of amounts."""
    if value is None:
        return ""
    if not isinstance(value, int | float) or not column.numeric:
        if column.type == "boolean":
            return "yes" if value else "no"
        return " ".join(str(value).split())
    if isinstance(value, float) and not math.isfinite(value):
        return ""
    if digits is None:
        if _are_names(column, [value]):
            return str(int(value))
        digits = digits_of([value])
    number = f"{abs(value):,.{digits}f}"
    sign = "-" if value < 0 and re.search(r"[1-9]", number) else ""
    unit = column.unit or ""
    if unit == "%":
        return f"{sign}{number}%"
    if unit in _ISO_CODES:
        return f"{sign}{unit}{number}"
    return f"{sign}{number}{f' {unit}' if unit else ''}"


def short(value: float) -> str:
    """For an axis: 0, 2,000, 15K, 1.2M."""
    size = abs(value)
    for limit, letter in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e4, "K")):
        if size >= limit:
            unit = 1e3 if letter == "K" else limit
            return f"{value / unit:,.2f}".rstrip("0").rstrip(".") + letter
    return f"{value:,.{digits_of([value])}f}"


# ---- markdown ----


def fits_markdown(table: Table, rows: int = MARKDOWN_ROWS) -> bool:
    return table.total <= rows and len(table.rows) == table.total and len(table.visible) <= FIT_COLUMNS


def markdown_table(table: Table) -> str:
    table = _with_names(table)
    columns, digits = [table.columns[at] for at in table.visible], _digits(table)
    lines = [
        "| " + " | ".join(_md(heading(column)) for column in columns) + " |",
        "|" + "|".join(" ---: " if column.numeric else " --- " for column in columns) + "|",
    ]
    for row in table.rows:
        cells = [_md(_cell(row[at], table.columns[at], digits[at])) for at in table.visible]
        if _stands_out(table, row) and cells[0]:
            cells[0] = f"**{cells[0]}**"
        lines.append("| " + " | ".join(cells) + " |")
    title = f"**{_md(table.title)}**\n\n" if table.title else ""
    return title + "\n".join(lines)


def markdown_figures(figures: Figures) -> str:
    changes = any(item.change is not None for item in figures.items)
    lines = ["| Figure | Value |" + " Change |" * changes, "| --- | ---: |" + " ---: |" * changes]
    for item in figures.items:
        line = f"| {_md(item.label)} | **{_md(_with_scale(item.value, item.column))}** |"
        if changes:
            sign = "+" if (item.change or 0) > 0 else ""
            line += f" {sign + _md(written(item.change, item.change_column)) if item.change is not None else ''} |"
        lines.append(line)
    title = f"**{_md(figures.title)}**\n\n" if figures.title else ""
    return title + "\n".join(lines)


def _with_scale(value: float, column: Column) -> str:
    scale = f" {_MAGNITUDES[column.scale]}" if column.scale in _MAGNITUDES else ""
    return written(value, column) + ("" if _are_names(column, [value]) else scale)


def _md(text: str) -> str:
    """Text that stays text inside a table cell."""
    return re.sub(r"([\\`*\[\]|<>~])", r"\\\1", text)


def _cell(value: Any, column: Column, digits: int) -> str:
    """A value of a table. A date has its month as a word, as in the user's own table: 10/11/26 is another day on
    the other side of an ocean."""
    if value is None or column.type not in ("date", "datetime"):
        return written(value, column, digits)
    try:
        date = datetime.fromisoformat(str(value))
    except ValueError:
        return written(value, column)
    text = f"{date:%b} {date.day}, {date.year}"
    if len(str(value)) > len("2026-10-28"):
        text += f", {date:%I:%M %p}" + (f" {date.tzname()}" if date.tzinfo else "")
    return text


def _stands_out(table: Table, row: list[Any]) -> bool:
    return table.mark is not None and bool(row[table.mark])


def _digits(table: Table) -> list[int]:
    return [
        digits_of([row[at] for row in table.rows]) if column.numeric else 0 for at, column in enumerate(table.columns)
    ]


# ---- html: the table ----

# Colours: the first six steps of a set tested for colour-blind readers, light and dark each on its surface.
_STYLE = """
:root{--surface:#fff;--ink:#191919;--soft:#666;--grid:#e7e7e7;--axis:#c2c2c2;--band:#f6f6f6;
--s1:#257de0;--s2:#f47230;--s3:#00b894;--s4:#f2a600;--s5:#ee7fac;--s6:#008a17}
@media (prefers-color-scheme:dark){:root{--surface:#191919;--ink:#efefef;--soft:#9c9c9c;--grid:#303030;--axis:#474747;
--band:#222;--s1:#338ced;--s2:#e76624;--s3:#00a888;--s4:#d28e05;--s5:#e24d8b;--s6:#0aac23}}
body{margin:0;background:transparent;color:var(--ink);font:12px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
.card{background:var(--surface);border-radius:6px;padding:10px 12px;box-sizing:border-box}
h1{font-size:13px;font-weight:600;margin:0 0 8px}
p{margin:6px 0 0;color:var(--soft)}
table{border-collapse:collapse;min-width:100%}
th,td{padding:4px 10px 4px 0;text-align:left;vertical-align:top;border-bottom:1px solid var(--grid)}
th{font-weight:600;color:var(--soft)}
td{max-width:260px;overflow-wrap:anywhere}
.n{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
.d{white-space:nowrap}
.t{min-width:160px}
.wide{overflow-x:auto}
svg{display:block;width:100%;max-width:640px;height:auto;overflow:visible}
svg text{font-size:11px;fill:var(--soft)}
svg .v{fill:var(--ink)}
.legend{display:flex;flex-wrap:wrap;gap:4px 14px;margin:0 0 6px;color:var(--soft)}
.legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px;vertical-align:-1px}
.grid{stroke:var(--grid);stroke-width:1}
.base{stroke:var(--axis);stroke-width:1}
.line{fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
.dot{stroke:var(--surface);stroke-width:2}
.hit{fill:transparent}
details{margin-top:8px}
summary{cursor:pointer;color:var(--soft)}
details table{margin-top:6px}
.chart{display:grid;grid-template-columns:minmax(0,1fr) auto;column-gap:12px;padding:8px 12px}
.chart h1,.chart p,.chart summary,.legend span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.chart h1{margin:0 0 4px;line-height:17px}
.chart details{margin:0;line-height:17px;grid-area:1/2;justify-self:end}
.chart details[open]{grid-area:2/1/auto/-1;justify-self:stretch;margin:0 0 8px}
.chart details:not([open]) summary span{display:none}
.chart .legend{grid-area:3/1;display:grid;grid-auto-flow:column;grid-auto-columns:minmax(0,max-content);margin:0;height:18px}
.chart p{grid-area:3/2;margin:0;height:18px}
.chart p.only{grid-column:1/-1}
.chart svg{grid-area:4/1/auto/-1;width:auto;max-width:100%}
.chart p.foot{grid-area:5/1/auto/-1}
.chart .tall{display:none}
@media (scripting:none),(min-height:240px){
.chart{display:block;padding:10px 12px}
.chart h1{margin:0 0 8px;line-height:inherit}
.chart h1,.chart p,.chart summary,.legend span{white-space:normal;overflow:visible}
.chart details,.chart details[open]{margin:8px 0 0;line-height:inherit;justify-self:auto}
.chart details:not([open]) summary span{display:inline}
.chart .legend{display:flex;margin:0 0 6px;height:auto}
.chart p{margin:6px 0 0;height:auto}
.chart .tall{display:block;width:100%;max-width:640px;height:auto}
.chart .squat{display:none}
}
""".replace("\n", "")


def _table_html(table: Table) -> str:
    table = _with_names(table)
    rows = table.rows[:HTML_ROWS]
    # Wide rows: as many as a document of a sensible size takes.
    while len(rows) > 20 and sum(len(str(value)) + 12 for row in rows for value in row) > HTML_CHARS:
        rows = rows[: len(rows) // 2]
    note = f"<p>The first {len(rows):,} of {table.total:,} rows.</p>" if table.total > len(rows) else ""
    return _html_rows(table, table.visible, rows) + note


def _html_rows(table: Table, shown: list[int], rows: list[list]) -> str:
    digits = _digits(table)
    look = {at: _look(table.columns[at], [row[at] for row in rows]) for at in shown}
    head = "".join(f"<th{look[at]}>{escape(heading(table.columns[at]))}</th>" for at in shown)
    body = ""
    for row in rows:
        cells = [escape(_cell(row[at], table.columns[at], digits[at])) for at in shown]
        if _stands_out(table, row):
            cells[0] = f"<strong>{cells[0]}</strong>"
        body += f"<tr>{''.join(f'<td{look[at]}>{cell}</td>' for at, cell in zip(shown, cells, strict=True))}</tr>"
    return f'<div class="wide"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def _look(column: Column, values: list[Any]) -> str:
    """Numbers stand right, dates do not break, long texts get room to break well."""
    if column.numeric:
        return ' class="n"'
    if column.type in ("date", "datetime"):
        return ' class="d"'
    return ' class="t"' if any(isinstance(value, str) and len(value) > 30 for value in values) else ""


# ---- html: the chart ----

# Drawn for the width of a card in the chat, so that its text keeps its size there.
_WIDTH, _HEIGHT = 320.0, 190.0
# In a frame of 150 pixels: what the padding and the title leave, and the line of the legend and the unit.
_SQUAT, _KEY = 112.0, 18.0
_LINE = 13.0  # the least height of a row with a name
_LETTER = 6.0  # the width of a letter at 11 pixels, on the safe side


def _chart_html(chart: Chart) -> str:
    chart = replace(chart, data=_with_names(chart.data, chart.series))
    columns, note = chart.data.columns, ""
    unit = columns[chart.series[0]]
    dated = columns[chart.x].type in ("date", "datetime")
    if unit.scale in _MAGNITUDES:
        note = f"In {' '.join(filter(None, [currency_code(unit) or '', _MAGNITUDES[unit.scale] + 's']))}."
    elif unit.unit and unit.unit != "%":
        note = f"In {currency_code(unit) or unit.unit}."
    squat = _SQUAT - (_KEY if note or len(chart.series) > 1 else 0)
    if chart.kind != "bar":
        drawings = _lines(chart, squat) + _lines(chart, _HEIGHT)
    elif dated:
        drawings = _columns(chart, squat) + _columns(chart, _HEIGHT)
    elif len(chart.series) == 1 and len(chart.data.rows) <= 2 * (squat // _LINE):
        drawings = _short_bars(chart, squat) + _bars(chart)
    else:
        drawings = _columns(chart, squat) + _bars(chart)
    legend = ""
    if len(chart.series) > 1:
        legend = '<div class="legend">' + "".join(
            f'<span><i style="background:var(--s{number})"></i>{escape(heading(columns[at], scale=False))}</span>'
            for number, at in enumerate(chart.series, 1)
        ) + "</div>"
    rows = chart.data.rows[:VALUE_ROWS]
    summary = "Values"
    if chart.data.total > len(rows):
        summary += f"<span>, the first {len(rows)} of {chart.data.total:,}</span>"
    table = _html_rows(chart.data, [chart.x, *chart.series], rows)
    values = f"<details><summary>{summary}</summary>{table}</details>"
    if note:
        note = f"<p{'' if legend else ' class=\"only\"'}>{escape(note)}</p>"
    return legend + drawings + note + values


@dataclass(frozen=True)
class _Scale:
    """Values to pixels, with clean ticks."""

    low: float
    high: float
    ticks: list[float]
    start: float
    end: float

    def __call__(self, value: float) -> float:
        return self.start + (value - self.low) / (self.high - self.low) * (self.end - self.start)


def _scale(values: list[float], start: float, end: float, *, zero: bool, count: int = 4) -> _Scale:
    low, high = min(values, default=0.0), max(values, default=1.0)
    if zero:
        low, high = min(low, 0.0), max(high, 0.0)
    if low == high:
        low, high = (low - abs(low) * 0.1, high + abs(high) * 0.1) if low else (0.0, 1.0)
    rough = (high - low) / count
    power = 10 ** math.floor(math.log10(rough))
    step = next(factor * power for factor in (1, 2, 2.5, 5, 10) if factor * power >= rough * 0.999)
    first, last = math.floor(low / step + 1e-9), math.ceil(high / step - 1e-9)
    ticks = [float(f"{number * step:.12g}") for number in range(first, last + 1)]
    return _Scale(ticks[0], ticks[-1], ticks, start, end)


def _numbers(chart: Chart, rows: list[list]) -> list[float]:
    return [float(row[at]) for row in rows for at in chart.series if isinstance(row[at], int | float)]


def _tick(value: float, column: Column) -> str:
    return short(value) + ("%" if column.unit == "%" else "")


def _title(chart: Chart, row: list, at: int) -> str:
    """What a pointer over a mark reads."""
    x, column = chart.data.columns[chart.x], chart.data.columns[at]
    name = f"{heading(column, scale=False)}, " if len(chart.series) > 1 else ""
    value = written(row[at], column, digits_of([row[at]]))
    return f"<title>{escape(f'{name}{written(row[chart.x], x)}: {value}')}</title>"


def _svg(chart: Chart, height: float, marks: list[str]) -> str:
    label = escape(f"{chart.kind.capitalize()} chart: {chart.title}", quote=True)
    size = f'class="squat" height="{height:g}"' if height <= _SQUAT else 'class="tall"'
    return f'<svg {size} viewBox="0 0 {_WIDTH:g} {height:g}" role="img" aria-label="{label}">{"".join(marks)}</svg>'


def _bars(chart: Chart) -> str:
    """Horizontal bars, so that names have room."""
    rows, column = chart.data.rows, chart.data.columns[chart.series[0]]
    names = [written(row[chart.x], chart.data.columns[chart.x]) or "(none)" for row in rows]
    left = min(120.0, max(map(len, names), default=0) * _LETTER + 10)
    single = len(chart.series) == 1
    digits = digits_of([row[chart.series[0]] for row in rows])
    room = max((len(written(row[chart.series[0]], column, digits)) for row in rows), default=0) * _LETTER + 8
    right = _WIDTH - (room if single else 10)
    scale = _scale(_numbers(chart, rows), left, right, zero=True)
    if single and scale.low < 0:  # a label of a negative bar stands on its left
        scale = _scale(_numbers(chart, rows), left + room, right, zero=True)
    thick = 16.0 if single else max(5.0, 18.0 / len(chart.series))
    band = thick * len(chart.series) + 2 * (len(chart.series) - 1) + (8 if single else 12)
    height = band * len(rows) + 22
    marks = [
        f'<line class="grid" x1="{scale(tick):.1f}" x2="{scale(tick):.1f}" y1="0" y2="{height - 22:g}"/>'
        f'<text x="{scale(tick):.1f}" y="{height - 6:g}" text-anchor="middle">{_tick(tick, column)}</text>'
        for tick in _with_zero(scale, 44)
    ]
    zero = scale(0)
    for number, (row, name) in enumerate(zip(rows, names, strict=True)):
        top = number * band + 4
        marks.append(_name(name, left, top + (band - 8) / 2 + 3))
        for place, at in enumerate(chart.series):
            value = row[at]
            if not isinstance(value, int | float):
                continue
            y = top + place * (thick + 2)
            marks.append(f'<path fill="var(--s{place + 1})" d="{_rounded(zero, y, scale(value), y + thick)}">{_title(chart, row, at)}</path>')
            if single:
                ahead = value >= 0
                marks.append(
                    f'<text class="v" x="{scale(value) + (6 if ahead else -6):.1f}" y="{y + thick / 2 + 4:.1f}" '
                    f'text-anchor="{"start" if ahead else "end"}">{escape(written(value, column, digits))}</text>'
                )
    marks.append(f'<line class="base" x1="{zero:.1f}" x2="{zero:.1f}" y1="0" y2="{height - 22:g}"/>')
    return _svg(chart, height, marks)


def _short_bars(chart: Chart, height: float) -> str:
    """Horizontal bars for a low frame: each carries its value, so there is no axis, and many stand in two
    columns. With negative values among them the values stand in line at the right."""
    rows, at = chart.data.rows, chart.series[0]
    column = chart.data.columns[at]
    beside = 1 if len(rows) * _LINE <= height else 2
    below = math.ceil(len(rows) / beside)
    band, width = min(24.0, height / below), (_WIDTH - 16 * (beside - 1)) / beside
    thick = min(16.0, band - 3)
    names = [written(row[chart.x], chart.data.columns[chart.x]) or "(none)" for row in rows]
    digits = digits_of([row[at] for row in rows])
    values = ["" if row[at] is None else _tick(row[at], column) if beside > 1 else written(row[at], column, digits) for row in rows]
    left = min(width * (0.4 if beside == 1 else 0.46), max(map(len, names), default=0) * _LETTER + 8)
    room = max(map(len, values), default=0) * _LETTER + 6
    scale = _scale(_numbers(chart, rows), left, width - room, zero=True)
    marks = []
    for first in range(0, len(rows), below):
        group = [f'<line class="base" x1="{scale(0):.1f}" x2="{scale(0):.1f}" y1="0" y2="{height:g}"/>']
        for number, (row, name, value) in enumerate(zip(rows, names, values, strict=True)):
            if not first <= number < first + below:
                continue
            y = (number - first) * band + (band - thick) / 2
            base = y + thick / 2 + 4
            group.append(_name(name, left, base))
            if isinstance(row[at], int | float):
                place = f'x="{scale(row[at]) + 5:.1f}"' if scale.low >= 0 else f'x="{width:g}" text-anchor="end"'
                group.append(
                    f'<path fill="var(--s1)" d="{_rounded(scale(0), y, scale(row[at]), y + thick)}">{_title(chart, row, at)}</path>'
                    f'<text class="v" {place} y="{base:.1f}">{escape(value)}</text>'
                )
        marks.append(f'<g transform="translate({first // below * (width + 16):g} 0)">{"".join(group)}</g>')
    return _svg(chart, height, marks)


def _name(name: str, left: float, y: float) -> str:
    """The name of a bar that begins at `left`, cut to the room before it."""
    most = int((left - 8) / _LETTER)
    clipped = name if len(name) <= most else name[: max(1, most - 1)] + "…"
    return f'<text class="v" x="{left - 8:g}" y="{y:.1f}" text-anchor="end">{escape(clipped)}<title>{escape(name)}</title></text>'


def _with_zero(scale: _Scale, need: float) -> list[float]:
    """The ticks that have `need` pixels each, counted from zero."""
    zero = min(range(len(scale.ticks)), key=lambda at: abs(scale.ticks[at]))
    apart = abs(scale(scale.ticks[1]) - scale(scale.ticks[0]))
    every = max(1, math.ceil(need / apart))
    return [tick for at, tick in enumerate(scale.ticks) if (at - zero) % every == 0]


def _rounded(x1: float, y1: float, x2: float, y2: float) -> str:
    """A horizontal bar from x1 to x2: square at the baseline, round at its end."""
    way = 1 if x2 >= x1 else -1
    corner = min(3.0, abs(x2 - x1), (y2 - y1) / 2)
    edge = x2 - way * corner
    return (
        f"M{x1:.1f} {y1:.1f}H{edge:.1f}Q{x2:.1f} {y1:.1f} {x2:.1f} {y1 + corner:.1f}"
        f"V{y2 - corner:.1f}Q{x2:.1f} {y2:.1f} {edge:.1f} {y2:.1f}H{x1:.1f}Z"
    )


def _upright(x1: float, x2: float, base: float, end: float) -> str:
    """A column from `base` to `end`: square at the baseline, round at its end."""
    way = 1 if end >= base else -1
    corner = min(3.0, abs(end - base), (x2 - x1) / 2)
    edge = end - way * corner
    return (
        f"M{x1:.1f} {base:.1f}V{edge:.1f}Q{x1:.1f} {end:.1f} {x1 + corner:.1f} {end:.1f}"
        f"H{x2 - corner:.1f}Q{x2:.1f} {end:.1f} {x2:.1f} {edge:.1f}V{base:.1f}Z"
    )


def _columns(chart: Chart, height: float) -> str:
    """Upright columns, over dates or, in a low frame, over names."""
    rows, column = chart.data.rows, chart.data.columns[chart.series[0]]
    scale, left, marks = _y_axis(_numbers(chart, rows), column, height, zero=True)
    band = (_WIDTH - left - 4) / max(1, len(rows))
    group = min(24.0 * len(chart.series), band * 0.72)
    thick = max(1.5, group / len(chart.series) - (2 if len(chart.series) > 1 else 0))
    for number, row in enumerate(rows):
        start = left + number * band + (band - group) / 2
        for place, at in enumerate(chart.series):
            if isinstance(row[at], int | float):
                x = start + place * (group / len(chart.series))
                d = _upright(x, x + thick, scale(0), scale(row[at]))
                marks.append(f'<path fill="var(--s{place + 1})" d="{d}">{_title(chart, row, at)}</path>')
    marks.append(f'<line class="base" x1="{left:g}" x2="{_WIDTH:g}" y1="{scale(0):.1f}" y2="{scale(0):.1f}"/>')
    middles = [left + (number + 0.5) * band for number in range(len(rows))]
    marks += _x_labels([row[chart.x] for row in rows], middles, chart.data.columns[chart.x], height)
    return _svg(chart, height, marks)


def _lines(chart: Chart, height: float) -> str:
    rows, column = _thinned(chart, 240), chart.data.columns[chart.series[0]]
    area = chart.kind == "area"
    scale, left, marks = _y_axis(_numbers(chart, rows), column, height, zero=area)
    ends = [
        next((row[at] for row in reversed(rows) if isinstance(row[at], int | float)), None) for at in chart.series
    ]
    labels = [
        written(value, chart.data.columns[at], digits_of([value])) for value, at in zip(ends, chart.series, strict=True)
    ]
    heights = sorted(scale(value) for value in ends if value is not None)
    apart = all(after - before >= 13 for before, after in zip(heights, heights[1:], strict=False))
    right = _WIDTH - (max(map(len, labels)) * _LETTER + 10 if apart else 8)
    places = _places(rows, chart, left + 6, right)
    for number, at in enumerate(chart.series, 1):
        for run in _runs([(x, row[at]) for x, row in zip(places, rows, strict=True)]):
            path = "M" + "L".join(f"{x:.1f} {scale(value):.1f}" for x, value in run)
            if area:
                floor = scale(max(scale.low, 0.0) if scale.high > 0 else scale.high)
                closed = f"{path}L{run[-1][0]:.1f} {floor:.1f}L{run[0][0]:.1f} {floor:.1f}Z"
                marks.append(f'<path fill="var(--s{number})" fill-opacity=".1" d="{closed}"/>')
            marks.append(f'<path class="line" stroke="var(--s{number})" d="{path}"/>')
            if len(run) == 1:
                marks.append(f'<circle class="dot" fill="var(--s{number})" cx="{run[0][0]:.1f}" cy="{scale(run[0][1]):.1f}" r="4"/>')
    marks.append(f'<line class="base" x1="{left:g}" x2="{right:.1f}" y1="{scale(scale.ticks[0]):.1f}" y2="{scale(scale.ticks[0]):.1f}"/>')
    for number, (at, value, label) in enumerate(zip(chart.series, ends, labels, strict=True), 1):
        if value is None:
            continue
        x = next(x for x, row in zip(reversed(places), reversed(rows), strict=True) if isinstance(row[at], int | float))
        marks.append(f'<circle class="dot" fill="var(--s{number})" cx="{x:.1f}" cy="{scale(value):.1f}" r="4.5"/>')
        if apart:
            marks.append(f'<text class="v" x="{x + 8:.1f}" y="{scale(value) + 4:.1f}">{escape(label)}</text>')
    # A pointer near a point reads its value: the circle that takes it is larger than any mark.
    if len(rows) * len(chart.series) <= 200:
        marks += [
            f'<circle class="hit" cx="{x:.1f}" cy="{scale(row[at]):.1f}" r="7">{_title(chart, row, at)}</circle>'
            for x, row in zip(places, rows, strict=True)
            for at in chart.series
            if isinstance(row[at], int | float)
        ]
    marks += _x_labels([row[chart.x] for row in rows], places, chart.data.columns[chart.x], height)
    return _svg(chart, height, marks)


def _y_axis(
    values: list[float], column: Column, height: float, *, zero: bool
) -> tuple[_Scale, float, list[str]]:
    scale = _scale(values, height - 24, 8, zero=zero, count=2 if height <= _SQUAT else 4)
    left = max(len(_tick(tick, column)) for tick in scale.ticks) * _LETTER + 8
    return scale, left, [
        f'<line class="grid" x1="{left:g}" x2="{_WIDTH:g}" y1="{scale(tick):.1f}" y2="{scale(tick):.1f}"/>'
        f'<text x="{left - 6:g}" y="{scale(tick) + 4:.1f}" text-anchor="end">{_tick(tick, column)}</text>'
        for tick in scale.ticks
    ]


def _places(rows: list[list], chart: Chart, left: float, right: float) -> list[float]:
    """Where each row stands: dates by time, anything else side by side."""
    if chart.data.columns[chart.x].type in ("date", "datetime"):
        stamps = [_stamp(row[chart.x]) for row in rows]
        known = [stamp for stamp in stamps if stamp is not None]
        if len(known) == len(stamps) and known and max(known) > min(known):
            low, span = min(known), max(known) - min(known)
            return [left + (stamp - low) / span * (right - left) for stamp in known]
    gap = (right - left) / max(1, len(rows) - 1)
    return [left + number * gap for number in range(len(rows))]


def _x_labels(values: list[Any], places: list[float], column: Column, height: float) -> list[str]:
    if not values:
        return []
    if column.type in ("date", "datetime"):
        texts, between = _date_labels(values), 12
    else:
        between = 6
        # A name is cut to stand below its own mark, unless too little would be left of it. Then some are left out.
        apart = (places[-1] - places[0]) / max(1, len(places) - 1) or _WIDTH
        most = int((apart - between) / _LETTER)
        most = most if 7 <= most <= 14 else 14
        names = [written(value, column) for value in values]
        texts = [name if len(name) <= most else name[: most - 1] + "…" for name in names]
    need = max(map(len, texts)) * _LETTER + between
    kept = _sparse(list(range(len(values))), lambda at: places[at], need)
    marks = []
    for at in kept:
        half = len(texts[at]) * _LETTER / 2
        x = min(max(places[at], half), _WIDTH - half)
        marks.append(f'<text x="{x:.1f}" y="{height - 6:g}" text-anchor="middle">{escape(texts[at])}</text>')
    return marks


def _date_labels(values: list[Any]) -> list[str]:
    """Days, months or years, whatever tells the dates apart."""
    dates = [_date(value) for value in values]
    known = [date for date in dates if date is not None]
    days = (max(known) - min(known)).days if known else 0
    form = "%H:%M" if days < 1 and any(date.hour or date.minute for date in known) else (
        "%d %b" if days <= 180 else "%b %Y" if days <= 365 * 6 else "%Y"
    )
    return [date.strftime(form).lstrip("0") if date else str(value) for date, value in zip(dates, values, strict=True)]


def _date(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)).replace(tzinfo=None)
    except ValueError:
        return None


def _stamp(value: Any) -> float | None:
    date = _date(value)
    return None if date is None else (date - datetime(1970, 1, 1)).total_seconds()


def _sparse[T](items: list[T], place: Callable[[T], float], need: float) -> list[T]:
    """As many of the items as have `need` pixels each."""
    kept: list[T] = []
    for item in items:
        if not kept or abs(place(item) - place(kept[-1])) >= need:
            kept.append(item)
    return kept


def _runs(points: list[tuple[float, Any]]) -> list[list[tuple[float, float]]]:
    """A line breaks where a value is missing."""
    runs: list[list[tuple[float, float]]] = [[]]
    for x, value in points:
        if isinstance(value, int | float):
            runs[-1].append((x, value))
        elif runs[-1]:
            runs.append([])
    return [run for run in runs if run]


def _thinned(chart: Chart, most: int) -> list[list]:
    """At most `most` rows. Of each stretch the rows with the lowest and the highest value stay, so that a
    peak is never lost."""
    rows = chart.data.rows
    if len(rows) <= most:
        return rows
    per_stretch = 2 * len(chart.series)
    stretches = max(1, (most - 2) // per_stretch)
    kept = {0, len(rows) - 1}
    for number in range(stretches):
        stretch = range(number * len(rows) // stretches, (number + 1) * len(rows) // stretches)
        for at in chart.series:
            valued = [row for row in stretch if isinstance(rows[row][at], int | float)]
            if valued:
                kept |= {min(valued, key=lambda row: rows[row][at]), max(valued, key=lambda row: rows[row][at])}
    return [rows[number] for number in sorted(kept)]
