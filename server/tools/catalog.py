"""The map of what the user has: widgets, attached files, loaded tables, skills and dashboards.

Three tools stand on it: `find_data` (search), `workspace_map` (dashboards, tabs, widgets) and `go_to`. The
other tool modules read the request through this one (which widgets are on screen, which of the workspace's
tools are offered) and keep what must last between two questions of a chat on the chat's `Shelf`.
"""

from __future__ import annotations

import asyncio
import copy
import json
import math
import re
import threading
import time
import weakref
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
from typing import Any

import jsonschema

from server.data.cards import clip, cut
from server.registry import Result, Tool, ToolError
from server.wire import NO_TAB, tab_map, tabs_of, unplaced

WORKSPACE = "workspace"
AGENT_TOOLS = "agent-tools"  # their document and web tools, which refuse our agent
RESULT_CHARS = 5900  # of one tool result, under the cap of 6,000 that holds for all of them
HITS = 8
HIT_CHARS = 1200  # of a whole `find_data` answer
MOST_SOURCES = 5  # named in the line about what it did not show
KEPT_MAP_SECONDS = 300


# ---- what the tools keep of one chat ----


class Shelf:
    """What the tools keep of one chat between questions. It goes when the chat goes."""

    def __init__(self) -> None:
        self.files: dict[str, Any] = {}  # attached files by their uuid (uploads.KeptFile)
        self.reads: dict[str, Any] = {}  # what was read, by widget and parameters (reads.KeptRead)
        self.options: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self.not_known: dict[str, float] = {}  # when their app last did not know a widget after several tries (reads)
        self.skills: dict[str, dict[str, Any]] = {}
        self.listed: list[dict[str, Any]] | None = None  # their widget list, when the request brings none
        self.widget_list_task: asyncio.Task[list[dict[str, Any]] | None] | None = None
        self.snapshot: tuple[float, dict[str, Any]] | None = None
        self.dashboards: dict[str, tuple[float, dict[str, Any]]] = {}  # tabs and widgets by dashboard id
        self.pending: Any = None  # a change the user was asked about in the chat (consent.Pending)
        self.declined: set[tuple[str, str]] = set()  # (run id, deed) the user said no to
        self.unverified: dict[str, str] = {}  # deeds that may or may not have happened: the run that tried
        self.done: tuple[str, ...] = ()  # the change carried out after a yes in the chat (consent.answer)
        self.listing: tuple[Any, Catalog] | None = None  # the catalog of the latest request
        self.connections_loaded = False
        self.connections_unavailable = False
        self.connections_waited = 0.0
        self.connections_last: list[dict[str, Any]] = []
        self.connections_lock = asyncio.Lock()
        self.dashboard_widgets: dict[str, dict[str, Any]] = {}

    def forget_map(self) -> None:
        """After a change: what was known of the workspace may be wrong now."""
        self.snapshot = None
        self.dashboards.clear()
        self.connections_loaded = False
        self.connections_waited = 0.0
        self.connections_last.clear()
        self.dashboard_widgets.clear()
        self.listed = None
        self.listing = None


_SHELVES: weakref.WeakKeyDictionary[Any, Shelf] = weakref.WeakKeyDictionary()
SHELF_LOCK = threading.Lock()  # an upload is taken in on a thread of its own, while the chat may be answering


def shelf_of(chat: Any) -> Shelf:
    with SHELF_LOCK:
        shelf = _SHELVES.get(chat)
        if shelf is None:
            shelf = _SHELVES[chat] = Shelf()
        return shelf


# ---- the request ----


def offered(request: Mapping[str, Any], tool: str, server: str = WORKSPACE) -> dict[str, Any] | None:
    """The entry of a tool in the request's `tools`, the only place a server or tool name is taken from: a call
    with a server that does not exist ends the user's turn with no result."""
    for entry in request.get("tools") or []:
        if isinstance(entry, dict) and entry.get("server_id") == server and entry.get("tool_name") == tool:
            return entry
    return None


def schema_problem(schema: Any, value: Any) -> str | None:
    """What is wrong with `value` by a schema that came with the request. A schema we cannot use says nothing."""
    if not isinstance(schema, dict) or not schema:
        return None
    try:
        validator = jsonschema.Draft202012Validator(schema)
        problem = jsonschema.exceptions.best_match(validator.iter_errors(value))
    except Exception:  # their schema, not ours: the browser will say what it does not like
        return None
    if problem is None:
        return None
    at = ".".join(str(part) for part in problem.absolute_path)
    return clip(f"`{at}`: {problem.message}" if at else problem.message, 300)


async def call_workspace(
    ctx: Any, tool: str, params: dict[str, Any], label: str | None = None, *, changes: bool = False
) -> Any:
    """Runs one of the workspace's own tools after checking the arguments against the request's schema."""
    entry = offered(ctx.request, tool)
    if entry is None:
        raise ToolError("not_available", f"This user's workspace does not offer {tool}. Do without it.")
    params = {name: value for name, value in params.items() if value is not None}
    if problem := schema_problem(entry.get("input_schema"), params):
        raise ToolError("bad_args", f"{tool} takes other arguments here: {problem}")
    return await ctx.browser.workspace(tool, params, label, changes=changes)


def current_dashboard(request: Mapping[str, Any]) -> dict[str, Any] | None:
    """The open dashboard as `workspace_state` describes it, or None on a page without one."""
    state = request.get("workspace_state")
    if not isinstance(state, dict) or not state.get("current_dashboard_uuid"):
        return None
    uuid = str(state["current_dashboard_uuid"])
    info = state.get("current_dashboard_info")
    if isinstance(info, dict) and str(info.get("id") or uuid) == uuid:
        return info | {"id": uuid}
    return {"id": uuid, "name": "", "tabs": []}


def as_map(dashboard: Mapping[str, Any]) -> dict[str, Any]:
    """A dashboard description in the shape of the page's `map` (screen-protocol.md section 2)."""
    return {"id": str(dashboard.get("id")), "name": str(dashboard.get("name") or ""), "tabs": tab_map(dashboard)}


