"""Which tools the model is offered at a step, and what the list may cost.

`Offer` applies the rules of agent-server.md section 8. The budgets limit the size of the offered tools:

    python -m server.toolspec      prints the table of the installed tools, and fails above a budget

They count characters / 4, a unit that needs no model. A model reads more: see `REAL_JSON` and `CLI_ADDS`.
"""

from __future__ import annotations

import json
import logging
import math
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from server.config import Config
from server.registry import Registry, Tool

if TYPE_CHECKING:
    from server.context import Context

log = logging.getLogger("agent.tools")

CORE, SCREEN = "core", "screen"
# Groups the model unlocks with `more_tools`, and what each is for: the words of the tools that are there.
UNLOCKABLE = {
    "build": {
        "pin": "pin a chart, table or answer to a dashboard",
        "add_widget": "add or change widgets",
        "edit_dashboard": "make or change dashboards and tabs",
    },
    "library": {"save_analysis": "save an analysis"},
    "outside": {"call_tool": "tools of connected MCP servers", "read_web": "web pages"},
}
MORE_TOOLS = "more_tools"
# Moves between dashboards without the page script; `screen_open` does it better.
GO_TO, SCREEN_OPEN, SCREEN_POINT = "go_to", "screen_open", "screen_point"

# In characters / 4.
BUDGET = {CORE: 1500, SCREEN: 1100, "build": 600, "library": 250, "outside": 350}
PREAMBLE_BUDGET = 250
WHOLE_BUDGET = 4050
SYSTEM_BUDGET = 1450
# What a real model makes of it, from a test run (2026-12-29, claude-sonnet-5-6): a prompt of
# 3,364 tokens for a system text of 831 and five tools of 730 in our unit. The JSON of a tool takes about twice its
# count, plain text about its count, and the CLI adds a text of its own.
REAL_JSON = 2
CLI_ADDS = 1050


def tokens(value: Tool | ScreenSpec | str) -> int:
    """What a text, or the entry of a tool in the list, costs in the unit of the budget."""
    if not isinstance(value, str):
        entry = {"name": value.name, "description": value.description, "input_schema": value.input_schema}
        value = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
    return math.ceil(len(value) / 4)


# ---- the page's tools (page/tools.json) ----


@dataclass(frozen=True)
class ScreenSpec:
    """One command of the page that the model may be offered."""

    name: str
    command: str
    level: str  # look, guide or act
    since: str
    needs: frozenset[str]
    timeout_ms: int
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class ScreenFile:
    preamble: str = ""
    tools: dict[str, ScreenSpec] = field(default_factory=dict)


@lru_cache(maxsize=8)
def screen_file(path: Path) -> ScreenFile:
    """The tools the page wrote down for the model. Without the file there are none."""
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        log.warning("no screen tools: there is no %s", path)
        return ScreenFile()
    return ScreenFile(
        content["preamble"],
        {
            tool["name"]: ScreenSpec(
                name=tool["name"],
                command=tool["command"],
                level=tool["level"],
                since=tool["since"],
                needs=frozenset(tool["needs"]),
                timeout_ms=tool["timeout_ms"],
                description=tool["description"],
                input_schema=tool["input_schema"],
            )
            for tool in content["tools"]
            if tool["offer"]
        },
    )


def _version(text: Any) -> tuple[int, ...]:
    try:
        return tuple(int(part) for part in str(text).split("."))
    except ValueError:
        return ()


# ---- what is offered ----


