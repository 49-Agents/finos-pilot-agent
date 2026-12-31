"""Four tools for the built-in agent of FINOS Workspace, made of the parts our own agent works with: its reader of
tables, its check of figures and its charts (`server/`).

Every tool answers from its arguments alone. Nothing is kept between two calls, so no chat can see another one's data.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from fractions import Fraction
from functools import wraps
from typing import Annotated, Any, Literal

from pydantic import Field

from helper_tools import exact
from helper_tools.items import Items, artifact, error, model_context, sqlite_table
from server import render
from server.answer import _matters as matters
from server.data import ChatData, Column, DataError
from server.data.files import sniff_csv
from server.data.numbers import parse_number
from server.data.tables import clean_name
from server.registry import ToolError
from server.talk.show import _chart as chart_of
from server.talk.show import _with_units as with_units

Format = Literal["auto", "csv", "markdown", "html", "json"]
_ENDINGS = {"csv": "csv", "markdown": "md", "html": "html", "json": "json", "auto": "txt"}

MOST_TEXT = 2_000_000  # characters of one argument
CELL_CHARS = 60  # of a cell in what the model reads
SAMPLE = 5
MOST_NAMED = 20  # figures or columns in one summary


def answers(tool: Callable[..., Items]) -> Callable[..., Items]:
    """Turns what a tool cannot do into the error item the agent knows."""

    @wraps(tool)
    def run(**args: Any) -> Items:
        try:
            return tool(**args)
        except (ToolError, DataError) as problem:
            return [error(problem.code, problem.message)]

    return run


# ---- reading tables ----


class _Read:
    """A table found in a text."""

    def __init__(self, name: str, title: str, columns: list[Column], rows: list[list[Any]]) -> None:
        self.name, self.title, self.columns, self.rows = name, title, columns, rows


def _tables(text: str, name: str, form: Format, data: ChatData | None = None) -> list[_Read]:
    """The tables of a text, read as our agent reads a file. Their names are those `execute_sql` will know."""
    if not text.strip():
        raise ToolError("no_text", "The text is empty.")
    if len(text) > MOST_TEXT:
        raise ToolError("too_large", f"The text is longer than {MOST_TEXT:,} characters. Send a part of it.")
    data = data or ChatData("helper")
    cards = data.ingest_file(text.encode(), f"{name}.{_ENDINGS[_guess(text) if form == 'auto' else form]}")
    if problems := [card.body for card in cards if card.kind == "error"]:
        raise ToolError("unreadable", problems[0])
    found, taken = [], set[str]()
    for card in cards:
        if card.kind == "table" and card.table:
            columns, rows = data.table(card.table, None)
            title = card.name.removesuffix(f".{_ENDINGS[form]}")
            found.append(_Read(clean_name(name, taken, "data"), title, columns, rows))
    return found


def _guess(text: str) -> Format:
    head = text.lstrip()[:1]
    if head in ("{", "["):
        try:
            json.loads(text)
            return "json"
        except ValueError:
            pass
    if re.search(r"<table\b", text, re.IGNORECASE):
        return "html"
    lines = [line for line in text.splitlines() if line.strip()]
    if any(line.lstrip().startswith("|") for line in lines):
        return "markdown"
    if sniff_csv(text) is not None:
        return "csv"
    # That reader wants three lines, to be sure. A heading with one row is a table when the row holds a number.
    if len(lines) == 2:
        for mark in "\t;,":
            heading, row = (line.split(mark) for line in lines)
            if len(heading) == len(row) > 1 and any(map(parse_number, row)) and not any(map(parse_number, heading)):
                return "csv"
    return "auto"


def _rows(data: str, name: str) -> _Read:
    """The table of an argument that has to be one. A single column of numbers is a table here too."""
    form = _guess(data)
    found = _tables(data, name, "csv" if form == "auto" else form) if data.strip() else []
    if not found or not found[0].rows:
        raise ToolError("no_table", "There are no rows in `data`. Send CSV with a heading, or a JSON list of objects.")
    return found[0]


def _described(table: _Read) -> str:
    """What the model has to know to query a table: its name, columns with their units, and the first rows."""
    size = f"{len(table.rows):,} row{'s' * (len(table.rows) != 1)}"
    columns = [f'- "{c.name}": {c.type}{_unit(c)}' + (f', headed "{c.label}"' if c.label != c.name else "")
               for c in table.columns[:MOST_NAMED]]
    if len(table.columns) > MOST_NAMED:
        columns.append(f"- and {len(table.columns) - MOST_NAMED} more columns")
    shown = table.columns[:MOST_NAMED]
    sample = [" | ".join(c.name for c in shown)]
    sample += [" | ".join(_cell(value) for value in row[: len(shown)]) for row in table.rows[:SAMPLE]]
    first = "All rows" if len(table.rows) <= SAMPLE else f"The first {SAMPLE} rows"
    return "\n".join([f'Table "{table.name}", {size}. Query it with execute_sql.', "Columns:", *columns, f"{first}:", *sample])


def _unit(column: Column) -> str:
    unit = f" in {column.unit}" if column.unit else ""
    if column.scale != 1:
        unit += f", counted in {column.scale:,}s (1 stands for {column.scale:,})"
    return unit


def _cell(value: Any) -> str:
    text = "" if value is None else " ".join(str(value).split())
    return text if len(text) <= CELL_CHARS else f"{text[: CELL_CHARS - 1]}…"


@answers
def table_from_text(
    text: Annotated[str, Field(description="The text with the table: CSV, TSV, a markdown or HTML table, or JSON rows")],
    name: Annotated[str, Field(description="What to call the table in SQL")] = "data",
    format: Annotated[Format, Field(description="What the text is, when that cannot be told from it")] = "auto",
) -> Items:
    """Turn a table that stands in a text (pasted by the user, on a web page, in a document) into a table for
    execute_sql, with real numbers and dates: "$1,200.50", "48.02%", "(3.2)" and "12 Mar 2026" are read as values,
    and units stay known."""
    found = _tables(text, name, format)
    if not found:
        hint = 'If there is one, say its `format`: "csv", "markdown", "html" or "json".'
        raise ToolError("no_table", f"There is no table in this text. {hint}")
    items = [
        sqlite_table(table.name, [dict(zip((c.name for c in table.columns), row, strict=True)) for row in table.rows])
        for table in found
    ]
    return [*items, model_context("\n\n".join(map(_described, found)))]


# ---- checking figures ----


@answers
def check_numbers(
    answer: Annotated[str, Field(description="The text whose figures to check, as you mean to send it")],
    sources: Annotated[
        list[str],
        Field(description="What the figures come from: tool results, tables, passages, as you read them", min_length=1),
    ],
) -> Items:
    """Check a draft answer before you send it: which of its figures do the sources not hold? Rounding, percent and
    words like million are understood. A figure you worked out yourself is only found when the sources include the
    result of that calculation."""
    data = ChatData("helper")
    for number, source in enumerate(sources, 1):
        if not source.strip():
            continue
        form = _guess(source)
        if form != "csv":  # read as a text, two of its cells such as 1,200 would be one number
            data.ledger.add_text(source)
        for table in _tables(source, f"source_{number}", form, data):
            for row in table.rows:
                for value, column in zip(row, table.columns, strict=True):
                    if isinstance(value, str):
                        data.ledger.add_text(value)
                    else:
                        data.ledger.add(value, column.unit, column.scale)
    claims = [claim for claim in data.ledger.check(answer) if matters(claim)]
    if not claims:
        return [model_context("Every figure of the text is in the sources.")]
    listed = [f"- “{claim.text}” in “{_around(answer, claim.start, claim.end)}”" for claim in claims[:MOST_NAMED]]
    if len(claims) > MOST_NAMED:
        listed.append(f"- and {len(claims) - MOST_NAMED} more")
    many = len(claims) != 1
    head = f"{len(claims)} figure{'s' * many} of the text {'are' if many else 'is'} not in the sources:"
    tail = "Write each as a source states it, work it out with a tool, or leave it out and say what is missing."
    return [model_context("\n".join([head, *listed, tail]))]


def _around(text: str, start: int, end: int) -> str:
    before, after = text[max(0, start - 40) : start], text[end : end + 30]
    before = before.rsplit("\n", 1)[-1]
    after = after.split("\n", 1)[0]
    return f"{before}{text[start:end]}{after}".strip()


# ---- drawing ----


@answers
def make_chart(
    title: Annotated[str, Field(description="What the chart shows", min_length=1, max_length=100)],
    data: Annotated[
        str, Field(description="The rows to draw: CSV with a heading, a markdown table, or a JSON list of objects")
    ],
    kind: Annotated[Literal["line", "bar", "area"], Field(description="line and area for time, bar to compare")] = "bar",
    x: Annotated[
        str | None, Field(description="The column along the bottom; else the first with dates, or with names")
    ] = None,
    y: Annotated[
        list[str] | None,
        Field(description="The columns of numbers, all of one unit; else every one", max_length=render.MAX_SERIES),
    ] = None,
    units: Annotated[
        dict[str, str] | None,
        Field(description="By column, where the data names none: %, fraction (0.12 is 12%), bps, or a currency such as USD"),
    ] = None,
) -> Items:
    """Draw a line, bar or area chart from rows and show it in the chat, with its values as a table that folds out."""
    read = _rows(data, "chart")
    table = render.Table(title, read.columns, read.rows, len(read.rows))
    if units:
        table = with_units(table, units)
    drawn = chart_of(table, kind, {key: value for key, value in (("x", x), ("y", y)) if value})
    columns = drawn.data.columns
    lines = ", ".join(render.heading(columns[at]) for at in drawn.series)
    about = f"{kind} chart of {lines} by {render.heading(columns[drawn.x])}, {len(drawn.data.rows)} points"
    told = f"The user sees the chart “{title}” now: {about}. Do not write its values again."
    name = re.sub(r"[^A-Za-z0-9.]+", "-", title).strip("-.")[:60] or "chart"
    return [artifact(name, title, render.html_artifact(drawn)["content"]), model_context(told)]


# ---- calculating ----


@answers
def exact_calc(
    steps: Annotated[
        dict[str, str],
        Field(
            description="Names and expressions, in order; each can use the names before it: "
            '{"total": "sum(value)", "share": "round(100 * 1200.5 / total, 2)"}'
        ),
    ],
    data: Annotated[
        str, Field(description="Rows whose columns the expressions can use by name: CSV, a markdown table or JSON rows")
    ] = "",
) -> Items:
    """Calculate exactly, without the small errors of floating point, and round as people do (a half goes up). Takes
    + - * / **, brackets, sum, avg, min, max, median, count, abs and round(x, digits). Two columns are joined row by
    row: sum(weight * beta)."""
    if not steps:
        raise ToolError("no_steps", "Give at least one name with its expression.")
    names: dict[str, exact.Value] = {}
    notes: list[str] = []
    if data.strip():
        read = _rows(data, "data")
        for at, column in enumerate(read.columns):
            if column.numeric:
                names[column.name] = [None if row[at] is None else Fraction(repr(row[at])) for row in read.rows]
                if column.scale != 1:
                    notes.append(f"`{column.name}` counts in {column.scale:,}s.")
        gaps = [name for name, column in names.items() if None in column]
        if gaps:
            notes.append(f"Rows without a value were left out in: {', '.join(gaps)}.")
    rows, lines = [], []
    for name, expression in steps.items():
        if not name.isidentifier():
            raise ToolError("bad_name", f"`{name}` cannot be a name. Use letters, digits and _.")
        try:
            value = exact.calculate(expression, names)
        except exact.CalcError as problem:
            raise ToolError("bad_expression", f"`{name}` = {expression}: {problem}.") from None
        names[name] = value
        if isinstance(value, list):
            lines.append(f"{name}: a column of {len(value)} rows, for later steps")
            continue
        text, whole = exact.written(value)
        rows.append({"name": name, "expression": expression, "value": float(text), "exact": text})
        lines.append(f"{name} = {text}" + ("" if whole else f" (cut to {exact.DIGITS} digits; later steps use the exact value)"))
    summary = "\n".join([*lines, *notes])
    return [sqlite_table("exact_calc", rows), model_context(summary)] if rows else [model_context(summary)]


TOOLS = (table_from_text, check_numbers, make_chart, exact_calc)
