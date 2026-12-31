"""`read_data` and `param_options`: what the browser reads for the model.

Reads of one run that start close together go out as one native `get_widget_data` call. Everything read goes
through the data gate (`server.data`), so the model gets cards, and is kept for the chat: the same read again
costs no round trip. A widget made from a plugin artifact is read with `read_widget` once the page has left
its dashboard, because `get_widget_data` no longer finds it.

Their app learns the widgets of a connection some seconds after the page opens. A widget that the user has before
them and their app does not know is therefore asked for again (`_until_loaded`).
"""

from __future__ import annotations

import asyncio
import json
import math
import time
import weakref
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from server import memory
from server.data.cards import Card, clip, cut, render_cards
from server.registry import Result, Tool, ToolError
from server.tools import outside
from server.tools.catalog import (
    NO_TAB,
    RESULT_CHARS,
    Shelf,
    Widget,
    call_workspace,
    catalog_of,
    offered,
    params_of,
    shelf_of,
)

GATHER_SECONDS = 0.03  # reads that start within this of each other share a round trip
MAX_SOURCES = 16  # of one get_widget_data call
MAX_READ = 8  # of one read_data call
KEPT_SECONDS = 600  # older data is read again when it is asked for
OPTIONS_SECONDS = 600
LOADING_SECONDS = (2.0, 4.0)  # before the second and before the third try for a widget their app does not know
# What such a try has to leave of a run: calls to the browser, and seconds.
CALLS_LEFT, SECONDS_LEFT = 3, 60


@dataclass
class KeptRead:
    """What an earlier read gave, so that asking again costs nothing."""

    at: float
    clock: str
    sid: str
    fetched: str
    cards: list[Card]


@dataclass
class _Want:
    """One source of a `read_data` call."""

    name: str
    widget: Widget | None = None
    send: dict[str, Any] = field(default_factory=dict)  # input_args for their app
    recorded: dict[str, Any] = field(default_factory=dict)  # input_args of the source: what the data shows
    key: str = ""
    cards: list[Card] = field(default_factory=list)
    kept: str = ""  # when it was read, for data we had already
    missing: bool = False  # their app does not know it, although the user has it before them
    missing_loading: bool = False
    failure: ToolError | None = None  # the browser could not finish this source
    given: dict[str, Any] = field(default_factory=dict)
    prepared: bool = False
    ready_entry: Any = None


# ---- one round trip for reads that come together ----


class _Gatherer:
    """Collects the sources of concurrent reads of a run and asks for them in as few calls as possible."""

    def __init__(self) -> None:
        self.waiting: dict[str, tuple[dict[str, Any], asyncio.Future[Any]]] = {}
        self.out: dict[str, tuple[dict[str, Any], asyncio.Future[Any]]] = {}
        self.task: asyncio.Task[None] | None = None
        self.taking_in = asyncio.Lock()  # one read at a time enters the data gate, so numbering keeps order

    def ask(self, ctx: Any, key: str, source: dict[str, Any]) -> asyncio.Future[Any]:
        """The entry of `data` that their app answers for `source`."""
        held = self.waiting.get(key) or self.out.get(key)
        if held is None:
            held = self.waiting[key] = (source, asyncio.get_running_loop().create_future())
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._send(ctx))
        return asyncio.shield(held[1])  # one reader that gives up must not take the answer from another

    async def _send(self, ctx: Any) -> None:
        try:
            await asyncio.sleep(GATHER_SECONDS)
            while self.waiting:
                self.out = {key: self.waiting.pop(key) for key in list(self.waiting)[:MAX_SOURCES]}
                arguments = {"data_sources": [source for source, _ in self.out.values()]}
                try:
                    data = await ctx.browser.call("get_widget_data", arguments, changes=False)
                except ToolError as error:
                    _fail(self.out, error)
                else:
                    for number, (_, future) in enumerate(self.out.values()):
                        if not future.done():
                            future.set_result(data[number] if number < len(data) else None)
                self.out = {}
        except BaseException as error:  # the run ended, or worse: nobody may be left waiting
            _fail(self.out | self.waiting, error)
            self.out, self.waiting = {}, {}
            if isinstance(error, asyncio.CancelledError):
                raise


