"""Runs: one question, one task on the server, watched by whatever stream is open.

A run owns the work on a question: its state, its numbered events and its answer. A stream (one open response
of `POST /v1/query`) only shows it. A function call ends a stream and the result opens the next one; a page
change or a reload cuts a stream and a later request picks the run up again. Nothing in here knows what
answers the question: the brain gets a context and works through it, with as many model calls, processes and
tools at once as it likes. The rules are those of docs/contracts/agent-server.md, sections 4, 5 and 10.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
import time
import uuid
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cached_property
from typing import TYPE_CHECKING, Any

from server import wire
from server.config import BLOCK_GAP, PACE_CHARS, PACE_LEAST, PACE_MOST, Limits
from server.identity import NotAllowed

if TYPE_CHECKING:
    from server.data import ChatData

log = logging.getLogger("agent.runs")
query_log = logging.getLogger("uvicorn.error")  # the server shows its INFO lines, those of ours only from WARNING

ENDED = {"asked", "done", "stopped", "failed", "expired"}
# What the page sees (`screenState` `run`) for each state of a run.
PAGE_STATE = {
    "running": "running",
    "waiting": "running",
    "done": "done",
    "asked": "done",
    "stopped": "stopped",
    "failed": "failed",
    "expired": "failed",
}
IDLE_LABEL = {"running": "Thinking", "done": "Done", "stopped": "Stopped", "failed": "Failed"}


# The line of the page's pill holds about 26 characters (screen-protocol.md, section 8, point 14).
PILL_CHARS = 23
PILL_HOLD = 2.0  # Seconds from the start of a step, so even a quick one can be read.
_LITTLE_WORDS = frozenset("a an and as at across by for from in into of on or over the to with".split())


def pill_label(row: str, *, ours: bool = True) -> str:
    """Fit a complete house label or mark a shortened model remark with an ellipsis."""
    words = re.sub(r"[“”„‟«»\"…]|\.{3}|(?<!\w)['‘’]|['‘’](?!\w)", " ", row).split()
    text = " ".join(words).rstrip(".")
    if len(text) <= PILL_CHARS:
        return text
    if ours:
        counted = re.match(r"^(Reading \d+ widgets?)\b", text)
        if counted:
            return counted.group(1)
        # These join the complete deed to a longer object or destination.
        shorter = re.split(r"\s+(?:with|of|on|to|against)\s+|\s*\(|:\s+", text, maxsplit=1)[0].rstrip(" ,:;")
        if len(shorter) <= PILL_CHARS and shorter != text:
            return shorter
        if " " in text:
            return text.split()[0]
    limit = PILL_CHARS - 1
    prefix = text[:limit]
    if len(text) > limit and not text[limit].isspace():
        prefix = prefix.rsplit(" ", 1)[0] if " " in prefix else prefix
    prefix = prefix.rstrip(" .,:;–-(")
    while " " in prefix and prefix.rsplit(" ", 1)[-1].lower() in _LITTLE_WORDS:
        prefix = prefix.rsplit(" ", 1)[0].rstrip(" .,:;–-(")
    return prefix + "…"


class RunEnded(asyncio.CancelledError):
    """The run is over. Raised in whatever still works for it, so that nothing goes on after Stop."""


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def now_text() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class _Chunk:
    data: bytes
    written: float
    size: int | None  # None for everything but text
    replay: bool
    replies: bool
    drop_on_stop: bool


class Stream:
    """One open response of `POST /v1/query`: the run writes, the route reads."""

    def __init__(
        self, *, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    ) -> None:
        self._clock, self._sleep = clock, sleep
        self._chunks: deque[_Chunk] = deque()
        self._changed = asyncio.Event()
        self._closed = False
        self._waiting = 0  # characters of text still in the queue, each piece counted up to PACE_MOST
        self._last: tuple[float, int] | None = None
        self._sent_reply = False
        self.replied = False
        self.pace_seconds = 0.0
        self.shows_text: Callable[[], bool] = lambda: False
        # What the page was sent in this stream. None until its first command, even if the map is empty.
        self.mapped: dict[str, dict[str, Any]] | None = None
        self.on_left: Callable[[Stream, bool], None] | None = None

    def write(self, event: wire.Event, *, replay: bool = False) -> None:
        if self._closed:
            return
        size = min(len(event.data["delta"]), PACE_MOST) if event.name == "copilotMessageChunk" else None
        cites = event.name == "copilotCitationCollection" or (
            event.name == "screenState" and event.data["kind"] == "cites"
        )
        self._chunks.append(_Chunk(event.encode(), self._clock(), size, replay, event.replies, size is not None or cites))
        self._waiting += size or 0
        self.replied |= event.replies
        self._changed.set()

    def hurry(self, *, stopped: bool = False) -> None:
        """A takeover drains the old stream. A Stop also withdraws the words and sources still in it."""
        self.pace_seconds = 0
        if stopped:
            self._chunks = deque(chunk for chunk in self._chunks if not chunk.drop_on_stop)
            self._waiting = 0
            self.replied = self._sent_reply or any(chunk.replies for chunk in self._chunks)
        self._changed.set()

    def close(self) -> None:
        self._closed = True
        # The run keeps its last stream. Once writes end it no longer needs a copy of the chat's dashboards.
        self.mapped = None
        self._changed.set()

    def _delay(self, chunk: _Chunk, now: float) -> float:
        if not self.pace_seconds or chunk.size is None or chunk.replay or self._last is None:
            return 0
        left_at, size = self._last
        if not size or chunk.written > left_at + BLOCK_GAP or not self.shows_text():
            return 0
        # Share the time up to the oldest waiting text's deadline. Everything behind it has at least as long.
        left = chunk.written + self.pace_seconds - left_at
        gap = min(max(size / PACE_CHARS, PACE_LEAST), left * size / (size + self._waiting))
        return left_at + gap - now

    async def _wait(self, seconds: float) -> None:
        # A Stop or takeover breaks the sleep. More text can bring the next piece forward, too.
        self._changed.clear()
        changed = asyncio.create_task(self._changed.wait())
        timer = asyncio.ensure_future(self._sleep(seconds))
        try:
            done, _ = await asyncio.wait((timer, changed), return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            changed.cancel()
            timer.cancel()

    async def read(self, keep_alive: float) -> AsyncIterator[bytes]:
        next_ping = self._clock() + keep_alive
        while self._chunks or not self._closed:
            now = self._clock()
            delay = next_ping - now
            if self._chunks:
                delay = self._delay(self._chunks[0], now)
                if delay <= 0:
                    chunk = self._chunks.popleft()
                    if chunk.size is not None:
                        self._last = now, chunk.size
                        self._waiting -= chunk.size
                    self._sent_reply |= chunk.replies
                    next_ping = now + keep_alive
                    yield chunk.data
                    continue
            if now >= next_ping:
                next_ping = now + keep_alive
                yield wire.KEEP_ALIVE
            else:
                await self._wait(min(delay, next_ping - now))

    def left(self, whole: bool) -> None:
        """The reader is gone: `whole` when it got everything, otherwise the stream was cut."""
        self._chunks.clear()
        self.close()
        if self.on_left is not None:
            self.on_left(self, whole)


@dataclass
class Step:
    n: int
    tool: str | None
    label: str
    where: str
    args_preview: str = ""
    result_preview: str = ""
    state: str = "started"
    ms: int | None = None
    began: float = field(default_factory=time.monotonic)
    model_words: bool = False

    def record(self) -> dict[str, Any]:
        return {key: getattr(self, key) for key in ("n", "tool", "label", "state", "ms", "where")}

    def event(self) -> dict[str, Any]:
        return self.record() | {"args_preview": self.args_preview, "result_preview": self.result_preview}


@dataclass
class Pending:
    """A function call that is out in the browser."""

    call: str
    n: int
    function: str
    input_arguments: dict[str, Any]
    changes: bool
    result: asyncio.Future[list[Any]]


class NoRoundTripLeft(Exception):
    """The browser was asked as often as one question may."""


class CallLost(Exception):
    """The page went away while a call that changes something was out. Nobody knows whether it happened."""


class Run:
    def __init__(
        self, chat: Chat, question: wire.Question, request: dict[str, Any], limits: Limits,
        shows_text: Callable[[Run], bool] = lambda run: False,
    ) -> None:
        self._shows_text = shows_text
        self.id = new_id("r")
        self.chat = chat
        self.user = chat.user
        self.question = question.text
        self.human_index = question.index
        self._human_number = question.number
        self.limits = limits
        self.request = request
        # Where the user was when they asked. Their app adds an artifact there, wherever the page has gone since.
        self.began_on = wire.open_place(request)
        # Results their app still holds from a run this server no longer knows (it was restarted).
        self.leftovers = wire.tool_messages(wire.messages_of(request), question.index)
        self.page_news, chat.page_news = chat.page_news, []

        self.state = "running"
        self.wait: str | None = None
        self.delivered = False
        self.created = self.updated = now_text()
        self.events: list[dict[str, Any]] = []
        self.plan: list[dict[str, Any]] = []
        self._plan_now: int | None = None
        self.steps: list[Step] = []
        self.sources: dict[str, dict[str, Any]] = {}
        self.answer = wire.Answer()
        self.usage = {"model_calls": 0, "input_tokens": 0, "output_tokens": 0}
        self.model: str | None = None  # the id of the model that answers
        self.work: list[dict[str, Any]] = []  # what the data engine worked out, see `Context.worked`
        self.typed_numbers: list[str] = []  # that the model wrote into SQL, and that stood in nothing it had read
        self.round_trips = 0
        self.asked = False
        self.cut_short = False  # the answer ends before its work does, so what is open in the plan stays open
        self.screen_off = False
        # Has the model written any of the answer yet? What `show` drew does not count. From then on nothing goes out
        # that makes their chat draw, except a call that has to go to the browser or the page.
        self.written = False
        self.cited: set[str] = set()  # the ids of the sources that the answer cites so far
        # Sends what the writer of the answer holds back. Called before anything that is not more of the answer's text.
        self.holds: Callable[[], None] | None = None
        # What the chat was given last: "row"; "answer"; "pause", where a cut made it draw an answer that goes on; or
        # "" for nothing that the next row or text belongs to.
        self.showing = ""
        # Since when their chat holds a part of the answer that it has not drawn yet (monotonic seconds).
        self.waiting_since: float | None = None

        # One thing at a time leaves for the browser or the page. A function call ends the stream, so a
        # screen command or a second call has to wait until the next one is open.
        self.outside = asyncio.Lock()
        self.stream: Stream | None = None
        self.pending: Pending | None = None
        # Called when a new stream takes over or the run ends: a screen command still out gets no answer.
        self.on_new_stream: Callable[[], None] | None = None

        self._loop = asyncio.get_running_loop()
        self._task: asyncio.Task[None] | None = None
        self._latest: Stream | None = None
        self._attached = asyncio.Event()
        self._changed = asyncio.Event()
        self._waits: list[str] = []
        self._cut = False
        self._alone_since: float | None = None
        self._alone_turns = 0
        self._alone_timer: asyncio.TimerHandle | None = None
        self._armed_until = float("-inf")
        self._held = ""
        # Rows for the chat that found no stream. The next one brings them.
        self._unseen: list[wire.Event] = []
        self._page_state: tuple[Any, ...] | None = None
        self._writing = False
        self._pill_step: Step | None = None
        self._pill_timer: asyncio.TimerHandle | None = None
        self._ending: wire.Event | None = None
        self._on_end: list[Callable[[], Any]] = []
        self._closing: set[asyncio.Task[Any]] = set()
        self._used_seconds = 0.0
        self._clock_since: float | None = None
        self._clock_timer: asyncio.TimerHandle | None = None
        self._first_row_timer: asyncio.TimerHandle | None = None

    # ---- the record ----

    @property
    def live(self) -> bool:
        return self.state not in ENDED

    @property
    def seq(self) -> int:
        return len(self.events)

    def emit(self, kind: str, data: dict[str, Any]) -> None:
        """Adds a numbered event to the record. What the chat shows goes through `show`."""
        self.events.append({"seq": self.seq + 1, "type": kind, "data": data})
        self.updated = now_text()
        self._changed.set()
        self._changed = asyncio.Event()

    async def watch(self, after: int, keep_alive: float) -> AsyncIterator[dict[str, Any] | None]:
        """The events from `after` + 1 on, until the run has ended. None now and then while nothing happens."""
        after = max(0, after)
        while True:
            changed = self._changed
            for event in self.events[after:]:
                after = event["seq"]
                yield event
            if after < self.seq:
                continue
            if not self.live:
                return
            try:
                await asyncio.wait_for(changed.wait(), keep_alive)
            except TimeoutError:
                yield None

    def summary(self) -> dict[str, Any]:
        pending = self.pending
        return {
            "run": self.id,
            "chat": self.chat.id,
            "user": self.user,
            "question": self.question,
            "human_index": self.human_index,
            "state": self.state,
            "wait": self.wait,
            "seq": self.seq,
            "step": self.usage["model_calls"],
            "step_cap": self.limits.model_turns,
            "created": self.created,
            "updated": self.updated,
            "delivered": self.delivered,
            "pending": pending and {"call": pending.call, "n": pending.n, "function": pending.function},
            "usage": self.usage,
        }

    def record(self) -> dict[str, Any]:
        return self.summary() | {
            "plan": self.plan,
            "steps": [step.record() for step in self.steps],
            "sources": list(self.sources.values()),
            "answer": self.answer.text,
            "model": self.model,
            "typed_numbers": self.typed_numbers,
        }

    # ---- work: used by the context ----

    def check_live(self) -> None:
        if not self.live:
            raise RunEnded

    def let_go(self) -> None:
        if self.holds is not None:
            self.holds()

    def show(self, event: wire.Event) -> None:
        """Sends an event to the chat. What finds no stream goes out with the next one."""
        self.check_live()
        if event.name not in {"copilotMessageChunk", "copilotCitationCollection"}:
            self.let_go()
        if event.name in wire.ANSWER_EVENTS:
            self.answer.add(event)
            self._writing = True
            self.show_state()
        if wire.shown_as(event):
            self.showing = "answer"
        elif event.name == "copilotStatusUpdate" and not event.data.get("hidden"):
            self.showing = "row"
        if self.stream is not None:
            self._write(self.stream, event)
        elif event.name not in wire.ANSWER_EVENTS and not event.data.get("hidden"):
            self._unseen.append(event)

    def cut(self, *, goes_on: bool = True) -> None:
        """Makes their chat draw what waits in it. Nothing happens when nothing does. When the text does not go on
        behind it, because the model works on, the run is back at its steps, for the chat and for the page."""
        if self.waiting_since is None:
            return
        self.show(wire.cut())
        self.showing = "pause" if goes_on else ""
        if not goes_on:
            self._writing = False
            self.show_state()

    def start_step(self, label: str, tool: str | None, where: str, args_preview: str = "", *, model_words: bool = False) -> Step:
        self.check_live()
        step = Step(len(self.steps) + 1, tool, label, where, args_preview, model_words=model_words)
        self.steps.append(step)
        if tool != "plan":
            self._pill_step = step
            if self._pill_timer is not None:
                self._pill_timer.cancel()
                self._pill_timer = None
        self._writing = False
        self.emit("step", step.event())
        self.show_state()
        return step

    def finish_step(self, step: Step, ok: bool, result_preview: str = "") -> None:
        if step.state != "started":
            return
        step.state = "done" if ok else "failed"
        step.ms = round((time.monotonic() - step.began) * 1000)
        step.result_preview = result_preview
        self.emit("step", step.event())
        if step is self._pill_step:
            remaining = step.began + PILL_HOLD - time.monotonic()
            if remaining > 0:
                self._pill_timer = self._loop.call_later(remaining, self.show_state)
            else:
                self.show_state()

    def set_plan(self, items: list[dict[str, Any]], *, now: int | None = None) -> None:
        self.check_live()
        self.plan, self._plan_now = items, now
        self.emit("plan", {"items": items})
        self.show_state()

    def show_state(self, *, moved: bool = False) -> None:
        """Report changes and always close with the run state, even after replaying an ended answer."""
        if self.stream is None:
            return
        state = PAGE_STATE[self.state]
        label = IDLE_LABEL[state]
        if state == "running" and self._writing:
            label = "Writing the answer"
        elif state == "running" and (current := self._pill_step) is not None:
            if current.state == "started" or time.monotonic() < current.began + PILL_HOLD:
                label = pill_label(current.label, ours=not current.model_words)
        step, of = len(self.steps), None
        if self.plan:
            of = len(self.plan)
            finished = sum(item["state"] in {"done", "skipped"} for item in self.plan)
            step = min(finished + (state == "running"), of)
            # A later skipped step counts towards completion, but cannot advance an explicit `now`.
            if state == "running" and self._plan_now is not None:
                step = self._plan_now
        told = (self.stream, state, label, step, of)
        if moved or not self.live or told != self._page_state:
            self._page_state = told
            data = {"state": state, "label": label, "step": step, "of": of}
            if moved:
                data["moved"] = True
            self.stream.write(wire.screen_state(self.id, "run", data))

    async def model_turn(self) -> None:
        """A model call begins. Without a page the run gets one more, then it waits."""
        await self.may_go_on(turn=True)
        self.usage["model_calls"] += 1

    async def may_go_on(self, *, turn: bool = False) -> None:
        self.check_live()
        if self._alone_since is None:
            return
        too_long = time.monotonic() - self._alone_since > self.limits.alone_seconds
        if too_long or (turn and self._alone_turns >= self.limits.alone_turns):
            await self.page()
        elif turn:
            self._alone_turns += 1

    async def page(self) -> Stream:
        """The open stream; waits for one when there is none."""
        while self.stream is None:
            self.check_live()
            await self.wait_for("page", self._attached.wait())
        return self.stream

    async def wait_for[T](self, kind: str, awaitable: Awaitable[T], seconds: float | None = None) -> T:
        """Waits for something outside the server. Without `seconds` the run expires when nothing comes."""
        with self._waiting(kind):
            try:
                async with asyncio.timeout(self.limits.wait_seconds if seconds is None else seconds):
                    return await awaitable
            except TimeoutError:
                if seconds is not None:
                    raise
        self.end("expired", f"no_{kind}", "Nobody was there to go on with, so I stopped. Ask again to continue.")
        raise RunEnded

    async def call_browser(self, function: str, input_arguments: dict[str, Any], *, changes: bool) -> list[Any]:
        """One round trip: the call ends the stream, the result comes with their next request."""
        async with self.outside:
            # Counted here and not before the wait, because several calls may stand in line.
            if self.round_trips >= self.limits.round_trips:
                raise NoRoundTripLeft
            await self.page()
            self.round_trips += 1
            self.pending = Pending(
                new_id("b"), self.round_trips, function, input_arguments, changes, self._loop.create_future()
            )
            self._send_call(self.pending)
            try:
                return await self.wait_for("browser", self.pending.result)
            finally:
                self.pending = None

    def _send_call(self, pending: Pending) -> None:
        extra_state = {"run": self.id, "call": pending.call, "n": pending.n}
        self._write(self.stream, wire.function_call(pending.function, pending.input_arguments, extra_state))
        self._close_stream()

    def on_end(self, callback: Callable[[], Any]) -> None:
        """Calls (and awaits, if it is asynchronous) `callback` once the run is over, however it ended."""
        if self.live:
            self._on_end.append(callback)
        else:
            self._run_callback(callback)

    @property
    def seconds_left(self) -> float:
        """Of the time a run has with a stream open."""
        running = time.monotonic() - self._clock_since if self._clock_since is not None else 0.0
        return max(0.0, self.limits.run_seconds - self._used_seconds - running)

    # ---- streams ----

    def begin(self, answer: Callable[[Run], Awaitable[None]], stream: Stream) -> None:
        self.emit("state", {"state": self.state, "wait": None})
        self._open(stream)
        options = self.request.get("workspace_options")
        rows = not isinstance(options, dict) or options.get("show-steps", True)
        if rows and self.limits.first_row_seconds > 0:
            self._first_row_timer = self._loop.call_later(self.limits.first_row_seconds, self._say_something)
        self._task = self._loop.create_task(self._work(answer), name=self.id)

    def _say_something(self) -> None:
        """The chat has shown nothing since the question: a row, and no step, because nothing was done yet."""
        self.show(wire.row(IDLE_LABEL["running"]))

    def join(self, stream: Stream, request: dict[str, Any], *, resumed: bool) -> None:
        """A further request of the same question: its stream takes over from the one before."""
        cut = resumed or self._cut or self.stream is not None
        self._armed_until = float("-inf")
        if self.stream is not None:
            self.stream.hurry()
            self.show_state(moved=True)
            self._write_farewell(self.stream, "This answer goes on in another tab.")
            self._close_stream()
        if self.on_new_stream is not None:
            self.on_new_stream()
        if self.live:
            # Only the first request of a question names the time zone and the links.
            self.request = {key: self.request[key] for key in ("timezone", "urls") if key in self.request} | request
        messages = wire.messages_of(request)
        asked_at = wire.last_question(messages).index
        self._open(stream)
        if cut:
            stream.write(wire.row(self._picked_up()))
            self._resend(stream, wire.held_answer(messages, asked_at))
        else:
            self._resend(stream, self._held)
        if not self.live:
            self._finish_stream()
        elif self.pending is not None:
            self._settle(self.pending, wire.tool_messages(messages, asked_at))

    def _settle(self, pending: Pending, results: list[wire.ToolMessage]) -> None:
        """Hands the browser's result to the call that waits, or sends a lost call out again."""
        for result in results:
            if result.run == self.id and result.call == pending.call:
                if not pending.result.done():
                    pending.result.set_result(result.data)
                return
        if pending.changes:
            if not pending.result.done():
                pending.result.set_exception(CallLost())
        else:
            self._send_call(pending)

    def _picked_up(self) -> str:
        done = sum(step.state == "done" for step in self.steps)
        return "Picked up again" + (f", {done} step{'s' if done != 1 else ''} done" if done else "")

    def _resend(self, stream: Stream, held: str) -> None:
        """What the chat has not got yet: the rows that found no stream, then the answer after `held`."""
        for event in (*self._unseen, *self.answer.missing(held)):
            self._write(stream, event, replay=True)
        self._unseen.clear()

    def _open(self, stream: Stream) -> None:
        stream.on_left = self._left
        stream.pace_seconds = self.limits.pace_seconds
        stream.shows_text = lambda: self._shows_text(self)
        self.stream = self._latest = stream
        self.waiting_since = None
        self._cut = False
        self._alone_since = None
        if self._alone_timer is not None:
            self._alone_timer.cancel()
            self._alone_timer = None
        self._attached.set()
        if self.live:
            self._clock_start()
        self.show_state()

    def _write(self, stream: Stream, event: wire.Event, *, replay: bool = False) -> None:
        stream.write(event, replay=replay)
        if event.name in {"copilotStatusUpdate", "copilotFunctionCall"}:
            self.waiting_since = None
            self._drop_first_row()
        elif wire.shown_as(event).strip():
            self.waiting_since = self.waiting_since or time.monotonic()
            self._drop_first_row()
        if event.name == "copilotCitationCollection" and (places := wire.cites(self.answer.events)):
            stream.write(wire.screen_state(self.id, "cites", places))

    def _close_stream(self) -> None:
        """The server is done with this response."""
        self._held = "".join(map(wire.shown_as, self.answer.events))
        self.stream.close()
        self._let_go()

    def _drop_first_row(self) -> None:
        if self._first_row_timer is not None:
            self._first_row_timer.cancel()
            self._first_row_timer = None

    def _let_go(self) -> None:
        self._drop_first_row()
        self.stream = None
        self._attached.clear()
        self._clock_stop()

    def _left(self, stream: Stream, whole: bool) -> None:
        if stream is not self._latest:
            return
        if self.stream is stream:
            self._let_go()
        if whole:
            self.delivered = self.delivered or not self.live
            return
        self._cut = True
        if self.live:
            # A reload and their Stop button look the same from here.
            self._alone_since = time.monotonic()
            self._alone_turns = 0
            if not self.chat.page_known():
                self._alone_timer = self._loop.call_later(self.limits.no_page_seconds, self._nobody_there)

    def _nobody_there(self) -> None:
        """The stream broke and no page was known. One that said hello since then may pick the run up."""
        if not self.chat.page_known():
            self.end("stopped", "stream_cut")

    # ---- re-attach ----

    def arm(self) -> None:
        """The next request with this question belongs to this run."""
        self._armed_until = time.monotonic() + self.limits.resume_seconds

    def armed_for(self, question: str) -> bool:
        return time.monotonic() < self._armed_until and question == self.question

    def answers(self, question: wire.Question) -> bool:
        """Is it the run of this very message, not only of the same words?"""
        return (question.number, question.text) == (self._human_number, self.question)

    # ---- the end ----

    async def _work(self, answer: Callable[[Run], Awaitable[None]]) -> None:
        try:
            await answer(self)
        except asyncio.CancelledError:
            self.end("stopped", "cancelled")
            raise
        except Exception:
            log.exception("run %s failed", self.id)
            self.end("failed", "internal", "Something went wrong on my side. Ask again to retry.")
            return
        if self.asked:
            self.end("asked", "question")
        elif any(event.replies for event in self.answer.events):
            self.end("done", "answered")
        else:
            self.end("failed", "empty", "I did not come to an answer. Ask again to retry.")

    def end(self, state: str, reason: str, message: str = "") -> None:
        """Ends the run now. The first end counts; later ones change nothing."""
        if not self.live:
            return
        self.let_go()
        well = state in {"done", "asked"}
        for step in self.steps:
            self.finish_step(step, well, "" if well else reason)
        if state == "done" and not self.cut_short and any(item["state"] in {"todo", "doing"} for item in self.plan):
            # The model says once what it will do, and not again that it did it.
            self.plan = [item | {"state": "skipped" if item["state"] == "skipped" else "done"} for item in self.plan]
            self.emit("plan", {"items": self.plan})
        if self._pill_timer is not None:
            self._pill_timer.cancel()
        self.state, self.wait = state, None
        # Nobody waits for the rest of an answer the user stopped, so a reload does not bring it back.
        self.delivered = state == "stopped"
        self.emit("state", {"state": state, "wait": None})
        self.emit("end", {"state": state, "reason": reason})
        if message:
            self._ending = wire.row(message, "ERROR")
        if self._alone_timer is not None:
            self._alone_timer.cancel()
        if self.stream is not None:
            self._finish_stream()
        elif state == "stopped" and self._latest is not None:
            # A function call can already have closed a stream that is still draining.
            self._latest.hurry(stopped=True)
        self._attached.set()
        if self.pending is not None and not self.pending.result.done():
            self.pending.result.set_exception(RunEnded())
        if self.on_new_stream is not None:
            self.on_new_stream()
        if self._task is not None and self._task is not asyncio.current_task():
            self._task.cancel()
        self.request = {}
        self.leftovers = []
        for callback in self._on_end:
            self._run_callback(callback)
        self._on_end.clear()
        self.chat.touch()

    def _finish_stream(self) -> None:
        """The last events of an ended run."""
        if self.state == "stopped":
            self.stream.hurry(stopped=True)
        self.show_state()
        if self._ending is not None:
            self.stream.write(self._ending)
        self._write_farewell(self.stream, "Stopped." if self.state == "stopped" else "The answer above is complete.")
        self._close_stream()

    @staticmethod
    def _write_farewell(stream: Stream, message: str) -> None:
        """Their app shows an error for a response that held nothing to read."""
        if not stream.replied:
            stream.write(wire.text(message))

    def _run_callback(self, callback: Callable[[], Any]) -> None:
        async def call() -> None:
            try:
                result = callback()
                if inspect.isawaitable(result):
                    await result
            except Exception:
                log.exception("a callback at the end of run %s failed", self.id)

        task = self._loop.create_task(call())
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)

    async def closed(self) -> None:
        """Waits a moment for everything that worked for an ended run to stop."""
        if tasks := [task for task in (self._task, *self._closing) if task is not None]:
            await asyncio.wait(tasks, timeout=2)

    # ---- state and clock ----

    @contextmanager
    def _waiting(self, kind: str) -> Iterator[None]:
        self._waits.append(kind)
        self._set_wait()
        try:
            yield
        finally:
            self._waits.remove(kind)
            self._set_wait()

    def _set_wait(self) -> None:
        if not self.live:
            return
        wait = self._waits[-1] if self._waits else None
        if wait != self.wait:
            self.wait = wait
            self.state = "waiting" if wait else "running"
            self.emit("state", {"state": self.state, "wait": wait})

    def _clock_start(self) -> None:
        self._clock_stop()
        self._clock_since = time.monotonic()
        # The brain sees the time run out and can still write an ending. This is for one that does not.
        self._clock_timer = self._loop.call_later(
            self.seconds_left + self.limits.overrun_seconds,
            self.end,
            "failed",
            "time",
            f"This took more than {self.limits.run_seconds / 60:.0f} minutes, so I stopped. "
            "Ask me to go on, or ask for a smaller part.",
        )

    def _clock_stop(self) -> None:
        if self._clock_since is not None:
            self._used_seconds += time.monotonic() - self._clock_since
            self._clock_since = None
        if self._clock_timer is not None:
            self._clock_timer.cancel()
            self._clock_timer = None


