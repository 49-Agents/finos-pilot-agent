"""StepConversation: a Conversation over a model that answers one call at a time.

It keeps the message list (content blocks in the Anthropic form), waits for the results of all
calls of a step, and makes the next model call. The two HTTP wires and the scripted model run
under it.

`step` reaches the reader before the model call goes out. The call goes out when the reader asks
for the next event, so a reader that waits in between holds it back.

One rule needs care. A model that thinks signs its thinking to everything before it: system
text, tool list and earlier messages. If `set_tools` or `trim` changes any of that, the thinking
that followed the change would be refused by the API. So it is taken out, from the first changed
message on, and stays out. Each such change also loses the prompt cache from that point, so a
caller should change tools and old messages rarely and in large steps.
"""

from __future__ import annotations

import asyncio
import copy
import logging
from dataclasses import replace

from .types import Call, Caller, ModelError, Settings, Step, TurnEnd, tool_specs

log = logging.getLogger("server.model")

_DONE = object()
_BAD_ARGS = ("The arguments were not a JSON object, so nothing was run. "
             "Call the tool again with a valid JSON object.")
# Steps in a row in which every call was unreadable before the turn gives up.
_BAD_STEPS_ALLOWED = 3
_THINKING = ("thinking", "redacted_thinking")


class _TurnStream:
    """The events of one turn. Reading may be cancelled and taken up again."""

    def __init__(self, queue: asyncio.Queue):
        self._queue = queue
        self._held: asyncio.Event | None = None  # the model call behind the latest `step`
        self._over = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._over:
            raise StopAsyncIteration
        if self._held is not None:
            self._held.set()  # the reader is back for more: the call may go out
            self._held = None
        event = await self._queue.get()
        if event is _DONE:
            self._over = True
            raise StopAsyncIteration
        if isinstance(event, asyncio.Event):  # a step, with the gate its call waits behind
            self._held = event
            return Step()
        return event


