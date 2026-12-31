"""The question before a tool changes something, and what follows when the answer never arrives.

The page asks with its own card (the screen command `confirm`, agent-server.md section 8). Without a page the
question stands in the chat with the buttons "Yes, do it" and "No", and the run ends. The loop then hands the next
message to `answer`: at a plain yes the server itself carries out the change, as it was asked about, before the
model says a word. The model may word a call differently, forget it, or say "done" without one.

Every changing call asks for itself. Whether one yes may cover the rest of an answer is not ruled; `approve`
is the one place that would change.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Literal

from server.answer import new_block
from server.data.cards import clip
from server.registry import Result, ToolError
from server.tools.catalog import shelf_of

ANSWER_MS = 75_000  # the page's card closes by itself after 60 s
YES_LABEL, NO_LABEL = "Yes, do it", "No"
# A plain yes or no is short, begins with a word that says it, and holds none that says something else: "sure, go
# ahead", but not "yes, but only the first two".
PLAIN_WORDS = 6
_YES = frozenset(
    "yes yeah yep yup y ok okay sure confirm confirmed agreed approved proceed alright absolutely definitely "
    "certainly".split()
)
_YES_BEGINS = frozenset(
    "do it|do that|do so|go ahead|go on|go for|please do|please go|please proceed|please confirm|of course|"
    "all right|sounds good|looks good".split("|")
)
_AGREES = _YES | frozenset("do it that this so go ahead on for please thanks thank you thing course now".split()) | frozenset(
    word for phrase in _YES_BEGINS for word in phrase.split()
)
_NO = frozenset("no nope nah n dont cancel stop abort nevermind".split())
_NO_BEGINS = frozenset("do not|never mind|not now|not yet|leave it|please dont|please cancel|please stop".split("|"))
_REFUSES = _NO | frozenset("do it that this not now yet never mind leave please thanks thank you".split())
RESULT_CHARS = 1500  # of what a change gave back, in the first message


@dataclass
class Deed:
    """A change, in the words of the question about it."""

    key: str  # what makes it the same deed again, whatever its wording
    title: str
    lines: list[str] = field(default_factory=list)
    delete: bool = False
    agreed: bool = False  # by the user's message, after the question in the chat

    def card(self) -> dict[str, Any]:
        """The arguments of `confirm`, within its limits."""
        lines = [clip(line, 160) for line in self.lines]
        if len(lines) > 8:
            lines = [*lines[:7], f"and {len(lines) - 7} more"]
        return {
            "title": clip(self.title, 80),
            "lines": lines,
            "class": "delete" if self.delete else "change",
        }


@dataclass
class Pending:
    """A change that was asked about in the chat and waits for the user's next message."""

    run_id: str  # the run that asked
    tool: str
    args: dict[str, Any]  # those that begin with "_" are the tool's own: what `pin` was to put there
    deed: Deed
    agreed_in: str = ""  # the run whose question was the yes


def says(message: str) -> Literal["yes", "no", ""]:
    """What a message says to a question for consent: a plain yes, a plain no, or something else."""
    words = re.findall(r"\w+", message.lower().replace("’", "").replace("'", ""))
    if not words or len(words) > PLAIN_WORDS or "?" in message:
        return ""
    begins = " ".join(words[:2])
    if (words[0] in _YES or begins in _YES_BEGINS) and _AGREES.issuperset(words):
        return "yes"
    if (words[0] in _NO or begins in _NO_BEGINS) and _REFUSES.issuperset(words):
        return "no"
    return ""


async def answer(ctx: Any, run: Callable[[str, dict[str, Any]], Awaitable[Result]]) -> str:
    """Takes the message that began this run as the answer to a change asked about in the chat right before it:
    carries the change out at a plain yes, as `run(tool, arguments)`. Returns what the model has to know, or ""
    when no change was asked about. To be called once, before the model is."""
    shelf = shelf_of(ctx.run.chat)
    pending, runs = shelf.pending, ctx.run.chat.runs
    if pending is None:
        return ""
    if len(runs) < 2 or runs[1].id != pending.run_id:
        shelf.pending = None
        return ""
    lines = f" ({'; '.join(pending.deed.card()['lines'])})" if pending.deed.lines else ""
    asked = f"You asked the user: “{pending.deed.title}”{lines}."
    said = says(ctx.question)
    if said == "yes":
        pending.agreed_in = ctx.run.id
        result = await run(pending.tool, {name: value for name, value in pending.args.items() if name[0] != "_"})
        shelf.pending = None
        told = clip(result.text, RESULT_CHARS)
        if result.ok:
            return (
                f"{asked} They said yes, and the server has done it just now. The result: {told}\n"
                "Say that it is done. Do not do it again. Then go on with what is left of that work."
            )
        return f"{asked} They said yes, but it was not done: {told}\nTell the user, or do what this message advises."
    shelf.pending = None
    if said == "no":
        shelf.declined.add((ctx.run.id, pending.deed.key))
        return f"{asked} They said no. Nothing was changed. Do not try it again."
    return (
        f"{asked} The message below is no plain yes, so nothing was changed. Do what it says. A change, also this "
        f"one in another form, needs a new call of {pending.tool}, and the user is asked about it again."
    )


