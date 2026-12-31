"""`show`: a table, a chart or headline figures for the answer, drawn from a loaded table or from a query."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from server import render
from server.answer import say
from server.data import Column, DataError
from server.registry import Result, Tool, ToolError
from server.render import CHART_KINDS, Chart, Figure, Figures, Table
from server.talk.data import calculate, on_record
from server.toolspec import CORE

if TYPE_CHECKING:
    from server.context import Context
    from server.runs import Chat

MAX_COLUMNS = 24
MAX_POINTS = 20_000  # of a line, before it is thinned out for drawing
MAX_DATED_BARS = 60
FIGURES = "figures"
FRACTION = "fraction"
MOST_KEPT = 20
_MARKER = re.compile(r"<\|start_artifact_id\|>(.*?)<\|end_artifact_id\|>", re.DOTALL)


@dataclass(frozen=True)
class Kept:
    """Something the chat shows. `render.plugin_artifact` and `render.html_artifact` draw `shown` again."""

    name: str
    kind: str  # table or chart
    shown: render.Shown
    sids: list[str]


_kept: WeakKeyDictionary[Chat, dict[str, Kept]] = WeakKeyDictionary()


def shown_in(chat: Chat) -> dict[str, Kept]:
    """What `show` drew in this chat, by the name the model was told, the newest last. Their app sends the data
    of a plugin artifact never back, so whoever wants it again (to pin it, say) takes it from here."""
    return _kept.setdefault(chat, {})


@on_record
async def show(ctx: Context, args: dict[str, Any]) -> Result:
    if ("table" in args) == ("sql" in args):
        raise ToolError("bad_args", "Give either `table` or `sql`.")
    title, form = " ".join(args["title"].split()), args["as"]
    ctx.step(f"Drawing “{title}”", row=False)  # the chat sees the drawing itself
    try:
        table, sids, read, own = await asyncio.to_thread(_read, ctx, args, title)
    except DataError as error:
        raise ToolError(error.code, error.message) from None
    if not table.rows:
        raise ToolError("no_rows", "There are no rows to show.")
    table = _with_units(table, args.get("units") or {})
    if form in CHART_KINDS:
        shown = _chart(table, form, args)
    else:
        shown = _figures(table, args) if form == FIGURES else _with_look(_checked(table), args.get("look") or {})

    kind, name, written = "chart" if form in CHART_KINDS else "table", _name(ctx, title), ctx.run.written
    lines = isinstance(shown, Table) and render.fits_markdown(shown, render.LINES)
    item, how = None if lines else render.plugin_artifact(ctx.request, shown), "plugin"
    if item is None and (text := _as_markdown(shown)):
        # Part of the text, so their app draws it like every other table of an answer.
        say(ctx, f"\n\n{text}\n\n")
        ctx.run.emit("artifact", {"kind": kind, "name": name, "how": "markdown"})
    else:
        if item is None:
            item, how = render.html_artifact(shown), "html"
        ctx.artifact(render.finished(item, name, title, {"sources": sids}), kind=kind, how=how)
    ctx.cite(sids)
    kept = shown_in(ctx.run.chat)
    kept[name] = Kept(name, kind, shown, sids)
    if len(kept) > MOST_KEPT:
        del kept[next(iter(kept))]
    unused = " `look` is for tables and was left out." if args.get("look") and not isinstance(shown, Table) else ""
    return Result(True, f"{_place(title, written)}{unused}{read}", sources=sids, own=own)


def _place(title: str, written: bool) -> str:
    """Where the drawing stands, and how the answer goes on from there."""
    if written:
        return f"“{title}” stands at this point of your answer. Go on from there; do not write its rows again."
    return (
        f"“{title}” stands above your answer now. Nothing of your answer is written yet: begin with the sentence "
        "that answers the question, and do not write its rows again."
    )


def _as_markdown(shown: render.Shown) -> str:
    """A small table or the figures as markdown; empty for what needs more room or a drawing."""
    if isinstance(shown, Figures):
        return render.markdown_figures(shown)
    return render.markdown_table(shown) if isinstance(shown, Table) and render.fits_markdown(shown) else ""


def _read(ctx: Context, args: dict[str, Any], title: str) -> tuple[Table, list[str], str, frozenset[float]]:
    """The rows, the sources behind them, what the model reads of rows it has not seen yet, and the numbers in it
    that are the model's own."""
    data, limit = ctx.data, MAX_POINTS if args["as"] in CHART_KINDS else render.MOST_ROWS
    if "sql" in args:
        # Kept under a name, the result has typed columns with their units, and it can be pinned.
        result, text = calculate(ctx, args["sql"], f"shown {title}")
        name, read, sids, own = result.table, f"\n{text}", result.sources, result.own
    else:
        name, read, own = args["table"], "", frozenset()
        sids = data.base_sources([data.card(name).sid])
    columns, rows = data.table(name, limit)
    return Table(title, columns, rows, data.card(name).rows), sids, read, own


