"""What the model remembers: the first message of a run, and how a long conversation stays small.

The system text and the tool list are the same for every question, so that a provider can keep them. All
that belongs to this question stands in its first message.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from server import wire
from server.answer import ALL_UNVERIFIED, UNVERIFIED, age_of, in_words
from server.data import render_cards

if TYPE_CHECKING:
    from server.context import Context

log = logging.getLogger("agent.memory")

EARLIER_TURNS, TURN_CHARS, EARLIER_CHARS = 6, 1500, 6000
MOST_TABLES, MOST_COLUMNS, MOST_WIDGETS = 20, 20, 40
SKILL_CHARS = SELECTED_CHARS = 6000
LISTED_CHARS, SKILL_LINE = 1200, 140  # the list of the firm's skills, and the description of one in it
EARLIER = "earlier_in_this_chat"
SKILLS = "skills"

# ---- the first message ----


def first_message(ctx: Context, screen_limits: list[str], consented: str = "") -> str:
    """The question with what the model has to know around it. Every part is left out when it is empty.
    `consented` says what became of a change the user was asked about in the chat.

    The model may write every figure it reads here, also one in the name of a widget or in a parameter. Not one of
    the description of a skill: "the next 30 days" says how a task is done and nothing about the data."""
    from server.tools.connections import model_text

    parts = {
        "now": now(ctx.request.get("timezone")),
        EARLIER: earlier(ctx),
        "unfinished": unfinished(ctx, consented),
        "the_user_selected": selected(ctx),
        "loaded": loaded(ctx),
        "open_dashboard": open_dashboard(ctx),
        "data_connections": model_text(ctx),
        "widgets_the_user_chose": chosen_widgets(ctx.request),
        "the_page_reports": page_news(ctx.page_news),
        "screen_limits": f"These functions of the page do not work now: {', '.join(screen_limits)}."
        if screen_limits
        else "",
        SKILLS: listed_skills(ctx.request, ctx.question),
        "skills_the_user_chose": chosen_skills(ctx.request),
    }
    parts = {name: text for name, text in parts.items() if text} | {"question": ctx.question}
    # Each part alone: "USD million" in the name of one widget says nothing about the numbers of another part.
    for text in (verified(ctx), *(text for name, text in parts.items() if name not in {EARLIER, SKILLS})):
        ctx.data.ledger.add_text(text)
    return "\n\n".join(f"<{name}>\n{text}\n</{name}>" for name, text in parts.items())


def moment() -> datetime:
    """The moment that counts as now in everything the user and the model are told about today. Records, ages and
    limits read the real clock. Call it through the module, `memory.moment()`: a program outside `server` may put
    another function in its place before the app is made."""
    return datetime.now(UTC)


def today(timezone: Any) -> date:
    """The day of `moment` on the user's calendar."""
    return moment().astimezone(_zone(timezone)).date()


def now(timezone: Any) -> str:
    return f"{written_time(moment(), timezone)}\n{weeks(today(timezone))}"


def weeks(day: date) -> str:
    """The working days of this week and the next, so that nobody has to guess what "next week" is on a Monday."""
    monday = day - timedelta(days=day.weekday())
    spans = []
    for first in (monday, monday + timedelta(days=7)):
        last = first + timedelta(days=4)
        spans.append(f"{first:%A}, {first.day} {first:%B} to {last:%A}, {last.day} {last:%B %Y}")
    return f"This week: {spans[0]}. Next week: {spans[1]}. Use these for the user's words, whatever day the data stands at."


def written_time(at: datetime, timezone: Any) -> str:
    """A moment as the user's clock shows it, or in UTC when their time zone is not known."""
    zone = _zone(timezone)
    at = at.astimezone(zone)
    return f"{at:%A}, {at.day} {at:%B %Y, %H:%M} ({zone})"


def _zone(timezone: Any) -> tzinfo:
    try:
        return ZoneInfo(str(timezone)) if timezone else UTC
    except (KeyError, ValueError, OSError):
        return UTC


_MARKERS = re.compile(r"<\|start_(\w+)_id\|>(.*?)<\|end_\1_id\|>", re.DOTALL)
NO_TAB = "__no_tab__"  # the one tab of a dashboard without tabs; nothing leads to it


