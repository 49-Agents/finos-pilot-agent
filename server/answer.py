"""From the model's text to the answer in the chat.

The model writes markdown with `[S1]` behind what it took from a source, and ends with lines of `>> ` for
follow-up questions. `Writer` cuts that into pieces that mean something alone (a sentence, a line, a whole
table), checks the figures of each piece against the numbers of this chat before it goes out, and turns the
marks into citations: a paragraph or a list carries its sources once, at its end. What it lets through goes to
`say`, the only place where answer text leaves.

One answer is one message (docs/contracts/agent-server.md, section 3a): between its first piece and its end
nothing goes out that makes their chat draw, and no chunk is white space alone. The writer cuts behind a chart
or a table when the next model call begins, so that it does not wait for the model; behind the whole answer, so
that it stands there finished while the follow-ups are still coming; and, only while the page does not show the
text itself, a long answer between two blocks, so that the user need not wait for its end.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from server import wire
from server.data import BARE, Claim

if TYPE_CHECKING:
    from server.context import Context

# Text beside a call of a data tool is a remark, not the answer. A step's text waits this long to see one.
REMARK_CHARS = 200
ROW_CHARS = 120
# So old is the text that waits undrawn in their chat before a cut is worth a message of its own.
CUT_SECONDS = 5.0
FOLLOW_UPS = 3
OLD_SECONDS = 15 * 60
MOST_NOTES = 5


def say(ctx: Context, text: str) -> None:
    """Sends a piece of the answer. Everything that writes into the answer comes through here, with the blank
    line in front that parts it from what stands before. The first text of an answer needs none, also behind
    a chart that was cut off, and white space alone goes nowhere."""
    if text.strip():
        ctx.run.let_go()  # what the writer holds back belongs in front of it
        _put(ctx, text)


def _put(ctx: Context, text: str) -> None:
    ctx.text(text if _something_before(ctx) else text.lstrip())


def new_block(ctx: Context) -> str:
    """What to write in front of a block of its own: a blank line, if something of the answer stands before it."""
    events = ctx.run.answer.events
    return "\n\n" if _something_before(ctx) and not wire.shown_as(events[-1]).endswith("\n\n") else ""


def _something_before(ctx: Context) -> bool:
    """Is there text already, or something their chat makes one message of with the text that comes?"""
    run = ctx.run
    if run.answer.text.strip():
        return True
    # Without a stream, what was drawn waits here and goes out together with the text.
    return bool(run.answer.events) and (run.waiting_since is not None or run.stream is None)


# ---- cutting the text into pieces ----


@dataclass(frozen=True)
class Piece:
    """`before` is what its line already held: a figure is judged by the words around it."""

    kind: Literal["text", "table", "code", "follow_up"]
    text: str
    before: str = ""


_CITED = re.compile(r"\[\s*S\d+(?:\s*[,;]\s*S?\d+)*\s*\]")
_MARKS = re.compile(rf"(?:[ \t]*{_CITED.pattern})+")
_MARK_BEGUN = re.compile(r"[ \t]*\[\s*(?:S[\dS,; ]*)?")
# Marks that stand alone on their line, and what may still become such a line.
_MARKS_LINE = re.compile(rf"{_MARKS.pattern}[ \t]*(?:\n|$)")
_MARKS_BEGUN = re.compile(rf"{_MARKS.pattern}(?:{_MARK_BEGUN.pattern}|[ \t]*)")
_SENTENCE_END = re.compile(r"(?:[.!?…]+[)\"'”’*\]]*(?=\s)|[。！？])")
_NO_END = re.compile(
    r"(?:^\s*(?:#+\s+|[-*+]\s+)?(?:\*\*)?\d{1,3}"  # the number of a list item
    r"|\b(?:e\.g|i\.e|vs|approx|ca|incl|excl|Inc|Corp|Ltd|Co|No|Mr|Ms|Mrs|Dr|St|[A-Z]))$"
)
_FENCE = re.compile(r"[ \t]*(`{3,}|~{3,})")
# The beginning of a line that may still become a list, a heading, a quote, a table or a fence.
_LINE_BEGUN = re.compile(r"[ \t]*(?:[-*+_>|#`~]{0,3}|\d{1,3}[.)]?)[ \t]*")
_ITEM = re.compile(r"[ \t]*(?:[-*+]|\d{1,3}[.)])\s")
_EMPTY_LINES = re.compile(r"(?:[ \t]*\n)*")


class _Pieces:
    """Takes text as it comes and gives back what is whole."""

    def __init__(self) -> None:
        self._waiting = ""
        self._line = ""
        self._fence = ""  # what closes the code block that is open

    def add(self, delta: str) -> None:
        self._waiting += delta

    def rest(self) -> str:
        rest, self._waiting, self._line = self._waiting, "", ""
        return rest

    def new_line(self) -> None:
        """What comes next stands on a line of its own."""
        self._line = self._fence = ""

    @property
    def follow_up_begun(self) -> bool:
        return not (self._line or self._fence) and self._waiting.lstrip().startswith(">>")

    @property
    def in_code(self) -> bool:
        return bool(self._fence)

    def next_line(self) -> Literal["list", "other"] | None:
        """Does the line that has begun belong to the list above it? None while that cannot be told, and for a line
        of marks alone, which speaks of what is above."""
        text = self._waiting[_EMPTY_LINES.match(self._waiting).end() :]
        head = text.lstrip(" \t")
        if _LINE_BEGUN.fullmatch(text) or _MARK_BEGUN.fullmatch(head) or _MARKS_BEGUN.fullmatch(head) or _MARKS_LINE.match(head):
            return None
        own = head.startswith("|") or _FENCE.match(text)
        return "list" if not own and (_ITEM.match(text) or head != text) else "other"

    def at_line_end(self, final: bool) -> bool:
        """Did the last piece end its line? With `final` the end of the text ends it too."""
        return not self._line or (final and not self._waiting)

    def pull(self, *, final: bool) -> Iterator[Piece]:
        """The whole pieces; with `final` also what is left, because nothing follows."""
        while self._waiting:
            kind, end = self._next(final)
            if not end:
                return
            text, self._waiting = self._waiting[:end], self._waiting[end:]
            piece = Piece(kind, text, self._line)
            self._line = "" if text.endswith("\n") else self._line + text
            yield piece

    def _next(self, final: bool) -> tuple[Literal["text", "table", "code", "follow_up"], int]:
        """The kind of the next piece and where it ends; 0 when that cannot be told yet."""
        text = self._waiting
        if self._fence:
            return "code", self._code_end(text, final)
        if not self._line:
            head = text.lstrip(" \t")
            if head.startswith("|"):
                return "table", _table_end(text, final)
            if head.startswith(">>"):
                return "follow_up", _line_end(text, final)
            if fence := _FENCE.match(text):
                if end := _line_end(text, final):
                    self._fence = fence[1]
                return "code", end
            if not final and _LINE_BEGUN.fullmatch(text):
                return "text", 0
        return "text", self._sentence_end(text, final)

    def _code_end(self, text: str, final: bool) -> int:
        """Code holds no figure to check, so it goes out line by line."""
        end = _line_end(text, final)
        line = text[:end].strip()
        if line.startswith(self._fence) and not line.strip(self._fence[0]):
            self._fence = ""
        return end

    def _sentence_end(self, text: str, final: bool) -> int:
        newline = text.find("\n") + 1
        for match in _SENTENCE_END.finditer(text, 0, newline or len(text)):
            so_far = self._line + text[: match.start()]
            if _NO_END.search(so_far) or so_far.count("`") % 2:  # inside `code`
                continue
            end = match.end()
            # A citation may follow the full stop, so what comes next has to be known.
            if marks := _MARKS.match(text, end):
                end = marks.end()
            begun = _MARK_BEGUN.match(text, end)
            if not final and (begun.end() if begun else end + _blanks(text, end)) == len(text):
                return 0
            return end + _blanks(text, end) + text.startswith("\n", end + _blanks(text, end))
        return newline or (len(text) if final else 0)


def _blanks(text: str, start: int) -> int:
    return len(text) - start - len(text[start:].lstrip(" \t"))


def _line_end(text: str, final: bool) -> int:
    return text.find("\n") + 1 or (len(text) if final else 0)


def _table_end(text: str, final: bool) -> int:
    """After the last line that begins with a bar, and after the marks that stand alone under it: they are the
    table's. What follows has to be there far enough to tell."""
    start = 0
    while text[start:].lstrip(" \t").startswith("|"):
        newline = text.find("\n", start) + 1
        if not newline:
            return len(text) if final else 0
        start = newline
    below = text[start:].lstrip()
    if not final and (not below or _MARK_BEGUN.fullmatch(below) or _MARKS_BEGUN.fullmatch(below)):
        return 0
    marks = _MARKS_LINE.match(below)
    return len(text) - len(below) + marks.end() if marks else start