def kept_args(ctx: Any, tool: str, args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """The arguments to act on, and whether the user has already said yes to them. After a yes in the chat the
    change runs as it was asked about."""
    pending = shelf_of(ctx.run.chat).pending
    if pending is None or pending.tool != tool or pending.agreed_in != ctx.run.id:
        return args, False
    return pending.args, True


def _no_page(ctx: Any) -> bool:
    hello = ctx.screen.hello
    if ctx.screen.off or hello is None or hello.get("layout", "desktop") != "desktop":
        return True
    selfcheck = hello.get("selfcheck")
    failed = selfcheck.get("failed") if isinstance(selfcheck, dict) else None
    return "chat.panel" in (failed or ())


def _timeout_ms(ctx: Any) -> int:
    try:
        tools = json.loads(ctx.config.screen_tools_file.read_text())["tools"]
        return int(next(tool["timeout_ms"] for tool in tools if tool["command"] == "confirm"))
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return ANSWER_MS


def _ask_in_chat(ctx: Any, tool: str, args: dict[str, Any], deed: Deed) -> Result:
    if ctx.run.asked:  # one question at a time: a second would take the first one's place
        return Result(
            True,
            "Nothing was done: a question already waits for the user's answer. End your answer now.",
            label="Waiting for your answer",
        )
    shelf = shelf_of(ctx.run.chat)
    shelf.pending = Pending(ctx.run.id, tool, args, deed)
    lines = "\n".join(f"- {line}" for line in deed.lines)
    removes = "\nThis removes something." if deed.delete else ""
    ctx.ask(f"{new_block(ctx)}**{deed.title}**\n\n{lines}{removes}", [YES_LABEL, NO_LABEL])
    return Result(
        True,
        f"Nothing was done yet: the user was asked in the chat and can only answer with their next message. "
        "End your answer now without more text. The server carries it out when the user says yes.",
        label="Asked for your answer",
    )


async def approve(ctx: Any, tool: str, args: dict[str, Any], deed: Deed, agreed: bool = False) -> Result | None:
    """The user's yes to one change. None: go ahead. A Result: the question stands in the chat, so the tool
    returns it and does nothing. A no, or no answer, is a ToolError.

    `agreed` is what `kept_args` said: the yes came as the user's message.
    """
    shelf = shelf_of(ctx.run.chat)
    if shelf.done == _exactly(ctx, deed):
        return Result(True, "This was done already, right after the user's yes. Do not do it again.")
    if not ctx.option("act-for-me"):
        raise ToolError(
            "not_allowed",
            "The user has switched off changes by the agent (setting act-for-me). Say how to do it by hand.",
        )
    if (ctx.run.id, deed.key) in shelf.declined:
        raise ToolError("declined", "The user declined this. Do not try it again in this answer.")
    if tried := shelf.unverified.get(deed.key):
        if tried == ctx.run.id:
            raise ToolError(
                "look_first",
                "An earlier try may have done this already. Look first (workspace_map), then decide what is left.",
            )
        deed.lines = ["An earlier try may already have done this: check before you agree.", *deed.lines]
    if agreed:
        shelf.pending, deed.agreed = None, True
        return None
    if _no_page(ctx) or not ctx.has_time_for(_timeout_ms(ctx)):
        return _ask_in_chat(ctx, tool, args, deed)

    ctx.step("Waiting for your answer")
    answer = await ctx.screen.send("confirm", deed.card(), _timeout_ms(ctx))
    data = answer.get("data")
    if answer.get("ok") and isinstance(data, dict) and data.get("granted") is True:
        shelf.pending = None
        return None
    error = answer.get("error")
    code = str(error.get("code") or "") if isinstance(error, dict) else ""
    if code in ("no_page", "unsupported", "unknown_command"):
        return _ask_in_chat(ctx, tool, args, deed)
    if code == "declined" or answer.get("ok"):
        shelf.declined.add((ctx.run.id, deed.key))
        raise ToolError("declined", "The user declined. Nothing was changed. Do not try this again.")
    raise ToolError(
        code or "not_agreed",
        "The question was not answered, so nothing was changed. Ask in your answer whether to go on.",
    )


def _exactly(ctx: Any, deed: Deed) -> tuple[str, ...]:
    """What this run did to the letter: one widget may be wanted twice, with other parameters."""
    return (ctx.run.id, deed.key, *deed.lines)


@contextmanager
def changing(ctx: Any, deed: Deed) -> Iterator[list[str]]:
    """Wraps the calls that carry out a deed; add to the yielded list what has been done so far.

    Whatever happens, the kept map is dropped afterwards. A call that may or may not have happened is not made
    again: the model is told to look first. A failure half way says what is already there.
    """
    shelf = shelf_of(ctx.run.chat)
    done: list[str] = []
    try:
        yield done
        shelf.unverified.pop(deed.key, None)
        if deed.agreed:
            shelf.done = _exactly(ctx, deed)
    except ToolError as error:
        so_far = f" Already done: {'; '.join(done)}." if done else ""
        if error.code == "outcome_unknown":
            shelf.unverified[deed.key] = ctx.run.id
            raise ToolError(
                error.code,
                f"{error.message}{so_far} Do not repeat it: look first (workspace_map), then tell the user.",
                changed=True,
            ) from None
        if not so_far:
            raise
        raise ToolError(error.code, f"{error.message}{so_far}", changed=True) from None
    finally:
        shelf.forget_map()
