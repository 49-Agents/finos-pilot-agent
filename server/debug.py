"""Commands for tests, in place of a model (agent-server.md section 11).

`/screen <command> <json>` sends one screen command, `/tool <name> <json>` runs one tool of the workspace,
`/slow <seconds>` writes an answer slowly, to reload in the middle of it. With `DEBUG_COMMANDS=1` they work
beside any brain. `answer` is also the brain of a server that has no other yet.
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

from server.registry import ToolError
from server.screen_channel import DEFAULT_TIMEOUT_MS

if TYPE_CHECKING:
    from server.context import Context

COMMANDS = ("/screen", "/tool", "/slow")
HELP = (
    "No model answers here, only test commands:\n\n"
    "- `/screen <command> <json>`, for example `/screen open {\"page\":\"connections\"}`\n"
    "- `/tool <name> <json>`, for example `/tool get_workspace_snapshot {}`\n"
    "- `/slow <seconds>`\n"
)
WORDS_PER_SECOND = 5


def is_command(question: str) -> bool:
    return question.strip().split(maxsplit=1)[:1] != [] and question.split()[0] in COMMANDS


async def answer(ctx: Context) -> None:
    if not is_command(ctx.question):
        ctx.text(HELP)
        return
    command, *rest = ctx.question.split(maxsplit=1)
    try:
        if command == "/slow":
            await _slow(ctx, rest)
            return
        name, args = _name_and_args(command, rest)
        if command == "/screen":
            result = await ctx.screen.send(name, args, _timeout_of(ctx, name))
        else:
            result = await ctx.browser.workspace(name, args, f"Running {name}")
        ctx.text(f"`{name}` answered:\n\n```json\n{json.dumps(result, indent=1, ensure_ascii=False)}\n```\n")
    except ToolError as error:
        ctx.text(f"{command} failed ({error.code}): {error.message}")


def _name_and_args(command: str, rest: list[str]) -> tuple[str, dict[str, Any]]:
    name, *given = rest[0].split(maxsplit=1) if rest else [""]
    if not name:
        raise ToolError("bad_args", f"write {command} <name> <json>")
    try:
        args = json.loads(given[0]) if given else {}
    except ValueError as error:
        raise ToolError("bad_args", f"the arguments are no JSON: {error}") from None
    if not isinstance(args, dict):
        raise ToolError("bad_args", "the arguments are a JSON object")
    return name, args


def _timeout_of(ctx: Context, command: str) -> int:
    try:
        tools = json.loads(ctx.config.screen_tools_file.read_text())["tools"]
    except (OSError, ValueError, KeyError):
        return DEFAULT_TIMEOUT_MS
    return next((tool["timeout_ms"] for tool in tools if tool["command"] == command), DEFAULT_TIMEOUT_MS)


async def _slow(ctx: Context, rest: list[str]) -> None:
    """Counts, so that a lost or a doubled piece shows at once."""
    try:
        seconds = min(float(rest[0]), ctx.seconds_left) if rest else 10.0
        count = max(1, round(seconds * WORDS_PER_SECOND))
    except ValueError:
        raise ToolError("bad_args", "write /slow <seconds>") from None
    for number in range(1, count + 1):
        ctx.text(f"{number} ")
        await asyncio.sleep(1 / WORDS_PER_SECOND)
    ctx.text(f"\n\nCounted to {count}.")