class _LeadIn:
    """A line like "On Intel [S1]:" gives the source of the whole list or table under it."""

    _ENDS = re.compile(rf"(?:{_CITED.pattern}[*_\s]*:|:(?:[*_\s]*{_CITED.pattern})+)[*_\s]*$")

    def __init__(self) -> None:
        self._depth: int | None = None  # list items at least this far in are covered
        self._line_covered = False

    def covers(self, piece: Piece) -> bool:
        """Does the piece need no mark of its own? To be asked once for each piece, in order."""
        line = piece.before + piece.text
        if piece.kind != "text" or not line.strip():
            covered = self._depth is not None
            if line.strip():
                self._depth = None
            return covered
        depth, item = len(line) - len(line.lstrip()), bool(_ITEM.match(line))
        if not piece.before.strip():
            if self._depth is not None and not (depth >= self._depth and (item or depth)):
                self._depth = None
            self._line_covered = self._depth is not None
        if self._depth is None and self._ENDS.search(line):
            self._depth = depth + 1 if item else 0
        return self._line_covered


# ---- the writer ----

# Figures of an invented example claim nothing about the user's data. The system text asks for this word, in
# the language of the answer.
_INVENTED = re.compile(
    r"\b(?:suppos\w+|imagin\w+|hypothetical\w*|illustrative|angenommen|hypothetisch\w*|supongamos|supponiamo|stel dat|"
    r"varsayal[ıi]m|diyelim)\b",
    re.IGNORECASE,
)
_BLANK_LINES = re.compile(r"\n\s*\n\s*")
_DIGIT = re.compile(r"\d")
_CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)", re.DOTALL)
_HEADING = re.compile(r"#{1,6}\s|\*\*[^*\n]+\*\*:?\s*$")
# What belongs to the block before it, or is one that must not be torn: list, quote, table, rule, indented text.
_NO_NEW_BLOCK = re.compile(r"[ \t]|[-*+](?:\s|$)|\d{1,3}[.)](?:\s|$)|[>|]|([-*_])[ \t]*\1[ \t]*\1[-*_ \t]*$")
# What a model writes where it thinks a table of `show` will stand: "::shown", "[mcp-table-placeholder]".
_PLACEHOLDER = re.compile(r"[\[({<]*(?:::\S*|mcp(?=\S*[_-])\S*|\S*(?i:placeholder)\S*)[\])}>]*")
UNVERIFIED, ALL_UNVERIFIED = "*(not verified)*", "*(figures not verified)*"


