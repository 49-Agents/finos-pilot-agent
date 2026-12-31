"""Ask the browser whether its data connections have finished loading."""

from __future__ import annotations

import asyncio
import weakref
from dataclasses import dataclass, field
from typing import Any

from server.registry import ToolError
from server.tools.catalog import call_workspace, current_dashboard, offered, shelf_of, tabs_of

# Allow for slow connections, but bound a chat's total wait.
WAIT_LIMIT = 20.0
FIRST_WAIT, NEXT_WAIT = 2.0, 3.0


@dataclass
class State:
    asked: bool = False
    backends: list[dict[str, Any]] = field(default_factory=list)
    saw_pending: bool = False
    completed: bool = False


_STATES: weakref.WeakKeyDictionary[Any, State] = weakref.WeakKeyDictionary()


def state(ctx: Any) -> State:
    return _STATES.setdefault(ctx.run, State())


def may_be_early(request: dict[str, Any]) -> bool:
    widgets = request.get("widgets") or {}
    extra = widgets.get("extra") or []
    if not any(isinstance(w, dict) and w.get("origin") and w["origin"] != "Workspace" for w in extra):
        return True
    present = {str(w.get("uuid")) for group in ("primary", "secondary") for w in widgets.get(group) or []
               if isinstance(w, dict) and w.get("uuid")}
    return any(str(w["widget_uuid"]) not in present for tab in tabs_of(current_dashboard(request)) for w in tab["widgets"])


def _behind(request: dict[str, Any], backends: list[dict[str, Any]]) -> bool:
    extra = (request.get("widgets") or {}).get("extra") or []
    return bool(extra) and any(isinstance(b.get("widget_count"), (int, float)) and b["widget_count"] > 0 for b in backends) and not any(
        isinstance(w, dict) and w.get("origin") and w["origin"] != "Workspace" for w in extra
    )


async def at_start(ctx: Any) -> None:
    shelf = shelf_of(ctx.run.chat)
    if not shelf.connections_loaded and not shelf.connections_unavailable and may_be_early(ctx.request):
        await check(ctx)


async def check(ctx: Any, *, force: bool = False, for_read: bool = False) -> State:
    shelf, current = shelf_of(ctx.run.chat), state(ctx)
    async with shelf.connections_lock:
        if shelf.connections_unavailable or (current.asked and not force):
            return current
        if not offered(ctx.request, "manage_backends"):
            shelf.connections_unavailable = True
            return current
        delay = FIRST_WAIT
        waiting = False
        current.saw_pending = False
        current.completed = False
        while True:
            current.asked = True
            try:
                result = await call_workspace(ctx, "manage_backends", {"operation": "list"})
                backends = result.get("backends") if isinstance(result, dict) else None
                if not isinstance(backends, list):
                    raise ToolError("no_result", "The workspace gave no connection list.")
            except ToolError as error:
                if error.code != "round_trips":
                    shelf.connections_unavailable = True
                return current
            except Exception:
                shelf.connections_unavailable = True
                return current
            current.backends = [b for b in backends if isinstance(b, dict)]
            shelf.connections_last = [{key: b[key] for key in ("name", "status", "widget_count") if key in b}
                                      for b in current.backends]
            current.completed = True
            pending = any(b.get("status") == "pending" for b in current.backends)
            current.saw_pending |= pending
            if not pending and not _behind(ctx.request, current.backends):
                shelf.connections_loaded = True
                return current
            shelf.connections_loaded = False
            left = WAIT_LIMIT - shelf.connections_waited
            if left <= 0:
                return current
            seconds = min(delay, left)
            if for_read and (ctx.run.limits.round_trips - ctx.run.round_trips - 1 < 3 or ctx.seconds_left - seconds < 60):
                return current
            if not waiting:
                ctx.step("Waiting for your data connections to load")
                waiting = True
            await asyncio.sleep(seconds)
            shelf.connections_waited += seconds
            delay = NEXT_WAIT
            if shelf.connections_waited >= WAIT_LIMIT:
                return current


def model_text(ctx: Any) -> str:
    current = state(ctx)
    backends = current.backends if current.asked else shelf_of(ctx.run.chat).connections_last
    lines = []
    for status, template in (
        ("pending", "Still loading in the user's browser when this question came: {}. Their widgets cannot be found or read yet. If the answer needs them, say so, and that asking again in a moment will work."),
        ("error", "Failed to load in the user's browser: {}. Its widgets are not available; the user can check it under Connections."),
    ):
        names = [str(b["name"]) for b in backends if b.get("status") == status and b.get("name")]
        if names:
            lines.append(template.format(", ".join(names)))
    return "\n".join(lines)
