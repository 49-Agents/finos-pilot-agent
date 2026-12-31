"""What the brain and the tools work with: one `Context` per run, one child of it per tool call."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Iterator
from typing import TYPE_CHECKING, Any

from server import wire
from server.browser import Browser
from server.config import Config
from server.registry import Registry, Tool
from server.runs import Run, Step
from server.screen_channel import Desk, Screen

if TYPE_CHECKING:
    from server.data import ChatData

Source = dict[str, Any]

ANSWER_MS = 15_000  # of a run, kept for the answer when something on the page may take long


class Context:
    """The seam between the server and everything that answers a question.

    `run` is the run (`run.id` goes to whatever the brain calls), `browser` and `screen` reach the user's tab,
    `data` holds the chat's tables, `sources` its sources, `tools` all tools. The methods below write to the
    chat and to the run's record.

    A provider may run several tools at once, also from tasks of its own: calls to the browser and the page
    queue up by themselves. After the run has ended every method raises `RunEnded`.
    """

    def __init__(
        self, run: Run, tools: Registry, desk: Desk, config: Config, *, tool: Tool | None = None, args_preview: str = ""
    ) -> None:
        self.run = run
        self.tools = tools
        self.config = config
        self._desk = desk
        self._tool = tool
        self._args_preview = args_preview
        self._step: Step | None = None
        self.browser = Browser(run, self.step, changes=tool.changes if tool else False)
        self.screen = Screen(run, desk)
        self.sources = Sources(run)

    def for_tool(self, tool: Tool, args_preview: str) -> Context:
        """The same run for one tool call, with step rows of its own."""
        return Context(self.run, self.tools, self._desk, self.config, tool=tool, args_preview=args_preview)

    # ---- the question ----

    @property
    def question(self) -> str:
        return self.run.question

    @property
    def request(self) -> dict[str, Any]:
        """The body of their latest request: `messages`, `widgets`, `workspace_state`, `tools`, …"""
        return self.run.request

    @property
    def data(self) -> ChatData:
        return self.run.chat.data

    @property
    def page_news(self) -> list[dict[str, Any]]:
        """What happened on the page since the last answer: `{"name": "tour_ended", "data": {…}}`."""
        return self.run.page_news

    def option(self, key: str, default: Any = True) -> Any:
        """A setting the user made for this agent (agent-server.md section 9)."""
        options = self.request.get("workspace_options")
        return options.get(key, default) if isinstance(options, dict) else default

    # ---- the pace ----

    async def model_turn(self) -> None:
        """To be awaited when a model call begins (the `step` event of a conversation).

        Counts it. A run whose page is gone gets one more model call; then this waits for the page.
        """
        await self.run.model_turn()

    def usage(self, *, input_tokens: int = 0, output_tokens: int = 0) -> None:
        self.run.usage["input_tokens"] += input_tokens
        self.run.usage["output_tokens"] += output_tokens

    @property
    def seconds_left(self) -> float:
        """The time the run still has. At 0 the brain should close its answer; soon after the run is cut."""
        return self.run.seconds_left

    def has_time_for(self, timeout_ms: int) -> bool:
        """Is there time for something on the page that may take so long, and for the answer after it?"""
        return self.seconds_left * 1000 >= timeout_ms + ANSWER_MS

    def on_end(self, callback: Callable[[], Awaitable[None] | None]) -> None:
        """Runs `callback` when the run is over, however it ended: to close a process that serves the run."""
        self.run.on_end(callback)

    # ---- steps ----

    def step(self, label: str, details: dict[str, Any] | None = None, *, row: bool = True, model_words: bool = False) -> bool:
        """Says what is being done now: a row in the chat, a step in the record. Ends the step before it.
        With `row=False` it stands in the record only, and so does every step while their chat holds a part of the
        answer: a row would break it in two (agent-server.md, section 3a, rule 6)."""
        self._open_step(label, model_words=model_words)
        return row and self.step_row(label, details)

    def step_row(self, label: str, details: dict[str, Any] | None = None) -> bool:
        """Show a row for the current step if the chat is showing steps. Return whether it went out."""
        if (self.run.written and self.run.showing == "answer") or not self.option("show-steps"):
            return False
        self.run.show(wire.row(label, details=details))
        return True

    def finish_step(self, ok: bool, label: str = "", result_preview: str = "") -> None:
        """Ends the step of a tool. What a tool did without announcing it gets its row now; what failed that
        way (wrong arguments, say) is the model's business and stands in the record only."""
        if self._step is None and label:
            self.step(label, row=ok)
        self._close_step(ok, label or result_preview)

    def _open_step(self, label: str, *, model_words: bool = False) -> None:
        self._close_step(ok=True)
        tool = self._tool
        self._step = self.run.start_step(
            label, tool.name if tool else None, tool.where if tool else "server", self._args_preview, model_words=model_words
        )

    def _close_step(self, ok: bool, result_preview: str = "") -> None:
        if self._step is not None:
            self.run.finish_step(self._step, ok, result_preview)
            self._step = None

    def worked(self, sql: str, sources: Iterable[str] = (), **outcome: str) -> None:
        """Keeps a calculation of the step at hand; `outcome` is the `result` or the `error` the model read."""
        n = self._step.n if self._step else 0
        self.run.work.append({"n": n, "tool": self._tool and self._tool.name, "sql": sql, "sources": [*sources], **outcome})

    def plan(self, items: list[dict[str, Any]], *, now: int | None = None) -> None:
        """The whole plan each time: `[{"n", "text", "state": "todo"|"doing"|"done"|"skipped"}]`."""
        self.run.set_plan(items, now=now)

    def notice(self, code: str, text: str, level: str = "warning") -> None:
        """Records that something is missing, old or not verified. From `warning` on the chat shows a row, or, once
        the answer has begun, a note at its end."""
        self.run.check_live()
        self.run.emit("notice", {"level": level, "code": code, "text": text})
        if level != "info" and not self.run.written:
            self.run.show(wire.row(text, "WARNING"))

    # ---- the answer ----

    def text(self, delta: str) -> None:
        """A piece of the answer. Their chat draws it later, so a row says first that the answer is being
        written, unless the page shows the text itself or a part of the answer stands above already."""
        if delta:
            showing = self.run.showing
            if self.option("show-steps") and (showing == "row" or (not showing and not self.screen.shows_text)):
                self.run.show(wire.row("Writing the answer"))
            self.run.show(wire.text(delta))
            self.run.emit("text", {"delta": delta})

    def cut(self, *, goes_on: bool = True) -> None:
        """Makes their chat draw what it holds, as a message of its own. Does nothing when nothing waits. `goes_on`
        says whether more of the same text follows, or the model works on first."""
        self.run.cut(goes_on=goes_on)

    @property
    def waiting_since(self) -> float | None:
        """The time (monotonic seconds) of the oldest part of the answer their chat has not drawn yet."""
        return self.run.waiting_since

    def cite(self, sids: Iterable[str]) -> None:
        """Puts citations after the text so far, and tells the page which widgets they stand for. An id that
        the model made up is left out."""
        cited = [self.sources.use(sid) for sid in sids if self.sources.get(sid) is not None]
        if cited:
            self.run.cited.update(source["sid"] for source in cited)
            self.run.show(wire.citations(cited))

    def artifact(self, item: dict[str, Any], *, kind: str, how: str) -> None:
        """Puts a table or a chart into the chat: `item` is their artifact, `kind` table or chart, `how`
        plugin, html or markdown."""
        self.run.show(wire.artifact(item))
        self.run.emit("artifact", {"kind": kind, "name": item.get("name"), "how": how})

    def suggest(self, items: list[str]) -> None:
        """Follow-up questions under the answer."""
        if items:
            self.run.show(wire.suggestions(items))
            self.run.emit("suggestions", {"items": items})

    def ask(self, text: str, options: list[str]) -> None:
        """Puts one question to the user, with buttons. The brain returns after it; the run ends as `asked`."""
        self.run.asked = True
        self.run.emit("question", {"text": text, "options": options})
        self.text(text)
        self.suggest(options)


class Sources:
    """The sources of the chat (agent-server.md section 7). The data engine numbers and keeps them when it
    takes something in; a run records the ones it uses."""

    def __init__(self, run: Run) -> None:
        self._run = run

    def use(self, sid: str) -> Source:
        """Records a source for this run: one just read, or one that an earlier question read."""
        self._run.check_live()
        source = dict(self._run.chat.data.sources[sid])
        if self._run.sources.get(sid) != source:
            self._run.sources[sid] = source
            self._run.emit("source", source)
        return source

    def get(self, sid: str) -> Source | None:
        """Any source of the chat."""
        return self._run.chat.data.sources.get(sid)

    def __iter__(self) -> Iterator[Source]:
        """The sources this run has used, in the order of use."""
        return iter(self._run.sources.values())