# ---- widgets ----

# The types their app draws itself (frontend/src/lib/types/app.ts); widget plugins add all others.
_OWN_TYPES = frozenset({"", "custom", "html", "iframe", "markdown", "mcp_app", "newsfeed", "pdf"})


@dataclass
class Param:
    name: str
    type: str = "text"
    default: Any = None
    current: Any = None
    options: list[Any] = field(default_factory=list)  # the values, when the widget lists them itself
    multi: bool = False
    lookup: bool = False  # the values come from the backend (param_options)
    needs: list[tuple[str, str]] = field(default_factory=list)  # (name the lookup takes, parameter it is from)
    fixed: dict[str, Any] = field(default_factory=dict)  # values the lookup always takes

    def brief(self, with_current: bool) -> str:
        line = self.name
        value = self.current if with_current and self.current not in (None, "") else self.default
        if value not in (None, "", []):
            line += f"={clip(_word(value), 24)}"
        if self.lookup:
            line += " (look up)"
        elif self.options:
            listed = "|".join(_word(option) for option in self.options[:5])
            line += f" [{clip(listed, 48)}{'|…' if len(self.options) > 5 else ''}]"
        elif self.type not in ("text", ""):
            line += f" ({self.type})"
        return line


def params_of(raw: Any) -> list[Param]:
    """Parameters as the request lists them (`name`, `current_value`), or as `get_widget_schema` does
    (`param_name`, `value`)."""
    found = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("param_name") or item.get("paramName")
        if not name or item.get("type") in ("form", "button"):
            continue
        kind = str(item.get("type") or "text")
        needs, fixed = _lookup_needs(item.get("options_params"))
        options = item.get("options") or []
        found.append(
            Param(
                name=str(name),
                type=kind,
                default=item.get("default_value", item.get("value")),
                current=item.get("current_value", item.get("value")),
                options=[o.get("value") if isinstance(o, dict) else o for o in options],
                multi=bool(item.get("multi_select") or item.get("multiple")),
                lookup=kind == "endpoint" or bool(item.get("get_options")),
                needs=needs,
                fixed=fixed,
            )
        )
    return found


def _lookup_needs(raw: Any) -> tuple[list[tuple[str, str]], dict[str, Any]]:
    """What a lookup of values takes: from other parameters (`$country`) or as it stands. The request lists it
    as `[{"name", "inherit_value_from" or "value"}]`, `get_widget_schema` as `{name: "$country"}`."""
    needs, fixed = [], {}
    if isinstance(raw, dict):
        for name, value in raw.items():
            if str(value).startswith("$"):
                needs.append((name, str(value)[1:]))
            else:
                fixed[name] = value
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict) and item.get("name"):
            if item.get("value") is not None and not item.get("inherit_value_from"):
                fixed[str(item["name"])] = item["value"]
            else:
                needs.append((str(item["name"]), str(item.get("inherit_value_from") or item["name"])))
    return needs, fixed


@dataclass
class Widget:
    """A widget of the catalog, one instance of it on a dashboard, or an attached file."""

    ref: str
    name: str
    origin: str = ""
    widget_id: str = ""
    description: str = ""
    widget_type: str = ""
    category: str = ""
    raw_params: list[Any] | None = None  # as they came; read when first needed
    columns: list[str] = field(default_factory=list)
    uuid: str = ""
    dashboard_id: str = ""
    tab_id: str = ""
    tab: str = ""
    current_tab: bool = False
    on_screen: bool = False  # on the open dashboard
    picked: bool = False  # the user put it into the chat
    artifact: bool = False  # made from a plugin artifact; its rows go away with its dashboard
    file: str = ""  # the uuid of an attached file
    mapped_only: bool = False  # the request has not described this dashboard instance

    @cached_property
    def params(self) -> list[Param] | None:
        """None when nothing is known of them."""
        return None if self.raw_params is None else params_of(self.raw_params)

    def copy(self) -> Widget:
        return copy.copy(self)

    @property
    def framed(self) -> bool:
        """A backend's widget of a plugin type. Named by its uuid it is read from its frame, without the uuid
        from its endpoint; both give every row. We leave the uuid out, because the parameters we send are then
        the ones the result was read with. By uuid, the frame answers with its own, and nothing in the result
        says which."""
        return self.widget_type not in _OWN_TYPES and not self.artifact

    def values(self) -> dict[str, Any]:
        """What its parameters are set to now on its dashboard, or their defaults."""
        found = {}
        for param in self.params or []:
            value = param.current if self.uuid and param.current not in (None, "", []) else param.default
            if value not in (None, "", []):
                found[param.name] = value
        return found

    def check_args(self, args: Mapping[str, Any]) -> None:
        """Refuses arguments the widget does not declare, before the browser is asked for anything."""
        if self.params is None or not args:
            return
        declared = {param.name: param for param in self.params}
        if unknown := [name for name in args if name not in declared]:
            listed = ", ".join(declared) or "none"
            raise ToolError(
                "bad_args", f"{self.name} has no parameter {', '.join(unknown)}. Its parameters: {listed}."
            )
        for name, given in args.items():
            param = declared[name]
            if param.lookup or not param.options or given in (None, ""):
                continue
            allowed = {_word(option).lower() for option in param.options}
            values = given if isinstance(given, list) else [given]
            if param.multi and isinstance(given, str):
                values = given.split(",")
            if bad := [value for value in values if _word(value).strip().lower() not in allowed]:
                listed = ", ".join(_word(option) for option in param.options[:20])
                raise ToolError(
                    "bad_args", f"{self.name}: {name} cannot be {clip(_word(bad[0]), 40)}. Choose from: {listed}."
                )