class Chat:
    """What the server keeps of one chat of one user: its runs, its sources and its tables."""

    def __init__(self, user: str, chat_id: str, limits: Limits, page_known: Callable[[], bool]) -> None:
        self.user = user
        self.id = chat_id
        self.limits = limits
        self.page_known = page_known
        self.runs: list[Run] = []  # newest first
        # Every dashboard seen so far, by id, in the shape of `screenState` `map`.
        self.dashboards: dict[str, dict[str, Any]] = {}
        # The id of a model the user chose, and which is no longer offered, when they were told so.
        self.missed_model: str | None = None
        # What the page told since the last question (`tour_ended`), for the model at the next one.
        self.page_news: list[dict[str, Any]] = []
        self.used = time.monotonic()
        # When requests came, and what each asked for.
        self._arrivals: deque[tuple[float, int]] = deque()

    @cached_property
    def data(self) -> ChatData:
        """The tables, texts and sources of the chat, made at first use and gone with the chat."""
        from server.data import ChatData

        return ChatData(self.id)

    @property
    def busy(self) -> bool:
        return any(run.live for run in self.runs)

    def touch(self) -> None:
        self.used = time.monotonic()

    def overrun(self, asked: int) -> bool:
        """Counts a request, with `wire.asked_for` of it. True when their app sends the same one round and
        round; many different ones are a run at work."""
        self.touch()
        self._arrivals.append((self.used, asked))
        while self.used - self._arrivals[0][0] > self.limits.burst_seconds:
            self._arrivals.popleft()
        return sum(earlier == asked for _, earlier in self._arrivals) > self.limits.burst