def _fail(held: dict[str, tuple[dict[str, Any], asyncio.Future[Any]]], error: BaseException) -> None:
    for _, future in held.values():
        if not future.done():
            future.set_exception(error)
            future.exception()  # seen, even if its reader is gone


_GATHERERS: weakref.WeakKeyDictionary[Any, _Gatherer] = weakref.WeakKeyDictionary()
_DASHBOARD_READS: weakref.WeakKeyDictionary[Any, dict[str, dict[str, Any]]] = weakref.WeakKeyDictionary()


def _gatherer(run: Any) -> _Gatherer:
    held = _GATHERERS.get(run)
    if held is None:
        held = _GATHERERS[run] = _Gatherer()
    return held


# ---- a page that is still loading ----


async def _until_loaded(
    ctx: Any, widgets: list[Widget], ask: Callable[[list[int]], Awaitable[list[Any]]]
) -> tuple[list[Any], set[int]]:
    """What their app gives for `widgets`, and the places of those it does not know. `ask` asks for the ones at some
    places. One that is on the open dashboard or in the chat has to be there, so it is asked for twice more, unless
    that was in vain a short while ago."""
    unknown = shelf_of(ctx.run.chat).not_known
    keys = [json.dumps([widget.origin, widget.widget_id, widget.uuid]) for widget in widgets]
    has_to_be_there = [not widget.artifact for widget in widgets]
    entries = await ask([*range(len(widgets))])

    def missing(places: list[int]) -> list[int]:
        return [at for at in places if isinstance(entries[at], dict) and entries[at].get("error_type") == "not_found"
                and "names no param" not in str(entries[at].get("content") or "")]

    not_found = missing([at for at, there in enumerate(has_to_be_there) if there])
    if not_found:
        from server.tools import connections

        shelf = shelf_of(ctx.run.chat)
        calls_left = ctx.run.limits.round_trips - ctx.run.round_trips - 1
        if not shelf.connections_unavailable and calls_left >= CALLS_LEFT and ctx.seconds_left >= SECONDS_LEFT:
            connection_state = await connections.check(ctx, force=True, for_read=True)
            if not shelf.connections_unavailable and connection_state.completed:
                if (connection_state.saw_pending and
                        ctx.run.limits.round_trips - ctx.run.round_trips - 1 >= CALLS_LEFT and
                        ctx.seconds_left >= SECONDS_LEFT):
                    for at, entry in zip(not_found, await ask(not_found), strict=True):
                        entries[at] = entry
                remaining = missing(not_found)
                for at in remaining:
                    status = next((b.get("status") for b in connection_state.backends
                                   if b.get("name") == widgets[at].origin), "success")
                    entries[at] = _not_handed_over(widgets[at], "", status=status)
                return entries, set(remaining)
    in_vain = [at for at in not_found if time.monotonic() - unknown.get(keys[at], -math.inf) < KEPT_SECONDS]
    late, tries = [at for at in not_found if at not in in_vain], 1
    for seconds in LOADING_SECONDS:
        calls_left = ctx.run.limits.round_trips - ctx.run.round_trips - 1
        if not late or calls_left < CALLS_LEFT or ctx.seconds_left - seconds < SECONDS_LEFT:
            break
        if tries == 1:
            ctx.step("Waiting for the dashboard to finish loading")
        await asyncio.sleep(seconds)
        for at, entry in zip(late, await ask(late), strict=True):
            entries[at] = entry
        late, tries = missing(late), tries + 1

    times = ("once", "twice", "three times")[tries - 1]
    tried = f"asked {times} over {sum(LOADING_SECONDS[: tries - 1]):g} s" if tries > 1 else "asked once"
    for at in range(len(widgets)):
        if at in late:
            entries[at] = _not_handed_over(widgets[at], tried)
            if tries > len(LOADING_SECONDS):
                unknown[keys[at]] = time.monotonic()
        elif at in in_vain:
            entries[at] = _not_handed_over(widgets[at], "asked several times before, and once more now")
        else:
            unknown.pop(keys[at], None)
    return entries, {*late, *in_vain}