def _word(value: Any) -> str:
    """A parameter value as a user would write it."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return ",".join(_word(item) for item in value)
    return json.dumps(value, default=str)


_UUID = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){0,3}(?:-[0-9a-f]{0,12})?$", re.IGNORECASE)


class Catalog:
    """Every widget the request knows, and the dashboards the shelf knows, addressed by short ids.

    A widget's id is `origin/widget_id`. It stands for the instance on screen when there is one, so that a read
    gets what the user sees; a second instance of the same widget adds `#` and the start of its uuid.
    """

    def __init__(self, request: Mapping[str, Any], shelf: Shelf, listed: list[dict[str, Any]] | None = None) -> None:
        widgets = request.get("widgets") if isinstance(request.get("widgets"), dict) else {}
        dashboard = current_dashboard(request)
        places = {
            str(widget["widget_uuid"]): (tab, widget)
            for tab in tabs_of(dashboard)
            for widget in tab["widgets"]
        }
        open_tab = str((dashboard or {}).get("current_tab_id") or "")
        self.dashboard_id = str(dashboard["id"]) if dashboard else ""
        self.known: dict[tuple[str, str], Widget] = {}
        self.instances: list[Widget] = []
        self.files: list[Widget] = []
        self._shelf = shelf
        self._open = dashboard

        for raw in widgets.get("extra") or listed or shelf.listed or []:
            if widget := _widget(raw):
                self.known.setdefault((widget.origin, widget.widget_id), widget)

        by_uuid: dict[str, Widget] = {}
        unseen = unplaced(dashboard)
        for source, picked in (("primary", True), ("secondary", False)):
            for raw in widgets.get(source) or []:
                widget = _widget(raw)
                if widget is None or widget.uuid in unseen:
                    continue
                if widget.widget_id.startswith("file-"):
                    widget.file, widget.picked = widget.widget_id[5:], True
                    self.files.append(widget)
                    continue
                widget.picked = picked
                if not widget.uuid:
                    known = self.known.get((widget.origin, widget.widget_id))
                    if known:
                        known.picked = known.picked or picked
                    else:
                        self.known[widget.origin, widget.widget_id] = widget
                    continue
                if widget.uuid in by_uuid:
                    by_uuid[widget.uuid].picked = by_uuid[widget.uuid].picked or picked
                    continue
                # `secondary` outlives its dashboard: only what stands on the open one is on screen.
                place = places.get(widget.uuid)
                widget.on_screen = place is not None
                if place:
                    widget.dashboard_id = self.dashboard_id
                    widget.tab_id, widget.tab = place[0]["id"], place[0]["name"]
                    widget.current_tab = widget.tab_id == open_tab
                else:
                    self._place(widget)
                by_uuid[widget.uuid] = widget
                self.instances.append(widget)

        # The dashboard can name instances that the request has not described yet.
        for uuid, (tab, raw) in places.items():
            if uuid not in by_uuid:
                known = shelf.dashboard_widgets.get(uuid)
                widget = _widget(known) if known else None
                if widget is None:
                    widget = Widget(ref=f"widget:{uuid[:8]}", name=str(raw.get("name") or uuid[:8]))
                widget.uuid, widget.dashboard_id = uuid, self.dashboard_id
                widget.tab_id, widget.tab = tab["id"], tab["name"]
                widget.current_tab, widget.on_screen, widget.mapped_only = tab["id"] == open_tab, True, True
                by_uuid[uuid] = widget
                self.instances.append(widget)

        for file in self.files:
            twins = [other for other in self.files if other.name == file.name]
            file.ref = file.name if len(twins) == 1 else f"{file.name}#{file.file[:8]}"

        seen: dict[tuple[str, str], int] = {}
        for widget in sorted(self.instances, key=_preference):
            if not widget.widget_id:
                continue
            key = (widget.origin, widget.widget_id)
            seen[key] = seen.get(key, 0) + 1
            if widget.widget_id == widget.uuid:
                widget.ref = f"widget:{widget.uuid[:8]}"
            elif seen[key] > 1:
                widget.ref = f"{widget.origin}/{widget.widget_id}#{widget.uuid[:8]}"
            if catalog := self.known.get(key):
                widget.description = widget.description or catalog.description
                widget.category = widget.category or catalog.category

    def _place(self, widget: Widget) -> None:
        """The dashboard of a widget that is not on screen, when a kept map knows it."""
        for dashboard_id, (_, dashboard) in self._shelf.dashboards.items():
            for tab in tabs_of(dashboard):
                if any(str(w["widget_uuid"]) == widget.uuid for w in tab["widgets"]):
                    widget.dashboard_id, widget.tab_id, widget.tab = dashboard_id, tab["id"], tab["name"]
                    return

    def listed(self) -> list[Widget]:
        """One entry per widget for a search: instances stand for their catalog widget."""
        covered = {(widget.origin, widget.widget_id) for widget in self.instances}
        rest = [widget for key, widget in self.known.items() if key not in covered]
        return [*self.instances, *rest, *self.files]

    def resolve(self, ref: str) -> Widget:
        """The widget or file the model means, or a ToolError that names what it could have meant."""
        wanted = ref.strip()
        low = wanted.lower()
        everything = self.listed()
        for widget in everything:
            if widget.ref.lower() == low:
                return widget

        uuid = low.removeprefix("widget:")
        if _UUID.match(uuid):
            found = [widget for widget in self.instances if widget.uuid.lower().startswith(uuid)]
            found = found or self._mapped(lambda u, _: u.lower().startswith(uuid))
            if len(found) == 1:
                return found[0]

        by_key = [w for w in self.instances if f"{w.origin}/{w.widget_id}".lower() == low]
        if by_key:
            return min(by_key, key=_preference)
        for (origin, widget_id), widget in self.known.items():
            if f"{origin}/{widget_id}".lower() == low:
                return widget

        named = [w for w in everything if w.name.lower() == low]
        mapped = [w for w in named if w.on_screen and not w.widget_id]
        if len(mapped) == 1 and all(w is mapped[0] or not w.uuid for w in named):
            return mapped[0]

        for test in (
            lambda w: bool(w.file) and low in (w.file.lower(), f"file-{w.file}".lower(), w.name.lower()),
            lambda w: w.widget_id.lower() == low,
            lambda w: w.name.lower() == low,
        ):
            found = [widget for widget in everything if test(widget)]
            if len({(w.origin, w.widget_id) for w in found}) == 1:
                return min(found, key=_preference)
            if found:
                names = ", ".join(w.ref for w in found[:5])
                raise ToolError("ambiguous", f"'{clip(wanted, 60)}' could be {names}. Use one of these ids.")
        placed = self._mapped(lambda _, name: name.lower() == low)
        if len(placed) == 1:
            return placed[0]
        if placed:
            names = ", ".join(f"{w.ref} (tab {w.tab})" for w in placed[:5])
            raise ToolError("ambiguous", f"Several widgets are called '{clip(wanted, 60)}': {names}.")

        close = search([_hit(widget) for widget in everything], wanted, 3)
        hint = f" Did you mean {', '.join(hit.ref for hit in close)}?" if close else " Use find_data."
        raise ToolError("unknown_source", f"Nothing is called '{clip(wanted, 60)}'.{hint}")

    def _mapped(self, test: Callable[[str, str], bool]) -> list[Widget]:
        """Widgets known from a map only, on the open dashboard or another: uuid, name and dashboard. `test`
        takes the uuid and the name."""
        found: dict[str, Widget] = {}  # by uuid: the latest map of a widget counts
        maps = {dashboard_id: dashboard for dashboard_id, (_, dashboard) in self._shelf.dashboards.items()}
        if self._open:
            maps[self.dashboard_id] = self._open
        for dashboard_id, dashboard in maps.items():
            for tab in tabs_of(dashboard):
                for w in tab["widgets"]:
                    full, name = str(w["widget_uuid"]), str(w.get("name") or "")
                    if test(full, name):
                        found[full] = Widget(
                            ref=f"widget:{full[:8]}", name=name or full[:8], uuid=full,
                            dashboard_id=dashboard_id, tab_id=tab["id"], tab=tab["name"],
                            on_screen=dashboard_id == self.dashboard_id,
                        )
        return list(found.values())


def catalog_of(ctx: Any) -> Catalog:
    """The catalog of the latest request, built once for each."""
    shelf = shelf_of(ctx.run.chat)
    maps = tuple(id(dashboard) for _, dashboard in shelf.dashboards.values())
    key = (ctx.request, maps, len(shelf.listed or ()))
    if shelf.listing is not None:
        (request, *seen), catalog = shelf.listing
        if request is key[0] and tuple(seen) == key[1:]:
            return catalog
    catalog = Catalog(ctx.request, shelf)
    shelf.listing = (key, catalog)
    return catalog


def _widget(raw: Any) -> Widget | None:
    """A widget as the request or `list_available_widgets` describes it."""
    if not isinstance(raw, dict) or not raw.get("widget_id"):
        return None
    origin, widget_id = str(raw.get("origin") or ""), str(raw["widget_id"])
    metadata = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
    category, under = raw.get("category"), raw.get("sub_category")
    category = f"{category} {under}" if category and under else str(category or under or "")
    return Widget(
        ref=f"{origin}/{widget_id}",
        name=str(raw.get("name") or widget_id),
        origin=origin,
        widget_id=widget_id,
        description=str(raw.get("description") or ""),
        widget_type=str(raw.get("widget_type") or ""),
        category=category,
        raw_params=(raw["params"] or []) if "params" in raw else None,
        columns=[str(column) for column in raw.get("columns") or []],
        uuid=str(raw.get("uuid") or ""),
        artifact=raw.get("widget_type") == "plugin" and (origin == "Workspace" or "fromArtifact" in metadata),
    )


def _preference(widget: Widget) -> tuple[bool, bool, bool]:
    """Which of several instances an id stands for: the picked one, then the one in view."""
    return (not widget.picked, not widget.current_tab, not widget.on_screen)


# ---- search ----

# Where camelCase turns: written from the capital, which is rare, so that the scan is quick.
_CAMEL = re.compile(r"[A-Z](?<=[a-z0-9].)")
_TOKEN = re.compile(r"[^\W_]+")
_STOP = frozenset(
    "a an and are at be by can data do find for from get give how i in is it me my of on or our show that the "
    "their them there these this to us we what when where which who widget widgets with you your".split()
)


# Words that mean the same in the catalog of a fund: whoever asks for one of a line also finds the others.
_ALIKE = (
    ("earnings", "results", "report"),
    ("guidance", "outlook", "forecast"),
    ("filing", "release", "8-K"),
    ("P&L", "profit and loss", "performance"),
    ("price", "quote", "close"),
    ("holdings", "positions", "book"),
    ("risk", "VaR", "volatility"),
)
_ALIKE_WORTH = 0.7  # of the word itself


@lru_cache(maxsize=16_384)  # a catalog repeats its origins, categories and parameter names
def words(text: str) -> tuple[str, ...]:
    return tuple(map(_stem, spelled(text)))


def spelled(text: str) -> list[str]:
    """The words of a text or of a name like `listOpen_orders`, as they are written."""
    return _TOKEN.findall(_CAMEL.sub(r" \g<0>", text).lower())


@lru_cache(maxsize=16_384)
def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss") and word != "news":
        return word[:-1]
    return word


# Words that say one thing only together. `daily_pnl` holds the one word already, "P&L" two letters.
_AS_ONE = {" p l ": "pnl", " profit and loss ": "pnl", " 8 k ": "8k", " value at risk ": "var"}


@lru_cache(maxsize=16_384)
def _searched(text: str) -> tuple[str, ...]:
    """The words of a text for the search: its own, and one for each expression of several words."""
    own = words.__wrapped__(text)  # kept once is enough
    line = f" {' '.join(own)} "
    return own + tuple(one for several, one in _AS_ONE.items() if several in line)


_ALIKE_LINES = [frozenset(_searched(member)[-1] for member in line) for line in _ALIKE]


@lru_cache(maxsize=1024)
def _others(word: str) -> frozenset[str]:
    """The words that mean the same as this one, also as it is in "reporting" or "closed"."""
    for line in _ALIKE_LINES:
        if any(word == one or (len(one) >= 5 and word.startswith(one)) for one in line):
            return line
    return frozenset()


@dataclass
class Hit:
    """One thing a search can find."""

    ref: str
    name: str
    description: str = ""
    facts: str = ""  # where it is and what it takes
    fields: tuple[tuple[str, float], ...] = ()  # (text, weight)
    boost: float = 0.0
    about: Callable[[], str] | None = None  # writes the facts of a hit that is shown, when that costs


def _facts(widget: Widget) -> str:
    """Where a widget is and what it takes."""
    where = ""
    if widget.on_screen:
        where = "on screen" + (f", tab {widget.tab}" if widget.tab and widget.tab_id != NO_TAB else "")
        if not widget.widget_id:
            where += "; read it by this id to get it as the user has set it"
    elif widget.uuid:
        where = "on another dashboard"
    if widget.file:
        where = "attached file"
    elif widget.picked:
        where = f"picked by the user, {where}" if where else "picked by the user"
    if not widget.params:
        return where
    listed = "; ".join(param.brief(bool(widget.uuid)) for param in widget.params[:4])
    more = f"; +{len(widget.params) - 4} more" if len(widget.params) > 4 else ""
    return f"{where} | params: {listed}{more}".lstrip(" |")


def _hit(widget: Widget) -> Hit:
    described = " ".join(
        str(param.get("name") or "") for param in widget.raw_params or () if isinstance(param, dict)
    )
    return Hit(
        ref=widget.ref,
        name=widget.name,
        description=widget.description,
        about=lambda: _facts(widget),
        fields=(
            (widget.name, 3.0),
            (widget.widget_id if widget.widget_id != widget.uuid else "", 2.0),
            (widget.category, 1.5),
            (" ".join(widget.columns), 1.5),
            (widget.description, 1.0),
            (widget.origin, 1.0),
            (described, 0.5),
        ),
        boost=1.0 if widget.picked else 0.4 if widget.on_screen else 0.0,
    )


def search(hits: list[Hit], query: str, limit: int = HITS) -> list[Hit]:
    """The best matches first: rare words count more, a word in a name more than one in a description, and a
    word that only begins alike counts less than the word itself."""
    asked = [word for word in dict.fromkeys(_searched(query)) if word not in _STOP] or list(words(query))
    if not asked or not hits:
        return []
    documents = [[(_searched(text), weight) for text, weight in hit.fields if text] for hit in hits]
    vocabulary: set[str] = set()
    for fields in documents:
        for tokens, _ in fields:
            vocabulary.update(tokens)

    # The words of the catalog that each asked word can stand for, and how well.
    stands_for: list[dict[str, float]] = []
    for word in asked:
        terms = {word: 1.0} if word in vocabulary else {}
        if len(word) >= 3:
            for term in vocabulary:
                if term.startswith(word):
                    terms.setdefault(term, 0.6)
        for length in range(4, len(word)):
            if word[:length] in vocabulary:
                terms.setdefault(word[:length], 0.5)
        for other in _others(word):
            if other in vocabulary:
                terms.setdefault(other, _ALIKE_WORTH)
        stands_for.append(terms)

    # Where those words stand, each at the weight of the best field that holds it.
    postings: dict[str, dict[int, float]] = {term: {} for terms in stands_for for term in terms}
    wanted = set(postings)
    for number, fields in enumerate(documents):
        for tokens, weight in fields:
            for term in wanted.intersection(tokens):
                if weight > postings[term].get(number, 0):
                    postings[term][number] = weight

    scores: dict[int, float] = {}
    matched: dict[int, int] = {}
    for terms in stands_for:
        best: dict[int, float] = {}
        for term, factor in terms.items():
            found = postings[term]
            worth = factor * math.log(1 + len(hits) / len(found))
            for number, weight in found.items():
                if weight * worth > best.get(number, 0):
                    best[number] = weight * worth
        for number, score in best.items():
            scores[number] = scores.get(number, 0) + score
            matched[number] = matched.get(number, 0) + 1

    def rank(number: int) -> tuple[float, int]:
        coverage = matched[number] / len(asked)
        return (-(scores[number] * (0.5 + coverage) + hits[number].boost), number)

    return [hits[number] for number in sorted(scores, key=rank)[:limit]]


def render_hits(hits: list[Hit], budget: int) -> str:
    """One line for each hit, all within `budget`: id and facts always, names and descriptions as room allows."""
    if not hits:
        return ""
    share = budget // len(hits) - 1
    lines = []
    for hit in hits:
        head = f"- {hit.ref}"
        if words(hit.name) != words(hit.ref.split("/", 1)[-1]):
            head += f' "{clip(hit.name, 40)}"'
        known = hit.about() if hit.about else hit.facts
        facts = f" [{clip(known, max(20, share - len(head) - 3))}]" if known else ""
        room = share - len(head) - len(facts) - 2
        description = f": {clip(hit.description, room)}" if hit.description and room >= 20 else ""
        lines.append(cut(head + description + facts, share))
    return "\n".join(lines)


# ---- find_data ----


def skill_hits(request: Mapping[str, Any]) -> list[Hit]:
    """The skills the request lists."""
    return [
        Hit(
            ref=f"skill:{skill['slug']}",
            name=str(skill["slug"]),
            description=str(skill.get("description") or ""),
            facts="skill; read it with use_skill",
            fields=((str(skill["slug"]), 3.0), (str(skill.get("description") or ""), 1.0)),
        )
        for skill in request.get("skills_catalog") or []
        if isinstance(skill, dict) and skill.get("slug")
    ]


def _table_hits(listing: list[dict[str, Any]], files: set[str]) -> list[Hit]:
    """What this chat holds already; a file that is listed as a file is not listed again."""
    found = []
    for entry in listing:
        if entry["name"] in files:
            continue
        size = f"{entry['rows']} rows" if entry.get("rows") is not None else str(entry.get("kind"))
        found.append(
            Hit(
                ref=entry["id"],
                name=entry["name"],
                description=", ".join(entry.get("columns") or []),
                facts=f"loaded, {size}, source {entry['sid']}",
                fields=((entry["name"], 3.0), (" ".join(entry.get("columns") or []), 1.5)),
                boost=0.2,
            )
        )
    return found


def _file_hits(catalog: Catalog, shelf: Shelf, listing: list[dict[str, Any]], data_sources: Mapping[str, Any]) -> list[Hit]:
    """The attached files: those of the request, and those of earlier questions that the chat still holds."""
    named = {}
    for widget in catalog.files:
        hit = named[widget.file] = _hit(widget)
        hit.facts, hit.about = _facts(widget), None
    for uuid, file in list(shelf.files.items()):
        named.setdefault(
            uuid, Hit(ref=file.name, name=file.name, facts="attached file", fields=((file.name, 3.0),), boost=0.5)
        )
    for uuid, hit in named.items():
        loaded = [
            f"{entry['id']} ({entry['rows']} rows)" if entry.get("rows") is not None else entry["id"]
            for entry in listing
            if (data_sources.get(entry["sid"]) or {}).get("widget_id") == f"file-{uuid}"
        ]
        if loaded:
            hit.facts += f", loaded as {', '.join(loaded)}"
    return list(named.values())


def _overview(catalog: Catalog, hits: list[Hit], tables: list[Hit]) -> str:
    """What there is, for a question like "what data do I have?"."""
    origins: dict[str, list[str]] = {}
    for widget in catalog.listed():
        if not widget.file and widget.origin:
            origins.setdefault(widget.origin, []).append(widget.category)
    lines = [f"{sum(map(len, origins.values()))} widgets from {len(origins)} sources:"]
    for origin, categories in sorted(origins.items(), key=lambda item: -len(item[1])):
        common = sorted({c for c in categories if c}, key=lambda c: (-categories.count(c), c))
        lines.append(f"- {origin}: {len(categories)}" + (f" ({clip('; '.join(common), 90)})" if common else ""))
    shown = [widget.ref for widget in catalog.instances if widget.on_screen]
    if shown:
        lines.append(f"On screen: {clip(', '.join(shown), 300)}")
    for title, group in (("Attached", [h for h in hits if h.facts.startswith("attached")]), ("Loaded", tables)):
        if group:
            lines.append(f"{title}: {clip(', '.join(h.ref for h in group), 200)}")
    lines.append("Search with words to see ids and parameters.")
    return cut("\n".join(lines), HIT_CHARS)


async def _list_widgets(ctx: Any, shelf: Shelf) -> list[dict[str, Any]] | None:
    """When the request carries no catalog, share a list read among simultaneous searches."""
    widgets = ctx.request.get("widgets") or {}
    if widgets.get("extra") or not offered(ctx.request, "list_available_widgets"):
        return
    if shelf.listed is not None:
        return

    async def load() -> list[dict[str, Any]] | None:
        if shelf.listed is not None:
            return
        try:
            data = await call_workspace(ctx, "list_available_widgets", {}, "Listing your widgets")
        except ToolError as error:
            ctx.notice("no_catalog", f"The list of all widgets could not be read: {error.message}")
            return
        listed = data.get("widgets") if isinstance(data, dict) else None
        found = [widget for widget in listed or [] if isinstance(widget, dict)]
        if shelf.connections_loaded:
            shelf.listed = found
        return found

    task = shelf.widget_list_task
    if task is None:
        task = shelf.widget_list_task = asyncio.create_task(load())
        def clear(finished: asyncio.Task[list[dict[str, Any]] | None]) -> None:
            if shelf.widget_list_task is finished:
                shelf.widget_list_task = None
        task.add_done_callback(clear)
    try:
        return await asyncio.shield(task)
    finally:
        if task.done() and shelf.widget_list_task is task:
            shelf.widget_list_task = None


async def find_data(ctx: Any, args: dict[str, Any]) -> Result:
    query = args["query"].strip()
    shelf = shelf_of(ctx.run.chat)
    listed = await _list_widgets(ctx, shelf)
    catalog = Catalog(ctx.request, shelf, listed) if listed is not None else catalog_of(ctx)
    listing = ctx.data.listing()
    files = _file_hits(catalog, shelf, listing, ctx.data.sources)
    widgets = [_hit(widget) for widget in catalog.listed() if not widget.file]
    tables = _table_hits(listing, {hit.name for hit in files})
    everything = [*widgets, *files, *tables, *skill_hits(ctx.request)]
    if not words(query):
        return Result(True, _overview(catalog, files, tables), label="Looking at your data")

    found = search(everything, query)
    if not any(hit.ref in {widget.ref for widget in widgets} for hit in found):
        from server.tools import connections

        if not connections.state(ctx).asked and not shelf.connections_unavailable:
            before = ctx.request
            await connections.check(ctx)
            if ctx.request is not before:
                listed = await _list_widgets(ctx, shelf)
            catalog = Catalog(ctx.request, shelf, listed) if listed is not None else catalog_of(ctx)
            listing = ctx.data.listing()
            files = _file_hits(catalog, shelf, listing, ctx.data.sources)
            widgets = [_hit(widget) for widget in catalog.listed() if not widget.file]
            tables = _table_hits(listing, {hit.name for hit in files})
            everything = [*widgets, *files, *tables, *skill_hits(ctx.request)]
            found = search(everything, query)
    tools = _matching_tools(ctx.request, query)
    notes = [f"{tools} of the connected servers' tools also match: more_tools outside, then find_tools."] if tools else []
    notes.append(_left_out(catalog, found))
    below = "".join(f"\n{note}" for note in notes if note)
    label = f"Searching your data for “{clip(query, 40)}”"
    if not found:
        return Result(True, f"Nothing matches '{clip(query, 60)}'.{below or ' Try other words.'}", label=label)
    return Result(True, render_hits(found, HIT_CHARS - len(below)) + below, label=label)


def _left_out(catalog: Catalog, found: list[Hit]) -> str:
    """How much of each source a search did not show, so that nobody takes eight hits for all there is."""
    shown = {hit.ref for hit in found}
    seen: set[tuple[str, str]] = set()  # the same widget may stand in several places
    left: dict[tuple[str, str], str] = {}
    for widget in catalog.listed():
        if widget.file or not widget.origin:
            continue
        one = (widget.origin, widget.widget_id)
        left.setdefault(one, widget.origin or "Workspace")
        if widget.ref in shown:
            seen.add(one)
    counts = Counter(origin for one, origin in left.items() if one not in seen)
    if not counts:
        return ""
    most = [f"{count:,} of {clip(origin, 40)}" for origin, count in counts.most_common(MOST_SOURCES)]
    if found:
        most[0] = most[0].replace(" of ", " more of ", 1)
    if rest := counts.total() - sum(count for _, count in counts.most_common(MOST_SOURCES)):
        most.append(f"{rest:,} of other sources")
    return f"Not shown: {', '.join(most)}. Search again with other words or with a source's name."


def mcp_tools(request: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The tools of the user's MCP servers that we can call. Left out: the workspace's own, and those that only
    obey calls signed by the workspace's own agent (its Agent Tools)."""
    found = []
    for entry in request.get("tools") or []:
        if not isinstance(entry, dict) or entry.get("server_id") in (None, WORKSPACE, AGENT_TOOLS):
            continue
        if not entry.get("tool_name"):
            continue
        schema = entry.get("input_schema")
        properties = schema.get("properties") if isinstance(schema, dict) else None
        if any(str(name).startswith("x-agent-") for name in properties or ()):
            continue
        found.append(entry)
    return found


