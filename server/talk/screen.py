"""The page's own tools (page/tools.json), as tools of the registry.

Names, descriptions and schemas go to the model as the page wrote them. A tool sends its command, waits for
the page and hands the result back; what may be offered when is decided in `server/toolspec.py`.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from functools import partial
from typing import TYPE_CHECKING, Any

from server import toolspec, wire
from server.answer import unknown_figures
from server.config import Config
from server.registry import Result, Tool
from server.toolspec import SCREEN, ScreenSpec

if TYPE_CHECKING:
    from server.context import Context

RESULT_CHARS = 6000
# An `act` command that is not done after this long most likely shows its question to the user.
ASKS_AFTER_SECONDS = 3.0

DECLINED = "The user said no. Do not try this deed again."
NO_TIME = {
    "ok": False,
    "error": {"code": "no_time", "message": "The time for this answer is nearly used up, so this was not done."},
}
_HINTS = {
    "declined": DECLINED,
    "consent_timeout": "Ask in text whether to go on.",
    "no_page": "The page is gone. Go on without the screen tools.",
    "no_time": "Write your answer now, and say in it what is left to do.",
}

_PAGES = {"ai": "AI", "apps": "Apps", "help": "Help"}


async def _unknown_figures(spec: ScreenSpec, ctx: Context, args: dict[str, Any]) -> list[str]:
    """Figures in the words beside the pointer or in a tour that match nothing the chat holds, like those of an answer."""
    said = [args] if spec.command == "point" else args.get("steps") if spec.command == "tour" else []
    words = [one.get(key) for one in said or [] if isinstance(one, dict) for key in ("title", "note")]
    found = [figure for text in words if isinstance(text, str) for figure in await unknown_figures(ctx, text)]
    return list(dict.fromkeys(found))


async def _run(spec: ScreenSpec, ctx: Context, args: dict[str, Any]) -> Result:
    if unknown := await _unknown_figures(spec, ctx, args):
        listed = ", ".join(f"“{figure}”" for figure in unknown)
        message = f"These figures match no tool result: {listed}. Read or compute them first, or leave them out."
        return Result(False, _text({"ok": False, "error": {"code": "not_in_data", "message": message}}))
    shown = False
    if spec.level == "act" and not ctx.has_time_for(spec.timeout_ms):
        answer = NO_TIME
    else:
        if label := _label(ctx, spec, args):
            shown = ctx.step(label)
        answer = await _send(ctx, spec, args)
    if answer["ok"]:
        return Result(True, _text(answer))
    error = answer.get("error")
    error = error if isinstance(error, dict) else {}
    code = str(error.get("code") or "failed")
    if shown and spec.level == "act":
        outcome = "you said no" if code == "declined" else "not done"
        ctx.step_row(f"{label}: {outcome}")
    if code in _HINTS:
        answer = answer | {"hint": _HINTS[code]}
    return Result(False, _text(answer), label=str(error.get("message") or code))


async def _send(ctx: Context, spec: ScreenSpec, args: dict[str, Any]) -> dict[str, Any]:
    if spec.level != "act":
        return await ctx.screen.send(spec.command, args, spec.timeout_ms)
    sending = asyncio.ensure_future(ctx.screen.send(spec.command, args, spec.timeout_ms))
    try:
        await asyncio.wait({sending}, timeout=ASKS_AFTER_SECONDS)
        if not sending.done():
            ctx.step("Waiting for the page, or for your answer")
        return await sending
    finally:
        sending.cancel()


def _text(answer: dict[str, Any]) -> str:
    """The result as the model reads it, always JSON. The page keeps it under 6,000 characters; when it did
    not, the end of the data goes."""
    parts = {key: answer[key] for key in ("ok", "error", "hint", "page", "data") if key in answer}
    whole = _dump(parts)
    if len(whole) <= RESULT_CHARS or "data" not in parts:
        return whole
    data = _dump(parts["data"])
    room = RESULT_CHARS - len(_dump(parts | {"data": "", "cut": True}))
    data = data[: max(0, room)]
    # Written as a string, every quotation mark in it takes one character more.
    while (over := len(_dump(data)) - 2 - room) > 0 and data:
        data = data[:-over]
    return _dump(parts | {"data": data, "cut": True})


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


# ---- what the user reads while it happens ----


def _label(ctx: Context, spec: ScreenSpec, args: dict[str, Any]) -> str:
    match spec.command:
        case "read":
            return "Looking at the page"
        case "open":
            return f"Opening {_place(ctx, args)}"
        case "point":
            return f"Pointing at {_target(ctx, args['target'])}"
        case "tour":
            return f"Starting the tour “{args['title']}”"
        case "click":
            return f"Pressing {_target(ctx, args['target'])}"
        case "fill":
            count = len(args["fields"])
            return f"Filling in {count} field{'s' * (count != 1)}"
    # Tidying up is not worth a row, and a command of a later page version shows its own name.
    return "" if spec.command in {"clear", "dismiss"} else spec.command.replace("_", " ").capitalize()


def _place(ctx: Context, args: dict[str, Any]) -> str:
    for dashboard in _dashboards(ctx):
        for tab in dashboard["tabs"]:
            if args.get("tab_id") == tab["id"] and args.get("dashboard_id") in (None, dashboard["id"]):
                return f"{dashboard['name']}, tab {tab['name']}"
    for dashboard in _dashboards(ctx):
        if args.get("dashboard_id") == dashboard["id"]:
            return dashboard["name"] or "a dashboard"
    page = args.get("page")
    if page == "dashboard" or args.get("tab_id") or args.get("dashboard_id"):
        return "a dashboard"
    if page:
        section, _, name = page.partition(".")
        return f"{name.capitalize()} in Admin" if name else _PAGES.get(section, section.capitalize())
    return str(args.get("path") or "a page")


def _target(ctx: Context, target: str) -> str:
    """A target in words: the widget's name for its uuid, "Connections" for `@sidebar.connections`."""
    kind, colon, name = target.partition(":")
    if kind == "widget" and colon:
        for dashboard in _dashboards(ctx):
            for tab in dashboard["tabs"]:
                for widget in tab["widgets"]:
                    if widget["uuid"] == name:
                        return widget["name"] or "a widget"
        return "a widget"
    if target.startswith("@"):
        return target.rpartition(".")[2].replace("_", " ").capitalize()
    if target[:1] == "e" and target[1:].isdecimal():
        return "a control"
    return name if colon else target


def _dashboards(ctx: Context) -> Iterator[dict[str, Any]]:
    if (opened := wire.open_dashboard(ctx.request)) is not None:
        yield opened
    yield from ctx.run.chat.dashboards.values()


# ---- the list ----


def tools_of(file: toolspec.ScreenFile) -> list[Tool]:
    toolspec.check_screen(file)
    return [
        Tool(
            name=spec.name,
            description=spec.description,
            input_schema=spec.input_schema,
            where="screen",
            group=SCREEN,
            changes=spec.level == "act",
            run=partial(_run, spec),
        )
        for spec in file.tools.values()
    ]


TOOLS = tools_of(toolspec.screen_file(Config.from_env().screen_tools_file))