def _not_handed_over(widget: Widget, tried: str, *, status: str | None = None) -> dict[str, str]:
    if status in ("pending", "success", "rehydrated", "error"):
        if status == "pending":
            reason = "the user's browser was still loading its data connections; asking again in a moment will work"
        else:
            reason = "the workspace does not know this widget for this user"
            if status == "error":
                reason += "; its data connection failed to load"
        return {"error_type": "not_found", "content": f"{reason}. It was not read: answer nothing from it and say that it could not be read."}
    return {
        "error_type": "not_found",
        "content": (
            f"the workspace does not hand “{clip(widget.name, 60)}” to this browser now; {tried}. Either the page had not "
            "finished loading or this user cannot reach the widget's connection. It is not read: answer nothing from "
            "it, say that it could not be read, and that asking again in a moment may help."
        ),
    }


# ---- reading one widget ----


def _source(widget: Widget, input_args: dict[str, Any]) -> dict[str, Any]:
    """Where data came from, as agent-server.md section 7 has it."""
    return {
        "kind": "widget",
        "name": widget.name,
        "origin": widget.origin,
        "widget_id": widget.widget_id,
        "widget_uuid": widget.uuid or None,
        "dashboard_id": widget.dashboard_id or None,
        "tab_id": widget.tab_id if widget.tab_id != NO_TAB and widget.tab_id else None,
        "input_args": input_args,
    }


def _data_source(widget: Widget, send: dict[str, Any]) -> dict[str, Any]:
    source = {"origin": widget.origin, "id": widget.widget_id, "input_args": send}
    # On screen, naming the instance gets the rows the user sees; elsewhere their app has none to give.
    return source | {"widget_uuid": widget.uuid} if widget.on_screen and not widget.framed else source


def _through_read_widget(ctx: Any, widget: Widget) -> bool:
    """Whether `read_widget` reads it: known from a map only, or made from an artifact (`get_widget_data`
    finds such a widget only while its dashboard is open)."""
    made = widget.artifact and bool(widget.uuid) and bool(offered(ctx.request, "read_widget"))
    return widget.mapped_only or not widget.widget_id or made


async def _read_widget(ctx: Any, want: _Want) -> Any:
    """The data entry of one instance through `read_widget`, which reaches any dashboard."""
    widget = want.widget
    if not offered(ctx.request, "read_widget"):
        raise ToolError("not_available", f"{widget.name} can only be read while its dashboard is open.")
    if not widget.dashboard_id and not widget.on_screen:
        raise ToolError(
            "not_available",
            f"{widget.name} is on a dashboard that is not open. Call workspace_map with that dashboard first.",
        )
    snapshots = _DASHBOARD_READS.setdefault(ctx.run, {})
    found = snapshots.get(widget.uuid)
    if found is None:
        params = {"widget_uuid": widget.uuid, "dashboard_id": widget.dashboard_id or None}
        data = await call_workspace(ctx, "read_widget", params)
        found = data.get("widget") if isinstance(data, dict) else None
        if not isinstance(found, dict):
            raise ToolError("no_result", "The workspace gave no readable widget.")
        snapshots[widget.uuid] = found
        if widget.mapped_only:
            shelf = shelf_of(ctx.run.chat)
            shelf.dashboard_widgets[widget.uuid] = {name: found[name] for name in
                ("origin", "widget_id", "name", "params", "description", "widget_type") if name in found}
            shelf.listing = None

    widget.origin = str(found.get("origin") or widget.origin)
    widget.widget_id = str(found.get("widget_id") or widget.widget_id)
    widget.name = str(found.get("name") or widget.name)
    widget.params = params_of(found.get("params"))
    widget.check_args(want.given)
    base = found.get("data_args") if isinstance(found.get("data_args"), dict) else {}
    want.recorded = want.send = {**base, **want.given}
    want.prepared = True
    if not want.given and found.get("data") not in (None, ""):
        return {"items": [{"content": found["data"]}]}
    return None