def tool_hit(entry: Mapping[str, Any]) -> Hit:
    name, description = str(entry["tool_name"]), str(entry.get("description") or "")
    return Hit(
        ref=f"{entry['server_id']}/{name}",
        name=name,
        description=description,
        fields=((name, 3.0), (str(entry["server_id"]), 1.0), (description, 1.0)),
    )


def _matching_tools(request: Mapping[str, Any], query: str) -> int:
    return len(search([tool_hit(entry) for entry in mcp_tools(request)], query, 5))


# ---- dashboards ----


async def snapshot(ctx: Any) -> dict[str, Any] | None:
    """Their workspace snapshot, kept 5 minutes; None when this user's workspace offers none."""
    shelf = shelf_of(ctx.run.chat)
    if shelf.snapshot is not None and time.monotonic() - shelf.snapshot[0] < KEPT_MAP_SECONDS:
        return shelf.snapshot[1]
    if not offered(ctx.request, "get_workspace_snapshot"):
        return None
    data = await call_workspace(ctx, "get_workspace_snapshot", {}, "Mapping your workspace")
    if not isinstance(data, dict):
        raise ToolError("no_result", "The workspace gave no readable snapshot.")
    shelf.snapshot = (time.monotonic(), data)
    composition = data.get("dashboard_composition")
    if isinstance(composition, dict) and composition.get("id"):
        shelf.dashboards[str(composition["id"])] = (time.monotonic(), composition)
    return data


