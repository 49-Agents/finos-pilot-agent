"""The shapes of the Model seam: settings, tools, events and errors.

A provider (`get_provider`) has `fixed_tools`, `tool_prefix` and `await open(system, tools,
settings)`, which returns a Conversation:

    async for event in conversation.send(content):   # step, text, call, usage, turn_end
        if event.type == "call":
            ...run the tool, then:  await conversation.result(event.id, text, is_error)
    conversation.set_tools(tools)                    # ignored when fixed_tools
    conversation.trim = some_function                # ignored when fixed_tools
    await conversation.close()                       # at any moment; ends the running stream

With the HTTP wires and the scripted model, `step` comes before the model call goes out; the
call goes out when the stream is read on, and uses the tools set by then. (The CLI provider
tells of a call that has already begun.)

`result` may be called in any order and while other calls are still open; the next model call
starts when every call of the step has its result. A turn always ends with one `turn_end`,
unless the conversation is closed first.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar, Protocol


@dataclass(frozen=True)
class Settings:
    """What a run hands to `open`.

    `model` is a model name or a full id ("anthropic:…"); None means the model that
    `get_provider` was given. `tools_off` is set by StepConversation for a call in which the
    model may not use a tool; a caller of `open` leaves it False.
    """

    run_id: str = ""
    model: str | None = None
    effort: str | None = None
    tools_off: bool = False


@dataclass(frozen=True)
class ToolSpec:
    """The part of a tool that a model sees. `read_only` is true when it changes nothing."""

    name: str
    description: str
    input_schema: dict
    read_only: bool = False


def tool_specs(tools) -> list[ToolSpec]:
    """Takes ToolSpec objects, registry tools (with `changes`) or plain mappings."""
    specs = []
    for tool in tools or ():
        if isinstance(tool, ToolSpec):
            specs.append(tool)
            continue
        if isinstance(tool, Mapping):
            get = tool.get
        else:
            def get(key, default=None, tool=tool):
                return getattr(tool, key, default)
        if not get("name"):
            raise ValueError(f"a tool without a name: {tool!r}")
        read_only = get("read_only")
        if read_only is None:
            read_only = not get("changes", True)
        specs.append(ToolSpec(
            name=get("name"),
            description=get("description") or "",
            input_schema=get("input_schema") or {"type": "object", "properties": {}},
            read_only=bool(read_only),
        ))
    names = [spec.name for spec in specs]
    if len(names) != len(set(names)):
        raise ValueError(f"two tools share a name: {sorted({n for n in names if names.count(n) > 1})}")
    return specs


# ---- events of a Conversation ------------------------------------------------------------------

@dataclass(frozen=True)
class Step:
    """A model call begins."""

    type: ClassVar[str] = "step"


@dataclass(frozen=True)
class Text:
    delta: str
    type: ClassVar[str] = "text"


@dataclass(frozen=True)
class Call:
    """The model wants a tool run; answer with `conversation.result(id, …)`."""

    id: str
    name: str
    args: dict
    type: ClassVar[str] = "call"


@dataclass(frozen=True)
class Usage:
    """Tokens of one model call. `input_tokens` leaves out what was read from the cache."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    type: ClassVar[str] = "usage"


@dataclass(frozen=True)
class TurnEnd:
    """`reason` is "end", "limit" (cut off by a length limit) or "error".

    For "error", `code` is a short word (auth, rate_limit, overloaded, connection, timeout,
    refused, bad_request, …) and `detail` is a plain sentence without any key in it.
    `retry_after`: in how many seconds the service takes questions again, if it said so.
    """

    reason: str
    detail: str = ""
    code: str = ""
    retry_after: float | None = None
    type: ClassVar[str] = "turn_end"


# ---- events of one model call (`stream`), besides Text and Usage -------------------------------

@dataclass(frozen=True)
class ToolCall:
    """`args` is None when what the model wrote is not a JSON object; `raw` holds it then."""

    id: str
    name: str
    args: dict | None
    raw: str = ""
    type: ClassVar[str] = "tool_call"


@dataclass(frozen=True)
class End:
    """The last event of one model call.

    `stop` is "end", "tool_use", "limit" or "refused". `content` is the assistant message in the
    Anthropic block form, to be sent back unchanged on the next call. (The chat wire adds one
    block of its own, `reasoning_content`.)
    """

    stop: str
    content: list = field(default_factory=list)
    type: ClassVar[str] = "end"


class ModelError(Exception):
    """A model call or a model setting that failed. `message` is safe to show.

    `param` is the request field a service named when it refused the request, if it named one.
    """

    def __init__(self, code: str, message: str, *, retryable: bool = False,
                 retry_after: float | None = None, param: str = ""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.retry_after = retry_after
        self.param = param


def parse_args(raw: str) -> dict | None:
    """The arguments of a tool call: an object, or None if the model wrote something else."""
    if not raw or not raw.strip():
        return {}
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


# ---- what the providers look like --------------------------------------------------------------

class Caller(Protocol):
    """One model call at a time: what StepConversation builds a Conversation on."""

    def stream(self, system: str, messages: list[dict], tools: list[ToolSpec],
               settings: Settings) -> AsyncIterator[Any]:
        """Yields Text, ToolCall, Usage and then one End; raises ModelError."""


class Conversation(Protocol):
    trim: Callable[[list[dict]], list[dict] | None] | None

    def send(self, content: str | list[dict]) -> AsyncIterator[Any]: ...

    async def result(self, call_id: str, text: str, is_error: bool = False) -> None: ...

    def set_tools(self, tools) -> None: ...

    async def close(self) -> None: ...


class Provider(Protocol):
    fixed_tools: bool
    tool_prefix: str

    async def open(self, system: str, tools, settings: Settings) -> Conversation: ...