_WHAT_COMES_NEXT = re.compile(
    r"(?:(?:now|first|next|then),? (?:the|a|an|to|for|i|let)|let me|i(?:'ll| will|'m| am)|here(?:'s| is| are)|drawing|showing)\b",
    re.IGNORECASE,
)


class Writer:
    """Writes the answer of one run.

    A step's text waits until it is known to be answer text: `aside` takes it back when the step calls a
    data tool, `settle` lets it go. When a figure matches nothing the chat holds, the writer stops at that
    sentence and is `in_doubt`; `correction` gives the message that makes the model write the rest again.
    That happens once; a figure that still matches nothing is marked.

    The sources of a block, a paragraph or a list with the line that introduces it, wait until it ends and then go
    out once (agent-server.md, section 7). Anything else that goes to the chat meanwhile ends the block, and so does
    the end of the run.
    """

    def __init__(self, ctx: Context) -> None:
        self._ctx = ctx
        self._pieces = _Pieces()
        self._remark = ""
        self._is_answer = False
        self._gap = ""  # white space that goes out with what follows it, or never
        self._under_heading = False  # the line before was a heading
        self._block: Literal["", "text", "list", "heading", "table", "code"] = ""  # what is being written
        self._introduces = False  # the line before ended with a colon
        self._to_cite: list[str] = []  # the sources that the block has named so far
        # The end of a list or of code: a line of citations under it needs a blank line, and no chunk is white space
        # alone. So the last line waits for the first characters of the next one.
        self._late = ""
        ctx.run.holds = self._end_block
        self._held: str | None = None  # everything since the first figure in doubt
        self._doubts: list[Claim] = []
        self._last_try = False
        self._shown: list[str] = []
        self._step_begins = 0  # in `_shown`
        self._lead_in = _LeadIn()
        self._artifacts = 0  # so many of the run are cut off, or were drawn some other way
        self._repeated: deque[str] = deque()
        self._unverified: list[str] = []
        self._noted: list[str] = []  # the notes that stand in the answer already
        self.follow_ups: list[str] = []

    # ---- what the loop calls ----

    def begin_step(self, *, only_answer: bool = False, again: bool = False) -> None:
        """A model call begins. With `only_answer` it can call no tool, so its text need not wait. With `again`
        the call before broke off and is made once more, so what it wrote comes a second time."""
        events = self._ctx.run.answer.events
        if events and not (self._gap or wire.shown_as(events[-1])).endswith("\n\n"):
            self._gap = "\n\n"
        self.let_drawings_show()
        self._artifacts = self._drawn()  # what a row or a call to the browser has drawn already needs no cut later
        self._is_answer = only_answer
        if again:
            self._remark, self._held = "", None
            self._pieces = _Pieces()
            self._repeated = self._of_this_step()
        else:
            self._step_begins = len(self._shown)

    def let_drawings_show(self) -> None:
        """The model reads and thinks next, for seconds. Their chat draws an artifact only at a row, a cut or the
        end, so a new one is cut off. The gap stays: it goes out with the text it is owed to, if there is any."""
        drawn = self._drawn()
        if drawn > self._artifacts and self._ctx.waiting_since is not None:
            self._artifacts = drawn
            self._ctx.cut(goes_on=False)

    def _drawn(self) -> int:
        return sum(event["type"] == "artifact" for event in self._ctx.run.events)

    async def feed(self, delta: str) -> None:
        if not self._is_answer:
            self._remark += delta
            if len(self._remark) < REMARK_CHARS:
                return
            delta, self._remark, self._is_answer = self._remark, "", True
        await self._take(delta)

    async def states_a_finding(self) -> bool:
        """Whether the text of this step belongs in the answer though a drawing follows it: it holds a figure of the
        data read, or one that has to be put right, and is more than a short word on what comes next ("Now the table
        of all 16.")."""
        text = self._remark.strip()
        if not _states_figures(text) or (len(text.split()) <= 12 and _WHAT_COMES_NEXT.match(text)):
            return False
        origins = await asyncio.to_thread(self._ctx.data.ledger.origins, text)
        return any(ways for _, ways in origins) or any(map(_matters, await _claims(self._ctx, "text", text)))

    async def aside(self) -> str:
        """The step calls a data tool: returns its text, for a step row. Text that ran on too long for a
        remark is in the answer already and stays there."""
        remark, self._remark = self._remark, ""
        await self.settle()
        return _first_sentence("\n".join(line for line in remark.splitlines() if not _is_placeholder(line)))

    async def settle(self) -> None:
        """What this step wrote so far belongs to the answer, and nothing follows it for now."""
        if self._remark:
            delta, self._remark, self._is_answer = self._remark, "", True
            await self._take(delta)
        if self._held is None:
            await self._release(final=True)
        self._end_block()
        self._pieces.new_line()

    @property
    def in_doubt(self) -> bool:
        """Is a part of the answer held back because of a figure?"""
        return self._held is not None

    async def correction(self) -> str:
        """What to tell the model about the figures in doubt. The held text is dropped: the model writes it
        again."""
        self._ctx.finish_step(True)  # the row that says what is being checked
        held, self._held, self._last_try = self._held or "", None, True
        self._repeated = self._of_this_step()
        more = [claim for claim in await _claims(self._ctx, "text", held) if _matters(claim)]
        figures = ", ".join(f"“{text}”" for text in _figures([*self._doubts, *more]))
        seen = "".join(self._shown)[-300:].strip()
        so_far = f"The user has read your answer up to: “…{seen}”" if seen else "The user has read nothing of it yet."
        return (
            f"The server held back your answer from “{_clip(held, 120)}” on, because these figures match no tool "
            f"result: {figures}. {so_far} Now write only what comes after that, corrected: write each of these "
            f"figures as a tool result states it, with its unit and scale, work it out with a query, or leave it "
            f"out and say what is missing. Everything else stays. End with the follow-up lines. Do not repeat what "
            f"the user has read, and do not mention this check."
        )

    async def show_unchecked(self) -> None:
        """There is no turn left for a correction: the held text goes out, its figures marked."""
        self._ctx.finish_step(True)
        held, self._held, self._last_try = self._held or "", None, True
        await self._take(held)
        await self.settle()

    def finish(self) -> None:
        """The answer is complete: what the reader should still know about it, then the follow-ups."""
        ctx = self._ctx
        if self._unverified:
            ctx.notice("not_verified", f"Not found in the data: {', '.join(_unique(self._unverified))}", "info")
        self._close()
        ctx.suggest(_unique(self.follow_ups)[:FOLLOW_UPS])

    def _close(self) -> None:
        """The text of the answer is whole: the notes that belong to it, and then their chat may draw it, before the
        follow-ups are written. Once: later there is nothing left to draw."""
        self._end_block()
        if notes := [note for note in _notes(self._ctx) if note not in self._noted]:
            self._noted += notes
            say(self._ctx, "\n\n" + "\n\n".join(f"*Note: {_plain(note)}*" for note in notes))
        self._ctx.cut()

    # ---- the way of a piece ----

    async def _take(self, delta: str) -> None:
        if self._held is not None:
            self._held += delta
            return
        self._pieces.add(delta)
        await self._release(final=False)

    async def _release(self, *, final: bool) -> None:
        for piece in self._pieces.pull(final=final):
            if piece.kind == "follow_up":
                self.follow_ups.append(piece.text.strip().lstrip(">").strip())
                continue
            if piece.kind == "text" and self._pieces.at_line_end(final) and _is_placeholder(piece.text, piece.before):
                continue
            if self._is_repeated(piece.text):
                continue
            claims = await _claims(self._ctx, piece.kind, piece.text, piece.before)
            doubts = [claim for claim in claims if _matters(claim)]
            self._unverified += [claim.text for claim in claims if claim not in doubts]
            if doubts and not self._last_try:
                self._held, self._doubts = piece.text + self._pieces.rest(), doubts
                self._end_block()
                self._ctx.step(f"Checking {_listed(doubts)} against the data")
                return
            covered = self._lead_in.covers(piece)
            sids = self._marks_in(piece.text) if piece.kind != "code" else []
            if not (sids or covered or doubts):
                sids = await asyncio.to_thread(self._sources_of, piece)
            self._show(piece, _marked(piece, doubts), sids, self._pieces.at_line_end(final))
            self._unverified += [claim.text for claim in doubts]
            self._shown.append(piece.text)
        if self._late and (follows := self._pieces.next_line()):
            if self._block == follows == "list":
                self._send_late()
            else:
                self._end_block()
        if self._ctx.run.written and self._pieces.follow_up_begun:
            self._close()

    def _of_this_step(self) -> deque[str]:
        return deque(text for text in self._shown[self._step_begins :] if text.strip())

    def _is_repeated(self, text: str) -> bool:
        """The model was asked for the rest only. When it begins again at the start, that is not shown twice."""
        if not self._repeated:
            return False
        if not text.strip():
            return True
        if _dense(text) != _dense(self._repeated[0]):
            self._repeated.clear()
            return False
        self._repeated.popleft()
        return True

    def _marks_in(self, text: str) -> list[str]:
        """The sources the model marked. An id that it made up is none, and neither is a result with nothing behind
        it: then the server looks for the sources of the figures itself."""
        sids = [f"S{number}" for mark in _CITED.findall(text) for number in re.findall(r"\d+", mark)]
        return _unique(base for sid in sids for base in self._ctx.data.base_sources([sid]))

    def _sources_of(self, piece: Piece) -> list[str]:
        """The sources in which the figures of a piece were found, when the model left it without a mark. A bare
        small number stands in every source by chance, so it speaks for none."""
        whole = piece.before + piece.text
        if piece.kind == "code" or _is_heading(whole) or not _states_figures(whole):
            return []
        data = self._ctx.data
        figures = [
            ways
            for claim, ways in data.ledger.origins(whole)
            if claim.start >= len(piece.before) and ways and _matters(claim)
        ]
        return data.explain(figures, self._ctx.run.cited) if figures else []

    def _show(self, piece: Piece, text: str, sids: list[str], ends_line: bool) -> None:
        """Sends a piece, as `text` with its figures marked, and keeps its sources for the end of its block."""
        code = piece.kind == "code"
        text = text if code else _MARKS.sub("", text)
        body = text.rstrip("\n") if code else text.rstrip()
        if body.strip() and not piece.before.strip():
            self._begin_line(piece.kind, body)
            if not code:
                self._cut_before(piece.kind, body)
                self._under_heading = bool(_HEADING.match(body))
        self._to_cite = _unique([*self._to_cite, *sids])
        self._ctx.run.cited.update(sids)
        if body.strip():
            self._introduces = body.rstrip("*_ ").endswith((":", "："))
            self._send_late()
            self._late, self._gap = self._gap + body, ""
        self._gap += text[len(body) :]
        if not code:
            self._gap = _BLANK_LINES.sub("\n\n", self._gap)
        if piece.kind == "table":
            self._end_block()
        elif body.strip() and not (ends_line and (self._block == "list" or (code and not self._pieces.in_code))):
            self._send_late()

    def _begin_line(self, kind: str, line: str) -> None:
        """Ends the block before a line that is no part of it."""
        before, block = self._block, _block_of(kind, line, self._block)
        match before, block:
            case ("" | "heading"), ("text" | "list" | "heading"):
                goes_on = True  # a heading has no sources of its own, so those named there go with what follows
            case "text", "text":
                goes_on = "\n\n" not in self._gap
            case "text", "list":
                goes_on = self._introduces
            case _:
                goes_on = before == block and kind != "table"
        if not goes_on:
            self._end_block()
        self._block = block

    def _end_block(self) -> None:
        """Sends what is held back of the block: its last line, and its sources, each once. Right behind the last row
        of a table they would become a cell of it, and behind that of a list a part of its last item."""
        cites, self._to_cite, block, self._block = self._to_cite, [], self._block, ""
        apart = "\n\n" if cites and self._late and block in {"list", "table", "code"} else ""
        self._late += apart
        self._send_late()
        if cites:
            self._ctx.cite(cites)
        if apart:
            self._gap = apart

    def _send_late(self) -> None:
        late, self._late = self._late, ""
        if not late:
            return
        run = self._ctx.run
        run.holds = None  # the row in front of the first text ends no block
        try:
            _put(self._ctx, late)
        finally:
            run.holds = self._end_block
        run.written = True

    def _cut_before(self, kind: str, line: str) -> None:
        """While nobody but their chat shows the text, lets it draw what it holds before a new block begins.
        Every cut makes one more message, so the text has to have waited a while, and a heading stays with what
        it is for."""
        since = self._ctx.waiting_since
        if since is None or time.monotonic() - since < CUT_SECONDS:
            return
        if self._ctx.screen.shows_text or self._under_heading or _NO_NEW_BLOCK.match(line):
            return
        if kind == "text" and "\n\n" in self._gap:
            self._ctx.cut()