class StepConversation:
    def __init__(self, caller: Caller, system: str, tools, settings: Settings, *,
                 fixed_tools: bool = False):
        self._caller = caller
        self._system = system
        self._tools = tool_specs(tools)
        self._tools_off = False
        self._settings = settings
        self._fixed_tools = fixed_tools
        self.trim = None
        self._messages: list[dict] = []
        self._sent: tuple | None = None          # (tools, messages) of the latest model call
        self._open: dict[str, dict | None] = {}  # call id -> its result block, once given
        self._all_in = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._queue: asyncio.Queue | None = None
        self._closed = False

    @property
    def messages(self) -> list[dict]:
        """A copy of the history as it would be sent."""
        return copy.deepcopy(self._messages)

    def send(self, content: str | list[dict]):
        """Adds a user message and returns the stream of events of the turn it starts."""
        if self._closed:
            raise RuntimeError("the conversation is closed")
        if self._task is not None and not self._task.done():
            raise RuntimeError("a turn is already running")
        self._messages.append({"role": "user", "content": _blocks(content)})
        self._queue = asyncio.Queue()
        self._task = asyncio.get_running_loop().create_task(self._turn(self._queue))
        return _TurnStream(self._queue)

    async def result(self, call_id: str, text: str, is_error: bool = False) -> None:
        if self._closed:
            return  # a tool that finished after Stop
        if call_id not in self._open:
            raise ValueError(f"no open call {call_id!r}")
        if self._open[call_id] is not None:
            raise ValueError(f"call {call_id!r} already has its result")
        self._open[call_id] = _result_block(call_id, text, is_error)
        self._check_all_in()

    def set_tools(self, tools) -> None:
        """Takes effect at the next model call to go out, which includes one that `step` has
        announced and the reader has not let go yet. An empty list: that call may use no tool."""
        if self._fixed_tools:
            return
        specs = tool_specs(tools)
        self._tools_off = not specs
        if specs:
            self._tools = specs

    async def close(self) -> None:
        """Ends the running turn at once and frees the connection. Safe to call again."""
        if self._closed:
            return
        self._closed = True
        task, queue = self._task, self._queue
        if task is not None and not task.done():
            task.cancel()
            await asyncio.wait([task])
        if queue is not None:
            while not queue.empty():
                queue.get_nowait()
            queue.put_nowait(_DONE)
        self._open = {}
        aclose = getattr(self._caller, "aclose", None)
        if aclose is not None:
            await aclose()

    # ---- the turn ------------------------------------------------------------------------------

    async def _turn(self, queue: asyncio.Queue) -> None:
        bad_steps = 0
        try:
            while True:
                go = asyncio.Event()
                queue.put_nowait(go)  # reaches the reader as `step`
                await go.wait()
                messages = self._prepare()  # only now: the reader may have changed the tools
                settings = replace(self._settings, tools_off=self._tools_off)
                calls, end = [], None
                async for event in self._caller.stream(self._system, messages,
                                                       list(self._tools), settings):
                    if event.type == "tool_call":
                        calls.append(event)
                    elif event.type == "end":
                        end = event
                    else:
                        queue.put_nowait(event)
                if end is None:
                    raise ModelError("protocol", "The model's answer had no end.")

                if end.stop == "tool_use" and calls:
                    bad_steps = bad_steps + 1 if all(c.args is None for c in calls) else 0
                    if bad_steps >= _BAD_STEPS_ALLOWED:
                        raise ModelError("bad_tool_call",
                                         "The model kept writing tool calls that cannot be read.")
                    self._messages.append({"role": "assistant", "content": end.content})
                    results = await self._collect(calls, queue)
                    self._messages.append({"role": "user", "content": results})
                    continue

                self._keep(end.content, end.stop)
                queue.put_nowait(_turn_end(end.stop))
                return
        except ModelError as error:
            log.warning("model call failed (%s): %s", error.code, error.message)
            queue.put_nowait(TurnEnd("error", error.message, error.code, error.retry_after))
        except Exception as error:  # the reader of the stream must always get an end
            log.exception("model turn failed")
            queue.put_nowait(TurnEnd("error", f"The model step failed ({type(error).__name__}).",
                                     "internal"))
        finally:
            queue.put_nowait(_DONE)

    def _prepare(self) -> list[dict]:
        """Applies `trim`, drops thinking that no longer fits, and returns what to send."""
        if self.trim is not None and not self._fixed_tools:
            draft = copy.deepcopy(self._messages)
            trimmed = self.trim(draft)
            self._messages = draft if trimmed is None else list(trimmed)
        if self._sent is not None:
            tools, messages = self._sent
            changed_at = 0 if tools != self._tools else _first_change(messages, self._messages)
            if changed_at is not None:
                self._messages = _without_thinking(self._messages, changed_at)
        self._sent = (copy.deepcopy(self._tools), copy.deepcopy(self._messages))
        return copy.deepcopy(self._messages)

    async def _collect(self, calls, queue: asyncio.Queue) -> list[dict]:
        """Hands out the calls of a step and waits until each has its result."""
        self._open = {call.id: None for call in calls}
        self._all_in = asyncio.Event()
        for call in calls:
            if call.args is None:
                self._open[call.id] = _result_block(call.id, _BAD_ARGS, True)
            else:
                queue.put_nowait(Call(call.id, call.name, call.args))
        self._check_all_in()
        await self._all_in.wait()
        results, self._open = self._open, {}
        return [results[call.id] for call in calls]  # in the order of the calls

    def _check_all_in(self) -> None:
        if all(block is not None for block in self._open.values()):
            self._all_in.set()

    def _keep(self, content: list[dict], stop: str) -> None:
        """Keeps a final answer in the history, without what may not be sent back."""
        if stop == "refused":
            return
        blocks = [block for block in content if block.get("type") != "tool_use"]  # never run
        if stop == "limit":  # thinking may be cut off before its signature
            blocks = [block for block in blocks if block.get("type") not in _THINKING]
        if any(block.get("type") not in _THINKING for block in blocks):
            self._messages.append({"role": "assistant", "content": blocks})


def _blocks(content) -> list[dict]:
    if isinstance(content, str):
        content = [{"type": "text", "text": content}] if content.strip() else []
    if not isinstance(content, list) or not content:
        raise ValueError("a message needs text or content blocks")
    return copy.deepcopy(content)


def _result_block(call_id: str, text: str, is_error: bool) -> dict:
    block = {"type": "tool_result", "tool_use_id": call_id,
             "content": text or ("The tool failed without a message." if is_error else "(no output)")}
    if is_error:
        block["is_error"] = True
    return block


def _turn_end(stop: str) -> TurnEnd:
    if stop == "limit":
        return TurnEnd("limit", "The answer was cut off at the model's length limit.")
    if stop == "refused":
        return TurnEnd("error", "The model declined to answer this request.", "refused")
    return TurnEnd("end")


def _first_change(before: list[dict], now: list[dict]) -> int | None:
    """The index of the first earlier message that is different or gone, or None."""
    for index, (old, new) in enumerate(zip(before, now)):
        if old != new:
            return index
    return len(now) if len(now) < len(before) else None


def _without_thinking(messages: list[dict], start: int) -> list[dict]:
    kept = messages[:start]
    for message in messages[start:]:
        if message.get("role") == "assistant" and isinstance(message.get("content"), list):
            content = [b for b in message["content"] if b.get("type") not in _THINKING]
            if not content:
                continue
            message = {**message, "content": content}
        kept.append(message)
    return kept