async def _fetch(ctx: Any, want: _Want) -> Any:
    widget = want.widget
    if want.prepared:
        if want.ready_entry is not None:
            return want.ready_entry
        source = {"origin": widget.origin, "id": widget.widget_id, "input_args": want.send}
        return await _gatherer(ctx.run).ask(ctx, want.key, source)
    entry = await _gatherer(ctx.run).ask(ctx, want.key, _data_source(widget, want.send))
    if widget.artifact and isinstance(entry, dict) and entry.get("error_type") == "not_found":
        raise ToolError("not_available", f"{widget.name} can only be read while its dashboard is open.")
    return entry


async def _answer_for(ctx: Any, want: _Want) -> Any:
    """What their app gives for one source; what went wrong with this source alone comes as its error."""
    try:
        entry = await _fetch(ctx, want)
    except ToolError as error:
        return error
    if entry is None:
        return {"error_type": "no_result", "content": "The workspace gave no answer for this source."}
    return entry


async def _read(ctx: Any, wants: list[_Want]) -> None:
    """Fetches the widgets, together where it can, then puts what they give through the data gate in the order
    they were asked for."""

    prepared_errors: dict[int, ToolError] = {}
    for at, want in enumerate(wants):
        if not _through_read_widget(ctx, want.widget):
            continue
        cached = want.widget.uuid in _DASHBOARD_READS.get(ctx.run, {})
        if not cached and ctx.run.limits.round_trips - ctx.run.round_trips < 2:
            prepared_errors[at] = ToolError("round_trips", "The browser call limit was reached.")
            continue
        try:
            want.ready_entry = await _read_widget(ctx, want)
        except ToolError as error:
            prepared_errors[at] = error

    async def ask(places: list[int]) -> list[Any]:
        async def answer(at: int) -> Any:
            return prepared_errors[at] if at in prepared_errors else await _answer_for(ctx, wants[at])
        return await asyncio.gather(*(answer(at) for at in places), return_exceptions=True)

    answers, missing = await _until_loaded(ctx, [want.widget for want in wants], ask)
    for at in missing:
        wants[at].missing = True
        wants[at].missing_loading = any(phrase in str(answers[at]) for phrase in ("still loading", "page had not finished loading"))
    fetch = outside.file_fetcher(asyncio.get_running_loop())
    async with _gatherer(ctx.run).taking_in:
        for want, entry in zip(wants, answers, strict=True):
            if isinstance(entry, ToolError):
                want.failure = entry
            elif not isinstance(entry, BaseException):
                source = _source(want.widget, want.recorded)
                want.cards = await asyncio.to_thread(ctx.data.ingest, entry, source, fetch)
    if failed := next((entry for entry in answers if isinstance(entry, BaseException) and not isinstance(entry, ToolError)), None):
        raise failed


def _key(widget: Widget, input_args: dict[str, Any]) -> str:
    if widget.mapped_only:
        return json.dumps(["dashboard", widget.uuid, input_args], sort_keys=True, default=str)
    instance = widget.uuid if widget.on_screen or not widget.widget_id else ""
    return json.dumps([widget.origin, widget.widget_id, instance, input_args], sort_keys=True, default=str)


# ---- read_data ----