def _block_of(kind: str, line: str, before: str) -> str:
    """What a line belongs to. `before` is the block it follows: an indented line goes on with a list."""
    if kind != "text":
        return kind
    if _ITEM.match(line) or (before == "list" and line[:1] in " \t"):
        return "list"
    return "heading" if _is_heading(line) else "text"


def _is_heading(line: str) -> bool:
    """A bold line with a full stop is a sentence."""
    line = line.strip()
    return bool(_HEADING.match(line)) and (line.startswith("#") or not re.search(r"[.!?。！？]\**$", line))


def _is_placeholder(line: str, before: str = "") -> bool:
    """`before` is what its line held already: then it is no line that says nothing else."""
    return not before.strip() and bool(_PLACEHOLDER.fullmatch(line.strip()))


def _first_sentence(text: str) -> str:
    """A remark as a step row: one line, no markdown."""
    text = " ".join(_MARKS.sub("", text).split())
    ends = (match.end() for match in _SENTENCE_END.finditer(text) if not _NO_END.search(text[: match.start()]))
    return _clip(re.sub(r"[*`]+|^[#>\s]+", "", text[: next(ends, len(text))]), ROW_CHARS)


async def unknown_figures(ctx: Context, text: str) -> list[str]:
    """The figures of a whole text by the model that match nothing the chat holds, judged like those of an answer."""
    pieces = _Pieces()
    pieces.add(text)
    found = [
        claim
        for piece in pieces.pull(final=True)
        for claim in await _claims(ctx, piece.kind, piece.text, piece.before)
        if _matters(claim)
    ]
    return _unique(claim.text for claim in found)