class Offer:
    """The tools of one run. With `fixed` the provider takes its list once, at the start: everything the
    rules allow then, every group included. Otherwise the list may differ from step to step."""

    def __init__(self, ctx: Context, *, fixed: bool = False) -> None:
        self._ctx = ctx
        self._fixed = fixed
        self._specs = screen_file(ctx.config.screen_tools_file).tools
        self.unlocked: set[str] = set()
        self.with_screen = True

    def now(self) -> list[Tool]:
        tools = [tool for tool in self._ctx.tools if self._allowed(tool)]
        names = {tool.name for tool in tools}
        if SCREEN_OPEN in names:
            tools = [tool for tool in tools if tool.name != GO_TO]
        locked = {} if self._fixed else self._locked_groups()
        return [
            _unlocks(tool, locked) if tool.name == MORE_TOOLS else tool
            for tool in tools
            if tool.name != MORE_TOOLS or locked
        ]

    def refusal(self, tool: Tool) -> str | None:
        """Why the model may not use this tool now, in words for the model."""
        if tool.group == SCREEN and not self._screen_allowed(tool):
            return "The page does not take this now. Go on without the screen tools."
        if not self._allowed(tool):
            if not available(self._ctx, tool):
                return f"This user's workspace has nothing that {tool.name} works with. Go on without it."
            if tool.changes and not acts(self._ctx):
                return CHANGES_OFF
            return f'{tool.name} is locked. Call {MORE_TOOLS} with group "{tool.group}" first.'
        return None

    def speaks(self, tool: Tool) -> bool:
        """Does it show the user something on the page? Then the text beside it is said to them."""
        return self._level(tool) in {"guide", "act"}

    def looks(self, tool: Tool) -> bool:
        """Does it only look at the page? The page changes by itself, so a second look is a new one."""
        return self._level(tool) == "look"

    def _level(self, tool: Tool) -> str:
        spec = self._specs.get(tool.name) if tool.group == SCREEN else None
        return spec.level if spec is not None else ""

    def screen_limits(self) -> list[str]:
        """What failed in the page's check of itself: the reason why some screen tools are missing."""
        return sorted(_failed(self._ctx.screen.hello or {}))

    def _allowed(self, tool: Tool) -> bool:
        if tool.group == SCREEN:
            return self._screen_allowed(tool)
        if not available(self._ctx, tool) or (tool.changes and not acts(self._ctx)):
            return False
        return self._fixed or tool.group not in UNLOCKABLE or tool.group in self.unlocked

    def _screen_allowed(self, tool: Tool) -> bool:
        return self.with_screen and screen_spec(self._ctx, tool.name) is not None

    def _locked_groups(self) -> dict[str, list[Tool]]:
        groups = {group: usable(self._ctx, group) for group in UNLOCKABLE if group not in self.unlocked}
        return {group: tools for group, tools in groups.items() if tools}


CHANGES_OFF = (
    'The user switched "Act for me" off, so nothing in the workspace can be changed. Tell them how to do it '
    "themselves, or that they can switch it on in the agent's settings."
)


def screen_spec(ctx: Context, name: str) -> ScreenSpec | None:
    """A command of the page, when this user may be offered it now: the three conditions of agent-server.md,
    section 8."""
    spec, hello = screen_file(ctx.config.screen_tools_file).tools.get(name), ctx.screen.hello
    if spec is None or hello is None or ctx.screen.off or not ctx.option("lead-on-screen"):
        return None
    if spec.level == "act" and not acts(ctx):
        return None
    fits = (
        hello.get("layout") == "desktop"
        and _version(hello.get("protocol")) >= _version(spec.since)
        and not spec.needs & _failed(hello)
    )
    return spec if fits else None


def acts(ctx: Context) -> bool:
    return bool(ctx.option("act-for-me"))


def available(ctx: Context, tool: Tool) -> bool:
    """Whether the request brings what the tool works with."""
    return tool.needs is None or tool.needs(ctx.request)


def usable(ctx: Context, group: str) -> list[Tool]:
    """The tools of a group that would work for this user in this request."""
    return [tool for tool in ctx.tools.group(group) if available(ctx, tool) and (acts(ctx) or not tool.changes)]


def _unlocks(more_tools: Tool, groups: Mapping[str, Iterable[Tool]]) -> Tool:
    """`more_tools` with the groups it can unlock, each in the words of the tools it has."""
    said = []
    for group, tools in groups.items():
        names = {tool.name for tool in tools}
        words = ", ".join(words for name, words in UNLOCKABLE[group].items() if name in names)
        said.append(f"{group}: {words}." if words else f"{group}.")
    schema = more_tools.input_schema | {"properties": {"group": {"enum": list(groups)}}}
    return replace(more_tools, description=f"{more_tools.description} {' '.join(said)}", input_schema=schema)


