"""The channel to the page script (docs/contracts/screen-protocol.md).

A command goes out inside the open answer stream; the page posts its result to `/v1/screen`. The same address
takes `hello` (who the page is and what it can do) and events (Stop, the end of a tour, …). The server passes
arguments and results through without reading them.
"""

from __future__ import annotations

import asyncio
import time
from copy import deepcopy
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from server import wire
from server.config import VERSION, Limits
from server.identity import NotAllowed
from server.runs import UnknownRun, new_id

if TYPE_CHECKING:
    from server.runs import Run, Runs, Stream

PROTOCOL = "1.0"
DEFAULT_TIMEOUT_MS = 8000
# How many events of the page (the end of a tour, say) wait for the next question.
PAGE_NEWS = 10
STOP_FOLLOWS = 0.3  # seconds that a `stop` may come behind the `declined` it caused

PAGE_GONE = {
    "ok": False,
    "error": {
        "code": "page_changed",
        "message": "The page was reloaded while this ran. Read the screen again before you go on.",
    },
}


@dataclass
class _Command:
    run: Run
    name: str
    result: asyncio.Future[dict[str, Any]]


@dataclass
class _Page:
    """What a page said of itself and when, and when it was last heard."""

    hello: dict[str, Any]
    said: float
    heard: float


