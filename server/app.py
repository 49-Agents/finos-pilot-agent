"""The agent server: `python -m uvicorn server.app:app`.

Only the routes of docs/contracts/agent-server.md section 2. What a run is stands in `runs.py`.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.datastructures import UploadFile
from starlette.types import Message, Receive, Scope, Send

from server import debug, wire
from server.config import AGENT_DESCRIPTION, VERSION, Config
from server.context import Context
from server.data.files import pdf_reader
from server.identity import FetchKeys, Identity, NotAllowed, keys_from
from server.registry import Registry, module_if_there
from server.runs import Run, Runs, Stream, UnknownRun, new_id
from server.screen_channel import Desk

log = logging.getLogger("agent.app")
# Uvicorn shows its own start lines; ours belongs beside them.
start_log = logging.getLogger("uvicorn.error")

Brain = Callable[[Context], Awaitable[None]]

SWEEP_SECONDS = 60
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
# Longer bodies are parsed beside the event loop, so that other streams do not stutter.
SMALL_BODY = 1024 * 1024
# A page message holds at most 6,000 characters of result.
PAGE_MESSAGE_BYTES = 256 * 1024
# The chat ids of their app have 36 characters. A much longer value is none of theirs, and is not kept.
CHAT_ID_CHARS = 100

SETTINGS = {
    "lead-on-screen": {
        "type": "toggle",
        "label": "Lead me on screen",
        "description": "Opens pages, points at widgets and gives tours while it answers.",
        "default": True,
    },
    "act-for-me": {
        "type": "toggle",
        "label": "Act for me",
        "description": "Clicks, fills forms and builds dashboards when you ask. It asks before every change.",
        "default": True,
    },
    "show-steps": {
        "type": "toggle",
        "label": "Show steps",
        "description": "Lists what it does while it works.",
        "default": True,
    },
}


class BadBody(Exception):
    pass


class AnswerResponse(StreamingResponse):
    """Writes a run's stream, and tells the run whether the reader got all of it."""

    def __init__(self, stream: Stream, keep_alive: float) -> None:
        self._stream = stream
        self._whole = False
        super().__init__(self._read(keep_alive), media_type="text/event-stream", headers=SSE_HEADERS)

    async def _read(self, keep_alive: float) -> AsyncIterator[bytes]:
        async for chunk in self._stream.read(keep_alive):
            yield chunk
        self._whole = True

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._stream.left(self._whole)