def _states_figures(text: str) -> bool:
    """Can the text state a figure of the data at all?"""
    return bool(_DIGIT.search(text)) and not _INVENTED.search(text)


async def _claims(ctx: Context, kind: str, text: str, before: str = "") -> list[Claim]:
    if kind == "code" or not _DIGIT.search(text) or not _states_figures(before + text):
        return []
    # A query of this chat may hold the numbers for seconds, so the check waits in a thread.
    claims = await asyncio.to_thread(ctx.data.ledger.check, before + text)
    return [
        Claim(claim.text, claim.start - len(before), claim.end - len(before), claim.value)
        for claim in claims
        if claim.start >= len(before)
    ]


_ALL_OF_IT = re.compile(r"100\s?(?:%|percent)")


def _matters(claim: Claim) -> bool:
    """Is a figure that matches nothing worth a correction? The others stand in the run's record only. A bare small
    number is none: "top 20 holdings", "over 24 months", "60/40"."""
    return not (claim.text.isdecimal() and int(claim.text) < BARE or _ALL_OF_IT.fullmatch(claim.text))


def _marked(piece: Piece, doubts: list[Claim]) -> str:
    """The text with a mark behind each figure in doubt, or one mark for all when there are many."""
    text = piece.text
    if not doubts:
        return text
    if len(doubts) > 2:
        body = text.rstrip()
        between = "\n\n" if piece.kind == "table" else " "
        return f"{body}{between}{ALL_UNVERIFIED}{text[len(body) :]}"
    spans = [match.span() for match in _CODE_SPAN.finditer(text)]
    for claim in reversed(doubts):
        end = next((end for start, end in spans if start < claim.end <= end), claim.end)
        while end < len(text) and text[end] in "*_)":
            end += 1
        text = f"{text[:end]} {UNVERIFIED}{text[end:]}"
    return text