def as_offered(tools: Iterable[Tool]) -> list[Tool]:
    """All tools as a model reads them that may use every one."""
    tools = list(tools)
    groups = {group: [tool for tool in tools if tool.group == group] for group in UNLOCKABLE}
    groups = {group: members for group, members in groups.items() if members}
    return [_unlocks(tool, groups) if tool.name == MORE_TOOLS and groups else tool for tool in tools]


def _failed(hello: dict[str, Any]) -> set[str]:
    check = hello.get("selfcheck")
    failed = check.get("failed") if isinstance(check, dict) else None
    return {str(name) for name in failed} if isinstance(failed, list) else set()


# ---- the budget ----


@dataclass(frozen=True)
class Line:
    part: str
    count: int
    cost: int
    budget: int
    real: int  # tokens a model reads, about

    @property
    def over(self) -> bool:
        return self.cost > self.budget


def table(tools: Iterable[Tool], preamble: str = "", system: str = "") -> list[Line]:
    """What each part of the list costs next to its budget. A tool in an unknown group has no budget."""
    groups: dict[str, list[Tool]] = {group: [] for group in BUDGET}
    for tool in as_offered(tools):
        groups.setdefault(tool.group, []).append(tool)
    lines = []
    for group, members in groups.items():
        cost = sum(map(tokens, members))
        lines.append(Line(group, len(members), cost, BUDGET.get(group, 0), cost * REAL_JSON))
    lines.append(Line("preamble", 0, tokens(preamble), PREAMBLE_BUDGET, tokens(preamble)))
    count, cost, real = (sum(getattr(line, what) for line in lines) for what in ("count", "cost", "real"))
    lines.append(Line("whole list", count, cost, WHOLE_BUDGET, real))
    lines.append(Line("system text", 0, tokens(system), SYSTEM_BUDGET, tokens(system)))
    return lines


def check_screen(file: ScreenFile) -> None:
    """The page's tools ride along in most model calls. A list above its budget stops the start."""
    cost = sum(map(tokens, file.tools.values()))
    if cost > BUDGET[SCREEN] or tokens(file.preamble) > PREAMBLE_BUDGET:
        raise ValueError(
            f"the screen tools cost {cost} of {BUDGET[SCREEN]} tokens and their preamble "
            f"{tokens(file.preamble)} of {PREAMBLE_BUDGET}: shorten page/tools.json"
        )
    if file.tools:
        log.info("%d screen tools, %d tokens, preamble %d", len(file.tools), cost, tokens(file.preamble))


def main() -> int:
    from server.prompt import system_text

    config = Config.from_env()
    registry = Registry.load(config.tool_packages)
    preamble = screen_file(config.screen_tools_file).preamble
    # The preamble stands inside the system text and has its own line in the table.
    system = system_text(preamble=preamble, name=config.agent_name)
    lines = table(registry, preamble, system.replace(preamble, ""))
    print("Count and budget are in characters / 4. Real is about what a model reads.")
    print(f"{'part':<14}{'tools':>6}{'count':>8}{'budget':>8}{'real':>8}")
    for line in lines:
        over = "  OVER" if line.over else ""
        print(f"{line.part:<14}{line.count:>6}{line.cost:>8}{line.budget:>8}{line.real:>8}{over}")
    whole = lines[-2].real + lines[-1].real
    print(f"\nA whole prompt: about {whole:,} tokens over HTTP, {whole + CLI_ADDS:,} through a CLI, which adds a text of")
    print("its own. A provider with a prompt cache reads all of it once and then from its cache.\n")
    for tool in sorted(as_offered(registry), key=tokens, reverse=True):
        print(f"  {tool.group:<12}{tool.name:<18}{tokens(tool):>6}")
    return 1 if any(line.over for line in lines) else 0


if __name__ == "__main__":
    sys.exit(main())
