"""`query` and `search_text`: how the model works on what was read, without reading it itself."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from functools import wraps
from typing import TYPE_CHECKING, Any

from server import memory
from server.data import DataError, QueryResult, format_passages
from server.data.chat import asks_the_clock
from server.data.ledger import named_as_typed
from server.registry import Result, Tool, ToolError
from server.toolspec import CORE

if TYPE_CHECKING:
    from server.context import Context

    Run = Callable[[Context, dict[str, Any]], Awaitable[Result]]


def on_record(run: Run) -> Run:
    """Keeps what a call with SQL gave, as the model read it: `GET /v1/runs/<id>/work`."""

    @wraps(run)
    async def kept(ctx: Context, args: dict[str, Any]) -> Result:
        try:
            result = await run(ctx, args)
        except ToolError as error:
            if "sql" in args:
                ctx.worked(args["sql"], error=error.message)
            raise
        if "sql" in args:
            ctx.worked(args["sql"], sources=result.sources, result=result.text)
        return result

    return kept


def calculate(ctx: Context, sql: str, save_as: str | None = None) -> tuple[QueryResult, str]:
    """Runs a query; returns it with the text for the model. A number in the query that nothing in this chat holds may
    not stand in the answer: the model is told so, and the run counts it."""
    if asks_the_clock(sql):
        today = memory.today(ctx.request.get("timezone")).isoformat()
        raise DataError(
            "no_clock",
            f"The data engine does not know what day it is. Write the day as text, for example date('{today}'): "
            "today is in <now> of the first message.",
        )
    result = ctx.data.query(sql, save_as)
    if not result.typed:
        return result, result.text
    ctx.run.typed_numbers = list(dict.fromkeys([*ctx.run.typed_numbers, *result.typed]))
    return result, f"{result.text}\n{named_as_typed(result.typed)}"


@on_record
async def query(ctx: Context, args: dict[str, Any]) -> Result:
    sql = args["sql"]
    names = await asyncio.to_thread(names_in, ctx, sql)
    ctx.step(f"Calculating with {names}" if names else "Calculating", {"SQL": sql})
    try:
        result, text = await asyncio.to_thread(calculate, ctx, sql, args.get("save_as"))
    except DataError as error:
        raise ToolError(error.code, error.message) from None
    for sid in result.sources:
        ctx.sources.use(sid)
    return Result(True, text, sources=result.sources, own=result.own)


async def search_text(ctx: Context, args: dict[str, Any]) -> Result:
    text, within = args["text"], args.get("within") or None
    ctx.step(f"Searching the texts for “{text[:80]}”")
    try:
        found = await asyncio.to_thread(ctx.data.search, text, within)
    except DataError as error:
        raise ToolError(error.code, error.message) from None
    sids = list(dict.fromkeys(passage.sid for passage in found if passage.sid))
    for sid in sids:
        ctx.sources.use(sid)
    return Result(True, format_passages(found), sources=sids)


def names_in(ctx: Context, sql: str, most: int = 3) -> str:
    """The names, as the user knows them, of the tables a query reads."""
    words = {word.lower() for word in re.findall(r"\w+", sql)}
    names = []
    earlier = 0
    for entry in ctx.data.listing():
        named = entry["id"].lower() in words
        if ctx.data.sources.get(entry["sid"], {}).get("kind") == "derived":
            # A saved result can also be read by its numbered alias, t11 for S11.
            if named or f"t{entry['sid'][1:]}" in words:
                earlier += 1
        elif named and entry["name"] not in names:
            names.append(entry["name"])
    # Keep the last place for earlier results even when the list of sources has to be shortened.
    room = most - bool(earlier)
    if len(names) > room:
        names = [*names[: room - 1], f"{len(names) - room + 1} more"]
    if earlier:
        names.append("an earlier result" if earlier == 1 else "earlier results")
    return " and ".join(filter(None, [", ".join(names[:-1]), names[-1]])) if names else ""


TOOLS = [
    Tool(
        name="query",
        description=(
            "Run one read-only SQL SELECT (SQLite) over the loaded tables; join them freely. SUM and AVG are "
            "exact. Up to 40 rows come back; more are kept as a new table and you get its card. Get every "
            "total, share, difference, rank and count here, never in your head."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "sql": {"type": "string", "minLength": 1},
                "save_as": {"type": "string", "description": "Keep the result as a table of this name."},
            },
            "required": ["sql"],
            "additionalProperties": False,
        },
        where="server",
        group=CORE,
        changes=False,
        run=query,
    ),
    Tool(
        name="search_text",
        description="Find passages in the loaded texts: news, documents, long table cells.",
        input_schema={
            "type": "object",
            "properties": {
                "text": {"type": "string", "minLength": 1},
                "within": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Only these text, table or source ids.",
                },
            },
            "required": ["text"],
            "additionalProperties": False,
        },
        where="server",
        group=CORE,
        changes=False,
        run=search_text,
    ),
]
