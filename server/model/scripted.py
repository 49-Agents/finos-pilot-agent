"""The scripted model: fixed model turns for tests and demos. No key, no network.

A script is a list of turns, one for each model call of a run, or
`{"turns": [...], "fixed_tools": true, "tool_prefix": "..."}` to behave like the CLI provider
(tool list fixed at the start, calls several at once). Every run starts at the first turn.

A turn:
    {"text": "one piece" | ["several", " pieces"],
     "calls": [{"name": "query", "args": {...}, "id": "optional"}],
     "stop": "end" | "tool_use" | "limit" | "refused",   (default: tool_use with calls, else end)
     "usage": {"input_tokens": 1, "output_tokens": 2},
     "wait_ms": 0, "chunk_ms": 0,                        (before the answer, between pieces)
     "repeat": 0 | 3 | true,                             (more times; true: for ever)
     "error": {"code": "overloaded", "message": "..."},  (the call fails instead)
     "no_tools": {...turn}}                              (played when no tool may be used)

`args` as a string stands for arguments exactly as a model wrote them, valid JSON or not.
"""

from __future__ import annotations

import asyncio
import copy
import json
from dataclasses import dataclass, fields

from .conversation import StepConversation
from .types import (End, ModelError, Settings, Text, ToolCall, ToolSpec, Usage, parse_args)

CLI_PREFIX = "mcp__agent__"
_NO_TOOLS_TEXT = "No tools may be used now, so the script ends here."
_TURN_KEYS = {"text", "calls", "stop", "usage", "wait_ms", "chunk_ms", "repeat", "error",
              "no_tools"}
_CALL_KEYS = {"name", "args", "id"}
_STOPS = {"end", "tool_use", "limit", "refused"}
_USAGE_KEYS = {f.name for f in fields(Usage)}


@dataclass(frozen=True)
class ModelCall:
    """What one call to the scripted model was given."""

    system: str
    messages: list[dict]
    tools: list[ToolSpec]  # those the model could use; empty when none
    settings: Settings


class ScriptedProvider:
    def __init__(self, turns: list[dict], *, fixed_tools: bool = False,
                 tool_prefix: str | None = None):
        _check_turns(turns, "turn")
        self.turns = copy.deepcopy(turns)
        self.fixed_tools = fixed_tools
        self.tool_prefix = tool_prefix if tool_prefix is not None else (
            CLI_PREFIX if fixed_tools else "")
        self.calls: list[ModelCall] = []  # every model call of every conversation

    @classmethod
    def from_file(cls, path: str) -> "ScriptedProvider":
        try:
            with open(path, encoding="utf-8") as file:
                script = json.load(file)
        except (OSError, ValueError) as error:
            raise ModelError("config", f"The script {path} cannot be read: {error}") from error
        if isinstance(script, list):
            return cls(script)
        if not isinstance(script, dict) or set(script) - {"turns", "fixed_tools", "tool_prefix"} \
                or "turns" not in script:
            raise ModelError("config", "A script is a list of turns, or an object with "
                             "turns, fixed_tools and tool_prefix.")
        return cls(script["turns"], fixed_tools=bool(script.get("fixed_tools")),
                   tool_prefix=script.get("tool_prefix"))

    async def open(self, system: str, tools, settings: Settings) -> StepConversation:
        return StepConversation(_ScriptedCaller(self), system, tools, settings,
                                fixed_tools=self.fixed_tools)