def _turns(ctx: Context) -> list[tuple[str, str]]:
    """The questions before this one, each with its answer as their chat holds it: one answer may be several
    `ai` messages in a row."""
    messages = wire.messages_of(ctx.request)[: ctx.run.human_index]
    asked = [at for at, message in enumerate(messages) if message.get("role") == "human"]
    turns = []
    for at, following in zip(asked, [*asked[1:], len(messages)], strict=False):
        parts = [wire.held_answer([message], -1).strip() for message in messages[at + 1 : following]]
        answer = "\n\n".join(part for part in parts if part)
        turns.append((str(messages[at].get("content") or ""), _MARKERS.sub(_in_words, answer)))
    return turns


def _in_words(marker: re.Match[str]) -> str:
    """A table or chart in an earlier answer is named, a citation is left out."""
    return f" [shown: {marker[2]}] " if marker[1] == "artifact" else ""


def earlier(ctx: Context) -> str:
    """The last turns of the chat, short: the user's words, and the beginning of each answer."""
    turns = _turns(ctx)
    lines: list[str] = []
    room = EARLIER_CHARS
    for question, answer in reversed(turns[-EARLIER_TURNS:]):
        text = f"User: {clip(question, TURN_CHARS)}\nYou: {clip(answer, TURN_CHARS) or '(no answer)'}"
        if len(text) > room:
            break
        room -= len(text)
        lines.insert(0, text)
    if len(turns) > len(lines):
        lines.insert(0, f"({len(turns) - len(lines)} earlier questions left out)")
    return "\n\n".join(lines)


def unfinished(ctx: Context, consented: str = "") -> str:
    """The run before this one, when it ended with a question to the user or before it was done."""
    before = next((run for run in ctx.run.chat.runs if run is not ctx.run), None)
    if before is None or before.state == "done":
        return ""
    why = consented or {
        "asked": "You asked the user something, and the message below is most likely the answer. Go on with that work.",
        "stopped": "It was stopped before you were done. Go on with it only if the message below asks for that.",
    }.get(before.state, "Your work on it broke off.")
    lines = [f"Question before: {clip(before.question, 500)}", why]
    if before.plan:
        lines.append("Plan: " + "; ".join(f"{item['n']}. {item['text']} ({item['state']})" for item in before.plan))
    done = [step.label for step in before.steps if step.state == "done" and step.tool]
    if done:
        lines.append("Done: " + "; ".join(clip(label, 100) for label in done[-12:]))
    return "\n".join(lines)


def selected(ctx: Context) -> str:
    """What the user marked inside a widget and sent along. It becomes a source like everything that is read.

    Their `context` also holds the charts of this chat, which are ours; a selection has a plain text as data."""
    cards = []
    items = [item for item in ctx.request.get("context") or () if isinstance(item, dict)]
    for number, item in enumerate(items, 1):
        data = item.get("data")
        text = data.get("content") if isinstance(data, dict) else None
        if isinstance(text, str) and text.strip():
            name = f"{item.get('name') or 'Widget'}, selection {number}"
            source = {"kind": "widget", "name": name, "widget_uuid": item.get("uuid"), "input_args": {}}
            cards += ctx.data.ingest({"items": [{"content": text}]}, source)
    return clip(render_cards(cards), SELECTED_CHARS, lines=True) if cards else ""


def loaded(ctx: Context) -> str:
    """The tables and texts of this chat, which need not be read again."""
    entries = ctx.data.listing()
    lines = []
    for entry in entries[-MOST_TABLES:]:
        age = age_of(ctx.sources.get(entry["sid"]) or {})
        read = f", read {in_words(age)} ago" if age is not None else ""
        size = f"{entry['rows']:,} rows" if entry["kind"] == "table" else "text"
        columns = ", ".join(entry["columns"][:MOST_COLUMNS])
        more = f" and {len(entry['columns']) - MOST_COLUMNS} more" if len(entry["columns"]) > MOST_COLUMNS else ""
        lines.append(
            f"{entry['id']} “{clip(entry['name'], 80)}” [{entry['sid']}], {size}{read}{': ' if columns else ''}"
            f"{columns}{more}"
        )
    if len(entries) > MOST_TABLES:
        lines.insert(0, f"({len(entries) - MOST_TABLES} older ones left out)")
    return "\n".join(lines)