def create_app(
    config: Config,
    *,
    brain: Brain | None = None,
    tools: Registry | None = None,
    fetch_keys: FetchKeys | None = None,
) -> FastAPI:
    """The app for `config`. Tests pass a brain, tools and keys of their own."""
    limits = config.limits
    identity = Identity(
        config.agent_origin, fetch_keys or keys_from(config.workspace_api_url), check=config.check_identity
    )
    desk = Desk(limits, config.agent_name)
    parts: dict[str, Any] = {"brain": brain, "tools": tools, "uploads": None}

    async def answer(run: Run) -> None:
        ctx = Context(run, parts["tools"], desk, config)
        if config.debug_commands and debug.is_command(run.question):
            await debug.answer(ctx)
        else:
            await desk.meet(run)
            await parts["brain"](ctx)

    runs = Runs(limits, answer, desk.knows, desk.shows_text)
    pdf_text = config.pdf_text and pdf_reader() is not None

    async def sweep() -> None:
        while True:
            await asyncio.sleep(SWEEP_SECONDS)
            for tidy in (runs.sweep, desk.sweep, identity.refresh):
                try:
                    tidy()
                except Exception:
                    # The next round comes all the same: without it nothing would ever be forgotten again.
                    log.exception("a round of tidying up failed")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        config.check()
        if parts["tools"] is None:
            parts["tools"] = Registry.load(config.tool_packages)
        if parts["brain"] is None:
            parts["brain"] = load(config.brain)
        parts["uploads"] = load(config.uploads, optional=True)
        if not config.check_identity:
            log.warning("IDENTITY_CHECK is off: anyone who reaches this port can ask as any user")
        start_log.info(
            "%s %s, brain %s, model %s, %d tools",
            config.agent_name,
            VERSION,
            config.brain,
            config.model or "none",
            len(parts["tools"]),
        )
        identity.refresh()
        sweeper = asyncio.create_task(sweep())
        try:
            yield
        finally:
            sweeper.cancel()
            identity.close()
            await runs.close()

    app = FastAPI(title=config.agent_name, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.runs = runs

    # ---- errors ----

    @app.exception_handler(NotAllowed)
    async def not_allowed(_: Request, error: NotAllowed) -> JSONResponse:
        return JSONResponse(_error(error.code, error.message), error.status)

    @app.exception_handler(UnknownRun)
    async def unknown_run(_: Request, __: UnknownRun) -> JSONResponse:
        return JSONResponse(_error("unknown_run", "There is no such run any more."))

    @app.exception_handler(BadBody)
    async def bad_body(_: Request, error: BadBody) -> JSONResponse:
        return JSONResponse(_error("bad_body", str(error)))

    async def read_body(request: Request, most: int = limits.body_bytes) -> Any:
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > most:
                raise BadBody("The request is too large.")
        try:
            if len(body) > SMALL_BODY:
                return await asyncio.to_thread(json.loads, body)
            return json.loads(body)
        except (ValueError, RecursionError):
            raise BadBody("The request is not valid JSON.") from None

    # ---- their app ----

    @app.get("/agents.json")
    async def agents() -> JSONResponse:
        return JSONResponse(descriptor(config, takes_files=parts["uploads"] is not None))

    @app.post("/v1/query")
    async def query(request: Request) -> AnswerResponse:
        user = await identity.user(request.headers)
        chat_id = named_chat(request) or new_id("chat")
        try:
            stream = runs.accept(user, chat_id, await read_body(request))
        except (BadBody, wire.BadRequest) as error:
            # Their chat shows an ERROR row, but only a bare failure for a refused request.
            start_log.info("query refused: %s", error)
            stream = Stream()
            stream.write(wire.row(str(error), "ERROR"))
            stream.close()
        return AnswerResponse(stream, limits.keep_alive)

    @app.post("/v1/files")
    async def files(request: Request) -> JSONResponse:
        """Their app wants its own list back, not our `{"ok": …}` object: the handler's value goes out as is.

        Reading a large document takes seconds. The handler runs in a thread with an event loop of its own, so
        the open answers go on meanwhile.
        """
        user = await identity.user(request.headers)
        if parts["uploads"] is None:
            return JSONResponse(_error("no_uploads", "This server takes no files."))
        if int(request.headers.get("content-length") or 0) > limits.body_bytes:
            raise BadBody("The files are too large.")
        chat = runs.chat(user, named_chat(request) or new_id("chat"))
        async with Request(request.scope, at_most(limits.body_bytes, request.receive)).form() as form:
            attached = [item for item in form.getlist("files") if isinstance(item, UploadFile)]
            chat.data  # noqa: B018  (made here, so that a run of this chat cannot make a second one meanwhile)
            return JSONResponse(await asyncio.to_thread(asyncio.run, parts["uploads"](chat, attached)))

    # ---- the page script ----

    @app.post("/v1/screen")
    async def screen(request: Request) -> dict[str, Any]:
        user = await identity.user(request.headers)
        return desk.receive(runs, user, await read_body(request, PAGE_MESSAGE_BYTES), named_chat(request))

    @app.post("/v1/runs/{run_id}/resume")
    async def resume(run_id: str, request: Request) -> dict[str, Any]:
        user = await identity.user(request.headers)
        desk.heard(user, named_chat(request))
        reason = runs.resume(user, run_id)
        return {"ok": True} if reason is None else {"ok": False, "reason": reason}

    # ---- the record ----

    @app.get("/v1/runs")
    async def list_runs(request: Request, chat: str | None = None) -> Response:
        found = runs.of(await identity.user(request.headers), chat)
        return _record({"runs": [run.summary() for run in found[: limits.runs_per_chat]]})

    @app.get("/v1/runs/{run_id}")
    async def one_run(run_id: str, request: Request) -> Response:
        return _record(runs.get(await identity.user(request.headers), run_id).record())

    @app.get("/v1/runs/{run_id}/work")
    async def work(run_id: str, request: Request) -> Response:
        run = runs.get(await identity.user(request.headers), run_id)
        return _record({"run": run.id, "work": run.work})

    @app.get("/v1/runs/{run_id}/events")
    async def events(run_id: str, request: Request, after: str = "") -> StreamingResponse:
        run = runs.get(await identity.user(request.headers), run_id)
        seen = after or request.headers.get("last-event-id") or "0"

        async def read() -> AsyncIterator[bytes]:
            async for event in run.watch(int(seen) if seen.isdecimal() else 0, limits.keep_alive):
                yield wire.KEEP_ALIVE if event is None else wire.sse(event["type"], event["data"], event["seq"])

        return StreamingResponse(read(), media_type="text/event-stream", headers=SSE_HEADERS)

    @app.post("/v1/runs/{run_id}/stop")
    async def stop(run_id: str, request: Request) -> dict[str, Any]:
        runs.get(await identity.user(request.headers), run_id).end("stopped", "user")
        return {"ok": True}

    @app.get("/v1/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "version": VERSION, "model": config.model or None, "pdf_text": pdf_text}

    return app


def named_chat(request: Request) -> str | None:
    """The chat that their app or the page names in a request."""
    chat_id = request.headers.get("x-trace-id")
    return chat_id if chat_id and len(chat_id) <= CHAT_ID_CHARS else None


def at_most(most: int, receive: Receive) -> Receive:
    """Reads a body and stops one that is longer than its header said, or that came without a length."""
    size = 0

    async def counted() -> Message:
        nonlocal size
        message = await receive()
        size += len(message.get("body", b""))
        if size > most:
            raise BadBody("The files are too large.")
        return message

    return counted


def descriptor(config: Config, *, takes_files: bool) -> dict[str, Any]:
    """`agents.json`: what their app reads when a user adds the agent."""
    entry: dict[str, Any] = {
        "name": config.agent_name,
        "description": AGENT_DESCRIPTION,
        "endpoints": {"query": "/v1/query"},
        "features": {
            "streaming": True,
            "widget-dashboard-select": True,
            "widget-dashboard-search": True,
            "widget-global-search": True,
            "mcp-tools": True,
            **SETTINGS,
        },
    }
    if takes_files:
        entry["endpoints"]["upload_docs"] = "/v1/files"
        entry["features"]["file-upload"] = True
    if models := models_of(config):
        entry["models"] = models
    return {config.agent_id: entry}


def models_of(config: Config) -> list[dict[str, str]]:
    """The models their app offers for picking: those the firm configured, else the one the server runs."""
    list_models = getattr(module_if_there("server.model"), "list_models", None)
    if list_models is not None:
        return list_models()
    return [{"id": config.model, "name": config.model}] if config.model else []


def load(path: str, *, optional: bool = False) -> Any:
    """`module:name`. With `optional`, None when there is no such module."""
    module_name, _, name = path.partition(":")
    module = module_if_there(module_name) if optional else importlib.import_module(module_name)
    return None if module is None else getattr(module, name)


def _record(data: dict[str, Any]) -> Response:
    """Parameters and rows of any kind may stand in a record, so it is written like the stream."""
    return Response(wire.dump({"ok": True} | data), media_type="application/json")


def _error(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": code, "message": message}


app = create_app(Config.from_env())