def _want(ctx: Any, loaded: set[str], shelf: Shelf, asked: dict[str, Any]) -> _Want:
    """What one entry of `sources` means. Data at hand comes with its cards."""
    ref, given = asked["id"].strip(), asked.get("args") or {}
    if ref in loaded and not given:
        card = ctx.data.card(ref)
        return _Want(card.name, cards=[card], kept="earlier")
    widget = catalog_of(ctx).resolve(ref)
    if widget.file:
        file = shelf.files.get(widget.file)
        if file is None:
            told = f"Could not read “{widget.name}”: it is no longer held here, attach the file again."
            ctx.notice("file_gone", told)
            gone = "file_gone: the server no longer holds this file. Ask the user to attach it again."
            return _Want(widget.name, cards=[Card("error", widget.name, body=gone)], kept="attached")
        cards = file.cards
        if all(card.kind in ("note", "error") for card in cards):  # nothing of it can be read
            cards = [Card("error", widget.name, body=card.body) for card in cards]
        want = _Want(widget.name, cards=cards, kept="attached")
        _tell_what_is_missing(ctx, want)  # such a file is missing like any other source
        return want
    if not widget.mapped_only:
        widget.check_args(given)
    send = {**widget.values(), **given} if widget.uuid else dict(given)
    recorded = {**widget.values(), **given}
    want = _Want(widget.name, widget=widget.copy(), send=send, recorded=recorded, given=dict(given))
    want.key = _key(widget, given if widget.mapped_only else recorded)
    return want


def _from_shelf(ctx: Any, shelf: Shelf, want: _Want) -> bool:
    """Takes the cards of an earlier read, when the chat still holds exactly that data."""
    kept = shelf.reads.get(want.key)
    if want.widget.mapped_only and want.widget.uuid not in _DASHBOARD_READS.get(ctx.run, {}):
        return False
    if kept is None or time.monotonic() - kept.at > KEPT_SECONDS:
        return False
    source = ctx.data.sources.get(kept.sid)
    if source is None or source.get("fetched") != kept.fetched:
        return False
    for card in kept.cards:
        if card.table and not _still_holds(ctx, card):
            return False
    want.cards, want.kept = kept.cards, kept.clock
    return True


def _still_holds(ctx: Any, card: Card) -> bool:
    try:
        return ctx.data.card(card.table) is card
    except Exception:  # dropped by a later read that failed
        return False


def _keep(ctx: Any, shelf: Shelf, want: _Want) -> None:
    sid = next((card.sid for card in want.cards if card.sid), None)
    if sid is None or not all(card.ok for card in want.cards):
        shelf.reads.pop(want.key, None)
        return
    clock = memory.moment().strftime("%H:%M UTC")
    fetched = ctx.data.sources[sid]["fetched"]
    shelf.reads[want.key] = KeptRead(time.monotonic(), clock, sid, fetched, want.cards)


def _step_details(wants: list[_Want]) -> dict[str, str]:
    """The table behind the step row: each widget with the parameters it is read with."""
    details: dict[str, str] = {}
    for want in wants:
        name = want.name
        while name in details:
            name += " "
        listed = ", ".join(f"{key}={clip(value, 30)}" for key, value in want.recorded.items())
        details[name] = listed or "no parameters"
    return details


def _names(wants: list[_Want]) -> str:
    names = [want.name for want in wants]
    if len(names) > 3:
        return f"{len(names)} widgets"
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def _summary(wants: list[_Want]) -> str:
    """The label of the finished step: what came of each source."""
    read, failed = [], []
    for want in wants:
        rows = sum(card.rows or 0 for card in want.cards if card.kind == "table")
        if want.failure or (want.cards and not any(card.ok for card in want.cards)):
            failed.append(want.name)
        elif any(card.kind == "table" for card in want.cards):
            read.append(f"{want.name} ({rows} row{'s' * (rows != 1)})")
        else:
            read.append(want.name)
    parts = [f"Reading {', '.join(read)}"] if read else []
    if failed:
        parts.append(f"{'could' if read else 'Could'} not read {', '.join(failed)}")
    return cut("; ".join(parts), 120)