def open_dashboard(ctx: Context) -> str:
    dashboard = wire.open_dashboard(ctx.request)
    if dashboard is None:
        return ""
    info = ctx.request["workspace_state"]["current_dashboard_info"]
    lines = [f"{dashboard['name'] or 'Unnamed'} (dashboard_id {dashboard['id']})"]
    room = MOST_WIDGETS
    for tab in dashboard["tabs"]:
        here = ", open now" if tab["id"] == info.get("current_tab_id") else ""
        widgets = [f"{clip(widget['name'], 60) or 'unnamed'} ({widget['uuid']})" for widget in tab["widgets"]]
        more = f", and {len(widgets) - room} more" if len(widgets) > room else ""
        place = f"tab {tab['name'] or 'without a name'} (tab_id {tab['id']}{here})"
        lines.append(
            f"- {'widgets' if tab['id'] == NO_TAB else place}: {', '.join(widgets[:room]) or 'no widgets'}{more}"
        )
        room = max(0, room - len(widgets))
    return "\n".join(lines)


def chosen_widgets(request: dict[str, Any]) -> str:
    """The widgets the user attached to this question: it is about them."""
    widgets = request.get("widgets")
    chosen = widgets.get("primary") if isinstance(widgets, dict) else None
    lines = []
    for widget in (chosen or [])[:MOST_WIDGETS]:
        if not isinstance(widget, dict):
            continue
        known = [f"{key} {widget[key]}" for key in ("uuid", "origin", "widget_id") if widget.get(key)]
        if str(widget.get("widget_id")).startswith("file-"):
            known.insert(0, "attached file")
        values = [
            f"{param['name']}={clip(json.dumps(param['current_value'], ensure_ascii=False), 80)}"
            for param in widget.get("params") or []
            if isinstance(param, dict) and param.get("name") and param.get("current_value") not in (None, "", [])
        ]
        lines.append(
            f"- {clip(str(widget.get('name') or 'unnamed'), 80)} ({', '.join(known)})"
            + (f", set to {', '.join(values[:12])}" if values else "")
        )
    return "\n".join(lines)


def page_news(news: list[dict[str, Any]]) -> str:
    lines = []
    for event in news:
        data = event.get("data")
        data = data if isinstance(data, dict) else {}
        if event.get("name") != "tour_ended":
            lines.append(f"{event.get('name')}: {_short(data)}")
        elif data.get("finished"):
            lines.append("The user went through your tour to its end.")
        else:
            where = f" at step {data['at_step']} of {data['of']}" if data.get("at_step") and data.get("of") else ""
            lines.append(f"The user closed your tour{where}.")
    return "\n".join(lines[-5:])


def listed_skills(request: dict[str, Any], question: str) -> str:
    """The firm's skills, one line for each, so that the model comes to the one that covers its task by itself. When
    there are too many, those that fit the question best by the search of `find_data`; the last line says how many
    more there are. The search only shortens the list: which skill covers a task, the model sees better."""
    from server.tools.catalog import search, skill_hits  # its package reads this module while it loads

    came_along = {skill.get("slug") for skill in request.get("selected_skills") or [] if isinstance(skill, dict)}
    hits = [hit for hit in skill_hits(request) if hit.name not in came_along]

    def line(hit: Any) -> str:
        about = clip_words(hit.description, SKILL_LINE)
        return f"/{hit.name}: {about}" if about else f"/{hit.name}"

    lines = [line(hit) for hit in hits]
    if len("\n".join(lines)) <= LISTED_CHARS:
        return "\n".join(lines)
    fitting = search(hits, question, len(hits))
    named = {id(hit) for hit in fitting}
    lines = [line(hit) for hit in (*fitting, *(hit for hit in hits if id(hit) not in named))]
    while len(told := "\n".join([*lines, f"({len(hits) - len(lines)} more: find_data finds them)"])) > LISTED_CHARS:
        lines.pop()
    return told


def chosen_skills(request: dict[str, Any]) -> str:
    """Skills the user picked for this question come with their text. It is theirs, so it counts as their word."""
    skills, room = [], SKILL_CHARS
    for skill in request.get("selected_skills") or []:
        if not isinstance(skill, dict) or room <= 0:
            continue
        text = str(skill.get("contentMarkdown") or skill.get("description") or "").strip()
        skills.append(f"## {skill.get('slug') or 'skill'}\n{clip(text, room, lines=True)}")
        room -= len(text)
    return "\n\n".join(skills)