class UnknownRun(Exception):
    pass


def _loggable(value: Any) -> str:
    """A name that came with a request, for the log: nothing in it can look like another line."""
    return re.sub(r"[^\w.:-]", "?", str(value or "none")[:80], flags=re.ASCII)


class Runs:
    """All chats and runs of this process, and the rule which request belongs to which run."""

    def __init__(
        self,
        limits: Limits,
        answer: Callable[[Run], Awaitable[None]],
        page_known: Callable[[str], bool] = lambda user: False,
        shows_text: Callable[[Run], bool] = lambda run: False,
    ) -> None:
        self._limits = limits
        self._answer = answer
        self._page_known = page_known
        self._shows_text = shows_text
        self._chats: dict[str, Chat] = {}
        # Who used a chat id first, in the order of last use. It outlives the chat, because files may be kept
        # by chat id as well.
        self._owners: dict[str, str] = {}
        self._by_id: dict[str, Run] = {}

    def chat(self, user: str, chat_id: str) -> Chat:
        """The chat with that id, made at its first use. It stays with the user who used it first."""
        self._check_owner(user, chat_id)
        self._owners.pop(chat_id, None)
        self._owners[chat_id] = user
        if len(self._owners) > self._limits.owners:
            del self._owners[next(iter(self._owners))]
        chat = self._chats.get(chat_id)
        if chat is None:
            chat = self._chats[chat_id] = Chat(user, chat_id, self._limits, lambda: self._page_known(user))
        chat.touch()
        self._make_room(chat)
        return chat

    def _make_room(self, newest: Chat) -> None:
        """Keeps the chats of a user and those of all within their numbers. What was not used for longest goes.

        Users pay for their own chats: above their number even one that is at work has to go. Above the number
        of all only chats at rest go, so nobody's answer ends because of somebody else.
        """
        others = sorted((chat for chat in self._chats.values() if chat is not newest), key=lambda chat: chat.used)
        own = sorted((chat for chat in others if chat.user == newest.user), key=lambda chat: chat.busy)
        for chat in own[: max(0, len(own) + 1 - self._limits.chats_per_user)]:
            most = self._limits.chats_per_user
            message = f"More than {most} of your chats were in use at once, so I stopped this one. Ask again to go on."
            self._forget(chat.id, "too_many_chats", message)
        resting = [chat for chat in others if chat.id in self._chats and not chat.busy]
        for chat in resting[: max(0, len(self._chats) - self._limits.chats)]:
            self._forget(chat.id)

    def accept(self, user: str, chat_id: str, body: dict[str, Any]) -> Stream:
        """Starts, continues or picks up a run for one request, and returns the stream to answer it with. An answer
        starts only for a question the user has just asked, or sends again after its answer came through: the table
        of agent-server.md, section 5."""
        messages = wire.messages_of(body)
        question = wire.last_question(messages)
        chat = self.chat(user, chat_id)
        stream = Stream()
        result = next(iter(wire.tool_messages(messages, len(messages) - 2)), None)

        def decided(what: str) -> Stream:
            last = _loggable(messages[-1].get("role")) + (f" for run {_loggable(result.run)}" if result else "")
            query_log.info("query in chat %s, last message %s, question at %d: %s", _loggable(chat_id), last, question.index, what)
            return stream

        if chat.overrun(wire.asked_for(messages)):
            self._refuse(chat, stream)
            return decided("refused, the same request came too often")

        def goes_on(run: Run, *, whole: bool = False) -> Stream:
            """`whole`: the chat holds everything that went out before the call."""
            armed = run.armed_for(question.text)
            run.join(stream, body, resumed=armed or not whole)
            return decided(f"{'re-attached' if armed else 'joined'} {run.id} ({run.state})")

        run = self._by_id.get((result and result.run) or "")
        if run is not None and run.user == user:
            # Also one that ended while its call was out. Starting the question again would go round and round with
            # a brain that fails each time.
            return goes_on(run, whole=True)
        if (run := next((run for run in chat.runs if run.armed_for(question.text)), None)) is not None:
            return goes_on(run)
        run = next((run for run in chat.runs if run.answers(question)), None)
        if run is not None and (result or not (run.live or run.delivered)):
            return goes_on(run)
        if result and chat.runs:
            stream.write(wire.row("That belongs to an earlier question, which I no longer hold. Ask it again.", "ERROR"))
            stream.close()
            return decided("refused, a result for a question that is no longer held")
        # A result comes here only when no run of the chat is held (the server was restarted): it is in the messages.
        run = self._start(chat, question, body, stream)
        return decided(f"new run {run.id}")

    def _start(self, chat: Chat, question: wire.Question, body: dict[str, Any], stream: Stream) -> Run:
        for older in chat.runs:
            older.end("stopped", "new_question")
        run = Run(chat, question, body, self._limits, self._shows_text)
        chat.runs.insert(0, run)
        self._by_id[run.id] = run
        for old in chat.runs[self._limits.runs_per_chat :]:
            del self._by_id[old.id]
        del chat.runs[self._limits.runs_per_chat :]
        run.begin(self._answer, stream)
        return run

    def _refuse(self, chat: Chat, stream: Stream) -> None:
        """Breaks the request loop of their v0.1.0: an error row and no function call."""
        message = (
            f"The workspace sent the same request more than {self._limits.burst} times in "
            f"{self._limits.burst_seconds:.0f} seconds, so I stopped. Wait a moment and ask again."
        )
        log.warning("a chat sent the same request more than %s times", self._limits.burst)
        for run in chat.runs:
            run.end("failed", "request_loop", message)
        if chat.runs:
            state = {"state": "failed", "label": IDLE_LABEL["failed"], "step": 0, "of": None}
            stream.write(wire.screen_state(chat.runs[0].id, "run", state))
        stream.write(wire.row(message, "ERROR"))
        stream.close()

    # ---- for the routes ----

    def get(self, user: str, run_id: str) -> Run:
        run = self._by_id.get(run_id)
        if run is None:
            raise UnknownRun(run_id)
        if run.user != user:
            raise NotAllowed(403, "not_yours", "This run belongs to another user.")
        return run

    def at_work(self, user: str, chat_id: str) -> Run:
        """The run of that chat that has not ended."""
        run = next((run for run in self.of(user, chat_id) if run.live), None)
        if run is None:
            raise UnknownRun(chat_id)
        return run

    def of(self, user: str, chat_id: str | None = None) -> list[Run]:
        """The user's runs, newest first."""
        if chat_id is not None:
            self._check_owner(user, chat_id)
        chats = [chat for chat in self._chats.values() if chat.user == user and chat_id in (None, chat.id)]
        found = [run for chat in chats for run in chat.runs]
        return sorted(found, key=lambda run: run.created, reverse=True)

    def resume(self, user: str, run_id: str) -> str | None:
        """Arms a re-attach. Returns why not, if there is nothing to pick up."""
        try:
            run = self.get(user, run_id)
        except UnknownRun:
            return "gone"
        if run.delivered:
            return "delivered"
        run.arm()
        return None

    def sweep(self) -> None:
        """Forgets chats that nobody used for an hour, and with them their tables."""
        before = time.monotonic() - self._limits.chat_seconds
        for chat_id, chat in list(self._chats.items()):
            if chat.used < before:
                self._forget(chat_id)

    def _check_owner(self, user: str, chat_id: str) -> None:
        held = self._chats.get(chat_id)
        if (held.user if held is not None else self._owners.get(chat_id, user)) != user:
            raise NotAllowed(403, "not_yours", "This chat belongs to another user.")

    def _forget(
        self, chat_id: str, reason: str = "forgotten", message: str = "Nobody was there to go on with, so I stopped."
    ) -> None:
        chat = self._chats.pop(chat_id)
        for run in chat.runs:
            run.end("expired", reason, message)
            del self._by_id[run.id]
        # The tables go now, not when Python next looks for objects that hold each other.
        vars(chat).pop("data", None)

    async def close(self) -> None:
        """The server stops: every open stream gets a last word."""
        runs = [run for chat in self._chats.values() for run in chat.runs]
        for run in runs:
            run.end("failed", "server_stopped", "The agent is being restarted. Ask again in a moment.")
        for run in runs:
            await run.closed()
