"""What travels in an answer stream, and what a request's messages say.

The events are those of agent-server.md section 3: FINOS Workspace's own ones, and `screenCommand` and
`screenState`, which their app skips and the page script reads.
"""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

KEEP_ALIVE = b": k\n\n"
SCREEN_PATH = "/v1/screen"
WORKSPACE_SERVER = "workspace"

# Their app shows "The agent ended its reply without an answer" when a response held none of these.
_REPLIES = {"copilotMessageChunk", "copilotMessageArtifact", "copilotFunctionCall"}
# What makes up an answer: these are sent again when a chat lost them with a cut stream.
ANSWER_EVENTS = {
    "copilotMessageChunk",
    "copilotCitationCollection",
    "copilotMessageArtifact",
    "copilotPromptSuggestions",
}


# ---- writing ----


def dump(value: Any) -> str:
    """One line of JSON that their parser can read.

    Their parser stops the whole answer at the first line it cannot parse. It cuts a line at the
    characters U+2028 and U+2029, and it knows no NaN, so the text is ASCII only and NaN becomes null.
    """
    try:
        return json.dumps(value, allow_nan=False, separators=(",", ":"), default=str)
    except ValueError:
        return json.dumps(_finite(value), allow_nan=False, separators=(",", ":"), default=str)


def _finite(value: Any) -> Any:
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(key): _finite(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_finite(item) for item in value]
    return value


def sse(event: str, data: Any, number: int | None = None) -> bytes:
    head = f"id: {number}\n" if number is not None else ""
    return f"{head}event: {event}\ndata: {dump(data)}\n\n".encode()


@dataclass(frozen=True)
class Event:
    """One event for the open response."""

    name: str
    data: dict[str, Any]

    def encode(self) -> bytes:
        return sse(self.name, self.data)

    @property
    def replies(self) -> bool:
        if self.name == "copilotStatusUpdate":
            return self.data.get("eventType") == "ERROR"
        if self.name == "copilotMessageChunk":
            return bool(self.data.get("delta"))
        return self.name in _REPLIES


def text(delta: str) -> Event:
    return Event("copilotMessageChunk", {"delta": delta})


def row(message: str, level: str = "INFO", details: dict[str, Any] | None = None) -> Event:
    """A step row. Their app removes the last function call from the chat at an ERROR row, so ERROR is
    kept for the end of a run."""
    data: dict[str, Any] = {"eventType": level, "message": message, "group": "reasoning"}
    if details:
        data["details"] = [details]
    return Event("copilotStatusUpdate", data)


def cut() -> Event:
    """Draws nothing itself, but makes their chat draw the text it has collected (agent-server.md, 3a)."""
    return Event("copilotStatusUpdate", {"eventType": "INFO", "message": "", "hidden": True})


def citations(sources: Iterable[dict[str, Any]]) -> Event:
    """One chip per source in this block, in order of first mention."""
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for source in sources:
        key = tuple(source.get(field) for field in ("kind", "origin", "widget_id", "url", "name", "widget_uuid"))
        groups.setdefault(key, []).append(source)
    return Event("copilotCitationCollection", {"citations": [citation(*group) for group in groups.values()]})


def artifact(item: dict[str, Any]) -> Event:
    return Event("copilotMessageArtifact", item)


def suggestions(items: Iterable[str]) -> Event:
    return Event("copilotPromptSuggestions", {"suggestions": list(items)})


def function_call(function: str, input_arguments: dict[str, Any], extra_state: dict[str, Any]) -> Event:
    if not extra_state:
        raise ValueError("their app drops the data of a call whose extra_state is empty")
    return Event(
        "copilotFunctionCall",
        {"function": function, "input_arguments": input_arguments, "extra_state": extra_state},
    )


def screen_command(run: str, command_id: str, name: str, args: dict[str, Any], timeout_ms: int) -> Event:
    return Event(
        "screenCommand",
        {
            "v": 1,
            "id": command_id,
            "run": run,
            "name": name,
            "args": args,
            "reply_path": SCREEN_PATH,
            "timeout_ms": timeout_ms,
        },
    )