def dashboard_names(ctx: Any) -> dict[str, str]:
    """The dashboards known without asking: the open one and those of a kept snapshot."""
    shelf = shelf_of(ctx.run.chat)
    names = {}
    if shelf.snapshot is not None:
        for dashboard in shelf.snapshot[1].get("dashboards") or []:
            if isinstance(dashboard, dict) and dashboard.get("dashboard_id"):
                names[str(dashboard["dashboard_id"])] = str(dashboard.get("name") or "")
    for dashboard_id, (_, dashboard) in shelf.dashboards.items():
        if dashboard.get("name"):
            names[dashboard_id] = str(dashboard["name"])
    if opened := current_dashboard(ctx.request):
        names[str(opened["id"])] = str(opened.get("name") or names.get(str(opened["id"]), ""))
    return names


def _match_dashboard(names: Mapping[str, str], wanted: str) -> str | None:
    low = wanted.strip().lower()
    if wanted.strip() in names:
        return wanted.strip()
    found = [dashboard_id for dashboard_id, name in names.items() if name.strip().lower() == low]
    if len(found) > 1:
        raise ToolError("ambiguous", f"Several dashboards are called '{clip(wanted, 60)}': use the id.")
    return found[0] if found else None


async def find_dashboard(ctx: Any, wanted: str | None) -> tuple[str, str]:
    """(id, name) of a dashboard given by id or name; without one, the open dashboard."""
    if not wanted or not wanted.strip():
        opened = current_dashboard(ctx.request)
        if opened is None:
            raise ToolError("no_dashboard", "No dashboard is open. Name one with `dashboard`.")
        return str(opened["id"]), dashboard_names(ctx).get(str(opened["id"]), "")
    names = dashboard_names(ctx)
    found = _match_dashboard(names, wanted)
    if found is None and await snapshot(ctx) is not None:
        names = dashboard_names(ctx)
        found = _match_dashboard(names, wanted)
    if found is None:
        listed = ", ".join(name for name in names.values() if name) or "none known"
        raise ToolError("unknown_dashboard", f"No dashboard is called '{clip(wanted, 60)}'. There are: {listed}.")
    return found, names[found]


