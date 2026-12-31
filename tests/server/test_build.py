"""`pin`, `add_widget`, `edit_dashboard` and `change_widget`: the question first, then W1's recorded answers."""

import asyncio
import copy
import json
import unittest
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from fake_browser import Rig
from test_loop import play, results, said
from test_show import KIT

from server import memory
from server.registry import Registry
from server.talk import TOOLS as TALK
from server.talk.show import shown_in
from server.tools import TOOLS, build, consent

FIXTURES = Path(__file__).parent / "fixtures"
READ = ("read_data", {"sources": [{"id": "Reference backend/html_table_widget"}]})
HERE = "2a24d4e1-440d-4093-8a25-fa07805fb6e7"  # the open dashboard of the recordings
DEPENDENT = "9f56aa7e-3d95-4b67-b26e-9db524d1927f"
GRANTED = {"confirm": {"granted": True}, "open": {}, "point": {}}
NO = {"confirm": {"ok": False, "error": {"code": "declined", "message": "The user said no."}}}


def load(path):
    return json.loads((FIXTURES / path).read_text())


THEIRS = load("requests/first-turn.json")["body"]["tools"]


def request(tools=True, tabs=("overview", "zz-pin"), current="zz-pin", without=(), **more):
    """The recorded request from an open dashboard with two tabs, with all their tools or none of them, or all but
    those called `without`."""
    body = load("requests/on-dashboard.json")["body"]
    body.pop("messages")
    info = body["workspace_state"]["current_dashboard_info"]
    info["tabs"] = [tab for tab in info["tabs"] if tab["tab_id"] in tabs]
    info["current_tab_id"] = current
    first = load("requests/first-turn.json")["body"]
    body["widgets"]["extra"] = first["widgets"]["extra"]
    body["plugin_artifacts"] = first["plugin_artifacts"]
    body["workspace_options"] = body["workspace_options"] | {"show-steps": True}  # off when it was recorded
    theirs = [tool for tool in THEIRS if tool["tool_name"] not in without]
    return body | {"tools": copy.deepcopy(theirs) if tools else []} | more


def recorded(name, folder="workspace"):
    return load(f"results/{folder}/{name}.json")["data"]


def replay(table):
    """Their tools answered from the recordings: by tool name, or by `tool:operation`, or `tool:dry`."""

    def answer(arguments):
        tool, given = arguments["tool_name"], arguments["parameters"]
        key = f"{tool}:dry" if given.get("dry_run") else f"{tool}:{given.get('operation')}"
        return recorded(table[key] if key in table else table[tool])

    return answer


class Brain:
    def __init__(self):
        self.script, self.results, self.told = [], [], ""

    async def __call__(self, ctx):
        self.told = await consent.answer(ctx, partial(ctx.tools.run, ctx))  # as the loop begins
        for step in self.script.pop(0):
            if callable(step):
                step(ctx)
            else:
                self.results.append(await ctx.tools.run(ctx, *step))
        if not ctx.run.asked:
            ctx.text("Done.")


@asynccontextmanager
async def workspace(the_request, *, page=True, limits=None, **browser):
    brain = Brain()
    async with Rig(brain, tools=Registry(TOOLS + TALK), limits=limits) as rig, rig.browser(request=the_request, **browser) as tab:
        if page:
            await tab.hello()

        async def ask(*steps, question="Go on", **more):
            brain.script.append(list(steps))
            brain.results = []
            turn = await tab.ask(question, **more)
            return brain.results, turn

        yield SimpleNamespace(ask=ask, rig=rig, tab=tab, brain=brain)


def pin(title="Desk note", **more):
    """A `pin` call; of a note, unless something else is named."""
    if not {"note", "table", "answer", "shown"} & more.keys():
        more["note"] = "Rates are **inside** their limit. [S1]"
    return ("pin", {"title": title, **more})


def chart(title="Exposure", table="t1"):
    return ("show", {"title": title, "as": "bar", "table": table, "x": "company", "y": ["quantity"]})


def table(title="Holdings"):
    return ("show", {"title": title, "as": "table", "table": "t1"})


def pin_shown(title, **more):
    """A `pin` call of what was shown."""
    return ("pin", {"title": title, **more})


def holdings(**more):
    """What the browser answers: the recorded rows for a read, and their recordings for the workspace tools."""
    more = {"manage_dashboard": "manage_dashboard--read-tabs"} | more
    return {"get_widget_data": [ROWS], "execute_agent_tool": replay(more)}


class Board:
    """The open dashboard as their app keeps it, with the tab Overview. An artifact lands on the tab where the user was
    when they asked, and their tool reads it after `late` more looks; `late=None`: it never shows up."""

    def __init__(self, late=0, tabs=("overview",), current="overview"):
        self.info = request(tabs=tabs, current=current)["workspace_state"]["current_dashboard_info"]
        self.began, self.late, self.page, self.taken = current, late, None, 0
        self.tools = {"manage_dashboard": self.read, "manage_navigation_bar": self.add_tabs,
                      "update_widget_layout": self.place, "add_generative_widget": self.note}

    def tab(self, tab_id):
        return next(tab for tab in self.info["tabs"] if tab_id in (tab["tab_id"], tab["tab_name"]))

    def add(self, tab, uuid, name):
        """Where their app puts a new widget: under everything, 40 by 12."""
        under = max((place["y"] + place["h"] for place in tab["layout"]), default=2)
        tab["widgets"].append({"widget_uuid": uuid, "name": name})
        tab["layout"].append({"widget_uuid": uuid, "x": 0, "y": under, "w": 40, "h": 12})

    def read(self, given):
        if self.late:
            self.late -= 1
        elif self.late is not None:
            sent = [item for item in self.page.artifacts if item.get("add_to_dashboard")]
            for number, item in enumerate(sent[self.taken :], self.taken):
                self.add(self.tab(self.began), f"app-{number}", item["name"])
            self.taken = len(sent)
        return {"dashboard_id": HERE, "dashboard": copy.deepcopy(self.info)}

    def add_tabs(self, given):
        for tab in given["tabs"]:
            slug = tab["name"].lower().replace(" ", "-")
            self.info["tabs"].append({"tab_id": slug, "tab_name": tab["name"], "widgets": [], "layout": []})
        tabs = [{"id": tab["tab_id"], "name": tab["tab_name"]} for tab in self.info["tabs"]]
        return {"results": [{"status": "success", "message": "Added.", "tabs": tabs}]}

    def note(self, given):
        self.add(self.tab(given.get("inner_tab") or self.began), "note-1", given["name"])
        return {"widget_uuid": "note-1", "results": [{"status": "success", "message": "Made."}]}

    def place(self, given):
        """Their tool answers as if it had done it; where the widget stands afterwards is in `where`."""
        uuid = given["widget_uuid"]
        old = next(tab for tab in self.info["tabs"] if any(w["widget_uuid"] == uuid for w in tab["widgets"]))
        new = self.tab(given["tab_id"]) if given.get("tab_id") else old
        [widget] = [w for w in old["widgets"] if w["widget_uuid"] == uuid]
        old["widgets"].remove(widget)
        old["layout"] = [place for place in old["layout"] if place["widget_uuid"] != uuid]
        new["widgets"].append(widget)
        new["layout"].append({"widget_uuid": uuid} | {key: given[key] for key in ("x", "y", "w", "h")})
        return {"dashboard_id": HERE, "widget_uuid": uuid}

    def where(self, uuid):
        """(tab, x, y, w, h)"""
        return next((tab["tab_name"], *(place[key] for key in ("x", "y", "w", "h")))
                    for tab in self.info["tabs"] for place in tab["layout"] if place["widget_uuid"] == uuid)

    @asynccontextmanager
    async def open(self, **more):
        """The workspace with this dashboard, the kit, and the week's holdings loaded as t1."""
        screen = more.pop("screen", GRANTED)
        tabs = [tab["tab_id"] for tab in self.info["tabs"]]
        body = request(tabs=tabs, current=self.began, **{"plugin_artifacts": KIT} | more)
        async with workspace(body, functions={"get_widget_data": [ROWS]}, tools=self.tools, screen=screen) as w:
            self.page = w.tab
            yield w


