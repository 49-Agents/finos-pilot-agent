"""The system text. It is the same for every question of a kind, so that a provider can keep it."""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

from server import config

_FILE = Path(__file__).parent / "prompts" / "system.md"
_NAME = re.compile(r"\{\{(\w+)\}\}")
_SCREEN_TOOL = re.compile(r"\bscreen_\w+")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z]|screen_)")  # where one ends; the name of a tool may begin the next
_WITH_SCREEN = "?screen"  # begins a line that comes with the page's own text only


def system_text(
    *, offered: Iterable[str] | None = None, tool_prefix: str = "", preamble: str = "", name: str = ""
) -> str:
    """`offered` names the tools of this run: a line, or a sentence of the preamble, that counts on another one is
    left out. Without it all of them stand. `tool_prefix` comes before every tool name, `preamble` is the page's
    own text and comes with its tools. `name` is the agent's, `Config.agent_name` of this server."""
    named = tools_named() | frozenset(_SCREEN_TOOL.findall(preamble))
    return _text(
        named if offered is None else named.intersection(offered), tool_prefix, preamble, name or config.AGENT_NAME
    )


@lru_cache(maxsize=16)
def _text(offered: frozenset[str], tool_prefix: str, preamble: str, name: str) -> str:
    preamble = " ".join(
        sentence for sentence in _SENTENCE.split(preamble) if offered.issuperset(_SCREEN_TOOL.findall(sentence))
    )
    lines = []
    for line in _FILE.read_text(encoding="utf-8").splitlines():
        if line.startswith(_WITH_SCREEN) and not preamble or not _tools_in(line) <= offered:
            continue
        lines.append(line.removeprefix(_WITH_SCREEN))
    preamble = _SCREEN_TOOL.sub(lambda match: tool_prefix + match[0], preamble)
    words = {"AGENT": name, "PREAMBLE": preamble}
    return _NAME.sub(lambda match: words.get(match[1]) or f"`{tool_prefix}{match[1]}`", "\n".join(lines)).strip()


def tools_named() -> frozenset[str]:
    """The tools the system text counts on."""
    return _tools_in(_FILE.read_text(encoding="utf-8"))


def _tools_in(text: str) -> frozenset[str]:
    return frozenset(name for name in _NAME.findall(text) if name.islower())
