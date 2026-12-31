"""Tools that change the workspace: `pin`, `add_widget`, `edit_dashboard` and `change_widget`.

Changes go through the workspace's own tools, which take the dashboard they act on and say what they made.
Their native changing functions act on whatever dashboard is open, so they serve only when the target is that
one. Everything that can be checked is checked before the user is asked, nothing changes without their yes
(consent.py), and the answer reports what the workspace did, not what was asked for.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from server import memory, render
from server.answer import unknown_figures
from server.data.cards import clip, cut
from server.data.sql import DataError
from server.registry import Result, Tool, ToolError
from server.talk.show import Kept, shown_in
from server.tools.catalog import (
    NO_TAB,
    Widget,
    call_workspace,
    catalog_of,
    current_dashboard,
    dashboard_names,
    dashboard_tabs,
    find_dashboard,
    offered,
    shelf_of,
    snapshot,
    tab_named,
    tabs_of,
)
from server.tools.consent import Deed, approve, changing, kept_args
from server.toolspec import SCREEN_OPEN, SCREEN_POINT, screen_spec

PIN_ROWS = 200  # of a table pinned as a note
NOTE_CHARS = 60_000
POINT_MS = 4_000  # how long the pointer stays at a widget that was just added
# How high a widget has to be, in rows of their grid, to show the whole of a table. A widget of h rows is 35 h - 10
# pixels high: 25 for a row and 10 between two (their GridLayout.tsx; in a picture of the real app h 12 is 410).
GRID_ROW, GRID_GAP = 25, 10
# The user's own table, from our kit's entry.css. A row is a line of 12 px at 1.45, 10 of padding and its rule.
# The rest: 45 of the widget's bar (from a picture of the real app) and 10 under its content, 16 of the card's padding,
# 28.4 of the head and 20 of the line that counts the rows. A title, when present, needs another 26.
TABLE_ROW, TABLE_REST, TABLE_TITLE = 28.4, 119.4, 26
# A table in a note, from one picture and measured nowhere: a row, and as one more the line under it; the bar and the head.
NOTE_ROW, NOTE_REST = 30, 100
LOWEST, HIGHEST = 6, 24  # a lower one shows next to nothing, a higher one is more than a screen: it scrolls
FULL_WIDTH, USUAL_HEIGHT = 40, 12  # their grid's columns, and the height their app gives a new widget
BAR_ROWS = 2  # of the tab bar, above everything on a tab
EMPTY_DASHBOARD = "empty-dashboard-cta"
FIND_AFTER = (0, 2, 4)  # seconds before each look for a widget that their app adds in its own time
CANNOT_DELETE = "A dashboard cannot be deleted again from here, only by hand"
OVERVIEW = "Overview"  # the tab their first navigation bar keeps the old widgets on
_CITED = re.compile(r"\s*\[S\d+(?:\s*,\s*S?\d+)*\]")  # a source mark of the chat, which means nothing elsewhere
_ARTIFACT_MARKER = re.compile(r"<\|start_artifact_id\|>(.*?)<\|end_artifact_id\|>", re.DOTALL)


# ---- where a change goes ----


@dataclass
class Target:
    """The dashboard and tab a change is for."""

    dashboard_id: str = ""  # "" until a new dashboard is made
    name: str = ""
    new: bool = False
    tabs: list[dict[str, Any]] = field(default_factory=list)  # as they are now
    tab: str = ""  # the name of the tab to act on; "" for the one in view
    tab_id: str = ""  # of a tab that exists
    new_tab: bool = False

    @property
    def title(self) -> str:
        return f"“{self.name}”" if self.name else "the open dashboard"

    @property
    def place(self) -> str:
        return f"tab “{self.tab}” of {self.title}" if self.tab else self.title

    @property
    def where(self) -> str:
        """The place within the dashboard already named in a question."""
        if self.new_tab:
            return ", on the new tab"
        return f", on tab “{self.tab}”" if self.tab else ""

    def lines(self) -> list[str]:
        """What has to be made before anything can be put there, for the question."""
        lines = []
        if self.new:
            lines.append(f"Create the dashboard {self.title} and take you there")
            lines.append(CANNOT_DELETE)
        if self.new_tab:
            lines.append(f"Add the tab “{self.tab}”")
        return lines


def _has(ctx: Any, tool: str) -> bool:
    return offered(ctx.request, tool) is not None


def _open_id(ctx: Any) -> str:
    return str((current_dashboard(ctx.request) or {}).get("id") or "")


def _require(ctx: Any, tool: str, dashboard_id: str, native: bool = True) -> None:
    """A way to make the change: their tool, or the native function when the target is the open dashboard."""
    if _has(ctx, tool) or (native and dashboard_id and dashboard_id == _open_id(ctx)):
        return
    if native:
        raise ToolError(
            "open_first",
            "Open that dashboard first: from here only the open dashboard can be changed. Ask the user to open it.",
        )
    raise ToolError("not_available", f"This user's workspace does not offer {tool}. Say how to do it by hand.")


def _refuse_locked(ctx: Any, dashboard_id: str, name: str) -> None:
    kept = shelf_of(ctx.run.chat).snapshot
    for dashboard in (kept[1].get("dashboards") or []) if kept else []:
        if str(dashboard.get("dashboard_id")) == dashboard_id and dashboard.get("locked"):
            raise ToolError("locked", f"“{name}” is locked, so it cannot be changed. The user can unlock it.")


async def _dashboard(ctx: Any, wanted: str | None) -> tuple[str, str]:
    """`find_dashboard`, for a change: where only the open dashboard is known, any other has to be opened."""
    try:
        return await find_dashboard(ctx, wanted)
    except ToolError as error:
        if error.code != "unknown_dashboard" or _has(ctx, "get_workspace_snapshot"):
            raise
        raise ToolError(
            "open_first",
            f"“{clip(wanted, 60)}” is not the open dashboard, and from here only the open one can be changed. "
            "Ask the user to open that dashboard first.",
        ) from None


async def _target(ctx: Any, args: Mapping[str, Any]) -> Target:
    wanted = (args.get("dashboard") or "").strip()
    new = (args.get("new_dashboard") or "").strip()
    tab = (args.get("tab") or "").strip()
    if wanted and new:
        raise ToolError("bad_args", "Give `dashboard` or `new_dashboard`, not both.")
    if new:
        if not _has(ctx, "manage_dashboard"):
            raise ToolError("not_available", "A dashboard cannot be created from here. Offer the open one.")
        await snapshot(ctx)  # nothing deletes a dashboard, so a second one of a name must not slip in
        if new.lower() in {name.strip().lower() for name in dashboard_names(ctx).values()}:
            raise ToolError("exists", f"A dashboard called “{new}” exists already: give it as `dashboard`.")
        return Target(name=new, new=True, tab=tab, new_tab=bool(tab))

    dashboard_id, name = await _dashboard(ctx, wanted or None)
    _refuse_locked(ctx, dashboard_id, name)
    target = Target(dashboard_id=dashboard_id, name=name)
    if tab:
        target.tabs = await dashboard_tabs(ctx, dashboard_id) or []
        found = tab_named(target.tabs, tab)
        if found:
            target.tab, target.tab_id = found["name"], found["id"]
        else:
            target.tab, target.new_tab = tab, True
    return target


def _ways(ctx: Any, target: Target, content_tool: str) -> None:
    """Checks before the question that every step of putting something on `target` can be taken."""
    if target.new:
        if not _has(ctx, content_tool):
            raise ToolError("not_available", f"This user's workspace does not offer {content_tool}.")
        return
    _require(ctx, content_tool, target.dashboard_id)
    if target.new_tab:
        _require(ctx, "manage_navigation_bar", target.dashboard_id)


# ---- calls that change ----


def _succeeded(results: Any, what: str) -> dict[str, Any]:
    """Their changing functions answer a list of `{status, message, …}`; a refusal hides in there."""
    entries = results if isinstance(results, list) else []
    if not entries or not all(isinstance(entry, dict) for entry in entries):
        raise ToolError("no_result", f"The page gave no answer about {what}.")
    for entry in entries:
        if entry.get("error_type") or entry.get("status") != "success":
            message = entry.get("message") or entry.get("content") or "no reason given"
            raise ToolError("failed", f"The workspace refused {what}: {clip(message, 300)}")
    return entries[0]


async def _create_dashboard(ctx: Any, target: Target, done: list[str]) -> None:
    if not target.new:
        return
    params = {"operation": "create", "name": target.name}
    data = await call_workspace(ctx, "manage_dashboard", params, f"Creating {target.title}", changes=True)
    if not isinstance(data, dict) or not data.get("dashboard_id"):
        raise ToolError("no_result", "The workspace did not say which dashboard it made. Look with workspace_map.")
    target.dashboard_id = str(data["dashboard_id"])
    done.append(f"created dashboard {target.title} (id {target.dashboard_id}, now open)")


async def _navbar(
    ctx: Any, dashboard_id: str, operation: str, tabs: list[str] | None = None,
    rename: dict[str, str] | None = None, label: str = "Updating the tabs",
) -> list[dict[str, Any]]:
    """Their tab function; returns the tabs as they are afterwards."""
    params: dict[str, Any] = {"operation": operation}
    if tabs:
        params["tabs"] = [{"name": name} for name in tabs]
    if rename:
        params["rename_map"] = rename
    if _has(ctx, "manage_navigation_bar"):
        params["dashboard_id"] = dashboard_id
        data = await call_workspace(ctx, "manage_navigation_bar", params, label, changes=True)
        results = data.get("results") if isinstance(data, dict) else None
    else:
        _require(ctx, "manage_navigation_bar", dashboard_id)
        results = await ctx.browser.call("manage_navigation_bar", params, label, changes=True)
    return _succeeded(results, "the change to the tabs").get("tabs") or []


async def _add_tabs(ctx: Any, target: Target, names: list[str], label: str = "Adding tabs") -> list[dict[str, Any]]:
    """Adds tabs. A dashboard without a bar gets one, and what stood on it stays on a first tab."""
    has_bar = any(tab["id"] != NO_TAB for tab in target.tabs)
    holds = any(tab["widgets"] for tab in target.tabs)
    keep = not target.new and (holds or not target.tabs) and OVERVIEW.lower() not in [n.lower() for n in names]
    first = [OVERVIEW, *names] if keep else names
    if not (target.new or (target.tabs and not has_bar)):
        try:  # when the dashboard's shape is not known, this is the call that cannot replace a bar
            return await _navbar(ctx, target.dashboard_id, "add_tabs", names, label=label)
        except ToolError as error:
            if "No navigation bar" not in error.message:
                raise
    return await _navbar(ctx, target.dashboard_id, "create", first, label=label)


async def _make_tab(ctx: Any, target: Target, done: list[str]) -> None:
    if not target.new_tab:
        return
    tabs = await _add_tabs(ctx, target, [target.tab], f"Adding the tab {target.tab}")
    target.tab_id = _id_of(tabs, target.tab)
    done.append(f"added tab “{target.tab}”")


def _id_of(tabs: list[dict[str, Any]], name: str) -> str:
    return next((str(tab.get("id") or "") for tab in tabs if tab.get("name") == name), "")


# ---- what gets pinned ----


@dataclass
class Content:
    """What `pin` puts into a widget."""

    what: str  # as the question calls it: "a chart", "a note"
    kind: str = "note"  # the widget to make: "note" or "html"
    data: str = ""
    height: int = 0  # in rows of their grid, for a table; 0 leaves it to their app
    shown: Kept | None = None  # what `show` drew, which the user's own component may take as it is
    origins: list[str] = field(default_factory=list)  # the widgets and files its figures came from


def _origin_of(ctx: Any, sids: list[str | None]) -> list[str]:
    """The widgets and files behind some sources, through the queries they were derived by."""
    found: list[str] = []
    seen: set[str] = set()
    waiting = [sid for sid in sids if sid]
    while waiting:
        source = ctx.data.sources.get(waiting.pop(0))
        if source is None or source["sid"] in seen:
            continue
        seen.add(source["sid"])
        if source.get("kind") == "derived":
            waiting += source.get("from") or []
        else:
            origin = source.get("origin")
            found.append(f"{source['name']} ({origin})" if origin else str(source["name"]))
    return list(dict.fromkeys(found))


def _snapshot_line(ctx: Any, origins: list[str]) -> str:
    today = memory.today(ctx.request.get("timezone"))
    of = f" of {clip(', '.join(origins), 200)}" if origins else ""
    return f"Snapshot{of}, taken {today}. It does not update."


def _height(rows: int, each: float, rest: float) -> int:
    """The rows of their grid that show so many rows of a table."""
    pixels = rest + rows * each
    return min(HIGHEST, max(LOWEST, math.ceil((pixels + GRID_GAP) / (GRID_ROW + GRID_GAP))))


def _noted(ctx: Any, what: str, text: str, origins: list[str]) -> Content:
    """A note of data, which says when it was taken."""
    text = f"{text}\n\n_{_snapshot_line(ctx, origins)}_"
    return Content(what, "note", text, origins=origins)


def _noted_table(ctx: Any, table: render.Table, origins: list[str]) -> Content:
    text, rows = _note_table(table)
    return replace(_noted(ctx, "a table", text, origins), height=_height(rows + 1, NOTE_ROW, NOTE_REST))


def _untitled[T: render.Shown](shown: T, title: str) -> T:
    """What a pin draws: without its title where the widget's bar says most of it already, however it is worded."""
    said = set(re.findall(r"\w+", title.casefold()))
    own = set(re.findall(r"\w+", shown.title.casefold()))
    same = _words(shown.title) == _words(title) or len(own & said) * 5 >= len(own) * 3
    return replace(shown, title="") if same else shown


