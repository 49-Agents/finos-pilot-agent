"""The brain: one question, worked through with a model and our tools.

`answer` opens a conversation and follows its events. The model's text goes to a `Writer`, every tool call
becomes a task, and the guards see to it that a run ends with an answer. The conversation keeps the message
list; nothing in here knows which provider is behind it.

A provider with `fixed_tools` takes its tool list once and calls tools by itself. There the guards act
through the results: a call that is not allowed any more is answered with the reason.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from server import wire
from server.answer import Writer, say
from server.memory import Trim, first_message, written_time
from server.model import Call, ModelError, Settings, TurnEnd, Usage, get_provider, list_models, resolve_model
from server.prompt import system_text
from server.registry import Result, Tool
from server.tools import connections, consent
from server.toolspec import MORE_TOOLS, SCREEN, Offer, screen_file

if TYPE_CHECKING:
    from server.context import Context
    from server.model import Conversation, Provider
    from server.runs import Run

log = logging.getLogger("agent.loop")

# The last model calls of a run have to be the answer: of 24 those from the 22nd on.
LAST_CALLS = 2
# With less time than this no new work begins, and with less than the second no new turn.
LAST_SECONDS, TURN_SECONDS = 60, 20
RESULT_CHARS, CUT = 6000, "\n[cut here]"
WRITE_IT = "You ended without an answer. Write the answer to the question now, with what you have."
LIMIT = "Limit reached, answer now with what you have."
GO_ON = "Go on from here"
# The question speaks to the user where it is asked, as the screen tools do: the text before it is part of the
# answer. Beside any other tool, `show` too, it is a remark on the work.
ASK_USER, SHOW = "ask_user", "show"
# The only tool of the server that may have to wait for the browser, for the list of widgets. It changes nothing,
# so it does not take its turn with the others, which would wait along.
UNORDERED = {"find_data"}

# What the user reads when the model fails. A provider's own sentence stands for the codes not listed.
FAILURES = {
    "auth": "The model did not accept our access. Whoever runs this agent has to check its key.",
    "billing": "The model's account cannot be used right now. Whoever runs this agent has to look at it.",
    # The next minute, or hours from now: `_limit_reached` says when, if the provider told.
    "rate_limit": "The model takes no more questions right now, because its limit is reached. Ask again later.",
    "overloaded": "The model is overloaded right now. Ask again in a minute.",
    "connection": "The model could not be reached. Ask again in a moment.",
    "timeout": "The model took too long to answer. Ask again in a moment.",
    "config": "No model is set up. Whoever runs this agent has to choose one in its settings.",
    "not_found": (
        "The model service does not know the model that is set up here. Whoever runs this agent has to check its settings."
    ),
    "too_large": "This chat has become too long for the model. Ask again in a new chat.",
    "bad_request": "The model did not take this question. Ask again, and if that does not help, in a new chat.",
    "refused": "The model declined to answer this. Try to put the question in another way.",
}
FAILED = "The model could not finish this. Ask again to retry."
# In a `rate_limit` notice.
_RESETS = re.compile(r"\bresets at (\d{4}-\d\d-\d\d \d\d:\d\d) UTC")

# The groups each run unlocked: after a question to the user the next run goes on with them.
_unlocked: WeakKeyDictionary[Run, set[str]] = WeakKeyDictionary()


async def answer(ctx: Context) -> None:
    """Works on the question of `ctx` until there is an answer, a question to the user, or an ending."""
    asked = ctx.request.get("model")
    try:
        model_id = resolve_model(asked)
        if asked and asked != model_id:  # the id comes from the request: quoted, and not at any length
            log.warning("run %s asked for the model %.200r, which is not offered: using %s",
                        ctx.run.id, asked, model_id)
        provider = get_provider(model_id)
        ctx.run.model = model_id
        _say_who_answers(ctx, asked, model_id)
    except ModelError as error:
        log.error("no model for run %s (%s): %s", ctx.run.id, error.code, error.message)
        ctx.run.end("failed", error.code, FAILURES.get(error.code, FAILURES["config"]))
        return
    await _Work(ctx, provider).go()


def _say_who_answers(ctx: Context, asked: Any, model_id: str) -> None:
    """Their app may go on naming a model that the firm took away since. Who could choose reads once in a chat that
    another one answers; with one model there was nothing to choose. A row only: it is no work on the question."""
    names = {model["id"]: model["name"] for model in list_models()}
    chat = ctx.run.chat
    if not isinstance(asked, str) or asked in {"", chat.missed_model, *names} or len(names) < 2:
        return
    chat.missed_model = asked
    text = f"The model you chose is no longer offered here. {names[model_id]} answers instead."
    ctx.run.show(wire.row(text, "WARNING"))


class _Work:
    """One run of the loop."""

    def __init__(self, ctx: Context, provider: Provider) -> None:
        self._ctx = ctx
        self._provider = provider
        self._fixed = provider.fixed_tools
        self._prefix = provider.tool_prefix
        self._offer = Offer(ctx, fixed=self._fixed)
        self._offered: list[str] = []
        self._writer = Writer(ctx)
        self._calls = _Calls(ctx, self._offer, self._tool_ran)
        self._trim = Trim(self._prefix)
        self._tasks: set[asyncio.Task[None]] = set()
        self._broke_off = False  # the CLI makes a model call again when its stream broke
        self._talk: Conversation

    async def go(self) -> None:
        ctx = self._ctx
        before = next((run for run in ctx.run.chat.runs if run is not ctx.run), None)
        if before is not None and before.state == "asked":
            self._offer.unlocked |= _unlocked.get(before, set())
        _unlocked[ctx.run] = self._offer.unlocked

        # A change the user agreed to in the chat. It may ask the browser, whose next request brings a new list of
        # tools, so it comes before everything else.
        consented = await consent.answer(ctx, self._calls.run)
        if ctx.run.asked:
            return
        await connections.at_start(ctx)
        tools = self._offer.now()
        self._offered = [tool.name for tool in tools]
        on_screen = any(tool.group == SCREEN for tool in tools)
        # The page's own words stand in the system text, so its tools come at the start or not in this run.
        self._offer.with_screen = on_screen
        system = system_text(
            offered=self._offered,
            tool_prefix=self._prefix,
            preamble=screen_file(ctx.config.screen_tools_file).preamble if on_screen else "",
            name=ctx.config.agent_name,
        )
        limits = self._offer.screen_limits() if on_screen else []
        # In a thread, because a query of the run before may still hold the chat's data.
        question = await asyncio.to_thread(first_message, ctx, limits, consented)
        try:
            self._talk = await self._provider.open(system, tools, Settings(run_id=ctx.run.id))
        except ModelError as error:
            self._fail(error.code, error.message, error.retry_after)
            return
        self._talk.trim = self._trim
        clock = asyncio.create_task(self._watch_the_clock())
        try:
            await self._converse(question)
        finally:
            clock.cancel()
            self._drop_calls()
            await self._talk.close()

    async def _converse(self, message: str) -> None:
        """Turn after turn, until the answer stands."""
        ctx, writer = self._ctx, self._writer
        reminded = False
        while True:
            end = await self._turn(message)
            if ctx.run.asked:
                return
            await writer.settle()
            broken = end is None or end.reason == "error"
            if broken and writer.in_doubt:
                await writer.show_unchecked()
            if end is None:  # closed from this side: the steps or the time are used up
                self._drop_calls()
                self._stop_short()
                return
            if broken:
                self._fail(end.code, end.detail, end.retry_after)
                return
            another = self._calls_made < ctx.run.limits.model_turns - 1 and ctx.seconds_left > TURN_SECONDS
            if writer.in_doubt:
                if another:
                    message = await writer.correction()
                    continue
                await writer.show_unchecked()
            if _answered(ctx):
                break
            if not another or reminded:
                self._stop_short()
                return
            message, reminded = WRITE_IT, True
        if end.reason == "limit":
            ctx.run.cut_short = True
            ctx.notice("cut_off", end.detail, "info")
            say(ctx, "\n\n*The answer was too long for the model and is cut off here.*")
            writer.follow_ups.append(GO_ON)
        writer.finish()

    async def _turn(self, message: str) -> TurnEnd | None:
        """Sends a message and follows what comes. None when the conversation was closed meanwhile."""
        self._broke_off = False
        async for event in self._talk.send(message):
            match event.type:
                case "step":
                    if not await self._begin_step():
                        await self._talk.close()
                        return None
                case "text":
                    await self._writer.feed(event.delta)
                case "call":
                    await self._begin_call(event)
                case "usage":
                    self._count(event)
                case "turn_end":
                    return event
        return None

    # ---- a model call ----

    @property
    def _calls_made(self) -> int:
        return self._ctx.run.usage["model_calls"]

    @property
    def _answer_now(self) -> bool:
        """What is left of this run is for the answer."""
        cap = self._ctx.run.limits.model_turns
        return self._calls_made >= cap - LAST_CALLS or self._ctx.seconds_left < LAST_SECONDS

    async def _begin_step(self) -> bool:
        """Counts a model call and sets what it may do. False when the run has none left."""
        ctx = self._ctx
        if self._calls_made >= ctx.run.limits.model_turns or ctx.seconds_left <= 0:
            return False
        await ctx.model_turn()
        again = self._broke_off and self._fixed
        if not again and (remark := await self._writer.aside()):
            ctx.step(remark, model_words=True)  # the arguments of the call beside it could not be read, so no call came
        self._broke_off = True  # until its usage or a call shows that it did not
        if self._fixed:
            # Its last call has begun already and could only ask for tools again.
            self._writer.begin_step(again=again)
            return self._calls_made < ctx.run.limits.model_turns
        self._trim.answer_now = self._answer_now
        tools = [] if self._answer_now else self._offer.now()
        names = [tool.name for tool in tools]
        if names != self._offered:
            self._talk.set_tools(tools)
            self._offered = names
        self._writer.begin_step(only_answer=not tools)
        return True

    def _count(self, usage: Usage) -> None:
        self._broke_off = False
        self._ctx.usage(
            input_tokens=usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens,
            output_tokens=usage.output_tokens,
        )

    async def _watch_the_clock(self) -> None:
        """Closes the conversation when the time is up. The clock stands still while no page is attached."""
        while (left := self._ctx.seconds_left) > 0:
            await asyncio.sleep(min(max(left, 0.2), 5))
        await self._talk.close()

    # ---- a tool call ----

    async def _begin_call(self, call: Call) -> None:
        """Starts the task of a call, and settles what the text beside it was."""
        self._broke_off = False
        name = call.name.removeprefix(self._prefix)
        tool = self._ctx.tools.get(name)
        speaks = name == ASK_USER or (tool is not None and self._offer.speaks(tool))
        in_place = speaks or name == SHOW
        # Beside `show`, too, a sentence says what is being done, until the answer has begun or it states a finding.
        if speaks or (name == SHOW and (self._ctx.run.written or await self._writer.states_a_finding())):
            await self._writer.settle()
        elif remark := await self._writer.aside():
            self._ctx.step(remark, model_words=True)
            self._ctx.finish_step(True)
        # A figure is in doubt and the turn goes on: the model hears of it with this result.
        correction = await self._writer.correction() if self._writer.in_doubt else ""
        task = asyncio.create_task(self._call(call, name, correction, in_place=in_place), name=name)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _call(self, call: Call, name: str, correction: str, *, in_place: bool) -> None:
        """Runs a call and hands its result back, whatever happens: a call without a result would hold the
        model for ever. What a call `in_place` shows stands behind the text before it, so that has to be right."""
        if name == ASK_USER:
            await self._others_done()
        if self._ctx.run.asked:
            return
        if correction and in_place:
            result = Result(False, "Not done yet, because the text before it has to be put right.")
        elif self._fixed and self._answer_now:
            result = Result(False, LIMIT)
        else:
            try:
                result = await self._calls.run(name, call.args)
            except Exception:
                log.exception("the call of %s failed in run %s", name, self._ctx.run.id)
                result = Result(False, f"{name} failed inside the server. Try another way.")
        if self._ctx.run.asked:
            await self._talk.close()
            return
        note = f"\n\n{correction}" if correction else ""
        await self._talk.result(call.id, _capped(result.text, RESULT_CHARS - len(note)) + note, not result.ok)

    def _tool_ran(self) -> None:
        """What a call drew is not left waiting until the next `step`: a CLI tells of that with the first byte of the
        model, a second later. When a question to the user ends the run, no model call follows."""
        if not self._ctx.run.asked and not any(task.get_name() == ASK_USER for task in self._tasks):
            self._writer.let_drawings_show()

    async def _others_done(self) -> None:
        """A question to the user ends the run. A call that is still out in the browser would come back after
        that, as a new question, so everything else the model asked for is done first."""
        while others := {task for task in self._tasks if task.get_name() != ASK_USER}:
            await asyncio.wait(others)

    def _drop_calls(self) -> None:
        for task in self._tasks:
            task.cancel()

    # ---- the end ----

    def _stop_short(self) -> None:
        """The steps or the time are used up."""
        why = "the time for one question is used up" if self._ctx.seconds_left <= 0 else "this took too many steps"
        close_out(self._ctx, f"I have to stop here, because {why}.")
        self._writer.follow_ups.append(GO_ON)
        self._writer.finish()

    def _fail(self, code: str, detail: str, retry_after: float | None = None) -> None:
        """The model gave up. What was found out so far is not lost. The provider's own words can name an account,
        so they go into the run's record and never into the chat."""
        ctx = self._ctx
        log.warning("the model failed in run %s (%s): %s", ctx.run.id, code, detail)
        message = _limit_reached(ctx, retry_after) if code == "rate_limit" else FAILURES.get(code, FAILED)
        if detail:
            ctx.notice(f"model_{code or 'failed'}", detail, "info")
        if code == "refused":
            say(ctx, f"\n\n{message}" if _answered(ctx) else message)
            return
        self._drop_calls()
        if ctx.run.sources or _answered(ctx):
            close_out(ctx, "I could not finish this.")
            if code not in FAILURES:
                message = "Ask again to retry."
        ctx.run.end("failed", code or "model", message)