ROWS = recorded("get_widget_data--three-sources", "native")[0]
# The first film's table, as the real chat drew it on 2026-12-30.
WEEK = "Holdings reporting this week, share of the fund and limit"
EARNINGS = [
    {"position": f"{ticker} (long)", "reports": "Wed 2026-10-28, after close", "day": "2026-10-28",
     "share_of_fund": 9.0 - number / 4, "limit": 8, "above": number == 0}
    for number, ticker in enumerate("MEDQ GASQ BNKQ KESX BRWQ GRMX VOLQ LOGQ TRVX PTRQ HD HEXR PEP MCHQ ABBV WHLQ".split())
]


def load_week(rows=16):
    about = {"kind": "widget", "name": "Positions", "origin": "Fund", "widget_id": "positions"}
    return lambda ctx: ctx.data.ingest({"items": [{"content": json.dumps(EARNINGS[:rows])}]}, about)


def week(**more):
    return ("show", {"title": WEEK, "as": "table", "table": "t1"} | more)


def order(turn):
    """Everything that left for the browser and the page, in the order in which it did."""
    names = {"copilotMessageArtifact": lambda data: "artifact", "screenCommand": lambda data: data["name"],
             "copilotFunctionCall": lambda data: data["input_arguments"].get("tool_name", data["function"])}
    return [names[name](data) for reply in turn.replies for name, data in reply.events if name in names]


def artifacts(turn):
    return [data for reply in turn.replies for data in reply.of("copilotMessageArtifact")]


def made(turn):
    """(tool, parameters) of every call of a workspace tool, in order."""
    return [(c["input_arguments"]["tool_name"], c["input_arguments"]["parameters"]) for c in turn.calls]


def led(w):
    """(command, arguments) of what the page was sent, except the questions."""
    return [(command["name"], command["args"]) for command in w.tab.commands if command["name"] != "confirm"]


def cards(w):
    return [command["args"] for command in w.tab.commands if command["name"] == "confirm"]


class Pin(unittest.IsolatedAsyncioTestCase):
    async def test_on_a_new_tab_it_asks_first_and_then_makes_the_recorded_calls_in_order(self):
        tools = replay({"manage_navigation_bar": "manage_navigation_bar--add",
                        "add_generative_widget": "add_generative_widget--note"})
        order = []

        def agree(args):
            order.append("confirm")
            return {"granted": True}

        def their(arguments):
            order.append(arguments["tool_name"])
            return tools(arguments)

        async with workspace(
            request(tabs=("overview",), current="overview"),
            functions={"execute_agent_tool": their}, screen=GRANTED | {"confirm": agree},
        ) as w:
            [result], turn = await w.ask(pin(tab="zz pin", note="Rates are **inside** their limit. [S1]"))
            [card] = cards(w)

        self.assertEqual(order, ["confirm", "manage_navigation_bar", "add_generative_widget"])
        self.assertEqual(card, {
            "class": "change", "title": "Add a note to “zz-fixtures”?",
            "lines": ["Add the tab “zz pin”", "“Desk note”, on the new tab"],
        })
        (_, tabs), (_, widget) = made(turn)
        self.assertEqual(tabs, {"operation": "add_tabs", "dashboard_id": HERE, "tabs": [{"name": "zz pin"}]})
        self.assertEqual(
            (widget["widget_type"], widget["dashboard_id"], widget["inner_tab"], widget["name"]),
            ("note", HERE, "zz pin", "Desk note"),
        )
        self.assertEqual(widget["data"], "Rates are **inside** their limit.")  # citations mean nothing there
        self.assertTrue(result.ok, result.text)
        self.assertIn("815e0116-0414-457d-b9b3-55af2a8814a2", result.text)
        self.assertIn(("INFO", "Waiting for your answer"), turn.rows)

    async def test_a_dashboard_without_a_tab_bar_gets_one_that_keeps_its_widgets(self):
        tools = replay({"manage_navigation_bar:add_tabs": "manage_navigation_bar--no-bar-yet",
                        "manage_navigation_bar:create": "manage_navigation_bar--create",
                        "add_generative_widget": "add_generative_widget--note"})
        async with workspace(
            request(tabs=("overview",)), functions={"execute_agent_tool": tools}, screen=GRANTED
        ) as w:
            [result], turn = await w.ask(pin(tab="Q3 Review"))

        self.assertEqual(
            [(tool, params.get("operation"), params.get("tabs")) for tool, params in made(turn)[:2]],
            [
                ("manage_navigation_bar", "add_tabs", [{"name": "Q3 Review"}]),
                ("manage_navigation_bar", "create", [{"name": "Overview"}, {"name": "Q3 Review"}]),
            ],
        )
        self.assertTrue(result.ok, result.text)

    async def test_after_a_reload_in_between_it_does_not_call_again(self):
        tools = replay({"add_generative_widget": "add_generative_widget--note",
                        "get_workspace_snapshot": "get_workspace_snapshot--with-tabs"})
        adds = []

        def their(arguments):
            adds.append(arguments["tool_name"])
            return tools(arguments)

        def reload_now(name, data):
            return name == "copilotFunctionCall" and data["input_arguments"]["tool_name"] == "add_generative_widget"

        async with workspace(request(), functions={"execute_agent_tool": their}, screen=GRANTED) as w:
            w.brain.script.append([pin(), pin(), ("workspace_map", {})])
            await w.tab.ask("Pin it", cut=reload_now)
            turn = await w.tab.pick_up()
            first, second, mapped = w.brain.results

        self.assertNotIn("add_generative_widget", adds)  # the page reloaded before it ran the call
        self.assertFalse(first.ok)
        self.assertIn("may or may not", first.text)
        self.assertTrue(first.changed, "the look at the map that it asks for must be a new one")
        self.assertIn("Do not repeat it", first.text)
        self.assertFalse(second.ok)
        self.assertIn("Look first", second.text)
        self.assertEqual(len(cards(w)), 1, "nothing to ask: nothing will be done")
        self.assertEqual([tool for tool, _ in made(turn)], ["get_workspace_snapshot"])
        self.assertTrue(mapped.ok)

    async def test_a_no_makes_no_call_and_is_not_asked_again(self):
        async with workspace(request(), screen=NO) as w:
            [first, again], turn = await w.ask(pin(), pin())

        self.assertEqual(turn.calls, [])
        self.assertEqual(len(cards(w)), 1)
        self.assertIn("declined", first.text)
        self.assertIn("declined", again.text)

    async def test_a_stop_while_it_asks_is_no_refusal(self):
        """The page answers `declined` for what the Stop ended, before its event `stop` or after it. The same request in
        the next message is asked about again (screen-protocol.md, section 8, point 13)."""
        for stop_first in (True, False):
            tools = replay({"add_generative_widget": "add_generative_widget--note"})
            async with workspace(request(), functions={"execute_agent_tool": tools}) as w:

                async def stop_later(w=w):
                    await asyncio.sleep(0.1)
                    await w.tab.event("stop")

                async def stopped(args, w=w, stop_first=stop_first, stop_later=stop_later):
                    if stop_first:
                        await w.tab.event("stop")
                    else:
                        w.stopping = asyncio.create_task(stop_later())
                    return NO["confirm"]

                w.tab.screen = GRANTED | {"confirm": stopped}
                results, turn = await w.ask(pin(), pin("Another", note="other"))
                run = w.rig.last_run()
                with self.subTest(stop_first=stop_first):
                    self.assertEqual((run.state, results), ("stopped", []), "no tool is told that the user said no")
                    self.assertEqual((len(w.tab.commands), turn.calls), (1, []), "nothing is sent after the stop")

                    w.tab.screen = GRANTED
                    [result], turn = await w.ask(pin())
                    self.assertEqual(len(cards(w)), 2)
                    self.assertTrue(result.ok, result.text)
                    self.assertEqual([tool for tool, _ in made(turn)], ["add_generative_widget"])

    async def test_without_a_page_the_question_is_asked_in_the_chat(self):
        tools = replay({"add_generative_widget": "add_generative_widget--note"})
        async with workspace(request(), page=False, functions={"execute_agent_tool": tools}) as w:
            _, turn = await w.ask(pin())
            self.assertEqual(turn.calls, [])
            self.assertEqual(turn.text, "**Add a note to “zz-fixtures”?**\n\n- “Desk note”")
            self.assertEqual(w.rig.last_run().answer.events[-1].data["suggestions"], ["Yes, do it", "No"])

            _, turn = await w.ask(question="Yes, do it")

        [(tool, params)] = made(turn)
        self.assertEqual((tool, params["name"]), ("add_generative_widget", "Desk note"))
        self.assertIn("inside", params["data"])
        self.assertIn("The result: Added “Desk note”", w.brain.told)

    async def test_a_second_change_does_not_take_the_place_of_the_question_that_waits(self):
        tools = replay({"add_generative_widget": "add_generative_widget--note"})
        async with workspace(request(), page=False, functions={"execute_agent_tool": tools}) as w:
            [_, second], turn = await w.ask(pin(), pin("Another", note="other"))
            self.assertEqual(turn.text.count("**Add a note to “zz-fixtures”?**"), 1)
            self.assertIn("already waits", second.text)

            _, turn = await w.ask(question="Yes, do it")

        [(_, params)] = made(turn)
        self.assertEqual(params["name"], "Desk note")

    async def test_with_changes_switched_off_nothing_is_asked(self):
        off = {"act-for-me": False, "show-steps": True, "lead-on-screen": True}
        async with workspace(request(workspace_options=off), screen=GRANTED) as w:
            [result], turn = await w.ask(pin())

        self.assertEqual((turn.calls, cards(w)), ([], []))
        self.assertIn("switched off", result.text)

    async def test_without_their_tools_the_open_dashboard_takes_the_native_function(self):
        native = recorded("add_generative_widget--note", "native")
        async with workspace(
            request(tools=False), functions={"add_generative_widget": native}, screen=GRANTED
        ) as w:
            [done, closed], turn = await w.ask(pin(), pin(dashboard="Reference backend tour"))

        [call] = turn.calls
        self.assertEqual(call["function"], "add_generative_widget")
        self.assertNotIn("dashboard_id", call["input_arguments"])
        self.assertIn("25d70e64-721d-4c2b-ab76-4e1f55c40ba6", done.text)
        self.assertFalse(closed.ok)
        self.assertIn("open that dashboard first", closed.text)
        self.assertEqual(len(cards(w)), 1)

    async def test_a_note_with_a_figure_that_is_in_no_data_is_refused_and_names_it(self):
        functions = holdings(add_generative_widget="add_generative_widget--note")
        async with workspace(request(), functions=functions, screen=GRANTED) as w:
            await w.ask(READ)
            wrong = "Alder holds 1,200 shares at 48.20, worth **$61,975** in all, and Birch 7.3%. [S1]"
            [refused], turn = await w.ask(pin(note=wrong))
            self.assertEqual((turn.calls, cards(w)), ([], []), "nobody is asked about a note that is wrong")
            self.assertIn("61,975", refused.text)
            self.assertIn("7.3%", refused.text)
            self.assertNotIn("48.20", refused.text)
            self.assertIn("read or compute them first", refused.text)

            [done], turn = await w.ask(pin(note="Alder holds 1,200 shares at 48.20. [S1]"))
        self.assertTrue(done.ok, done.text)
        self.assertEqual(made(turn)[0][1]["data"], "Alder holds 1,200 shares at 48.20.")

    async def test_a_loaded_table_becomes_a_note_that_says_when_it_was_taken(self):
        functions = holdings(add_generative_widget="add_generative_widget--note")
        async with workspace(request(), functions=functions, screen=GRANTED) as w:
            await w.ask(READ)
            _, turn = await w.ask(pin("Holdings", table="t1"))

        data = made(turn)[0][1]["data"]
        self.assertTrue(data.startswith("| Company | Sector | Quantity | Price | Weight |\n"), data)
        self.assertIn("| Alder Capital | Asset management | 1,200 | 48.20 | 31% |", data)
        today = datetime.now(ZoneInfo(request()["timezone"])).date()
        self.assertIn(f"Snapshot of HTML table widget (Reference backend), taken {today}. It does not update.", data)

    async def test_the_day_of_a_snapshot_and_the_time_of_a_kept_read_are_the_moment_the_model_is_told(self):
        functions = holdings(add_generative_widget="add_generative_widget--note")
        with mock.patch.object(memory, "moment", lambda: datetime(2026, 10, 26, 10, tzinfo=UTC)):
            async with workspace(request(), functions=functions, screen=GRANTED) as w:
                await w.ask(READ)
                [again], _ = await w.ask(READ)
                _, turn = await w.ask(pin("Holdings", table="t1"))
        self.assertRegex(again.text, "Already read, not asked again: .+ at 10:00 UTC")
        self.assertIn(", taken 2026-10-26. It does not update.", made(turn)[0][1]["data"])