async def dashboard_tabs(ctx: Any, dashboard_id: str, *, fresh: bool = False) -> list[dict[str, Any]] | None:
    """The tabs of a dashboard: from the request when it is open, else kept or read. None when nobody can say.
    `fresh`: read now, whatever is known of it."""
    opened = current_dashboard(ctx.request)
    if not fresh and opened and str(opened["id"]) == dashboard_id and opened.get("tabs"):
        return tabs_of(opened)
    shelf = shelf_of(ctx.run.chat)
    kept = shelf.dashboards.get(dashboard_id)
    if not fresh and kept is not None and time.monotonic() - kept[0] < KEPT_MAP_SECONDS:
        return tabs_of(kept[1])
    if not offered(ctx.request, "manage_dashboard"):
        return None
    name = dashboard_names(ctx).get(dashboard_id, "")
    params = {"operation": "read", "dashboard_id": dashboard_id}
    data = await call_workspace(ctx, "manage_dashboard", params, f"Looking at {name or 'the dashboard'}")
    dashboard = data.get("dashboard") if isinstance(data, dict) else None
    if not isinstance(dashboard, dict):
        raise ToolError("no_result", "The workspace gave no readable dashboard.")
    shelf.dashboards[dashboard_id] = (time.monotonic(), dashboard | {"id": dashboard_id})
    ctx.screen.know([as_map(dashboard | {"id": dashboard_id})])
    return tabs_of(dashboard)