class _ScriptedCaller:
    """Plays the script of one conversation from its first turn."""

    def __init__(self, provider: ScriptedProvider):
        self._provider = provider
        self._turns = _expand(provider.turns)
        self._number = 0
        self._call_ids = 0

    async def stream(self, system, messages, tools, settings):
        self._number += 1
        offered = [] if settings.tools_off else list(tools)
        self._provider.calls.append(
            ModelCall(system, copy.deepcopy(messages), offered, settings))
        turn = next(self._turns, None)
        if turn is None:
            raise ModelError("script_exhausted",
                             f"The script has no turn for model call {self._number}.")
        if settings.tools_off and turn.get("calls"):
            # A real model cannot call here either.
            turn = turn.get("no_tools") or {**turn, "calls": [], "stop": "end",
                                             "text": turn.get("text") or _NO_TOOLS_TEXT}

        if turn.get("wait_ms"):
            await asyncio.sleep(turn["wait_ms"] / 1000)
        if "error" in turn:
            error = turn["error"]
            raise ModelError(error.get("code", "server"), error.get("message", "scripted error"))

        text = turn.get("text") or []
        pieces = [text] if isinstance(text, str) else text
        for number, piece in enumerate(pieces):
            if number and turn.get("chunk_ms"):
                await asyncio.sleep(turn["chunk_ms"] / 1000)
            yield Text(piece)

        content = [{"type": "text", "text": "".join(pieces)}] if "".join(pieces).strip() else []
        calls = []
        for call in turn.get("calls") or []:
            self._call_ids += 1
            call_id = call.get("id") or f"toolu_script_{self._call_ids}"
            given = call.get("args", {})
            raw = given if isinstance(given, str) else json.dumps(given, ensure_ascii=False)
            args = parse_args(raw)
            content.append({"type": "tool_use", "id": call_id, "name": call["name"],
                            "input": args if args is not None else {}})
            calls.append(ToolCall(call_id, call["name"], args, raw))
        for call in calls:
            yield call
        yield Usage(**turn.get("usage", {}))
        yield End(turn.get("stop") or ("tool_use" if calls else "end"), content)


def _expand(turns: list[dict]):
    for turn in turns:
        repeat = turn.get("repeat", 0)
        while repeat is True:
            yield turn
        for _ in range(1 + repeat):
            yield turn


def _check_turns(turns, where: str) -> None:
    """A misspelt key would quietly change what a test shows, so it is refused."""
    if not isinstance(turns, list):
        raise ModelError("config", "A script's turns are a list.")
    for number, turn in enumerate(turns, 1):
        name = f"{where} {number}"
        if not isinstance(turn, dict) or set(turn) - _TURN_KEYS:
            unknown = sorted(set(turn) - _TURN_KEYS) if isinstance(turn, dict) else [turn]
            raise ModelError("config", f"Script {name}: not known: {unknown}")
        if turn.get("stop") not in _STOPS | {None}:
            raise ModelError("config", f"Script {name}: stop is one of {sorted(_STOPS)}")
        text = turn.get("text", "")
        if not isinstance(text, str) and not (
                isinstance(text, list) and all(isinstance(piece, str) for piece in text)):
            raise ModelError("config", f"Script {name}: text is a string or a list of strings")
        for key in ("wait_ms", "chunk_ms"):
            if not isinstance(turn.get(key, 0), (int, float)) or turn.get(key, 0) < 0:
                raise ModelError("config", f"Script {name}: {key} is a number of milliseconds")
        error = turn.get("error", {})
        if not isinstance(error, dict) or set(error) - {"code", "message"}:
            raise ModelError("config", f"Script {name}: error has a code and a message")
        repeat = turn.get("repeat", 0)
        if not (repeat is True or (isinstance(repeat, int) and repeat >= 0)):
            raise ModelError("config", f"Script {name}: repeat is a number or true")
        if not isinstance(turn.get("usage", {}), dict) or set(turn.get("usage", {})) - _USAGE_KEYS:
            raise ModelError("config", f"Script {name}: usage takes {sorted(_USAGE_KEYS)}")
        ids = []
        for call in turn.get("calls") or []:
            if not isinstance(call, dict) or set(call) - _CALL_KEYS or not call.get("name"):
                raise ModelError("config", f"Script {name}: a call has name, args and id")
            ids.append(call.get("id"))
        given = [call_id for call_id in ids if call_id]
        if len(given) != len(set(given)):
            raise ModelError("config", f"Script {name}: two calls share an id")
        if "no_tools" in turn:
            _check_turns([turn["no_tools"]], f"{name}, no_tools")
