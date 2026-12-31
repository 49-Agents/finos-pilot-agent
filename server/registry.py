"""The shape of a tool, and the list of all tools.

A tool package exports `TOOLS`, a list of `Tool`. The registry checks the arguments against the tool's
schema, runs it with a context of its own, turns every failure into an answer the model can use, and records
the step.
"""

from __future__ import annotations

import importlib
import json
import logging
import re
from collections.abc import Awaitable, Callable, Iterable, Iterator
from dataclasses import dataclass, field
from types import ModuleType
from typing import TYPE_CHECKING, Any, Literal

import jsonschema

if TYPE_CHECKING:
    from server.context import Context

log = logging.getLogger("agent.tools")

Where = Literal["server", "browser", "screen"]

SECRET = re.compile(r"password|passphrase|secret|token|credential|authorization|key(?!word)", re.IGNORECASE)


@dataclass
class Result:
    """What a tool gives back: `text` for the model, the rest for the run's record and the chat."""

    ok: bool
    text: str
    label: str = ""
    sources: list[str] = field(default_factory=list)
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    changed: bool = False  # something in the workspace or behind it is different now; a tool that `changes` need not say
    own: frozenset[float] = frozenset()  # numbers in `text` that are the model's own: they vouch for nothing


class ToolError(Exception):
    """A tool cannot do what was asked. The message is written for the model: what is wrong, what to try.
    `changed`: something was done before it failed, or may have been."""

    def __init__(self, code: str, message: str, *, changed: bool = False) -> None:
        super().__init__(message)
        self.code, self.message, self.changed = code, message, changed


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    where: Where
    group: str
    changes: bool
    run: Callable[[Context, dict[str, Any]], Awaitable[Result]]
    # Whether a request brings what the tool works with. Without that it is not offered.
    needs: Callable[[dict[str, Any]], bool] | None = None

    def __post_init__(self) -> None:
        jsonschema.Draft202012Validator.check_schema(self.input_schema)

    def check(self, args: Any) -> dict[str, Any]:
        if args is None:
            args = {}
        problem = jsonschema.exceptions.best_match(
            jsonschema.Draft202012Validator(self.input_schema).iter_errors(args)
        )
        if problem is not None:
            at = ".".join(str(part) for part in problem.absolute_path)
            place = f"`{at}`: " if at else ""
            raise ToolError("bad_args", f"Wrong arguments for {self.name}. {place}{_short(problem.message, 300)}")
        return args


class Registry:
    def __init__(self, tools: Iterable[Tool] = ()) -> None:
        self._tools: dict[str, Tool] = {}
        for tool in tools:
            self.add(tool)

    @classmethod
    def load(cls, packages: Iterable[str]) -> Registry:
        """The tools of all packages that exist. A package that exists and does not load stops the start."""
        registry = cls()
        for package in packages:
            module = module_if_there(package)
            if module is None:
                log.warning("no tools from %s: there is no such package", package)
                continue
            for tool in module.TOOLS:
                registry.add(tool)
        return registry

    def add(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"two tools are called {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def group(self, *groups: str) -> list[Tool]:
        return [tool for tool in self._tools.values() if tool.group in groups]

    def __iter__(self) -> Iterator[Tool]:
        return iter(self._tools.values())

    def __len__(self) -> int:
        return len(self._tools)

    async def run(self, ctx: Context, name: str, args: Any) -> Result:
        """Runs one tool. Several may run at once; each has its own step rows.

        Never raises for anything the tool or the model did wrong. A run that ended meanwhile does raise
        (`RunEnded`), so that nothing goes on after Stop.
        """
        tool = self.get(name)
        if tool is None:
            return Result(False, f"There is no tool called {name}.")
        own = ctx.for_tool(tool, args_preview(args))
        try:
            checked = tool.check(args)
            await ctx.run.may_go_on()
            result = await tool.run(own, checked)
        except ToolError as error:
            # What is said of wrong arguments may quote them, and they do not go into the record.
            label = f"Wrong arguments for {name}" if error.code == "bad_args" else error.message
            result = Result(False, error.message, label=label, changed=error.changed)
        except Exception:
            log.exception("the tool %s failed in run %s", name, ctx.run.id)
            result = Result(False, f"{name} failed inside the server. Try another way.", label=f"{name} failed")
        own.finish_step(result.ok, result.label, preview(result.text))
        return result


def module_if_there(name: str) -> ModuleType | None:
    """Imports a module that may be absent. Only its own absence is forgiven, not that of something it needs."""
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as error:
        if error.name is not None and (name == error.name or name.startswith(error.name + ".")):
            return None
        raise


def preview(value: Any, limit: int = 200) -> str:
    """One short line for the run's record."""
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, default=str) if value is not None else ""
    return _short(" ".join(value.split()), limit)


def args_preview(args: Any) -> str:
    """The arguments of a call for the run's record: enough to know the call again, not what it carried.

    Arguments may hold what is typed into a form or a whole document. So short plain values stand there, long
    ones are cut, lists and objects are only counted, and what is called a secret is left out.
    """
    if not isinstance(args, dict):
        return "" if args is None else "(not an object)"
    shown = {}
    for name, value in args.items():
        if SECRET.search(str(name)):
            value = "…"
        elif isinstance(value, str):
            value = preview(value, 60)
        elif isinstance(value, list | dict):
            value = f"({len(value)} {'item' if isinstance(value, list) else 'value'}{'s' if len(value) != 1 else ''})"
        shown[name] = value
    return preview(shown)


def _short(value: str, limit: int) -> str:
    return value if len(value) <= limit else value[: limit - 1] + "…"