class AskedInTheChat(unittest.IsolatedAsyncioTestCase):
    """The question without a page, with the whole loop: the next message is the answer, and the server acts on it."""

    UNLOCK = {"calls": [{"name": "more_tools", "args": {"group": "build"}}]}

    @staticmethod
    def calls(*steps, text=""):
        return {"text": text, "calls": [{"name": name, "args": args} for name, args in steps]}

    @asynccontextmanager
    async def chat(self, answers=None):
        """`ask` puts a question to a model that answers with these turns. `made` is what their app was asked to do,
        each with the number of model calls before it."""
        made_at = []
        tools = replay(answers or {"add_generative_widget": "add_generative_widget--note"})

        def their(arguments):
            made_at.append((len(model.calls), arguments["parameters"]))
            return tools(arguments)

        functions = holdings() | {"execute_agent_tool": their}
        async with play([], tools=TOOLS, request=request(), functions=functions) as (model, rig, tab):

            async def ask(question, *turns):
                model.turns = list(turns)
                return await tab.ask(question)

            yield SimpleNamespace(ask=ask, model=model, rig=rig, tab=tab, made=made_at)

    async def test_a_yes_is_carried_out_before_the_model_is_called_and_once(self):
        same_deed = pin(dashboard="zz-fixtures")  # in other words: the open dashboard, by its name
        async with self.chat() as chat:
            asked = await chat.ask("Pin my note", self.UNLOCK, self.calls(pin()))
            self.assertEqual((chat.rig.last_run().state, chat.made), ("asked", []))
            self.assertIn("**Add a note to “zz-fixtures”?**", asked.text)

            turn = await chat.ask("Yes, do it", self.calls(pin(), same_deed), {"text": "It is on your dashboard."})
            [(before, params)] = chat.made
            self.assertEqual((before, params["name"]), (2, "Desk note"))
            first = said(chat.model, 2)
            self.assertIn("They said yes, and the server has done it just now. The result: Added “Desk note”", first)
            self.assertNotIn("most likely the answer", first)
            again, reworded = results(chat.model, 3)
            self.assertIn("nothing was done again", again)
            self.assertIn("This was done already", reworded)
            self.assertEqual(turn.text, "It is on your dashboard.")
            self.assertIn(("INFO", "Adding Desk note to “zz-fixtures”"), turn.rows)

            # The next message has nothing to do with it any more.
            await chat.ask("Yes", {"text": "You are welcome."})
            self.assertEqual(len(chat.made), 1)
            self.assertNotIn("They said yes", said(chat.model))

    async def test_a_yes_with_a_condition_is_told_to_the_model(self):
        async with self.chat() as chat:
            await chat.ask("Pin my note", self.UNLOCK, self.calls(pin(note="One, two, three.")))
            turn = await chat.ask("Yes, but only the first two", self.calls(pin(note="One, two.")))
            self.assertIn("The message below is no plain yes, so nothing was changed.", said(chat.model, 2))
            self.assertIn("**Add a note to “zz-fixtures”?**", turn.text)
            self.assertEqual(chat.made, [])

            await chat.ask("yes", {"text": "Done."})
            self.assertEqual([(at, params["data"]) for at, params in chat.made], [(3, "One, two.")])

    async def test_a_no_is_final_for_that_answer(self):
        async with self.chat() as chat:
            await chat.ask("Pin my note", self.UNLOCK, self.calls(pin()))
            turn = await chat.ask("No", self.calls(pin()), self.calls(pin()), {"text": "I left it."})
            self.assertIn("They said no. Nothing was changed.", said(chat.model, 2))
            for at in (3, 4):
                self.assertRegex(results(chat.model, at)[0], "The user (declined|said no)")
            self.assertEqual((turn.text, chat.made), ("I left it.", []))
            # Asked for anew, it is a new question.
            turn = await chat.ask("Pin it after all", self.UNLOCK, self.calls(pin()))
            self.assertIn("**Add a note to “zz-fixtures”?**", turn.text)

    async def test_what_is_pinned_is_what_was_asked_about(self):
        """The chart may be forgotten or drawn anew between the question and the yes."""
        async with self.chat({"add_generative_widget": "add_generative_widget--html"}) as chat:
            await chat.ask("Pin a chart", self.calls(READ), self.calls(chart()), self.UNLOCK, self.calls(pin_shown("Exposure")))
            shown_in(chat.rig.last_run().chat).clear()
            await chat.ask("Yes, do it", {"text": "Done."})
            [(_, params)] = chat.made
            self.assertEqual((params["widget_type"], params["name"]), ("html", "Exposure"))
            self.assertIn("Bar chart:", params["data"])

    async def test_a_yes_to_what_cannot_be_done_any_more_is_no_done(self):
        off = {"act-for-me": False, "show-steps": True, "lead-on-screen": True}
        async with self.chat() as chat:
            await chat.ask("Pin my note", self.UNLOCK, self.calls(pin()))
            chat.tab.request = chat.tab.request | {"workspace_options": off}
            await chat.ask("Yes, do it", {"text": "I could not."})
            self.assertEqual(chat.made, [])
            self.assertIn("They said yes, but it was not done: The user switched", said(chat.model, 2))

    def test_what_is_a_plain_yes(self):
        yes = ("Yes, do it", "yes", "Yep!", "yeah", "ok do it", "sure, go ahead", "yes do that", "sure thing", "proceed",
               "Alright", "yes go on", "please do", "go ahead please", "Yes please, thank you", "of course", "OK 👍")
        no = ("No", "no thanks", "nope", "don't", "No, don’t do it", "please don't", "do not do it", "cancel", "Not now", "never mind")
        neither = ("yes, but only the first two", "yes, except the chart", "ok wait", "ok?", "yes, but not now", "sure, on the other tab",
                   "yes 2", "yes, do it but do not delete it", "do", "go", "please", "What does it change?", "", "👍",
                   "no, the second one", "yes yes yes yes yes yes yes", "okay no", "maybe", "Does it cost anything")
        for expected, messages in (("yes", yes), ("no", no), ("", neither)):
            for message in messages:
                self.assertEqual(consent.says(message), expected, message)