async def read_data(ctx: Any, args: dict[str, Any]) -> Result:
    shelf = shelf_of(ctx.run.chat)
    loaded = {entry["id"] for entry in ctx.data.listing()}
    wants: list[_Want] = []
    problems: list[str] = []
    for asked in args["sources"]:
        try:
            wants.append(_want(ctx, loaded, shelf, asked))
        except ToolError as error:
            if error.code == "bad_args":
                raise  # before any round trip: the model mends the call and nothing was spent
            problems.append(error.message)

    to_fetch: dict[str, _Want] = {}
    for want in wants:
        if want.widget is None or (not args.get("fresh") and _from_shelf(ctx, shelf, want)):
            continue
        to_fetch.setdefault(want.key, want)
    if to_fetch:
        fetched = list(to_fetch.values())
        ctx.step(f"Reading {_names(fetched)}", _step_details(fetched))
        await _read(ctx, fetched)
        for want in fetched:
            _keep(ctx, shelf, want)
            _tell_what_is_missing(ctx, want)
        for want in wants:  # the same source asked twice in one call
            if want.widget is not None and not want.cards:
                want.cards = to_fetch[want.key].cards
                want.failure = to_fetch[want.key].failure
        _notice_failures(ctx, fetched)
    return _answer(ctx, wants, problems)


def _failure_groups(wants: list[_Want]) -> dict[tuple[str, str], list[_Want]]:
    groups: dict[tuple[str, str], list[_Want]] = {}
    for want in wants:
        if want.failure:
            error = want.failure
            key = (error.code, "" if error.code in ("round_trips", "outcome_unknown") else error.message)
            groups.setdefault(key, []).append(want)
    return groups


def _failure_names(wants: list[_Want]) -> str:
    names = [want.name for want in wants]
    return ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else names[0]


def _notice_failures(ctx: Any, wants: list[_Want]) -> None:
    for (code, message), group in _failure_groups(wants).items():
        why = {
            "round_trips": "this question reached its limit of browser calls.",
            "outcome_unknown": "the page was reloaded while they were read; read them again.",
        }.get(code, message)
        ctx.notice("read_failed", f"Could not read {_failure_names(group)}: {why}")


def _tell_what_is_missing(ctx: Any, want: _Want) -> None:
    for card in want.cards:
        if card.kind == "error":
            why = clip(card.body, 160)
            if want.missing:
                why = ("your data connections were still loading. Ask again in a moment." if want.missing_loading
                       else "the workspace does not know this widget.")
            ctx.notice("read_failed", f"Could not read “{want.name}”: {why}")
        elif card.kind == "note" and card.body.startswith("returned no data"):
            ctx.notice("no_data", f"“{want.name}” returned no data.", "info")


def _answer(ctx: Any, wants: list[_Want], problems: list[str]) -> Result:
    cards = list({id(card): card for want in wants for card in want.cards}.values())
    sids = list(dict.fromkeys(card.sid for card in cards if card.sid and card.ok))
    for sid in sids:
        ctx.sources.use(sid)

    notes = [f"Not read: {problem}" for problem in problems]
    for (code, message), group in _failure_groups(wants).items():
        why = {
            "round_trips": f"The limit of {ctx.run.limits.round_trips} browser calls for this question is reached; what is loaded can still be used.",
            "outcome_unknown": "The page was reloaded while they were read; read them again.",
        }.get(code, message)
        notes.append(f"Not read: {_failure_names(group)}. {why}")
    again = [want for want in wants if want.kept and want.kept not in ("attached", "earlier")]
    if again:
        listed = ", ".join(f"{want.name} at {want.kept}" for want in again)
        notes.append(f"Already read, not asked again: {clip(listed, 300)}. fresh=true reads anew.")
    tail = cut("\n".join(notes), 1500)
    text = "\n\n".join(part for part in (render_cards(cards, RESULT_CHARS - len(tail) - 2), tail) if part)

    ok = any(card.ok for card in cards)
    if not wants:
        return Result(False, text, label="Nothing to read")
    at_hand = ok and all(want.kept for want in wants)
    label = cut(f"Using {_names(wants)}, at hand", 120) if at_hand else _summary(wants)
    return Result(ok, text, label=label, sources=sids, own=ctx.data.own_numbers(sids))


# ---- param_options ----


def _options_text(widget: Widget, param: str, options: list[dict[str, Any]]) -> str:
    head = f"Values of {param} for {widget.name} ({len(options)}): "
    listed, used = [], len(head)
    for number, option in enumerate(options):
        value, label = option.get("value"), option.get("label")
        word = value if isinstance(value, str) else json.dumps(value)
        item = word if label in (None, value, word) else f"{word} ({clip(label, 60)})"
        if used + len(item) + 2 > RESULT_CHARS - 80:
            listed.append(f"and {len(options) - number} more (narrow them with `args`)")
            break
        listed.append(item)
        used += len(item) + 2
    return head + (", ".join(listed) if listed else "none")