class Desk:
    """Takes everything the pages of all users send."""

    def __init__(self, limits: Limits, name: str = "") -> None:
        """`name` is the agent's, as the page is told it."""
        self._limits = limits
        self._name = name
        self._commands: dict[str, _Command] = {}
        # Per user, by the chat that the page showed when it said hello. None: it named no chat.
        self._pages: dict[str, dict[str | None, _Page]] = {}
        # When a user's page was last asked whether it is there (`meet`).
        self._asked: dict[str, float] = {}

    def hello_of(self, user: str, chat_id: str | None = None) -> dict[str, Any] | None:
        """What the page that shows this chat said of itself, or None when no page of the user is there."""
        page = self._page(user, chat_id)
        return page.hello if page is not None else None

    def shows_text(self, run: Run) -> bool:
        """Does the page show the answer while it is written? (docs/contracts/screen-protocol.md, section 2a)"""
        return (self.hello_of(run.user, run.chat.id) or {}).get("live_text") is True

    def knows(self, user: str) -> bool:
        return self.hello_of(user) is not None

    def _page(self, user: str, chat_id: str | None) -> _Page | None:
        """The page that named this chat, or one that named none and spoke later, for it may be the same page.
        Without either, or without a chat, the user's page that spoke last."""
        since = time.monotonic() - self._limits.hello_seconds
        there = {chat: page for chat, page in self._pages.get(user, {}).items() if page.heard >= since}
        fitting = [there[chat] for chat in (chat_id, None) if chat in there] if chat_id is not None else []
        return max(fitting or there.values(), key=lambda page: page.said, default=None)

    def heard(self, user: str, chat_id: str | None) -> None:
        """The page sent something, so it is still there."""
        if (page := self._page(user, chat_id)) is not None:
            page.heard = time.monotonic()

    def _keep(self, user: str, chat_id: str | None, hello: dict[str, Any]) -> None:
        now = time.monotonic()
        pages = self._pages.setdefault(user, {})
        pages[chat_id] = _Page(hello, now, now)
        # One for each chat that is kept, and one that names none.
        if len(pages) > self._limits.chats_per_user + 1:
            del pages[min(pages, key=lambda chat: pages[chat].heard)]

    def sweep(self) -> None:
        since = time.monotonic() - self._limits.hello_seconds
        for user, pages in list(self._pages.items()):
            for chat_id in [chat_id for chat_id, page in pages.items() if page.heard < since]:
                del pages[chat_id]
            if not pages:
                del self._pages[user]
        self._asked = {user: asked for user, asked in self._asked.items() if asked >= since}

    # ---- from the page ----

    def receive(self, runs: Runs, user: str, message: Any, chat_id: str | None = None) -> dict[str, Any]:
        """Takes one message of a page. `chat_id` is the chat that the page shows, when it named one."""
        kind = message.get("type") if isinstance(message, dict) else None
        if kind == "result":
            return self._result(user, message)
        if kind == "hello":
            return self._hello(runs, user, message, chat_id)
        if kind == "event":
            return self._event(runs, user, message)
        return {"ok": False, "error": "bad_message", "message": "`type` is result, hello or event."}

    def _result(self, user: str, message: dict[str, Any]) -> dict[str, Any]:
        command = self._commands.get(str(message.get("id")))
        if command is not None and command.run.user != user:
            raise NotAllowed(403, "not_yours", "This command belongs to another user.")
        self.heard(user, command.run.chat.id if command is not None else None)
        if command is None or command.result.done():
            return {"ok": False, "error": "unknown_or_expired", "message": "Nobody waits for this result."}
        command.result.set_result(message)
        return {"ok": True}

    def _hello(self, runs: Runs, user: str, message: dict[str, Any], chat_id: str | None) -> dict[str, Any]:
        self._keep(user, chat_id, message)
        # Of each chat only the newest run can be picked up: the others' questions are not the last one there.
        newest = [run for run in runs.of(user) if run is run.chat.runs[0] and (run.live or not run.delivered)]
        newest.sort(key=lambda run: run.chat.id != chat_id)
        return {
            "ok": True,
            "agent": {"name": self._name, "version": VERSION},
            "protocol": PROTOCOL,
            "runs": [run.summary() for run in newest],
        }

    def _event(self, runs: Runs, user: str, message: dict[str, Any]) -> dict[str, Any]:
        name = str(message.get("name"))
        data = message.get("data")
        data = data if isinstance(data, dict) else {}
        try:
            if name == "stop" and message.get("run") is None:
                # The user was faster than the first event of the run, so the page knows only the chat.
                run = runs.at_work(user, str(data.get("chat")))
            else:
                run = runs.get(user, str(message.get("run")))
        except UnknownRun:
            self.heard(user, None)
            return {"ok": True}
        self.heard(user, run.chat.id)
        well = data.get("granted", data.get("finished", True)) is True
        run.emit("screen", {"id": data.get("id"), "name": name, "phase": "event", "ok": well})
        if name == "stop":
            run.end("stopped", "user")
        elif name == "tour_ended":
            run.chat.page_news.append({"name": name, "data": data})
            del run.chat.page_news[:-PAGE_NEWS]
        return {"ok": True}

    # ---- to the page ----

    async def meet(self, run: Run) -> None:
        """Asks the page of this run whether it is there, when no page of the user is known.

        A page says hello when it is loaded and then only now and then, so a server that was restarted would
        have no screen tools until the next time. `where` changes and shows nothing, and every page answers it.
        A user whose page does not answer is not asked again for as long as a hello would count.
        """
        now = time.monotonic()
        asked = self._asked.get(run.user, float("-inf"))
        if not self._limits.meet_seconds or self.knows(run.user) or now - asked < self._limits.hello_seconds:
            return
        if (stream := run.stream) is None:
            return
        self._asked[run.user] = now
        loop = asyncio.get_running_loop()
        command_id, command = new_id("c"), _Command(run, "where", loop.create_future())
        self._commands[command_id] = command
        # An answer that comes later than the question can wait still counts for its next step.
        command.result.add_done_callback(lambda result: self._met(run, command_id, result.result()))
        loop.call_later(DEFAULT_TIMEOUT_MS / 1000 + self._limits.screen_grace, self._commands.pop, command_id, None)
        self._map(run, stream)
        run.emit("screen", {"id": command_id, "name": "where", "phase": "sent", "ok": None})
        stream.write(wire.screen_command(run.id, command_id, "where", {}, DEFAULT_TIMEOUT_MS))
        await asyncio.wait({command.result}, timeout=self._limits.meet_seconds)

    def _met(self, run: Run, command_id: str, message: dict[str, Any]) -> None:
        """A page answered, so it is there. The `data` of its answer is what it says in its hello. An older page
        does not say what it can do: that is taken to be the least a page of this major version can, and what does
        not work there it answers with `unsupported` by itself."""
        if run.live:
            ok = message.get("ok") is True
            run.emit("screen", {"id": command_id, "name": "where", "phase": "result", "ok": ok})
        if self.knows(run.user):
            return  # It has said hello meanwhile.
        data, page = message.get("data"), message.get("page")
        if isinstance(data, dict) and isinstance(data.get("protocol"), str):
            page = {"page": page} if isinstance(page, dict) else {}
            self._keep(run.user, run.chat.id, data | {"type": "hello", "v": 1} | page)
            return
        error = message.get("error")
        # In the phone layout every command is answered this way.
        phone = isinstance(error, dict) and error.get("code") == "unsupported"
        hello = {"type": "hello", "v": 1, "protocol": "1.0", "layout": "phone" if phone else "desktop"}
        self._keep(run.user, run.chat.id, hello | {"selfcheck": {"ok": True, "failed": []}})

    async def send(self, run: Run, name: str, args: dict[str, Any], timeout_ms: int) -> dict[str, Any]:
        """Sends one command and waits for its result. One at a time per run, in order."""
        async with run.outside:
            if run.screen_off:
                return _no_page()
            stream = await run.page()
            self._map(run, stream)
            command_id = new_id("c")
            command = _Command(run, name, asyncio.get_running_loop().create_future())
            self._commands[command_id] = command
            run.on_new_stream = lambda: command.result.done() or command.result.set_result(PAGE_GONE)
            if not self.shows_text(run):
                run.cut()  # the words before a command are to be read before the pointer moves
            run.emit("screen", {"id": command_id, "name": name, "phase": "sent", "ok": None})
            stream.write(wire.screen_command(run.id, command_id, name, args, timeout_ms))
            try:
                message = await run.wait_for("screen", command.result, timeout_ms / 1000 + self._limits.screen_grace)
            except TimeoutError:
                # With the stream cut the page may be away for a reload. Only a silent page is no page.
                run.screen_off = run.stream is stream
                message = _no_page() if run.screen_off else PAGE_GONE
            finally:
                run.on_new_stream = None
                del self._commands[command_id]
            if _code_of(message) == "declined":
                # So the page answers what the user's Stop ended, too, and its `stop` may arrive a moment later. Until
                # then nothing else goes out, and nobody takes it for a no.
                await asyncio.sleep(STOP_FOLLOWS)
            run.check_live()
            result = {key: message[key] for key in ("ok", "data", "error", "page") if key in message}
            result["ok"] = message.get("ok") is True
            run.emit("screen", {"id": command_id, "name": name, "phase": "result", "ok": result["ok"]})
            return result

    @staticmethod
    def _map(run: Run, stream: Stream) -> None:
        """Send the full map before the first command and changes from then on."""
        dashboards = run.chat.dashboards
        if stream.mapped is None:
            stream.mapped = {}
            # The request supersedes the previous snapshot, but not updates learned later in this stream.
            if (opened := wire.open_dashboard(run.request)) is not None:
                dashboards[opened["id"]] = opened
        changed = {key: value for key, value in dashboards.items() if stream.mapped.get(key) != value}
        if changed:
            stream.write(wire.screen_state(run.id, "map", {"dashboards": list(changed.values())}))
            # Keep the nested tabs and widgets as they were when the event was encoded.
            stream.mapped.update(deepcopy(changed))