class LeadsThere(unittest.IsolatedAsyncioTestCase):
    """agent-server.md, section 8: what was added is shown to the user, without a model call."""

    NOTE = "815e0116-0414-457d-b9b3-55af2a8814a2"  # of the recording
    POINT = ("point", {"target": f"widget:{NOTE}", "note": "Desk note", "hold_ms": 4000})
    AWAY = "The user is not there now: offer to take them."
    TOOLS = {"manage_navigation_bar": "manage_navigation_bar--add", "add_generative_widget": "add_generative_widget--note"}

    def on_overview(self, order=None, **more):
        tools = replay(self.TOOLS)

        def their(arguments):
            if order is not None:
                order.append(arguments["tool_name"])
            return tools(arguments)

        more = {"functions": {"execute_agent_tool": their}, "screen": GRANTED} | more
        options = {"show-steps": True, "act-for-me": True, "lead-on-screen": more.pop("lead", True)}
        return workspace(request(tabs=("overview",), current="overview", workspace_options=options), **more)

    async def test_to_a_new_tab_it_goes_and_points_at_the_widget(self):
        order = []
        page = {name: lambda args, name=name: order.append(name) or {"granted": True} for name in GRANTED}
        async with self.on_overview(order, screen=page) as w:
            [result], turn = await w.ask(pin(tab="zz pin"))
        self.assertEqual(order, ["confirm", "manage_navigation_bar", "add_generative_widget", "open", "point"])
        self.assertEqual(led(w), [("open", {"page": "dashboard", "dashboard_id": HERE, "tab_id": "zz-pin"}), self.POINT])
        self.assertTrue(result.text.endswith("Also: added tab “zz pin”. The page shows it now."), result.text)
        self.assertNotIn(self.AWAY, result.text)
        self.assertEqual([m for _, m in turn.rows if m][-3:-1], ["Taking you to tab “zz pin” of “zz-fixtures”", "Pointing at Desk note"])

    async def test_where_the_user_is_already_it_only_points(self):
        async with workspace(request(), functions={"execute_agent_tool": replay(self.TOOLS)}, screen=GRANTED) as w:
            [result], _ = await w.ask(pin())
        self.assertEqual(led(w), [self.POINT])
        self.assertTrue(result.text.endswith("The page shows it now."), result.text)

    async def test_without_an_id_the_widget_is_found_by_its_name(self):
        native = {"add_widget_to_dashboard": [{"status": "success", "message": "Widget created"}]}
        async with workspace(request(tools=False), functions=native, screen=GRANTED) as w:
            await w.ask(("add_widget", {"widget": "Reference backend/company_performance"}))
        [(command, args)] = led(w)
        self.assertEqual((command, args["target"]), ("point", args["note"]))
        self.assertEqual(cards(w)[0]["title"], "Add a widget to “zz-fixtures”?")
        self.assertIn(args["note"], cards(w)[0]["lines"][-1])

    async def test_what_the_page_cannot_do_is_offered(self):
        gone = {"ok": False, "error": {"code": "not_found", "message": "No such tab."}}
        for more, commands, end in (
            ({"screen": GRANTED | {"open": gone}}, ["open"], self.AWAY),
            ({"screen": GRANTED | {"point": gone}}, ["open", "point"], "The user is there now."),
            ({"lead": False}, [], self.AWAY),
        ):
            async with self.on_overview(**more) as w:
                [result], _ = await w.ask(pin(tab="zz pin"))
            self.assertEqual([command for command, _ in led(w)], commands)
            self.assertTrue(result.ok and result.text.endswith(end), result.text)

    async def test_without_a_page_or_time_the_user_is_left_where_they_are(self):
        for more in ({"page": False}, {"limits": {"run_seconds": 30}}):
            async with self.on_overview(**more) as w:
                await w.ask(pin(tab="zz pin"))
                await w.ask(question="Yes, do it")  # the question could only stand in the chat
            self.assertEqual(w.tab.commands, [])
            self.assertIn(f"The result: Added “Desk note” to tab “zz pin” of “zz-fixtures” (widget uuid {self.NOTE})", w.brain.told)
            self.assertIn(self.AWAY, w.brain.told)

    async def test_a_no_sends_nothing(self):
        async with self.on_overview(screen=GRANTED | NO) as w:
            [result], turn = await w.ask(pin(tab="zz pin"))
        self.assertFalse(result.ok)
        self.assertEqual((led(w), turn.calls), ([], []))