def _capped(text: str, limit: int = RESULT_CHARS) -> str:
    """The one cap for what a model gets of a tool, whatever the tool gave."""
    return text if len(text) <= limit else text[: limit - len(CUT)] + CUT


def _limit_reached(ctx: Context, retry_after: float | None) -> str:
    """What the user reads at a limit: when to ask again, if the provider said it, in its answer or in a notice
    that names a time still to come."""
    if retry_after:
        return f"The limit of the model is reached. Ask again in about {_about(retry_after)}."
    notices = [event["data"] for event in ctx.run.events if event["type"] == "notice"]
    said = next((notice["text"] for notice in reversed(notices) if notice["code"] == "rate_limit"), "")
    if found := _RESETS.search(said):
        resets = datetime.strptime(found[1], "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
        if resets > datetime.now(UTC):
            when = written_time(resets, ctx.request.get("timezone"))
            return f"The limit of the model is reached. It resets on {when}."
    return FAILURES["rate_limit"]


def _about(seconds: float) -> str:
    """A wait in the unit one would say it in, never shorter than it is."""
    unit = "second"
    for larger in ("minute", "hour"):
        if seconds > 90:
            seconds, unit = seconds / 60, larger
    count = math.ceil(seconds)
    return f"{count} {unit}{'' if count == 1 else 's'}"


def _answered(ctx: Context) -> bool:
    return any(event.replies for event in ctx.run.answer.events)


def close_out(ctx: Context, why: str) -> None:
    """Writes the ending of a run from its record: what was done, what is at hand, what is open. For a run
    whose model may not or cannot go on."""
    run = ctx.run
    run.cut_short = True
    done = list(dict.fromkeys(step.label for step in run.steps if step.state == "done" and step.tool))
    sources = [source for source in ctx.sources if source.get("kind") != "derived"]
    names = dict.fromkeys(
        source["name"] + (f" ({source['rows']:,} rows)" if source.get("rows") else "") for source in sources
    )
    still_open = [item["text"] for item in run.plan if item["state"] in {"todo", "doing"}]
    parts = {"Done": "; ".join(done[-8:]), "At hand": ", ".join(list(names)[:12]), "Still open": "; ".join(still_open)}
    lines = [f"- **{name}:** {text}" for name, text in parts.items() if text]
    text = f"{why} This is how far I came:\n\n" + "\n".join(lines) if lines else why
    say(ctx, f"\n\n{text}" if _answered(ctx) else text)
    ctx.cite(source["sid"] for source in sources[:12])


# ---- the calls of a run, and what repeats ----


class _Calls:
    """Runs tool calls, those on the server one after the other. The second call with the same arguments gets
    the kept result, the third is refused. A call that failed may be tried once more. A look at the page always
    runs: a widget may have finished loading, or the user moved on. `ran` hears of every tool that ran, before the
    next one on the server begins."""

    def __init__(self, ctx: Context, offer: Offer, ran: Callable[[], None]) -> None:
        self._ctx = ctx
        self._offer = offer
        self._ran = ran
        self._one_by_one = asyncio.Lock()
        self._times: dict[tuple[str, str], int] = {}
        self._kept: dict[tuple[str, str], asyncio.Future[Result]] = {}
        self._declined: set[tuple[str, str]] = set()

    async def run(self, name: str, args: dict[str, Any]) -> Result:
        tool = self._ctx.tools.get(name)
        if tool is None:
            known = ", ".join(tool.name for tool in self._offer.now())
            return Result(False, f"There is no tool called {name}. There are: {known}.")
        if (why := self._offer.refusal(tool)) is not None:
            return Result(False, why)
        if self._offer.looks(tool):
            return await self._run_and_record(tool, args)
        if _deed(name, args) in self._declined:
            return Result(False, "The user said no to exactly this. Do not try it again.")
        key = _key(name, args)
        self._times[key] = self._times.get(key, 0) + 1
        if self._times[key] > 2:
            return Result(False, f"You called {name} with the same arguments twice already. Go on with what you have.")
        if (kept := self._kept.get(key)) is not None and (result := await asyncio.shield(kept)).ok:
            return Result(True, f"The same call as before, so nothing was done again. Its result was:\n{result.text}")
        return await self._run_and_keep(tool, key, args)

    async def _run_and_keep(self, tool: Tool, key: tuple[str, str], args: dict[str, Any]) -> Result:
        """Two equal calls at once run once: the second waits for the future of the first."""
        coming = self._kept[key] = asyncio.get_running_loop().create_future()
        result = Result(False, "")
        try:
            result = await self._run_and_record(tool, args)
        finally:
            coming.set_result(result)
            if not result.ok and self._kept.get(key) is coming:
                del self._kept[key]
        changed = result.changed or (result.ok and tool.changes)
        if result.ok or changed:
            self._forget_outdated(tool, key, args, changed)
        if result.ok:
            if tool.name == MORE_TOOLS:
                self._offer.unlocked.add(args["group"])
        elif tool.changes and "declined" in result.text:
            self._declined.add(_deed(tool.name, args))
        return result

    async def _run_and_record(self, tool: Tool, args: dict[str, Any]) -> Result:
        """The model is given every number in a result, so it may write them; those it typed itself it is only given
        back."""
        result = await self._run(tool, args)
        await asyncio.to_thread(self._ctx.data.ledger.add_text, _capped(result.text), own=result.own)
        return result

    async def _run(self, tool: Tool, args: dict[str, Any]) -> Result:
        turn = contextlib.nullcontext() if tool.where != "server" or tool.name in UNORDERED else self._one_by_one
        async with turn:
            result = await self._ctx.tools.run(self._ctx, tool.name, args)
            self._ran()
            return result

    def _forget_outdated(self, tool: Tool, key: tuple[str, str], args: dict[str, Any], changed: bool) -> None:
        """The same call may bring something new after this one: a query when a table was read or saved, a
        command of the page when another one moved it, anything when the workspace changed."""
        if changed:
            places = {"server", "browser", "screen"}
        elif tool.where == "browser" or "save_as" in args:
            places = {"server"}
        elif self._offer.speaks(tool):
            places = {"screen"}
        else:
            return
        for other in [other for other in self._times if other != key]:
            if self._ctx.tools.get(other[0]).where in places:
                del self._times[other]
                self._kept.pop(other, None)


def _key(name: str, args: dict[str, Any]) -> tuple[str, str]:
    """What makes two calls the same."""
    return name, json.dumps(args, sort_keys=True, ensure_ascii=False)


def _deed(name: str, args: dict[str, Any]) -> tuple[str, str]:
    """What the user said no to: the call without `why`, the model's own words for them. In other words it
    would be the same question again."""
    return _key(name, {key: value for key, value in args.items() if key != "why"})