def _code_of(message: dict[str, Any]) -> str:
    error = message.get("error")
    return str(error.get("code") or "") if isinstance(error, dict) else ""


def _no_page() -> dict[str, Any]:
    message = "No page answers. Go on without the screen tools."
    return {"ok": False, "error": {"code": "no_page", "message": message}}


class Screen:
    """`ctx.screen`: the page of the user who asked."""

    def __init__(self, run: Run, desk: Desk) -> None:
        self._run = run
        self._desk = desk

    @property
    def off(self) -> bool:
        """No command of this run got through, so no screen tool is offered any more."""
        return self._run.screen_off

    @property
    def hello(self) -> dict[str, Any] | None:
        """What the page said of itself: `protocol`, `layout`, `selfcheck`, …"""
        return self._desk.hello_of(self._run.user, self._run.chat.id)

    @property
    def shows_text(self) -> bool:
        """The page shows the answer while it is written, so nothing is cut to make their chat draw it."""
        return self._desk.shows_text(self._run)

    async def send(
        self, command: str, args: dict[str, Any] | None = None, timeout_ms: int = DEFAULT_TIMEOUT_MS
    ) -> dict[str, Any]:
        """`{"ok", "data" or "error", "page"}`. A page that does not answer is an error, never an exception."""
        return await self._desk.send(self._run, command, args or {}, timeout_ms)

    def know(self, dashboards: list[dict[str, Any]]) -> None:
        """Adds dashboards to the page's map: `{"id","name","tabs":[{"id","name","widgets":[{"uuid","name"}]}]}`.

        The open dashboard is always known. With a snapshot of the workspace in hand, the page can also find
        widgets on the others.
        """
        for dashboard in dashboards:
            self._run.chat.dashboards[dashboard["id"]] = dashboard
        stream = self._run.stream
        if stream is not None and stream.mapped is not None:
            self._desk._map(self._run, stream)