class PinTheUsersOwnTable(unittest.IsolatedAsyncioTestCase):
    """The component on any tab of the dashboard where the user asked (agent-server.md, section 8): it is sent, found
    and moved. Where their app really puts it only the check with the real app shows."""

    MADE = "widget:app-0"

    def setUp(self):
        self.enterContext(mock.patch.object(build, "FIND_AFTER", (0, 0, 0)))

    async def test_move_to_an_empty_tab_ignores_and_clears_the_placeholder(self):
        tabs = [
            {"id": "overview", "name": "Overview", "widgets": [{"widget_uuid": "w"}],
             "layout": [{"widget_uuid": "w", "x": 0, "y": 2, "w": 40, "h": 12}]},
            {"id": "earnings-week", "name": "Earnings week", "widgets": [],
             "layout": [{"widget_uuid": "empty-dashboard-cta", "x": 0, "y": 2, "w": 40, "h": 20}]},
        ]
        ctx = SimpleNamespace(request={}, finish_step=mock.Mock())
        target = build.Target(dashboard_id=HERE, tab="Earnings week", tab_id="earnings-week")
        with mock.patch.object(build, "call_workspace", new_callable=mock.AsyncMock) as call, \
             mock.patch.object(build, "_navbar", new_callable=mock.AsyncMock) as navbar:
            await build._bring(ctx, target, "w", "Table", tabs, 12)
        self.assertEqual(call.await_args.args[2]["y"], 2)
        navbar.assert_awaited_once()
        self.assertEqual(navbar.await_args.args[2], "rename_tabs")
        self.assertEqual(navbar.await_args.kwargs["rename"], {"Earnings week": "Earnings week"})

    async def test_placeholder_cleanup_failure_does_not_fail_the_move(self):
        tabs = [
            {"id": "a", "name": "A", "widgets": [{"widget_uuid": "w"}], "layout": []},
            {"id": "b", "name": "B", "widgets": [], "layout": [{"widget_uuid": "empty-dashboard-cta"}]},
        ]
        ctx = SimpleNamespace(request={}, finish_step=mock.Mock())
        target = build.Target(dashboard_id=HERE, tab="B", tab_id="b")
        with mock.patch.object(build, "call_workspace", new_callable=mock.AsyncMock), \
             mock.patch.object(build, "_navbar", new_callable=mock.AsyncMock,
                               side_effect=build.ToolError("failed", "no")):
            await build._bring(ctx, target, "w", "Table", tabs, 12)
        ctx.finish_step.assert_called_once_with(False)

    async def test_edit_move_to_empty_tab_defaults_to_the_first_row(self):
        tabs = [
            {"id": "a", "name": "A", "widgets": [{"widget_uuid": "w"}],
             "layout": [{"widget_uuid": "w", "x": 0, "y": 14, "w": 40, "h": 12}]},
            {"id": "b", "name": "B", "widgets": [], "layout": [{"widget_uuid": "empty-dashboard-cta"}]},
        ]
        widget = SimpleNamespace(uuid="w", name="Table")
        with mock.patch.object(build, "_placed", new_callable=mock.AsyncMock, return_value=(widget, None, None)):
            params, _ = await build._move(None, {"widget": "w", "tab": "B"}, HERE, tabs)
            explicit, _ = await build._move(None, {"widget": "w", "tab": "B", "y": 8}, HERE, tabs)
        self.assertEqual(params["y"], 2)
        self.assertEqual(explicit["y"], 8)

    async def test_to_a_new_tab_the_table_is_sent_found_moved_and_shown(self):
        board = Board()
        async with board.open() as w:
            _, first = await w.ask(load_week(), week())
            [result], turn = await w.ask(pin_shown(WEEK, tab="Earnings week"))

        self.assertEqual(order(turn), ["confirm", "manage_navigation_bar", "artifact", "manage_dashboard",
                                       "update_widget_layout", "open", "point"])
        [shown], [sent] = artifacts(first), artifacts(turn)
        self.assertEqual(shown["data"]["title"], WEEK)
        self.assertEqual((sent["add_to_dashboard"], sent["data"]), (True, shown["data"] | {"title": ""}))
        self.assertEqual(made(turn)[-1][1], {"widget_uuid": "app-0", "dashboard_id": HERE, "tab_id": "earnings-week",
                                             "x": 0, "y": 2, "w": 40, "h": 17})
        self.assertEqual(led(w), [
            ("open", {"page": "dashboard", "dashboard_id": HERE, "tab_id": "earnings-week"}),
            ("point", {"target": self.MADE, "note": WEEK, "hold_ms": 4000}),
        ])
        self.assertEqual(cards(w)[0]["lines"], [
            "Add the tab “Earnings week”", f"“{WEEK}”, on the new tab",
            "A copy of the table, taken now; it does not update.",
        ])
        self.assertEqual(
            result.text, f"Added “{WEEK}” to tab “Earnings week” of “zz-fixtures” (widget uuid app-0). Dashboard id {HERE}. "
            "Also: added tab “Earnings week”. The page shows it now.",
        )

    async def test_on_a_tab_that_holds_something_it_stands_under_it(self):
        board = Board(tabs=("overview", "zz-pin"))
        async with board.open() as w:
            await w.ask(load_week(6), week(), READ, chart(table="t2"))
            await w.ask(pin_shown("Exposure", tab="zz pin"))  # a chart keeps their height
            await w.ask(pin_shown(WEEK, shown=WEEK, tab="zz pin"))
        self.assertEqual(board.where("app-0"), ("zz pin", 0, 48, 40, 12))
        self.assertEqual(board.where("app-1"), ("zz pin", 0, 60, 40, 9))

    async def test_a_widget_that_takes_its_time_is_looked_for_again(self):
        board = Board(late=1)
        async with board.open() as w:
            await w.ask(load_week(), week())
            [result], turn = await w.ask(pin_shown(WEEK, tab="Earnings week"))
        self.assertEqual(order(turn)[2:], ["artifact", "manage_dashboard", "manage_dashboard", "update_widget_layout", "open", "point"])
        self.assertTrue(result.text.endswith("The page shows it now."), result.text)

    async def test_a_widget_that_never_shows_up_is_not_called_done(self):
        board = Board(late=None)
        async with board.open() as w:
            await w.ask(load_week(), week())
            [result, again], turn = await w.ask(pin_shown(WEEK, tab="Earnings week"), pin_shown(WEEK, tab="Earnings week"))
        self.assertEqual(order(turn), ["confirm", "manage_navigation_bar", "artifact", *["manage_dashboard"] * 3])
        self.assertFalse(result.ok)
        self.assertTrue(result.changed)
        self.assertEqual(
            result.text, f"“{WEEK}” was sent to tab “Overview” of “zz-fixtures”, where the user was when they asked, and has "
            "not shown up there, so it could not be moved to tab “Earnings week” of “zz-fixtures”. Do not say that it is "
            "done. Already done: added tab “Earnings week”. Do not repeat it: look first (workspace_map), then tell the user.",
        )
        self.assertFalse(again.ok, "a second copy would come beside the one that is late")

    async def test_when_it_cannot_be_moved_the_error_says_where_it_is(self):
        board = Board()
        del board.tools["update_widget_layout"]
        async with board.open() as w:
            await w.ask(load_week(), week())
            [result], turn = await w.ask(pin_shown(WEEK, tab="Earnings week"))
        self.assertFalse(result.ok)
        self.assertIn(f"Already done: added tab “Earnings week”; sent “{WEEK}” to tab “Overview” of “zz-fixtures”", result.text)
        self.assertNotIn("open", order(turn))

    async def test_on_the_tab_in_view_a_table_gets_its_height_and_a_chart_stays_as_it_is(self):
        board = Board()
        async with board.open() as w:
            await w.ask(load_week(), week())
            [result], turn = await w.ask(pin_shown(WEEK))
            self.assertEqual(order(turn), ["confirm", "artifact", "manage_dashboard", "update_widget_layout", "point"])
            self.assertNotIn("tab_id", made(turn)[-1][1])
            self.assertIn("The page shows it now.", result.text)
            _, turn = await w.ask(READ, chart(table="t2"), pin_shown("Exposure"))
            self.assertEqual(order(turn)[-4:], ["confirm", "artifact", "manage_dashboard", "point"])
        self.assertEqual(board.where("app-0"), ("Overview", 0, 46, 40, 17))

    async def test_a_page_that_was_moved_since_changes_nothing_for_the_run(self):
        """The user asked from Overview. The page has gone to another tab, and that is the tab in view now."""
        board = Board(tabs=("overview", "zz-pin"))
        async with board.open() as w:
            await w.ask(load_week(), week())

            def moves(arguments):
                w.tab.request = request(plugin_artifacts=KIT)  # on zz-pin
                return [ROWS]

            w.tab.functions["get_widget_data"] = moves
            _, turn = await w.ask(READ, pin_shown(WEEK, shown=WEEK))
        self.assertEqual(board.where("app-0"), ("zz pin", 0, 48, 40, 17))

    async def test_elsewhere_and_without_their_tools_it_is_a_plain_copy(self):
        for more, tab, dashboard in (
            ({}, {"new_dashboard": "Morning"}, "Morning"),
            ({}, {"dashboard": "Reference backend tour"}, "Reference backend tour"),
            ({"without": ["update_widget_layout"]}, {"tab": "Earnings week"}, "zz-fixtures"),
            ({"plugin_artifacts": []}, {"tab": "Earnings week"}, "zz-fixtures"),
        ):
            board = Board()
            board.tools |= {
                "get_workspace_snapshot": json.loads(recorded("get_workspace_snapshot--with-tabs")[0]["items"][0]["content"])["data"],
                "manage_dashboard": lambda given, board=board: {"dashboard_id": "new-1"} if given["operation"] == "create" else board.read(given),
            }
            async with board.open(**more) as w:
                await w.ask(load_week(), week())
                [result], turn = await w.ask(pin_shown(WEEK, **tab))
            with self.subTest(tab=tab, more=list(more)):
                self.assertTrue(result.ok, result.text)
                [card] = cards(w)
                self.assertEqual(card["title"], f"Add a table to “{dashboard}”?")
                where = ", on the new tab" if "tab" in tab else ""
                self.assertEqual(card["lines"][-2:], [f"“{WEEK}”{where}",
                                                      "A plain copy of the table, taken now; it does not update."])
                self.assertEqual(artifacts(turn), [])
                self.assertIn("add_generative_widget", order(turn))

    async def test_without_their_tools_the_tab_in_view_takes_the_component_as_it_is(self):
        async with Board().open(without=["update_widget_layout"]) as w:
            await w.ask(load_week(), week())
            [result], turn = await w.ask(pin_shown(WEEK))
        self.assertEqual(order(turn), ["confirm", "artifact", "point"])
        self.assertIn("workspace_map lists it", result.text)

    async def test_two_rows_stand_in_the_answer_and_are_pinned_as_the_component_with_their_look(self):
        look = {"above": "mark", "share_of_fund": "gain"}
        two = ("show", {"title": WEEK, "as": "table", "sql": "SELECT position, share_of_fund, above FROM t1", "look": look})
        board = Board()
        async with board.open() as w:
            _, first = await w.ask(load_week(2), two)
            _, turn = await w.ask(pin_shown(WEEK))
        self.assertEqual(artifacts(first), [])
        self.assertIn("| **MEDQ (long)** | 9.00 |", first.text)
        [sent] = artifacts(turn)
        self.assertEqual((sent["data"]["mark"], sent["data"]["columns"][1]["tone"]), ("above", True))
        self.assertEqual(board.where("app-0")[-1], 6, "both rows and the head, without a second title")

    async def test_a_shortened_table_still_says_how_many_rows_it_shows(self):
        kit = json.loads(json.dumps(KIT))
        table = next(entry for entry in kit if entry["widget"] == "table")
        table["data_schema"]["properties"]["rows"]["maxItems"] = 6
        board = Board()
        async with board.open(plugin_artifacts=kit) as w:
            await w.ask(load_week(), week())
            _, same = await w.ask(pin_shown(WEEK.upper()))
            _, other = await w.ask(pin_shown("For Monday", shown=WEEK))
        self.assertEqual(artifacts(same)[0]["data"]["title"], "First 6 of 16 rows")
        self.assertEqual(artifacts(other)[0]["data"]["title"], f"{WEEK} (first 6 of 16 rows)")
        self.assertEqual(board.where("app-0")[-1], 10)

    async def test_figures_keep_their_title_only_in_the_chat(self):
        figures = ("show", {"title": "The total", "as": "figures", "sql": "SELECT SUM(share_of_fund) AS total FROM t1"})
        async with Board().open() as w:
            _, first = await w.ask(load_week(), figures)
            _, turn = await w.ask(pin_shown("The total!"))
        [shown], [sent] = artifacts(first), artifacts(turn)
        self.assertEqual(shown["data"]["title"], "The total")
        self.assertEqual(sent["data"], shown["data"] | {"title": ""})
        self.assertEqual(cards(w)[0]["title"], "Add key figures to “zz-fixtures”?")

    async def test_a_note_of_the_table_has_its_title_once_and_room_for_its_rows(self):
        board = Board()
        async with board.open(plugin_artifacts=[]) as w:
            await w.ask(load_week(), week())
            _, turn = await w.ask(pin_shown(WEEK, tab="Earnings week"))
            _, other = await w.ask(pin_shown("For Monday", shown=WEEK))
        self.assertEqual(order(turn), ["confirm", "manage_navigation_bar", "add_generative_widget", "manage_dashboard",
                                       "update_widget_layout", "open", "point"])
        note = made(turn)[1][1]
        self.assertEqual(note["name"], WEEK)
        self.assertNotIn(WEEK, note["data"])
        self.assertIn(f"**{WEEK}**", made(other)[0][1]["data"], "under another name it still says what it is")
        self.assertIn("| MEDQ (long) | Wed 2026-10-28, after close | Oct 28, 2026 | 9.00 | 8 | yes |", note["data"])
        *_, height = board.where("note-1")
        self.assertGreaterEqual(35 * height - 10, 100 + 16 * 30)

    def test_the_height_of_a_table(self):
        for rows, height in ((0, 6), (2, 7), (7, 11), (16, 18), (23, 24), (24, 24), (200, 24)):
            self.assertEqual(build._height(rows, build.TABLE_ROW, build.TABLE_REST + build.TABLE_TITLE), height, rows)