def _with_units(table: Table, units: dict[str, str]) -> Table:
    """The table with the units the model gave for columns whose data does not state one."""
    if not units:
        return table
    columns, rows = list(table.columns), [list(row) for row in table.rows]
    for name, unit in units.items():
        at = _column(columns, name)
        if not columns[at].numeric:
            raise ToolError("no_numbers", f"`{columns[at].name}` holds {columns[at].type}, so it takes no unit.")
        if unit == FRACTION:
            unit = "%"
            for row in rows:
                if row[at] is not None:
                    row[at] = float(f"{row[at] * 100:.12g}")
        columns[at] = replace(columns[at], unit=unit)
    return replace(table, columns=columns, rows=rows)


def _with_look(table: Table, wanted: dict[str, str]) -> Table:
    """The table with the look the model gave some of its columns."""
    look: dict[int, str] = {}
    for name, value in wanted.items():
        at = _column(table.columns, name)
        column, values = table.columns[at], {row[at] for row in table.rows}
        if value == render.GAIN and not column.numeric:
            raise ToolError("no_numbers", f"`{column.name}` holds {column.type}, so it has no gain.")
        if value == render.MARK and not (column.type in ("boolean", "integer", "number") and values <= {0, 1, None}):
            raise ToolError("not_true_or_false", f"`{column.name}` holds something else than true or false: no mark.")
        look[at] = value
    marks = [f"`{table.columns[at].name}`" for at, value in look.items() if value == render.MARK]
    if len(marks) > 1:
        raise ToolError("bad_args", f"One column can mark rows, not {' and '.join(marks)}. Make one of them with `sql`.")
    if marks and len(table.columns) == 1:
        raise ToolError("bad_args", f"{marks[0]} marks rows and is not shown: the table needs another column.")
    return replace(table, look=look)


def _figures(table: Table, args: dict[str, Any]) -> Figures:
    """One row: each number in it is a figure. Several rows: a name, a value and perhaps a change in each."""
    columns, rows = table.columns, table.rows
    numbers = [_column(columns, name) for name in args.get("y") or ()]
    numbers = numbers or [at for at, column in enumerate(columns) if column.numeric]
    for at in numbers:
        if not columns[at].numeric:
            raise ToolError("no_numbers", f"`{columns[at].name}` holds {columns[at].type}, not numbers.")
    if len(rows) == 1 and "x" not in args:
        row = rows[0]
        items = [Figure(render.heading(columns[at], scale=False), row[at], columns[at]) for at in numbers]
    elif numbers:
        x = _column(columns, args["x"]) if "x" in args else _first_label(columns)
        value, change = numbers[0], numbers[1] if len(numbers) > 1 else None
        items = [
            Figure(
                render.written(row[x], columns[x]) or "(none)", row[value], columns[value],
                None if change is None else row[change], None if change is None else columns[change],
            )
            for row in rows
        ]
    else:
        items = []
    items = [item for item in items if item.value is not None]
    if not items:
        raise ToolError("no_numbers", "There are no numbers to show.")
    if table.total > render.MAX_FIGURES or len(items) > render.MAX_FIGURES:
        raise ToolError("too_many", f"At most {render.MAX_FIGURES} figures can be shown. Choose, or show a table.")
    return Figures(table.title, items)


def _checked(table: Table) -> Table:
    if len(table.columns) > MAX_COLUMNS:
        raise ToolError(
            "too_wide", f"The table has {len(table.columns)} columns. Choose at most {MAX_COLUMNS} with `sql`."
        )
    return table


def _chart(table: Table, kind: str, args: dict[str, Any]) -> Chart:
    columns = table.columns
    if table.total > MAX_POINTS:
        raise ToolError("too_many", f"{table.total:,} rows are too many for a chart. Aggregate them with `sql`.")
    x = _column(columns, args["x"]) if "x" in args else _first_label(columns)
    if "y" in args:
        series = list(dict.fromkeys(_column(columns, name) for name in args["y"]))
    else:
        series = [at for at, column in enumerate(columns) if at != x and column.numeric][: render.MAX_SERIES]
    _check_series(columns, x, series)

    rows = [row for row in table.rows if any(row[at] is not None for at in series)]
    if not rows:
        raise ToolError("no_rows", "The columns to draw hold no values.")
    dated = columns[x].type in ("date", "datetime")
    if dated:
        rows = sorted((row for row in rows if row[x] is not None), key=lambda row: row[x])
    if kind == "bar":
        most = MAX_DATED_BARS if dated else render.MAX_BARS
        if len(rows) > most:
            raise ToolError(
                "too_many", f"{len(rows)} bars cannot be read; {most} is the most. Take the largest with ORDER BY "
                "and LIMIT, or draw a line."
            )
    elif len({row[x] for row in rows}) < len(rows):
        raise ToolError(
            "repeated_x", f"`{columns[x].name}` holds the same value in several rows. Aggregate, or make one column "
            "for each series: SUM(CASE WHEN name = 'A' THEN value END) AS a."
        )
    return Chart(table.title, kind, x, series, Table(table.title, columns, rows, len(rows)))