def tab_named(tabs: Iterable[Mapping[str, Any]], wanted: str) -> dict[str, Any] | None:
    low = wanted.strip().lower()
    for tab in tabs:
        if tab["id"] != NO_TAB and low in (str(tab["id"]).lower(), str(tab["name"]).strip().lower()):
            return dict(tab)
    return None


def _composition(name: str, tabs: list[dict[str, Any]], budget: int) -> str:
    lines = [f'Dashboard "{name}":']
    for tab in tabs:
        widgets = ", ".join(f"{clip(w.get('name') or 'widget', 50)} ({w['widget_uuid']})" for w in tab["widgets"])
        title = "no tabs" if tab["id"] == NO_TAB else f"tab {tab['name']}"
        lines.append(f"  {title}: {widgets or 'empty'}")
    return cut("\n".join(lines), budget)


async def workspace_map(ctx: Any, args: dict[str, Any]) -> Result:
    shelf = shelf_of(ctx.run.chat)
    data = await snapshot(ctx)
    shelf.unverified.clear()  # the model has looked
    opened = current_dashboard(ctx.request)
    names = dashboard_names(ctx)
    lines = []
    if opened:
        tab = opened.get("current_tab_name")
        tab = f", tab {tab}" if tab and tab != NO_TAB else ""
        lines.append(f'Open now: "{names.get(str(opened["id"]), "")}" (id {opened["id"]}){tab}.')
    else:
        lines.append("No dashboard is open.")

    if data is not None:
        access = data.get("access") if isinstance(data.get("access"), dict) else {}
        if access.get("user_type"):
            may = "may" if access.get("may_add_connections") else "may not"
            lines.append(f"The user is {access['user_type']} and {may} add data connections.")
        dashboards = [d for d in data.get("dashboards") or [] if isinstance(d, dict)]
        lines.append(f"{len(dashboards)} dashboards:")
        for dashboard in dashboards[:40]:
            lock = ", locked" if dashboard.get("locked") else ""
            lines.append(
                f"- {clip(dashboard.get('name'), 60)} (id {dashboard.get('dashboard_id')}): "
                f"{dashboard.get('widget_count')} widgets, {dashboard.get('tab_count')} tabs{lock}"
            )
        if len(dashboards) > 40:
            lines.append(f"- and {len(dashboards) - 40} more")
    else:
        lines.append("This user's workspace offers no list of dashboards, so only the open one is known.")

    wanted = args.get("dashboard")
    if wanted or opened:
        dashboard_id, name = await find_dashboard(ctx, wanted)
        tabs = await dashboard_tabs(ctx, dashboard_id)
        if tabs is None:
            lines.append(f'The widgets of "{name}" cannot be listed from here.')
        else:
            lines.append(_composition(name, tabs, max(1500, RESULT_CHARS - sum(map(len, lines)) - len(lines))))

    known = [dashboard for _, dashboard in shelf.dashboards.values()]
    if opened and opened.get("tabs"):
        known.append(opened | {"name": names.get(str(opened["id"]), "")})
    ctx.screen.know([as_map(dashboard) for dashboard in known])
    return Result(True, cut("\n".join(lines), RESULT_CHARS), label="Mapping your workspace")