class PinWhatWasShown(unittest.IsolatedAsyncioTestCase):
    async def test_a_chart_goes_to_the_open_tab_as_the_users_component_without_a_call(self):
        body = request(plugin_artifacts=KIT, without=["update_widget_layout"])
        async with workspace(body, functions=holdings(), screen=GRANTED) as w:
            _, first = await w.ask(READ, chart())
            [result], turn = await w.ask(pin_shown("Exposure"))

        [shown], [sent] = artifacts(first), artifacts(turn)
        self.assertEqual(turn.calls, [])
        self.assertTrue(sent["add_to_dashboard"])
        self.assertEqual(shown["data"]["title"], "Exposure")
        self.assertEqual((sent["type"], sent["data"]), ("plugin", shown["data"] | {"title": ""}))
        self.assertNotEqual(sent["uuid"], shown["uuid"])
        self.assertEqual((shown["name"], sent["name"]), ("Exposure", "Exposure (pinned)"))  # found by name
        self.assertEqual(cards(w)[0]["title"], "Add a chart to “zz-fixtures”?")
        self.assertEqual(cards(w)[0]["lines"], ["“Exposure”", "A copy of the chart, taken now; it does not update."])
        self.assertIn("Added “Exposure (pinned)”", result.text)

    async def test_for_a_tab_that_is_not_on_view_it_is_drawn_there(self):
        functions = holdings(add_generative_widget="add_generative_widget--html")
        async with workspace(request(), functions=functions, screen=GRANTED) as w:  # a firm without the kit
            await w.ask(READ, chart())
            [result], turn = await w.ask(pin_shown("Exposure", tab="Overview"))

        [(tool, params)] = made(turn)
        self.assertEqual((tool, params["widget_type"], params["inner_tab"]), ("add_generative_widget", "html", "Overview"))
        self.assertIn("background:var(--surface)", params["data"])  # their frame is white in the dark theme too
        self.assertIn("<svg", params["data"])
        self.assertIn("Snapshot of HTML table widget (Reference backend)", params["data"])
        self.assertEqual(artifacts(turn), [])
        self.assertEqual([args.get("tab_id") for command, args in led(w) if command == "open"], ["overview"])
        self.assertIn("The page shows it now.", result.text)

    async def test_the_latest_shown_is_meant_also_when_it_stood_in_the_text(self):
        functions = holdings(add_generative_widget="add_generative_widget--note")
        async with workspace(request(), functions=functions, screen=GRANTED) as w:
            _, first = await w.ask(READ, chart(), table())  # no kit: an html chart, then a markdown table
            _, turn = await w.ask(pin_shown("Holdings"))

        self.assertEqual(len(artifacts(first)), 1)
        (_, params), _ = made(turn)
        self.assertEqual(params["widget_type"], "note")
        self.assertIn("| Alder Capital | Asset management |", params["data"])
        self.assertEqual(cards(w)[0]["lines"][-1], "A plain copy of the table, taken now; it does not update.")

    async def test_one_of_several_can_be_named(self):
        functions = holdings(add_generative_widget="add_generative_widget--html")
        async with workspace(request(), functions=functions, screen=GRANTED) as w:
            await w.ask(READ, chart("By company"), table())
            [unknown], turn = await w.ask(pin_shown("X", shown="By sector"))
            self.assertEqual((turn.calls, cards(w)), ([], []))
            _, turn = await w.ask(pin_shown("X", shown="by-company"))

        self.assertIn("Shown: “Holdings”, “By company”.", unknown.text)
        self.assertEqual(made(turn)[0][1]["widget_type"], "html")

    async def test_a_title_worded_a_little_differently_stands_once(self):
        """Seen while filming: the bar said the title, and the table inside said it again in other words."""
        functions = holdings(add_generative_widget="add_generative_widget--html")
        shown = "Holdings reporting 27 to 30 October, by size"
        async with workspace(request(plugin_artifacts=[], without=["update_widget_layout"]), functions=functions, screen=GRANTED) as w:
            await w.ask(READ, chart("Fund exposure by sector"), table(shown))
            _, alike = await w.ask(pin_shown("Positions reporting 27–30 October 2026, by size", shown=shown))
            _, drawn = await w.ask(pin_shown("Exposure of the fund by sector", shown="Fund exposure by sector"))
            _, other = await w.ask(pin_shown("Portfolio", shown="Fund exposure by sector"))
        self.assertNotIn(f"**{shown}**", made(alike)[0][1]["data"])
        self.assertNotIn("<h1", made(drawn)[0][1]["data"])
        self.assertIn("<h1", made(other)[0][1]["data"], "under another name it still says what it is")

    def test_a_note_loses_its_title_and_nothing_else(self):
        for note, left in (
            ("# Portfolio summary\n\nA finding.", "A finding."),
            ("**Portfolio summary**\n\nA finding.", "A finding."),
            ("**Microsoft is over its limit.**\n\nIt reports on Wednesday.", None),
            ("## Monday\nBoeing.\n\n## Tuesday\nVisa.", None),
            ("# Only a line", None),
        ):
            self.assertEqual(build._untitled_note(note), left or note)

    async def test_the_title_names_it_as_well_as_its_name(self):
        """The real chat's call of 21:02: `show` had been given this title, and `pin` knew the name only."""
        title = "Positions reporting 27–30 October 2026 (% of fund)"
        functions = holdings(add_generative_widget="add_generative_widget--html")
        async with workspace(request(), functions=functions, screen=GRANTED) as w:
            await w.ask(READ, chart(title), chart("Something else"))
            for shown in (title, "Positions-reporting-27-30-October-2026-of-fund", "positions reporting 27-30 october 2026, % of fund"):
                [result], turn = await w.ask(pin_shown(f"By {shown}", shown=shown))
                self.assertTrue(result.ok, result.text)
                self.assertNotIn("<h1", made(turn)[0][1]["data"], shown)

    async def test_on_a_new_dashboards_new_tab_it_is_drawn_into_that_tab(self):
        functions = holdings(
            get_workspace_snapshot="get_workspace_snapshot--with-tabs", manage_dashboard="manage_dashboard--create",
            manage_navigation_bar="manage_navigation_bar--create", add_generative_widget="add_generative_widget--html",
        )
        async with workspace(request(plugin_artifacts=KIT), functions=functions, screen=GRANTED) as w:
            await w.ask(READ, chart())
            _, turn = await w.ask(pin_shown("Exposure", new_dashboard="Morning", tab="Q3 Review"))

        self.assertEqual(
            [tool for tool, _ in made(turn)],
            ["get_workspace_snapshot", "manage_dashboard", "manage_navigation_bar", "add_generative_widget"],
        )
        self.assertEqual(made(turn)[-1][1]["inner_tab"], "Q3 Review")
        self.assertEqual(artifacts(turn), [])

    async def test_with_nothing_shown_it_asks_for_nothing(self):
        async with workspace(request(), screen=GRANTED) as w:
            [result], turn = await w.ask(pin_shown("It"))

        self.assertEqual((turn.calls, cards(w)), ([], []))
        self.assertIn("No chart or table is held", result.text)