def _options_of(entry: Any) -> list[dict[str, Any]]:
    """Their answer to one query: `items[0].content` is JSON text of `{param_options: [{param, options}]}`."""
    if isinstance(entry, dict) and entry.get("error_type"):
        raise ToolError(str(entry["error_type"]), f"No values: {clip(entry.get('content'), 500)}")
    try:
        content = entry["items"][0]["content"]
        answer = json.loads(content) if isinstance(content, str) else content
        options = answer["param_options"][0]["options"]
    except (KeyError, IndexError, TypeError, ValueError):
        raise ToolError("no_result", "The workspace gave no readable list of values.") from None
    return [o if isinstance(o, dict) else {"value": o} for o in options]


async def param_options(ctx: Any, args: dict[str, Any]) -> Result:
    widget = catalog_of(ctx).resolve(args["id"])
    if widget.file or not widget.widget_id:
        raise ToolError("bad_args", f"{widget.name} has no parameters to look up.")
    name, given = args["param"], args.get("args") or {}
    label = f"Looking up {name} for {widget.name}"
    param = next((p for p in widget.params or () if p.name == name), None)
    if widget.params is not None and param is None:
        listed = ", ".join(p.name for p in widget.params) or "none"
        raise ToolError("bad_args", f"{widget.name} has no parameter {name}. Its parameters: {listed}.")
    if param is not None and not param.lookup:
        if not param.options:
            return Result(True, f"{name} of {widget.name} takes any {param.type} value.", label=label)
        options = [{"value": value} for value in param.options]
        return Result(True, _options_text(widget, name, options), label=label)

    values = {**widget.values(), **given}
    inputs = dict(given)
    if param is not None:
        inputs = {take: values[source] for take, source in param.needs if source in values}
        inputs |= {take: given[take] for take, _ in param.needs if take in given} | param.fixed
    shelf = shelf_of(ctx.run.chat)
    key = json.dumps([widget.origin, widget.widget_id, name, inputs], sort_keys=True, default=str)
    kept = shelf.options.get(key)
    if kept is None or time.monotonic() - kept[0] > OPTIONS_SECONDS:
        query = {"origin": widget.origin, "id": widget.widget_id, "param": name, "options_endpoint_input_args": inputs}
        ctx.step(label)

        async def ask(_: list[int]) -> list[Any]:
            data = await ctx.browser.call("get_params_options", {"param_options_queries": [query]})
            return [data[0] if data else None]

        [entry], _ = await _until_loaded(ctx, [widget], ask)
        kept = shelf.options[key] = (time.monotonic(), _options_of(entry))
    return Result(True, _options_text(widget, name, kept[1]), label=label)


# ---- the tools ----

TOOLS = [
    Tool(
        name="read_data",
        description=(
            "Read up to 8 sources at once (ids from find_data). Each becomes a table or a text; returns its card: "
            "columns, sample rows, source id. Ask for every source you need in one call."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "sources": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": MAX_READ,
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "args": {"type": "object", "description": "The widget's parameters; omit to keep them"},
                        },
                        "required": ["id"],
                        "additionalProperties": False,
                    },
                },
                "fresh": {"type": "boolean", "description": "Read again what was read before"},
            },
            "required": ["sources"],
            "additionalProperties": False,
        },
        where="browser",
        group="core",
        changes=False,
        run=read_data,
    ),
    Tool(
        name="param_options",
        description="The valid values of a widget parameter marked (look up).",
        input_schema={
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "The widget, from find_data"},
                "param": {"type": "string"},
                "args": {"type": "object", "description": "Values of the parameters it depends on"},
            },
            "required": ["id", "param"],
            "additionalProperties": False,
        },
        where="browser",
        group="core",
        changes=False,
        run=param_options,
    ),
]