# A table with one mark for all its figures below it, or a line with a mark.
_NOT_VERIFIED = re.compile(
    rf"(?:^[ \t]*\|.*\n)+\s*{re.escape(ALL_UNVERIFIED)}|^.*(?:{re.escape(UNVERIFIED)}|{re.escape(ALL_UNVERIFIED)}).*$",
    re.MULTILINE,
)


def verified(ctx: Context) -> str:
    """The turns before, without what held a figure nobody could verify: an answer may not take that over."""
    before = "\n\n".join(text for turn in _turns(ctx)[-EARLIER_TURNS:] for text in turn)
    return _NOT_VERIFIED.sub("", before)


# ---- keeping a long conversation small ----

RECENT = 2  # the results of the last steps, which are never touched
SCREEN_SAVING = 500
ALL_CHARS, CUT_TO = 200_000, 120_000  # some 50,000 and 30,000 tokens
KEPT_OF_RESULT = 300
CUT = "\n[cut to save room; call the tool again if you need the rest]"
ANSWER_NOW = (
    "The limit of steps is reached and no tool can be called any more. Answer now with what you have, and say "
    "what is missing."
)


class Trim:
    """The `trim` hook of a conversation.

    Every change of an old message costs the provider's cache and the model's thinking after it, so old
    screen results go when they are worth it, and everything else only when the whole is too long, then far
    enough to last. What is cut stays cut.
    """

    def __init__(self, tool_prefix: str = "") -> None:
        self._screen = f"{tool_prefix}screen_"
        self.answer_now = False

    def __call__(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        results = [message for message in messages if _results(message)]
        old = [block for message in results[:-RECENT] for block in _results(message)]
        self._cut_screen(messages, old)
        size = _size(messages)
        if size > ALL_CHARS:
            self._cut_oldest(old, size)
        if self.answer_now and messages and not _holds(messages[-1], ANSWER_NOW):
            messages[-1]["content"].append({"type": "text", "text": ANSWER_NOW})
        return messages

    def _cut_screen(self, messages: list[dict[str, Any]], old: list[dict[str, Any]]) -> None:
        """Of what the screen showed some turns ago only the page still says something."""
        screen = {
            block["id"]
            for message in messages
            if message["role"] == "assistant"
            for block in message["content"]
            if block.get("type") == "tool_use" and block["name"].startswith(self._screen)
        }
        short = [(block, _page_only(block["content"])) for block in old if block["tool_use_id"] in screen]
        if sum(len(block["content"]) - len(text) for block, text in short) >= SCREEN_SAVING:
            for block, text in short:
                block["content"] = text

    @staticmethod
    def _cut_oldest(old: list[dict[str, Any]], size: int) -> None:
        for block in old:
            text = block["content"]
            if len(text) > KEPT_OF_RESULT + len(CUT):
                block["content"] = text[:KEPT_OF_RESULT] + CUT
                size -= len(text) - len(block["content"])
                if size <= CUT_TO:
                    return
        log.info("a conversation stays at %d characters: only its latest results are left", size)


def _results(message: dict[str, Any]) -> list[dict[str, Any]]:
    if message["role"] != "user":
        return []
    return [block for block in message["content"] if block.get("type") == "tool_result"]


def _page_only(content: str) -> str:
    try:
        result = json.loads(content)
    except ValueError:
        return content
    if not isinstance(result, dict) or "page" not in result:
        return content
    short = {key: result[key] for key in ("ok", "page") if key in result}
    text = json.dumps(short, ensure_ascii=False, separators=(",", ":"))
    return text if len(text) < len(content) else content


def _size(messages: list[dict[str, Any]]) -> int:
    return sum(len(str(block.get("content") or block.get("text") or block.get("input") or ""))
               for message in messages for block in message["content"])


def _holds(message: dict[str, Any], text: str) -> bool:
    return any(block.get("text") == text for block in message["content"])


def clip(text: str, limit: int, *, lines: bool = False) -> str:
    """The beginning of a text; without `lines` on one line."""
    text = text.strip() if lines else " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def clip_words(text: str, limit: int) -> str:
    """The beginning of a text on one line, cut between two words."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    whole = text[:limit].rpartition(" ")[0] or text[: limit - 1]
    return whole.rstrip(" ,;:.–-") + "…"


def _short(value: Any) -> str:
    return clip(json.dumps(value, ensure_ascii=False, default=str), 300)