class AddWidget(unittest.IsolatedAsyncioTestCase):
    def add(self, **more):
        return ("add_widget", {"widget": "Reference backend/company_performance", **more})

    async def test_a_trial_comes_before_the_question_and_the_report_is_what_they_did(self):
        tools = replay({"create_widget:dry": "create_widget--dry-run", "create_widget": "create_widget--into-tab"})
        async with workspace(request(), functions={"execute_agent_tool": tools}, screen=GRANTED) as w:
            [result], turn = await w.ask(self.add(args={"company": "alder"}, tab="zz pin"))

        (_, trial), (_, real) = made(turn)
        self.assertTrue(trial["dry_run"])
        self.assertEqual(
            real,
            {"origin": "Reference backend", "widget_id": "company_performance", "dashboard_id": HERE,
             "data_args": {"company": "alder"}, "ui_args": {"innerTab": "zz pin"}},
        )
        self.assertTrue(cards(w)[0]["lines"][-1].endswith(" with company=alder, on tab “zz pin”"))
        self.assertIn("375afa5f-35e7-4ca9-a89a-9a1a44abb25b", result.text)
        self.assertIn("Its parameters: company=alder.", result.text)

    async def test_a_refused_trial_asks_nothing(self):
        tools = replay({"create_widget:dry": "create_widget--dry-run-invalid"})
        async with workspace(request(), functions={"execute_agent_tool": tools}, screen=GRANTED) as w:
            [result], turn = await w.ask(self.add())

        self.assertEqual(len(turn.calls), 1)
        self.assertEqual(cards(w), [])
        self.assertFalse(result.ok)
        self.assertIn("`ui_args.wrong` is not a key", result.text)

    async def test_an_undeclared_argument_is_refused_before_anything(self):
        async with workspace(request(), screen=GRANTED) as w:
            [result], turn = await w.ask(self.add(args={"ticker": "X"}))

        self.assertEqual((turn.calls, cards(w)), ([], []))
        self.assertIn("has no parameter ticker", result.text)

    async def test_without_their_tools_the_native_function_takes_the_open_dashboard(self):
        native = [{"status": "success", "message": "Widget created"}]
        async with workspace(
            request(tools=False), functions={"add_widget_to_dashboard": native}, screen=GRANTED
        ) as w:
            [result], turn = await w.ask(self.add(tab="zz pin"))

        [call] = turn.calls
        self.assertEqual(
            call["input_arguments"]["data_sources"],
            [{"origin": "Reference backend", "id": "company_performance", "input_args": {"inner_tab": "zz pin"}}],
        )
        self.assertTrue(result.ok, result.text)

    async def test_the_native_function_cannot_title_a_widget_and_nothing_claims_it_did(self):
        native = [{"status": "success", "message": "Widget created"}]
        async with workspace(
            request(tools=False), functions={"add_widget_to_dashboard": native}, screen=GRANTED
        ) as w:
            [result], _ = await w.ask(self.add(title="Desk view"))

        self.assertNotIn("Desk view", json.dumps(cards(w)))
        self.assertNotIn("Desk view", result.text)
        self.assertIn("kept its own name", result.text)