def _untitled_note(note: str) -> str:
    """A note without a first line that is only its title: the bar says it. A line that states something stays, and
    so does the heading of a first section."""
    first, _, rest = note.partition("\n")
    if heading := re.match(r"(#{1,6})\s+\S", first):
        title = not re.search(rf"(?m)^{heading[1]}\s", rest)
    else:
        bold = re.fullmatch(r"\*\*([^*]+)\*\*:?", first.strip())
        title = bool(bold) and len(bold[1].split()) <= 12 and bold[1].strip()[-1:] not in tuple(".!?")
    return rest.strip() if title and rest.strip() else note


def _note_table(table: render.Table) -> tuple[str, int]:
    """A table as a note, and the rows in it: up to PIN_ROWS rows and NOTE_CHARS characters, saying so when that is
    not all."""
    rows = table.rows[:PIN_ROWS]
    text = render.markdown_table(replace(table, rows=rows))
    while len(text) > NOTE_CHARS and len(rows) > 1:
        rows = rows[: len(rows) // 2]
        text = render.markdown_table(replace(table, rows=rows))
    if table.total > len(rows):
        text += f"\n\n_The first {len(rows):,} of {table.total:,} rows._"
    return text, len(rows)


def _table_content(ctx: Any, name: str) -> Content:
    try:
        card = ctx.data.card(name)
        columns, rows = ctx.data.table(name, limit=PIN_ROWS)
    except DataError as error:
        raise ToolError(error.code, error.message) from None
    rows = list(rows)
    table = render.Table("", columns, rows, card.rows or len(rows))
    return _noted_table(ctx, table, _origin_of(ctx, [card.sid]))


def _words(text: str) -> str:
    """What tells one title from another: without case, white space and punctuation, unless there is nothing else."""
    return re.sub(r"[\W_]+", "", text).casefold() or text


def _shown_content(ctx: Any, wanted: str, title: str) -> Content:
    """Something `show` drew in this chat, by its name or its title, or the latest, drawn again for a widget."""
    kept = shown_in(ctx.run.chat)
    newest = list(reversed(kept.values()))
    if wanted:
        by_name = (item for item in newest if item.name.lower() == wanted.lower())
        by_words = (item for item in newest if _words(wanted) in (_words(item.name), _words(item.shown.title)))
        found = next(by_name, None) or next(by_words, None)
    else:
        found = next(iter(newest), None)
    if found is None:
        if kept:
            listed = clip(", ".join(f"“{title}”" for title in dict.fromkeys(item.shown.title for item in newest)), 300)
            raise ToolError("nothing_to_pin", f"Nothing shown is called “{clip(wanted, 60)}”. Shown: {listed}.")
        raise ToolError(
            "nothing_to_pin", "No chart or table is held for this chat. Show it first, or give `table` or `note`."
        )
    shown, origins = found.shown, _origin_of(ctx, list(found.sids))
    if isinstance(shown, render.Chart):
        # The document brings its own background and colours.
        document = render.html_artifact(_untitled(shown, title), _snapshot_line(ctx, origins))["content"]
        content = Content("a chart", "html", document)
    elif isinstance(shown, render.Figures):
        content = _noted(ctx, "key figures", render.markdown_figures(_untitled(shown, title)), origins)
    else:
        content = _noted_table(ctx, _untitled(shown, title), origins)
    content.shown, content.origins = found, origins
    return content


def _last_answer(ctx: Any) -> str:
    """The text of the latest answer: this one when it has one to speak of, else the one before. A run that
    only asked a question has none."""
    for number, run in enumerate(ctx.run.chat.runs):
        text = run.answer.text.strip()
        if text and not run.asked and (number or len(text) >= 200):
            return _CITED.sub("", text)
    return ""


async def _content(ctx: Any, args: Mapping[str, Any]) -> Content:
    given = [key for key in ("shown", "table", "note", "answer") if args.get(key)]
    if len(given) > 1:
        raise ToolError("bad_args", "Give one of `shown`, `table`, `note` or `answer`.")
    if args.get("table"):
        return _table_content(ctx, args["table"].strip())
    if args.get("note"):
        note = _CITED.sub("", args["note"]).strip()
        if unknown := await unknown_figures(ctx, note):
            raise ToolError(
                "not_in_data",
                f"Not in the data you read: {clip(', '.join(unknown), 300)}. A note stays, so its figures have to be "
                "right: read or compute them first, leave them out, or pin the table that holds them.",
            )
        return Content("a note", data=_untitled_note(note))
    if args.get("answer"):
        if not (text := _last_answer(ctx)):
            raise ToolError("nothing_to_pin", "There is no answer yet to pin. Give the text as `note`.")
        return Content("the answer as a note", data=cut(text, NOTE_CHARS))
    return _shown_content(ctx, (args.get("shown") or "").strip(), args["title"])


# ---- pin ----


def _component(ctx: Any, content: Content, target: Target, title: str) -> dict[str, Any] | None:
    """The user's own chart, table or figures for what was shown, where one can be brought to the target."""
    if content.shown is None or not _reaches(ctx, target):
        return None
    return render.plugin_artifact(ctx.request, _untitled(content.shown.shown, title))


def _reaches(ctx: Any, target: Target) -> bool:
    """Whether an artifact can get to the target. Their app adds it to the dashboard and the tab the user had open
    when they asked, wherever the page has gone since: a turn keeps the handler it began with. From there it can be
    moved to another tab of that dashboard, and to no other dashboard, a new one included."""
    dashboard_id, tab_id = ctx.run.began_on
    if target.new or not dashboard_id or target.dashboard_id != dashboard_id:
        return False
    return _can_place(ctx) or (not target.new_tab and _tab_id(ctx, target) == tab_id)


def _can_place(ctx: Any) -> bool:
    """Whether a widget can be found on a dashboard and moved there."""
    return _has(ctx, "manage_dashboard") and _has(ctx, "update_widget_layout")


def _tab_id(ctx: Any, target: Target) -> str:
    """The tab a change goes to; without a name it is the one in view."""
    return target.tab_id if target.tab else str((current_dashboard(ctx.request) or {}).get("current_tab_id") or "")


def _on_view(ctx: Any, target: Target) -> bool:
    """Whether the page shows the target once it is there. Creating a dashboard moves the page to it, but
    not to a tab that is added afterwards."""
    if target.new:
        return not target.tab
    opened = current_dashboard(ctx.request)
    if opened is None or str(opened["id"]) != target.dashboard_id:
        return False
    return not target.tab or target.tab_id == str(opened.get("current_tab_id") or "")


async def _lead(ctx: Any, target: Target, widget: str = "", widget_uuid: str = "") -> str:
    """Shows the user what was just added, without a model call: the page goes to its place, when it is not there,
    and points at the new widget. Returns the end of the tool's result: what the model may say about it
    (agent-server.md, section 8)."""
    there = _on_view(ctx, target)
    away = "" if there else " The user is not there now: offer to take them."
    go, point = screen_spec(ctx, SCREEN_OPEN), screen_spec(ctx, SCREEN_POINT)
    if go is None or point is None or not ctx.has_time_for(go.timeout_ms + point.timeout_ms):
        return away
    if not there:
        ctx.step(f"Taking you to {target.place}")
        place = {"page": "dashboard", "dashboard_id": target.dashboard_id}
        if target.tab_id:
            place["tab_id"] = target.tab_id
        if not (await ctx.screen.send(go.command, place, go.timeout_ms))["ok"]:
            ctx.finish_step(False)
            return away
    if widget:
        ctx.step(f"Pointing at {clip(widget, 60)}")
        # Without its id, the widget is found by its name.
        at = {"target": f"widget:{widget_uuid}" if widget_uuid else widget, "note": clip(widget, 140), "hold_ms": POINT_MS}
        if not (await ctx.screen.send(point.command, at, point.timeout_ms))["ok"]:
            ctx.finish_step(False)
            return "" if there else " The user is there now."
    return " The page shows it now."


def _unique_name(ctx: Any, title: str) -> str:
    """Their chat finds an artifact by its name, so each one of a chat needs its own."""
    taken = set(shown_in(ctx.run.chat))
    for message in ctx.request.get("messages") or ():
        taken.update(_ARTIFACT_MARKER.findall(str(message.get("content") or "")))
    name, number = title, 1
    while name in taken:
        name = f"{title} (pinned)" if number == 1 else f"{title} (pinned {number})"
        number += 1
    return name


def _send_component(ctx: Any, content: Content, item: dict[str, Any], title: str) -> str:
    """Puts the component into the chat, and by their app onto the dashboard; returns the name it has there."""
    kept, name = content.shown, _unique_name(ctx, title)
    drawn = render.finished(item, name, _snapshot_line(ctx, content.origins), {"sources": kept.sids})
    ctx.artifact(drawn | {"add_to_dashboard": True}, kind=kept.kind, how="plugin")
    shown_in(ctx.run.chat)[name] = replace(kept, name=name)  # so that `show` does not take the name again
    return name


async def _add_component(
    ctx: Any, target: Target, content: Content, item: dict[str, Any], title: str, done: list[str]
) -> tuple[str, str]:
    """The component on the target: sent, found, and moved there. Returns its name and its uuid; the uuid is "" where
    their tools cannot say it."""
    if not _can_place(ctx):
        return _send_component(ctx, content, item, title), ""
    known = await dashboard_tabs(ctx, target.dashboard_id) or []
    before = {widget["widget_uuid"] for tab in known for widget in tab["widgets"]}
    name = _send_component(ctx, content, item, title)

    moves = target.new_tab or _tab_id(ctx, target) != ctx.run.began_on[1]
    first = next((tab["name"] for tab in known if tab["id"] == ctx.run.began_on[1] != NO_TAB), "")
    first = f"tab “{first}” of {target.title}" if first else target.title
    # For the error, should one of the next calls fail.
    done.append(f"sent “{name}” to {first}, where the user was when they asked")
    tabs, widget_uuid = await _find_new(ctx, target, name, before)
    if not widget_uuid:
        done.pop()
        raise ToolError(
            "outcome_unknown",
            f"“{name}” was sent to {first}, where the user was when they asked, and has not shown up there"
            + (f", so it could not be moved to {target.place}" if moves else "")
            + ". Do not say that it is done.",
        )
    height = 0
    if isinstance(content.shown.shown, render.Table):
        rest = TABLE_REST + (TABLE_TITLE if item["data"]["title"] else 0)
        height = _height(len(item["data"]["rows"]), TABLE_ROW, rest)
    await _bring(ctx, target, widget_uuid, name, tabs, height)
    done.pop()
    return name, widget_uuid


async def _find_new(ctx: Any, target: Target, name: str, before: set[str]) -> tuple[list[dict[str, Any]], str]:
    """The widget their app made of an artifact: one that was not there before and has its name. The tabs as they are
    now, and its uuid, or "" when it does not show up."""
    tabs: list[dict[str, Any]] = []
    for seconds in FIND_AFTER:
        if seconds and not ctx.has_time_for(seconds * 1000):
            break
        await asyncio.sleep(seconds)
        tabs = await dashboard_tabs(ctx, target.dashboard_id, fresh=True) or []
        for widget in (widget for tab in tabs for widget in tab["widgets"]):
            if widget["widget_uuid"] not in before and widget.get("name") == name:
                return tabs, widget["widget_uuid"]
    return tabs, ""


def _standing(tabs: list[dict[str, Any]], widget_uuid: str) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """The tab a widget stands on, and its place there."""
    for tab in tabs:
        if any(widget["widget_uuid"] == widget_uuid for widget in tab["widgets"]):
            return tab, next((place for place in tab["layout"] if place.get("widget_uuid") == widget_uuid), {})
    return None, {}


def _empty_placeholder(tab: dict[str, Any] | None) -> bool:
    return bool(tab and tab["id"] != NO_TAB and not tab["widgets"] and any(
        place.get("widget_uuid") == EMPTY_DASHBOARD for place in tab["layout"]
    ))


async def _clear_placeholder(ctx: Any, dashboard_id: str, tab: dict[str, Any]) -> None:
    """Ask the workspace to reconcile the tab after a move; the move succeeds even if this fails."""
    try:
        await _navbar(ctx, dashboard_id, "rename_tabs", rename={tab["name"]: tab["name"]}, label="Updating the dashboard")
    except ToolError:
        ctx.finish_step(False)


async def _bring(
    ctx: Any, target: Target, widget_uuid: str, name: str, tabs: list[dict[str, Any]], height: int
) -> None:
    """Moves a widget to the tab of the target, at the left under what stands there, and gives it `height`. One that
    is on that tab already keeps its place."""
    stands, place = _standing(tabs, widget_uuid)
    wanted = _tab_id(ctx, target)
    goes = next((tab for tab in tabs if tab["id"] == wanted), None) or tab_named(tabs, target.tab)
    if goes is None and target.tab:
        raise ToolError("unknown_tab", f"{target.title} has no tab “{target.tab}” to move “{name}” to.")
    if goes is None or (stands and goes["id"] == stands["id"]):
        return await _fit(ctx, target, widget_uuid, name, place, height)
    empty = _empty_placeholder(goes)
    under = max((one.get("y", 0) + one.get("h", 0) for one in goes["layout"]
                 if one.get("widget_uuid") != EMPTY_DASHBOARD), default=0)
    params = {
        "widget_uuid": widget_uuid, "dashboard_id": target.dashboard_id, "tab_id": goes["id"],
        "x": 0, "y": max(under, BAR_ROWS), "w": FULL_WIDTH, "h": height or place.get("h") or USUAL_HEIGHT,
    }
    await call_workspace(ctx, "update_widget_layout", params, f"Moving {clip(name, 40)} to {goes['name']}", changes=True)
    if empty:
        await _clear_placeholder(ctx, target.dashboard_id, goes)


async def _fit(ctx: Any, target: Target, widget_uuid: str, name: str, place: dict[str, Any], height: int) -> None:
    """Gives a widget that stands where it should the height that shows its rows. Without it, it is there all the
    same, so a refusal is no failure of what was asked for."""
    if not height or not {"x", "y", "w"} <= place.keys() or place.get("h") == height:
        return
    params = {"widget_uuid": widget_uuid, "dashboard_id": target.dashboard_id, "h": height}
    params |= {key: place[key] for key in ("x", "y", "w")}
    try:
        await call_workspace(ctx, "update_widget_layout", params, f"Fitting {clip(name, 40)} to its rows", changes=True)
    except ToolError:
        ctx.finish_step(False)


async def _fit_note(ctx: Any, target: Target, widget_uuid: str, name: str, height: int) -> None:
    """The same for a note that was just made. Where it stands only a look at the dashboard says."""
    if not (height and widget_uuid and _can_place(ctx)):
        return
    try:
        tabs = await dashboard_tabs(ctx, target.dashboard_id, fresh=True) or []
    except ToolError:
        return ctx.finish_step(False)
    await _fit(ctx, target, widget_uuid, name, _standing(tabs, widget_uuid)[1], height)


async def pin(ctx: Any, args: dict[str, Any]) -> Result:
    args, agreed = kept_args(ctx, "pin", args)
    title = " ".join(args["title"].split())
    content = args.get("_content") or await _content(ctx, args)
    target = await _target(ctx, args)
    item = _component(ctx, content, target, title)
    if item is None:
        _ways(ctx, target, "add_generative_widget")
    elif target.new_tab:
        _require(ctx, "manage_navigation_bar", target.dashboard_id)

    lines = [*target.lines(), f"“{clip(title, 80)}”{target.where}"]
    if content.what in {"a table", "a chart", "key figures"}:
        copy = "A copy" if item is not None else "A plain copy"
        lines.append(f"{copy} of the {content.what.removeprefix('a ')}, taken now; it does not update.")
    deed = Deed(
        key=f"pin:{target.dashboard_id or target.name}:{target.tab}:{title}:{content.data[:200]}",
        title=f"Add {content.what} to {clip(target.title, 30)}?",
        lines=lines,
    )
    if asked := await approve(ctx, "pin", args | {"_content": content}, deed, agreed):
        return asked

    name, widget_uuid = title, ""
    with changing(ctx, deed) as done:
        await _create_dashboard(ctx, target, done)
        await _make_tab(ctx, target, done)
        if item is not None:
            name, widget_uuid = await _add_component(ctx, target, content, item, title, done)
        else:
            widget_uuid = await _add_content(ctx, target, content, title, _snapshot_line(ctx, content.origins))
            await _fit_note(ctx, target, widget_uuid, title, content.height)

    made = f" (widget uuid {widget_uuid})" if widget_uuid else ""
    if item is not None and not widget_uuid:
        made = " (their app adds it without saying its id; workspace_map lists it)"
    text = f"Added “{name}” to {target.place}{made}. Dashboard id {target.dashboard_id}."
    if done:
        text += f" Also: {'; '.join(done)}."
    text += await _lead(ctx, target, name, widget_uuid)
    return Result(True, text, label=f"Added “{clip(title, 40)}” to {clip(target.place, 60)}")


async def _add_content(ctx: Any, target: Target, content: Content, name: str, description: str) -> str:
    """A note or an html widget on the target; returns its uuid when the workspace says it."""
    params = {"widget_type": content.kind, "data": content.data, "name": name, "description": description}
    if target.tab:
        params["inner_tab"] = target.tab
    label = f"Adding {clip(name, 40)} to {clip(target.title, 40)}"
    if _has(ctx, "add_generative_widget"):
        params["dashboard_id"] = target.dashboard_id
        data = await call_workspace(ctx, "add_generative_widget", params, label, changes=True)
        data = data if isinstance(data, dict) else {}
        if data.get("results") is not None:
            _succeeded(data["results"], "the widget")
        return str(data.get("widget_uuid") or "")
    _require(ctx, "add_generative_widget", target.dashboard_id)
    results = await ctx.browser.call("add_generative_widget", params, label, changes=True)
    return str(_succeeded(results, "the widget").get("widget_uuid") or "")


# ---- add_widget ----


def _catalog_widget(ctx: Any, ref: str) -> Widget:
    widget = catalog_of(ctx).resolve(ref)
    if widget.file:
        raise ToolError("bad_args", f"{widget.name} is an attached file, not a widget. Use pin with its table id.")
    if not widget.widget_id or widget.artifact:
        raise ToolError("bad_args", f"{widget.name} was made on one dashboard and cannot be added again. Use pin.")
    return widget


def _checked(data: Any) -> list[str]:
    """What a dry run said against it; `valid: false` comes inside an answer that says ok."""
    if not isinstance(data, dict):
        raise ToolError("no_result", "The workspace gave no readable answer to the trial.")
    notes = [str(note) for key in ("problems", "warnings") for note in data.get(key) or []]
    if data.get("valid") is False:
        raise ToolError("bad_args", f"The workspace would not add it: {clip(' '.join(notes), 500)}")
    return notes


def _listed(args: Mapping[str, Any]) -> str:
    return ", ".join(f"{name}={value if isinstance(value, str) else json.dumps(value)}" for name, value in args.items())


async def add_widget(ctx: Any, args: dict[str, Any]) -> Result:
    args, agreed = kept_args(ctx, "add_widget", args)
    widget = _catalog_widget(ctx, args["widget"])
    values = args.get("args") or {}
    widget.check_args(values)
    target = await _target(ctx, args)
    _ways(ctx, target, "create_widget")
    named = _has(ctx, "create_widget")  # their native function cannot give a widget a title
    title = " ".join(((named and args.get("title")) or widget.name).split())

    params: dict[str, Any] = {"origin": widget.origin, "widget_id": widget.widget_id}
    if values:
        params["data_args"] = dict(values)
    ui: dict[str, Any] = {}
    if named and args.get("title"):
        ui["name"] = title
    if target.tab:
        ui["innerTab"] = target.tab
    if ui:
        params["ui_args"] = ui
    notes: list[str] = []
    if _has(ctx, "create_widget") and not target.new:
        trial = params | {"dashboard_id": target.dashboard_id, "dry_run": True}
        if target.new_tab:  # the tab is not there yet
            trial["ui_args"] = {key: value for key, value in ui.items() if key != "innerTab"} or None
        notes = _checked(await call_workspace(ctx, "create_widget", trial, f"Checking {widget.name}"))

    with_args = f" with {_listed(values)}" if values else ""
    deed = Deed(
        key=f"add_widget:{target.dashboard_id or target.name}:{target.tab}:{widget.origin}/{widget.widget_id}",
        title=f"Add a widget to {clip(target.title, 30)}?",
        lines=[*target.lines(), f"“{clip(title, 60)}” ({widget.origin}){with_args}{target.where}"],
    )
    if asked := await approve(ctx, "add_widget", args, deed, agreed):
        return asked

    with changing(ctx, deed) as done:
        await _create_dashboard(ctx, target, done)
        await _make_tab(ctx, target, done)
        label = f"Adding {clip(title, 40)} to {clip(target.title, 40)}"
        if _has(ctx, "create_widget"):
            call = params | {"dashboard_id": target.dashboard_id}
            data = await call_workspace(ctx, "create_widget", call, label, changes=True)
            data = data if isinstance(data, dict) else {}
            effective, widget_uuid = data.get("effective_params") or {}, data.get("widget_uuid") or ""
        else:
            _require(ctx, "add_widget_to_dashboard", target.dashboard_id)
            inputs = dict(values) | ({"inner_tab": target.tab} if target.tab else {})
            source = {"origin": widget.origin, "id": widget.widget_id, "input_args": inputs}
            results = await ctx.browser.call("add_widget_to_dashboard", {"data_sources": [source]}, label, changes=True)
            _succeeded(results, "the widget")
            effective, widget_uuid = dict(values), ""

    text = f"Added “{title}” to {target.place}" + (f" (widget uuid {widget_uuid})" if widget_uuid else "")
    text += f". Dashboard id {target.dashboard_id}."
    if effective:
        text += f" Its parameters: {clip(_listed(effective), 600)}."
    if args.get("title") and not named:
        text += " A title cannot be set from here, so it kept its own name."
    if notes:
        text += f" The workspace noted: {clip(' '.join(notes), 500)}"
    if done:
        text += f" Also: {'; '.join(done)}."
    text += await _lead(ctx, target, title, widget_uuid)
    return Result(True, text, label=f"Added {clip(title, 40)} to {clip(target.place, 60)}")


# ---- change_widget ----


async def _placed(ctx: Any, ref: str, dashboard: str | None) -> tuple[Widget, str, str]:
    """A widget standing on a dashboard: (the widget, the dashboard's id, its name)."""
    wanted_id, wanted_name = await _dashboard(ctx, dashboard) if dashboard else ("", "")
    if wanted_id:
        await dashboard_tabs(ctx, wanted_id)  # brings its widgets into the catalog
    widget = catalog_of(ctx).resolve(ref)
    if wanted_id and widget.dashboard_id != wanted_id:
        widget = _on_dashboard(ctx, widget, ref, await dashboard_tabs(ctx, wanted_id) or [], wanted_id)
    if not widget.uuid or not widget.dashboard_id:
        raise ToolError(
            "not_placed",
            f"{widget.name} stands on no dashboard that is known. Give `dashboard`, or look with workspace_map.",
        )
    name = wanted_name or dashboard_names(ctx).get(widget.dashboard_id, "")
    return widget, widget.dashboard_id, name


def _on_dashboard(ctx: Any, widget: Widget, ref: str, tabs: list[dict[str, Any]], dashboard_id: str) -> Widget:
    """The instance of `widget` on one dashboard, found by name among what stands there."""
    found = [
        (tab, placed) for tab in tabs for placed in tab["widgets"]
        if str(placed.get("name") or "").strip().lower() in (widget.name.lower(), ref.strip().lower())
    ]
    if len(found) != 1:
        raise ToolError(
            "unknown_source" if not found else "ambiguous",
            f"{'No' if not found else 'More than one'} widget called '{clip(ref, 60)}' is on that dashboard. "
            "Give its uuid from workspace_map.",
        )
    tab, placed = found[0]
    instance = catalog_of(ctx).resolve(str(placed["widget_uuid"]))
    instance.dashboard_id, instance.tab_id, instance.tab = dashboard_id, tab["id"], tab["name"]
    if instance.params is None:
        instance.params = widget.params
    return instance


async def change_widget(ctx: Any, args: dict[str, Any]) -> Result:
    args, agreed = kept_args(ctx, "change_widget", args)
    remove, values, title = bool(args.get("remove")), args.get("args") or {}, (args.get("title") or "").strip()
    if remove and (values or title):
        raise ToolError("bad_args", "Either `remove`, or `args` and `title`.")
    if not (remove or values or title):
        raise ToolError("bad_args", "Say what to change: `args`, `title` or `remove`.")
    widget, dashboard_id, dashboard_name = await _placed(ctx, args["widget"], args.get("dashboard"))
    widget.check_args(values)
    _refuse_locked(ctx, dashboard_id, dashboard_name)
    where = f"“{dashboard_name}”" if dashboard_name else "the open dashboard"

    if remove:
        _require(ctx, "delete_widget", dashboard_id, native=False)
        line = f"From {where}"
    else:
        native = not title and bool(widget.widget_id)  # their native change sets parameters only
        _require(ctx, "update_widget", dashboard_id, native=native)
        parts = [f"set {_listed(values)}"] if values else []
        parts += [f"rename it to “{title}”"] if title else []
        line = f"On {where}: {', '.join(parts)}"

    params: dict[str, Any] = {"widget_uuid": widget.uuid, "dashboard_id": dashboard_id}
    if values:
        params["data_args"] = dict(values)
    if title:
        params["ui_args"] = {"name": title}
    notes: list[str] = []
    if not remove and _has(ctx, "update_widget"):
        trial = params | {"dry_run": True}
        notes = _checked(await call_workspace(ctx, "update_widget", trial, f"Checking {widget.name}"))

    deed = Deed(
        key=f"change_widget:{widget.uuid}:{'remove' if remove else _listed(values) + title}",
        title=f"{'Remove' if remove else 'Change'} “{clip(widget.name, 50)}”?",
        lines=[line],
        delete=remove,
    )
    if asked := await approve(ctx, "change_widget", args, deed, agreed):
        return asked

    with changing(ctx, deed):
        label = f"{'Removing' if remove else 'Changing'} {clip(widget.name, 40)}"
        if remove:
            await call_workspace(ctx, "delete_widget", params, label, changes=True)
        elif _has(ctx, "update_widget"):
            data = await call_workspace(ctx, "update_widget", params, label, changes=True)
            effective = data.get("effective_params") if isinstance(data, dict) else None
        else:
            _require(ctx, "update_widget_in_dashboard", dashboard_id)
            source = {
                "widget_uuid": widget.uuid, "origin": widget.origin, "id": widget.widget_id,
                "input_args": {**widget.values(), **values},
            }
            arguments = {"data_sources": [source]}
            _succeeded(await ctx.browser.call("update_widget_in_dashboard", arguments, label, changes=True), "it")
            effective = source["input_args"]

    if remove:
        return Result(True, f"Removed “{widget.name}” from {where}.", label=f"Removed {clip(widget.name, 40)}")
    text = f"Changed “{widget.name}” on {where}."
    if title:
        text += f" It is now called “{title}”."
    if effective:
        text += f" Its parameters: {clip(_listed(effective), 600)}."
    if notes:
        text += f" The workspace noted: {clip(' '.join(notes), 500)}"
    return Result(True, text, label=f"Changed {clip(widget.name, 40)}")


# ---- edit_dashboard ----


@dataclass
class _Edit:
    """The changes `edit_dashboard` was asked for, checked against the dashboard as it is."""

    create: str = ""
    rename: str = ""
    add: list[str] = field(default_factory=list)
    rename_tabs: dict[str, str] = field(default_factory=dict)  # old name: new name
    remove: list[str] = field(default_factory=list)
    move: dict[str, Any] | None = None  # parameters of `update_widget_layout`


def _names(values: Any) -> list[str]:
    return list(dict.fromkeys(name.strip() for name in values or [] if name and name.strip()))


def _existing(tabs: list[dict[str, Any]], wanted: str, where: str) -> str:
    """The name of a tab that is there (their tab functions go by name)."""
    found = tab_named(tabs, wanted)
    if found is None:
        listed = ", ".join(tab["name"] for tab in tabs if tab["id"] != NO_TAB) or "none"
        raise ToolError("unknown_tab", f"{where} has no tab '{clip(wanted, 60)}'. Its tabs: {listed}.")
    return found["name"]


async def _move(
    ctx: Any, asked: Mapping[str, Any], dashboard_id: str, tabs: list[dict[str, Any]]
) -> tuple[dict[str, Any], str]:
    """The full placement of a widget (what was asked, the rest as it is now) and the widget's name."""
    widget, _, _ = await _placed(ctx, asked["widget"], dashboard_id)
    tab = next((t for t in tabs if any(w["widget_uuid"] == widget.uuid for w in t["widgets"])), None)
    place = next((p for p in tab["layout"] if p.get("widget_uuid") == widget.uuid), None) if tab else None
    if place is None:  # the request's picture of the open dashboard may come without the layout
        data = await call_workspace(ctx, "manage_dashboard", {"operation": "read", "dashboard_id": dashboard_id})
        for read in tabs_of(data.get("dashboard") if isinstance(data, dict) else None):
            place = place or next((p for p in read["layout"] if p.get("widget_uuid") == widget.uuid), None)
    params: dict[str, Any] = {"widget_uuid": widget.uuid, "dashboard_id": dashboard_id}
    for key in ("x", "y", "w", "h"):
        value = asked.get(key, (place or {}).get(key))
        if value is None:
            raise ToolError("bad_args", f"Where the widget stands now is not known: give x, y, w and h ({key}).")
        params[key] = value
    if wanted := (asked.get("tab") or "").strip():
        destination = tab_named(tabs, _existing(tabs, wanted, "The dashboard"))
        params["tab_id"] = destination["id"]
        if "y" not in asked and _empty_placeholder(destination):
            params["y"] = BAR_ROWS
    return params, widget.name


async def _plan_edit(ctx: Any, args: Mapping[str, Any]) -> tuple[_Edit, Target, list[str]]:
    """Checks everything that was asked and writes the lines of the question."""
    edit = _Edit(
        create=(args.get("create") or "").strip(),
        rename=(args.get("rename") or "").strip(),
        add=_names(args.get("add_tabs")),
        rename_tabs={old.strip(): str(new).strip() for old, new in (args.get("rename_tabs") or {}).items()},
        remove=_names(args.get("remove_tabs")),
    )
    if not all(edit.rename_tabs.values()):
        raise ToolError("bad_args", "Give every tab in `rename_tabs` its new name.")
    tab_work = edit.add or edit.rename_tabs or edit.remove
    if not (edit.create or edit.rename or tab_work or args.get("move")):
        raise ToolError("bad_args", "Say what to change: create, rename, add_tabs, rename_tabs, remove_tabs or move.")

    if edit.create:
        if args.get("dashboard") or edit.rename or edit.rename_tabs or edit.remove or args.get("move"):
            raise ToolError("bad_args", "`create` goes only with `add_tabs`.")
        target = await _target(ctx, {"new_dashboard": edit.create})
        if edit.add:
            _require_new(ctx, "manage_navigation_bar")
        lines = ["You are taken there once it is made", CANNOT_DELETE]
        if edit.add:
            lines.append(f"Its tabs: {', '.join(edit.add)}")
        return edit, target, lines

    target = await _target(ctx, {"dashboard": args.get("dashboard")})
    lines: list[str] = []
    if tab_work or args.get("move"):
        target.tabs = await dashboard_tabs(ctx, target.dashboard_id) or []
    if edit.rename:
        _require(ctx, "manage_dashboard", target.dashboard_id, native=False)
        if edit.rename.lower() in {
            name.strip().lower() for key, name in dashboard_names(ctx).items() if key != target.dashboard_id
        }:
            raise ToolError("exists", f"Another dashboard is already called “{edit.rename}”.")
        lines.append(f"Rename it to “{edit.rename}”")
    if tab_work:
        _require(ctx, "manage_navigation_bar", target.dashboard_id)
    if edit.add:
        there = [name for name in edit.add if tab_named(target.tabs, name)]
        edit.add = [name for name in edit.add if name not in there]
        if there and not (edit.add or edit.rename or edit.rename_tabs or edit.remove or args.get("move")):
            raise ToolError("exists", f"{target.title} already has the tab {', '.join(there)}.")
        if edit.add:
            lines.append(f"Add the tabs: {', '.join(edit.add)}")
    if edit.rename_tabs:
        edit.rename_tabs = {_existing(target.tabs, old, target.title): new for old, new in edit.rename_tabs.items()}
        for old, new in edit.rename_tabs.items():
            other = tab_named(target.tabs, new)
            if other and other["name"] != old:
                raise ToolError("exists", f"{target.title} already has a tab called “{new}”.")
        lines += [f"Rename the tab “{old}” to “{new}”" for old, new in edit.rename_tabs.items()]
    if edit.remove:
        edit.remove = [_existing(target.tabs, name, target.title) for name in edit.remove]
        for name in edit.remove:
            count = len(tab_named(target.tabs, name)["widgets"])
            holds = f" and the {count} widget{'s' * (count != 1)} on it" if count else ""
            lines.append(f"Remove the tab “{name}”{holds}")
    if args.get("move"):
        _require(ctx, "update_widget_layout", target.dashboard_id, native=False)
        edit.move, name = await _move(ctx, args["move"], target.dashboard_id, target.tabs)
        where = f" to tab {args['move']['tab']}" if args["move"].get("tab") else ""
        at = f"column {edit.move['x']}, row {edit.move['y']}, {edit.move['w']} wide, {edit.move['h']} high"
        lines.append(f"Move “{clip(name, 50)}”{where}: {at}")
    return edit, target, lines


def _require_new(ctx: Any, tool: str) -> None:
    if not _has(ctx, tool):
        raise ToolError("not_available", f"This user's workspace does not offer {tool}.")


async def edit_dashboard(ctx: Any, args: dict[str, Any]) -> Result:
    args, agreed = kept_args(ctx, "edit_dashboard", args)
    edit, target, lines = await _plan_edit(ctx, args)
    heading = f"Create the dashboard {target.title}?" if target.new else f"Change {target.title}?"
    deed = Deed(
        key=f"edit_dashboard:{target.dashboard_id or target.name}:"
        + json.dumps({k: v for k, v in vars(edit).items() if v}, sort_keys=True),
        title=heading,
        lines=lines,
        delete=bool(edit.remove),
    )
    if asked := await approve(ctx, "edit_dashboard", args, deed, agreed):
        return asked

    settled = ""
    with changing(ctx, deed) as done:
        await _create_dashboard(ctx, target, done)
        if edit.rename:
            params = {"operation": "update", "dashboard_id": target.dashboard_id, "name": edit.rename}
            await call_workspace(ctx, "manage_dashboard", params, f"Renaming {target.title}", changes=True)
            done.append(f"renamed the dashboard to “{edit.rename}”")
        if edit.add:
            tabs = await _add_tabs(ctx, target, edit.add)
            target.tab, target.tab_id = edit.add[0], _id_of(tabs, edit.add[0])
            done.append(f"added tabs {', '.join(edit.add)}")
        if edit.rename_tabs:
            await _navbar(ctx, target.dashboard_id, "rename_tabs", rename=edit.rename_tabs)
            done.append("renamed tabs " + ", ".join(f"{a} to {b}" for a, b in edit.rename_tabs.items()))
        if edit.move:
            destination = next((tab for tab in target.tabs if tab["id"] == edit.move.get("tab_id")), None)
            empty = _empty_placeholder(destination)
            data = await call_workspace(ctx, "update_widget_layout", edit.move, "Moving the widget", changes=True)
            if empty:
                destination = destination | {"name": edit.rename_tabs.get(destination["name"], destination["name"])}
                await _clear_placeholder(ctx, target.dashboard_id, destination)
            placed = (data.get("settled_layout") or {}).get("layout") if isinstance(data, dict) else None
            at = next((p for p in placed or [] if p.get("widget_uuid") == edit.move["widget_uuid"]), None)
            if at:
                settled = f" The widget settled at x={at['x']}, y={at['y']}, w={at['w']}, h={at['h']}."
            done.append("moved the widget")
        if edit.remove:
            await _navbar(ctx, target.dashboard_id, "remove_tabs", edit.remove)
            done.append(f"removed tabs {', '.join(edit.remove)}")

    text = f"Done: {'; '.join(done)}.{settled} Dashboard id {target.dashboard_id}."
    if target.new and not edit.add:
        text += " The user is on the new dashboard now."
    if edit.add:
        text += await _lead(ctx, target)
    return Result(True, text, label=cut(f"{'Created' if target.new else 'Changed'} {target.title}", 100))


# ---- the tools ----

_STRING = {"type": "string"}
_PLACED = {"type": "string", "description": "uuid or name from workspace_map"}
_PLACE = {
    "dashboard": {"type": "string", "description": "name or id; default: the open one"},
    "new_dashboard": _STRING,
    "tab": {"type": "string", "description": "made if missing"},
}


def _schema(properties: dict[str, Any], *required: str) -> dict[str, Any]:
    schema = {"type": "object", "properties": properties, "additionalProperties": False}
    return schema | {"required": list(required)} if required else schema


TOOLS = [
    Tool(
        name="pin",
        description=(
            "Keep something from this chat on a dashboard as a copy that does not update: what you showed "
            "(the last, or `shown` by name), a `table` (id), a `note` (markdown) or your `answer`. Asks the user first."
        ),
        input_schema=_schema(
            {"title": {"type": "string", "maxLength": 100}, "shown": _STRING, "table": _STRING, "note": _STRING,
             "answer": {"type": "boolean"}, **_PLACE},
            "title",
        ),
        where="browser",
        group="build",
        changes=True,
        run=pin,
    ),
    Tool(
        name="add_widget",
        description=(
            "Put a live widget of a connected backend on a dashboard (`widget`: an id from find_data, `args`: its "
            "parameters). Asks the user first."
        ),
        input_schema=_schema({"widget": _STRING, "args": {"type": "object"}, "title": _STRING, **_PLACE}, "widget"),
        where="browser",
        group="build",
        changes=True,
        run=add_widget,
    ),
    Tool(
        name="edit_dashboard",
        description="Create or rename a dashboard; add, rename, remove tabs; move a widget. Asks the user first.",
        input_schema=_schema(
            {
                "dashboard": _STRING,
                "create": _STRING,
                "rename": _STRING,
                "add_tabs": {"type": "array", "items": _STRING},
                "rename_tabs": {"type": "object", "description": "old name: new name"},
                "remove_tabs": {"type": "array", "items": _STRING},
                "move": _schema(
                    {"widget": _PLACED, "tab": _STRING,
                     **{k: {"type": "integer", "minimum": 0} for k in ("x", "y", "w", "h")}},
                    "widget",
                ),
            }
        ),
        where="browser",
        group="build",
        changes=True,
        run=edit_dashboard,
    ),
    Tool(
        name="change_widget",
        description="Change a widget's parameters or title on a dashboard, or remove it. Asks the user first.",
        input_schema=_schema(
            {"widget": _PLACED, "dashboard": _STRING, "args": {"type": "object"}, "title": _STRING,
             "remove": {"type": "boolean"}},
            "widget",
        ),
        where="browser",
        group="build",
        changes=True,
        run=change_widget,
    ),
]