# ---- what the reader should know ----

_ADMITS = re.compile(
    r"\b(?:could ?n[o']t|cannot|can't|unable|missing|failed|fails|unavailable|not (?:available|loaded|read)|"
    r"no (?:data|rows|values?)|empty|error)\b",
    re.IGNORECASE,
)
_SAYS_AGE = re.compile(r"\b(?:minutes?|hours?) (?:ago|old)\b|\bas of\b|\bread at\b", re.IGNORECASE)


def _notes(ctx: Context) -> list[str]:
    """What is missing or old and what the answer does not say itself."""
    answer = ctx.run.answer.text
    notes = [
        event["data"]["text"]
        for event in ctx.run.events
        if event["type"] == "notice"
        and event["data"]["level"] != "info"
        and event["data"]["code"] != "queue"  # true only while it waited
        and not _says(answer, event["data"]["text"])
    ]
    if not _SAYS_AGE.search(answer):
        notes += old_sources(ctx)
    return _unique(notes)[:MOST_NOTES]


def _says(answer: str, note: str) -> bool:
    """Does the answer admit it? Names in a notice stand in “…”."""
    names = re.findall(r"“([^”]+)”", note)
    return bool(_ADMITS.search(answer)) and all(name.lower() in answer.lower() for name in names)


def old_sources(ctx: Context) -> list[str]:
    ages = [(source, age_of(source)) for source in ctx.sources if source.get("kind") != "derived"]
    return [
        f"“{source.get('name')}” was read {in_words(age)} ago. Ask me to read it again for current figures."
        for source, age in ages
        if age is not None and age > OLD_SECONDS
    ]


def age_of(source: dict) -> float | None:
    """The seconds since a source was read."""
    try:
        fetched = datetime.fromisoformat(str(source.get("fetched")))
    except ValueError:
        return None
    return (datetime.now(UTC) - fetched).total_seconds()


def in_words(seconds: float) -> str:
    minutes = round(seconds / 60)
    if minutes < 1:
        return "less than a minute"
    count, unit = (minutes, "minute") if minutes < 90 else (round(minutes / 60), "hour")
    return f"{count} {unit}{'s' * (count != 1)}"


# ---- small helpers ----


def _figures(claims) -> list[str]:
    return _unique(claim.text for claim in claims)


def _listed(claims: list[Claim]) -> str:
    texts = _figures(claims)
    return ", ".join(texts[:3]) + (f" and {len(texts) - 3} more" if len(texts) > 3 else "")


def _unique(items) -> list[str]:
    return list(dict.fromkeys(items))


def _dense(text: str) -> str:
    return "".join(text.split())


def _plain(text: str) -> str:
    """One line that is safe between two asterisks."""
    return " ".join(re.sub(r"[*_`\[\]]", "", text).split())


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"