# ---- go_to ----


async def go_to(ctx: Any, args: dict[str, Any]) -> Result:
    if not args.get("dashboard") and not args.get("tab"):
        raise ToolError("bad_args", "Give a `dashboard`, a `tab`, or both.")
    if not offered(ctx.request, "navigate_workspace"):
        raise ToolError("not_available", "Pages cannot be opened from here. Tell the user where to click.")
    dashboard_id, name = await find_dashboard(ctx, args.get("dashboard"))
    params = {"operation": "dashboard", "dashboard_id": dashboard_id}
    place = f'"{name}"' if name else "the dashboard"
    if wanted := args.get("tab"):
        tabs = await dashboard_tabs(ctx, dashboard_id) or []
        tab = tab_named(tabs, wanted)
        if tab is None:
            listed = ", ".join(t["name"] for t in tabs if t["id"] != NO_TAB) or "none"
            raise ToolError("unknown_tab", f"{place} has no tab '{clip(wanted, 60)}'. Its tabs: {listed}.")
        params = {"operation": "tab", "dashboard_id": dashboard_id, "tab_id": tab["id"]}
        place = f"tab {tab['name']} of {place}"
    await call_workspace(ctx, "navigate_workspace", params, f"Opening {place}")
    return Result(True, f"The user is now on {place}.", label=f"Opened {place}")


# ---- the tools ----

TOOLS = [
    Tool(
        name="find_data",
        description=(
            "Search all the user's data: every widget of every connected backend (also widgets on no dashboard), "
            "attached files, loaded tables, skills. Returns ids, parameters and where each is. Empty query: overview."
        ),
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string", "maxLength": 200}},
            "required": ["query"],
            "additionalProperties": False,
        },
        where="server",
        group="core",
        changes=False,
        run=find_data,
    ),
    Tool(
        name="workspace_map",
        description="The user's dashboards, their tabs and widgets (with uuids), and what the user may do.",
        input_schema={
            "type": "object",
            "properties": {"dashboard": {"type": "string", "description": "Name or id; default: the open one"}},
            "additionalProperties": False,
        },
        where="browser",
        group="core",
        changes=False,
        run=workspace_map,
    ),
    Tool(
        name="go_to",
        description="Open a dashboard or one of its tabs for the user.",
        input_schema={
            "type": "object",
            "properties": {
                "dashboard": {"type": "string", "description": "Name or id; default: the open one"},
                "tab": {"type": "string"},
            },
            "additionalProperties": False,
        },
        where="browser",
        group="core",
        changes=False,
        run=go_to,
    ),
]