def screen_state(run: str, kind: str, data: Any) -> Event:
    return Event("screenState", {"v": 1, "run": run, "kind": kind, "data": data})


# ---- sources (agent-server.md section 7) ----

_CITATION_SPACE = uuid.UUID("5b0f6f0e-9a53-4f0a-8a35-0d9f3c1c7a11")


def _parameters(reads: list[dict[str, Any]]) -> dict[str, Any]:
    """The values to show on hover. Keep a shared value in its original type."""
    values: dict[str, list[Any]] = {}
    for args in reads:
        for key, value in args.items():
            seen = values.setdefault(key, [])
            if value not in seen:
                seen.append(value)
    result = {}
    for key, seen in values.items():
        if len(seen) == 1:
            result[key] = seen[0]
        else:
            parts = [value if isinstance(value, str) else dump(value) for value in seen[:12]]
            if len(seen) > 12:
                parts.append(f"and {len(seen) - 12} more")
            result[key] = ", ".join(parts)
    return result


def citation(source: dict[str, Any], *others: dict[str, Any]) -> dict[str, Any]:
    """The first read tells their widget how to open. The id and details cover all reads in the block."""
    kind = source.get("kind")
    name = source.get("name") or source.get("sid") or "Source"
    args = source.get("input_args") or {}
    reads = [args, *(other.get("input_args") or {} for other in others)]
    identity = [kind, source.get("origin"), source.get("widget_id"), source.get("url"), name, reads if others else args]
    details = {"Source type": kind, "Origin": source.get("origin"), "Data source": name}
    if source.get("url"):
        details |= {"link": source["url"], "title": name}
    details |= _parameters(reads) if others else args
    info = {
        "type": "web" if source.get("url") else "widget" if kind == "widget" else "file",
        "name": name,
        "origin": source.get("origin"),
        "widget_id": source.get("widget_id"),
        "uuid": source.get("widget_uuid"),
        "metadata": {"input_args": args}
        | {key: source.get(key) for key in ("widget_uuid", "sid", "tab_id", "dashboard_id")},
        "citable": True,
    }
    return {
        "id": str(uuid.uuid5(_CITATION_SPACE, json.dumps(identity, sort_keys=True, default=str))),
        "source_info": {key: value for key, value in info.items() if value is not None},
        "details": [{key: value for key, value in details.items() if value not in (None, "")}],
        "signature": "",
    }


def cites(events: Iterable[Event]) -> list[dict[str, Any]]:
    """The places a click on a citation can spotlight, for the citation events of an answer: only sources
    that stand on a dashboard, each once."""
    places: dict[tuple[Any, ...], dict[str, Any]] = {}
    for event in events:
        for cited in event.data["citations"] if event.name == "copilotCitationCollection" else ():
            place = cited["source_info"]["metadata"]
            if place.get("widget_uuid"):
                key = (place["widget_uuid"], place.get("dashboard_id"), place.get("tab_id"))
                places[key] = {
                    "widget": place["widget_uuid"],
                    "dashboard_id": place.get("dashboard_id"),
                    "tab_id": place.get("tab_id"),
                    "label": cited["source_info"]["name"],
                }
    return list(places.values())


# ---- the open dashboard, for the page's map ----


def open_place(request: dict[str, Any]) -> tuple[str, str]:
    """The ids of the dashboard and of the tab that a request came from; "" for what it does not say."""
    state = request.get("workspace_state")
    if not isinstance(state, dict) or not (dashboard := str(state.get("current_dashboard_uuid") or "")):
        return "", ""
    info = state.get("current_dashboard_info")
    known = isinstance(info, dict) and str(info.get("id") or dashboard) == dashboard
    return dashboard, str(info.get("current_tab_id") or "") if known else ""


NO_TAB = "__no_tab__"  # their name for the one tab of a dashboard without a navigation bar