def _check_series(columns: list[Column], x: int, series: list[int]) -> None:
    if not series:
        raise ToolError("no_numbers", "No column holds numbers to draw. Name them in `y`.")
    for at in series:
        if not columns[at].numeric:
            raise ToolError("no_numbers", f"`{columns[at].name}` holds {columns[at].type}, not numbers.")
        if at == x:
            raise ToolError("bad_args", f"`{columns[at].name}` cannot be both `x` and in `y`.")
    if len({(render.kind_of(columns[at]), columns[at].unit, columns[at].scale) for at in series}) > 1:
        raise ToolError(
            "mixed_units", "These columns have different units, which one axis cannot show. Draw them as two charts."
        )


def _column(columns: list[Column], name: str) -> int:
    """By the engine's name, or by the one the source or the query wrote."""
    wanted = " ".join(name.split()).lower()
    for at, column in enumerate(columns):
        if wanted in (column.name.lower(), " ".join(column.label.split()).lower()):
            return at
    have = ", ".join(
        column.name + (f" (“{column.label}”)" if column.label.lower() != column.name else "") for column in columns[:40]
    )
    raise ToolError("no_column", f"There is no column `{name}`. The columns are: {have}.")


def _first_label(columns: list[Column]) -> int:
    """What stands along the bottom when nothing is said: the first date, else the first text, else the first."""
    for kinds in (("date", "datetime"), ("text", "boolean")):
        for at, column in enumerate(columns):
            if column.type in kinds:
                return at
    return 0


def _name(ctx: Context, title: str) -> str:
    """A name that no other artifact of this chat has: their app finds an artifact by its name. Outside of
    letters, digits, `.` and `-` their app drops the mark that stands for it, when an answer becomes a note."""
    taken = {
        str(event.data.get("name"))
        for run in ctx.run.chat.runs
        for event in run.answer.events
        if event.name == "copilotMessageArtifact"
    }
    taken.update(shown_in(ctx.run.chat))
    for message in ctx.request.get("messages") or ():
        taken.update(_MARKER.findall(str(message.get("content") or "")))
    base = re.sub(r"[^A-Za-z0-9.]+", "-", title).strip("-.")[:60] or "shown"
    name, number = base, 1
    while name in taken:
        number += 1
        name = f"{base}-{number}"
    return name


TOOLS = [
    Tool(
        name="show",
        description=(
            "Put a table, a chart or headline figures above the answer; call it before you write. The chat is "
            f"narrow: at most {render.FIT_COLUMNS} columns or {render.FIT_FIGURES} figures fit. Line and area for "
            f"time, bar to compare up to {render.MAX_BARS} things. figures: one row whose columns are the figures, or "
            "rows of name, value and change."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "as": {"enum": ["table", *CHART_KINDS, FIGURES]},
                "title": {"type": "string", "minLength": 1, "maxLength": 100},
                "table": {"type": "string", "description": "A table id."},
                "sql": {"type": "string", "description": "Or a SELECT."},
                "x": {"type": "string", "description": "Column of dates or names."},
                "y": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": render.MAX_SERIES,
                    "description": "Columns of numbers; in a chart all of one unit.",
                },
                "units": {
                    "type": "object",
                    "additionalProperties": {"type": "string", "pattern": f"^(%|bps|{FRACTION}|[A-Z]{{3}})$"},
                    "description": f"By column, where the data states none: %, {FRACTION} (0.12 is 12%), bps, USD, …",
                },
                "look": {
                    "type": "object",
                    "additionalProperties": {"enum": list(render.LOOKS)},
                    "description": (
                        "By column: gain colours a change green or red, keep holds a column in a narrow card, mark "
                        "names a true/false column whose rows stand out."
                    ),
                },
            },
            "required": ["as", "title"],
            "additionalProperties": False,
        },
        where="server",
        group=CORE,
        changes=False,
        run=show,
    )
]