class ChangeWidget(unittest.IsolatedAsyncioTestCase):
    async def test_removing_is_asked_as_a_delete_and_names_the_dashboard(self):
        tools = replay({"delete_widget": "delete_widget--removed"})
        async with workspace(request(), functions={"execute_agent_tool": tools}, screen=GRANTED) as w:
            [result], turn = await w.ask(("change_widget", {"widget": "zz-native-note", "remove": True}))

        [card] = cards(w)
        self.assertEqual(card["class"], "delete")
        self.assertEqual(card["lines"], ["From “zz-fixtures”"])
        [(tool, params)] = made(turn)
        self.assertEqual(tool, "delete_widget")
        self.assertEqual((params["widget_uuid"][:8], params["dashboard_id"]), ("25d70e64", HERE))
        self.assertTrue(result.ok, result.text)

    async def test_new_parameters_are_tried_asked_and_reported_as_they_took_effect(self):
        tools = replay({"update_widget:dry": "update_widget--dry-run", "update_widget": "update_widget--changed"})
        async with workspace(request(), functions={"execute_agent_tool": tools}, screen=GRANTED) as w:
            [result], turn = await w.ask(
                ("change_widget", {"widget": f"widget:{DEPENDENT[:8]}", "args": {"country": "avalon"}})
            )

        (_, trial), (_, real) = made(turn)
        self.assertEqual((trial["dry_run"], real["data_args"]), (True, {"country": "avalon"}))
        self.assertEqual(cards(w)[0]["lines"], ["On “zz-fixtures”: set country=avalon"])
        self.assertEqual(real["widget_uuid"], DEPENDENT)
        self.assertIn("city=harborview", result.text)

    async def test_the_native_change_sends_every_parameter_of_the_open_widget(self):
        native = recorded("update_widget_in_dashboard--changed", "native")
        async with workspace(
            request(tools=False), functions={"update_widget_in_dashboard": native}, screen=GRANTED
        ) as w:
            [done, rename, remove], turn = await w.ask(
                ("change_widget", {"widget": f"widget:{DEPENDENT[:8]}", "args": {"country": "borealis"}}),
                ("change_widget", {"widget": "zz-native-note", "title": "New"}),
                ("change_widget", {"widget": "zz-native-note", "remove": True}),
            )

        [call] = turn.calls
        [source] = call["input_arguments"]["data_sources"]
        self.assertEqual(source["input_args"], {"country": "borealis", "city": "harborview"})
        self.assertTrue(done.ok, done.text)
        self.assertFalse(rename.ok)
        self.assertFalse(remove.ok)
        self.assertEqual(len(cards(w)), 1)

    async def test_one_call_must_say_what_to_change(self):
        async with workspace(request(), screen=GRANTED) as w:
            [nothing, both], turn = await w.ask(
                ("change_widget", {"widget": "zz-html"}),
                ("change_widget", {"widget": "zz-html", "remove": True, "title": "x"}),
            )

        self.assertEqual((turn.calls, cards(w)), ([], []))
        self.assertFalse(nothing.ok or both.ok)


class EditDashboard(unittest.IsolatedAsyncioTestCase):
    async def test_a_new_dashboard_with_tabs_says_that_it_cannot_be_deleted_again(self):
        tools = replay({"get_workspace_snapshot": "get_workspace_snapshot--with-tabs",
                        "manage_dashboard": "manage_dashboard--create",
                        "manage_navigation_bar": "manage_navigation_bar--create"})
        async with workspace(request(), functions={"execute_agent_tool": tools}, screen=GRANTED) as w:
            [result, taken], turn = await w.ask(
                ("edit_dashboard", {"create": "Morning", "add_tabs": ["Overview", "Q3 Review"]}),
                ("edit_dashboard", {"create": "Reference backend tour"}),
            )

        [card] = cards(w)
        self.assertEqual(card["title"], "Create the dashboard “Morning”?")
        self.assertEqual(card["lines"], [
            "You are taken there once it is made", "A dashboard cannot be deleted again from here, only by hand",
            "Its tabs: Overview, Q3 Review",
        ])
        self.assertEqual(
            [(tool, params.get("operation")) for tool, params in made(turn)],
            [
                ("get_workspace_snapshot", None), ("manage_dashboard", "create"), ("manage_navigation_bar", "create"),
                ("get_workspace_snapshot", None),  # what was kept is dropped after a change
            ],
        )
        self.assertEqual(made(turn)[2][1]["tabs"], [{"name": "Overview"}, {"name": "Q3 Review"}])
        self.assertTrue(result.ok, result.text)
        new = made(turn)[2][1]["dashboard_id"]  # there is no widget to point at yet
        self.assertEqual(led(w), [("open", {"page": "dashboard", "dashboard_id": new, "tab_id": "overview"})])
        self.assertTrue(result.text.endswith(f"Dashboard id {new}. The page shows it now."), result.text)
        self.assertFalse(taken.ok)
        self.assertIn("exists already", taken.text)

    async def test_tabs_are_renamed_and_removed_by_name_and_unknown_ones_refused_first(self):
        tools = replay({"manage_navigation_bar:rename_tabs": "manage_navigation_bar--rename",
                        "manage_navigation_bar:remove_tabs": "manage_navigation_bar--remove"})
        async with workspace(request(), functions={"execute_agent_tool": tools}, screen=GRANTED) as w:
            [unknown, clash, done], turn = await w.ask(
                ("edit_dashboard", {"remove_tabs": ["Nowhere"]}),
                ("edit_dashboard", {"rename_tabs": {"zz pin": "overview"}}),
                ("edit_dashboard", {"rename_tabs": {"zz-pin": "Q3 Final"}, "remove_tabs": ["overview"]}),
            )

        self.assertIn("has no tab 'Nowhere'", unknown.text)
        self.assertIn("already has a tab called", clash.text)
        [card] = cards(w)
        self.assertEqual(card["class"], "delete")
        self.assertIn("Remove the tab “Overview” and the 3 widgets on it", card["lines"])
        (_, rename), (_, remove) = made(turn)
        self.assertEqual(rename["rename_map"], {"zz pin": "Q3 Final"})
        self.assertEqual(remove["tabs"], [{"name": "Overview"}])
        self.assertTrue(done.ok, done.text)

    async def test_a_move_sends_the_whole_placement_and_reports_where_the_widget_settled(self):
        tools = replay({"update_widget_layout": "update_widget_layout--moved"})
        async with workspace(request(), functions={"execute_agent_tool": tools}, screen=GRANTED) as w:
            [result], turn = await w.ask(
                ("edit_dashboard", {"move": {"widget": f"widget:{DEPENDENT[:8]}", "x": 20, "w": 20}})
            )

        [(tool, params)] = made(turn)
        self.assertEqual(tool, "update_widget_layout")
        self.assertEqual(
            params, {"widget_uuid": DEPENDENT, "dashboard_id": HERE, "x": 20, "y": 14, "w": 20, "h": 12}
        )
        self.assertIn("settled at x=20, y=0, w=20, h=12", result.text)

    async def test_a_step_that_fails_says_what_was_done_before_it(self):
        tools = replay({"manage_dashboard": "manage_dashboard--rename",
                        "manage_navigation_bar": "manage_navigation_bar--no-bar-yet"})
        async with workspace(request(), functions={"execute_agent_tool": tools}, screen=GRANTED) as w:
            [result], _ = await w.ask(("edit_dashboard", {"rename": "Desk", "remove_tabs": ["zz pin"]}))

        self.assertFalse(result.ok)
        self.assertIn("No navigation bar found", result.text)
        self.assertIn("Already done: renamed the dashboard to “Desk”.", result.text)
        self.assertTrue(result.changed, "what was read of the workspace before is out of date")


if __name__ == "__main__":
    unittest.main()