def tabs_of(dashboard: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The tabs of a dashboard description (`workspace_state`, their snapshot and `manage_dashboard` agree), each with
    the widgets that stand on it.

    Their description names a widget on the tab it was made for and places it in the grid of the tab it stands on. The
    two differ for an artifact that was moved, and a widget whose tab was deleted is still named but stands nowhere."""
    tabs = [tab for tab in (dashboard or {}).get("tabs") or [] if isinstance(tab, dict)]
    grids = _grids(tabs)
    unseen, here = unplaced(dashboard), [[] for _ in tabs]
    for at, tab in enumerate(tabs):
        for widget in tab.get("widgets") or []:
            if not isinstance(widget, dict) or not widget.get("widget_uuid"):
                continue
            uuid = str(widget["widget_uuid"])
            if uuid not in unseen:
                stands = at if uuid in grids[at] else next((n for n, grid in enumerate(grids) if uuid in grid), at)
                here[stands].append(widget)
    return [
        {
            "id": str(tab.get("tab_id") or NO_TAB),
            "name": str(tab.get("tab_name") or tab.get("tab_id") or NO_TAB),
            "widgets": widgets,
            "layout": [place for place in tab.get("layout") or [] if isinstance(place, dict)],
        }
        for tab, widgets in zip(tabs, here, strict=True)
    ]


def unplaced(dashboard: Mapping[str, Any] | None) -> set[str]:
    """The widgets that are named but stand on no tab, so nobody sees them. None while a grid is not known."""
    tabs = [tab for tab in (dashboard or {}).get("tabs") or [] if isinstance(tab, dict)]
    placed = set().union(*_grids(tabs))
    only = len(tabs) == 1 and (tabs[0].get("tab_id") or NO_TAB) == NO_TAB
    if not placed or only or not all(isinstance(tab.get("layout"), list) for tab in tabs):
        return set()
    return {
        str(widget["widget_uuid"])
        for tab in tabs
        for widget in tab.get("widgets") or []
        if isinstance(widget, dict) and widget.get("widget_uuid")
    } - placed


def _grids(tabs: list[dict[str, Any]]) -> list[set[str]]:
    return [
        {str(place["widget_uuid"]) for place in tab.get("layout") or [] if isinstance(place, dict) and place.get("widget_uuid")}
        for tab in tabs
    ]


def open_dashboard(request: dict[str, Any]) -> dict[str, Any] | None:
    state = request.get("workspace_state")
    info = state.get("current_dashboard_info") if isinstance(state, dict) else None
    if not isinstance(info, dict) or not info.get("id"):
        return None
    return {"id": info["id"], "name": info.get("name") or "", "tabs": tab_map(info)}


def tab_map(dashboard: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The tabs in the shape of the page's `map` (screen-protocol.md section 2)."""
    return [
        {
            "id": tab["id"],
            "name": tab["name"],
            "widgets": [{"uuid": w["widget_uuid"], "name": str(w.get("name") or "")} for w in tab["widgets"]],
        }
        for tab in tabs_of(dashboard)
    ]


# ---- reading a request ----


class BadRequest(Exception):
    """The body is not a question their protocol allows."""


@dataclass(frozen=True)
class Question:
    """A human message: where it stands among all messages, and which one of the user's it is, from 1. Only the
    number stays: their app takes calls and results out of a chat, also those before the question."""

    index: int
    number: int
    text: str


def messages_of(body: Any) -> list[dict[str, Any]]:
    messages = body.get("messages") if isinstance(body, dict) else None
    if not isinstance(messages, list) or not all(isinstance(message, dict) for message in messages):
        raise BadRequest("The request holds no messages.")
    return messages


def last_question(messages: list[dict[str, Any]]) -> Question:
    for index in range(len(messages) - 1, -1, -1):
        if messages[index].get("role") == "human":
            number = sum(message.get("role") == "human" for message in messages[: index + 1])
            return Question(index, number, str(messages[index].get("content") or ""))
    raise BadRequest("The request holds no question.")


@dataclass(frozen=True)
class ToolMessage:
    """A result their browser sent back."""

    function: str
    input_arguments: dict[str, Any]
    data: list[Any]
    run: str | None
    call: str | None


def tool_messages(messages: list[dict[str, Any]], after: int) -> list[ToolMessage]:
    """The results since the question. `extra_state` went through the browser: only strings are believed."""
    found = []
    for message in messages[after + 1 :]:
        if message.get("role") != "tool":
            continue
        state = message.get("extra_state")
        state = state if isinstance(state, dict) else {}
        data = message.get("data")
        arguments = message.get("input_arguments")
        found.append(
            ToolMessage(
                function=str(message.get("function") or ""),
                input_arguments=arguments if isinstance(arguments, dict) else {},
                data=data if isinstance(data, list) else [] if data is None else [data],
                run=_string(state.get("run")),
                call=_string(state.get("call")),
            )
        )
    return found


def asked_for(messages: list[dict[str, Any]]) -> int:
    """What a request wants, as a number to compare: to hand over the result of one call, or an answer to the
    question. Two requests with the same number ask for the same thing."""
    results = tool_messages(messages, len(messages) - 2)
    if results:
        wanted = [results[0].function, results[0].input_arguments]
    else:
        question = last_question(messages)
        wanted = [question.index, question.text]
    return hash(json.dumps(wanted, sort_keys=True, default=str))


def _string(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def held_answer(messages: list[dict[str, Any]], after: int) -> str:
    """The answer text their chat holds since the question, with their markers for citations and artifacts."""
    return "".join(
        str(message.get("content") or "")
        for message in messages[after + 1 :]
        if message.get("role") == "ai" and not _records_a_call(message)
    )


def _records_a_call(message: dict[str, Any]) -> bool:
    content = str(message.get("content") or "")
    if not content.startswith("{"):
        return False
    try:
        value = json.loads(content)
    except ValueError:
        return False
    return isinstance(value, dict) and isinstance(value.get("function"), str)


# ---- the answer, and what of it a chat misses ----


class Answer:
    """Everything of the answer that their chat shows, in order, so that a part of it can be sent again.

    Their chat keeps an answer as text in which `<|start_citation_id|>` and `<|start_artifact_id|>` mark the
    places of citations and artifacts. After a cut stream the next request holds the part that their app had
    stored; `missing` lines the two up and returns the rest.
    """

    def __init__(self) -> None:
        self.events: list[Event] = []

    def add(self, event: Event) -> None:
        last = self.events[-1] if self.events else None
        if last and last.name == event.name == "copilotMessageChunk":
            self.events[-1] = text(last.data["delta"] + event.data["delta"])
        else:
            self.events.append(event)

    @property
    def text(self) -> str:
        return "".join(event.data["delta"] for event in self.events if event.name == "copilotMessageChunk")

    def missing(self, held: str) -> list[Event]:
        """What a chat that holds `held` still needs. White space does not count: their app changes some."""
        held = _dense(held)
        for index, event in enumerate(self.events):
            if not held:
                return self.events[index:]
            shown = _dense(shown_as(event))
            if held.startswith(shown):
                held = held[len(shown) :]
                continue
            if event.name != "copilotMessageChunk":
                return self.events[index:]
            rest = text(_after(event.data["delta"], _common(shown, held)))
            return [rest, *self.events[index + 1 :]]
        return []


def shown_as(event: Event) -> str:
    """How an event stands in the text of their chat."""
    match event.name:
        case "copilotMessageChunk":
            return event.data["delta"]
        case "copilotCitationCollection":
            return "".join(
                f"<|start_citation_id|>{cited['id']}<|end_citation_id|>" for cited in event.data["citations"]
            )
        case "copilotMessageArtifact":
            return f"<|start_artifact_id|>{event.data.get('name')}<|end_artifact_id|>"
    return ""


def _dense(value: str) -> str:
    return "".join(value.split())


def _common(one: str, other: str) -> int:
    count = 0
    for a, b in zip(one, other, strict=False):
        if a != b:
            break
        count += 1
    return count


def _after(value: str, dense_count: int) -> str:
    """`value` without its first `dense_count` characters that are no white space."""
    for index, character in enumerate(value):
        if not dense_count:
            return value[index:]
        if not character.isspace():
            dense_count -= 1
    return ""
