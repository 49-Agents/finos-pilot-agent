"""The loop with a scripted model: how a question becomes steps, tool calls, an answer. `play` and the small
tools at the top are used by the other tests of this package too."""

from __future__ import annotations

import asyncio
import json
import os
import re
import unittest
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from fake_browser import BOB, FakeBrowser, Rig, until
from model_fixtures.support import Service

from server import loop, memory, wire
from server.data import render_cards
from server.data.chat import asks_the_clock
from server.model import ModelError, ScriptedProvider
from server.model.anthropic_wire import AnthropicProvider
from server.registry import Registry, Result, Tool
from server.talk import TOOLS

FIXTURES = Path(__file__).parent / "fixtures" / "requests"
ANY = {"type": "object"}
HOLDINGS = [
    {"name": "Alder", "sector": "Tech", "value": 1200.5, "weight": "48.02%"},
    {"name": "Birch", "sector": "Energy", "value": 800.25, "weight": "32.01%"},
    {"name": "Cedar", "sector": "Tech", "value": 499.25, "weight": "19.97%"},
]


def tool(name: str, run: Any, *, where: str = "server", group: str = "core", changes: bool = False) -> Tool:
    return Tool(name, f"{name}, for a test.", ANY, where, group, changes, run)


def reading(rows: list[dict[str, Any]], name: str = "Holdings", **source: Any) -> Tool:
    """A data tool that reads one widget with these rows."""

    async def read(ctx: Any, args: dict[str, Any]) -> Result:
        ctx.step(f"Reading {name}")
        entry = {"items": [{"content": json.dumps(rows)}]}
        about = {"kind": "widget", "name": name, "origin": "Test", "widget_id": name.lower(), "widget_uuid": "w-1",
                 "dashboard_id": "d-1", "tab_id": "risk", "input_args": {}}
        cards = await asyncio.to_thread(ctx.data.ingest, entry, about | source)
        for sid in {card.sid for card in cards}:
            ctx.sources.use(sid)
        return Result(True, render_cards(cards), sources=sorted({card.sid for card in cards}))

    return tool("read_data", read)


def in_the_browser(name: str = "param_options", **more: Any) -> Tool:
    """A tool that makes one round trip through the browser."""

    async def run(ctx: Any, args: dict[str, Any]) -> Result:
        found = await ctx.browser.call("get_params_options", args, "Asking the browser")
        return Result(True, json.dumps(found))

    return tool(name, run, where="browser", **more)


def call(name: str, **args: Any) -> dict[str, Any]:
    return {"calls": [{"name": name, "args": args}]}


@asynccontextmanager
async def play(
    turns: list[dict[str, Any]],
    *,
    tools: tuple[Tool, ...] | list[Tool] = (),
    fixed: bool = False,
    limits: dict[str, Any] | None = None,
    settings: dict[str, Any] | None = None,
    **browser: Any,
) -> AsyncIterator[tuple[ScriptedProvider, Rig, FakeBrowser]]:
    """The whole server with the loop as its brain, a scripted model, and a browser tab."""
    model = ScriptedProvider(turns, fixed_tools=fixed)
    with (
        patch.object(loop, "get_provider", lambda *_: model),
        patch.object(loop, "resolve_model", lambda *_: "script"),
    ):
        async with Rig(loop.answer, tools=Registry([*tools, *TOOLS]), limits=limits, **settings or {}) as rig:
            async with rig.browser(**browser) as tab:
                yield model, rig, tab


def results(model: ScriptedProvider, at: int = -1) -> list[str]:
    """The tool results in the newest message of a model call."""
    return [block["content"] for block in model.calls[at].messages[-1]["content"] if block["type"] == "tool_result"]


def said(model: ScriptedProvider, at: int = -1) -> str:
    """The text in the newest message of a model call."""
    return "\n".join(block["text"] for block in model.calls[at].messages[-1]["content"] if block["type"] == "text")


def steps(turn: Any) -> list[str]:
    """The step rows of a turn, without the row that announces the answer and the cuts, which draw nothing."""
    return [message for _, message in turn.rows if message not in {"", "Writing the answer"}]


def offered(model: ScriptedProvider, at: int = -1) -> set[str]:
    return {spec.name for spec in model.calls[at].tools}


class Questions(unittest.IsolatedAsyncioTestCase):
    async def test_the_model_is_told_the_name_of_the_setting(self) -> None:
        for settings, name in (({}, "49 Pilot"), ({"agent_name": "Northgate Desk"}, "Northgate Desk")):
            async with play([{"text": "Hello."}], settings=settings) as (model, _, tab):
                await tab.ask("Hi")
            self.assertTrue(model.calls[0].system.startswith(f"You are {name}, the assistant inside FINOS Workspace"))

    async def test_from_the_question_to_the_answer(self) -> None:
        turns = [
            {"text": "I look at the holdings first.", **call("read_data")},
            call("query", sql="SELECT sector, SUM(value) AS value FROM t1 GROUP BY sector ORDER BY 2 DESC"),
            {"text": ["Tech is the lar", "gest sector with $1,699.75 [S1].", " Energy has $800.25 [S1].\n\n>> And by",
                      " name?\n"], "usage": {"input_tokens": 10, "cache_read_tokens": 90, "output_tokens": 7}},
        ]
        async with play(turns, tools=[reading(HOLDINGS)]) as (model, rig, tab):
            turn = await tab.ask("Which sector is the largest?")
            run = rig.last_run()
            self.assertEqual(run.state, "done")
            self.assertEqual(run.answer.text, "Tech is the largest sector with $1,699.75. Energy has $800.25.")
            self.assertEqual(
                steps(turn),
                ["I look at the holdings first.", "Reading Holdings", "Calculating with Holdings"],
            )
            self.assertEqual(turn.replies[-1].of("copilotPromptSuggestions"), [{"suggestions": ["And by name?"]}])
            self.assertEqual(run.usage, {"model_calls": 3, "input_tokens": 100, "output_tokens": 7})
            self.assertIn("1699.75", results(model)[0])
            self.assertEqual(tab.unknown_events, [])

    async def test_calls_of_one_step_run_at_once_and_each_gets_its_result(self) -> None:
        order = []

        async def slow(ctx: Any, args: dict[str, Any]) -> Result:
            order.append("begun")
            await asyncio.sleep(0.05)
            order.append("done")
            return Result(True, f"slow {args['n']}")

        both = {"calls": [{"name": "param_options", "args": {"q": 1}}, {"name": "slow", "args": {"n": 1}},
                          {"name": "slow", "args": {"n": 2}}]}
        tools = [in_the_browser(), tool("slow", slow)]
        async with play([both, {"text": "Fine."}], tools=tools, functions={"get_params_options": ["yes"]}) as played:
            model, _, tab = played
            turn = await tab.ask("Go")
            self.assertEqual(results(model), ['["yes"]', "slow 1", "slow 2"])
            self.assertEqual(order, ["begun", "done"] * 2)  # tools on the server: one after the other
            self.assertEqual(turn.text, "Fine.")

    async def test_text_beside_a_screen_command_or_a_chart_is_part_of_the_answer(self) -> None:
        turns = [
            {"text": "Here is where you add data.", **call("screen_open", page="connections")},
            {"text": "Then press this button.", **call("screen_point", target="button:Add data")},
            {"text": "That is all."},
        ]
        async with play(turns, screen={"open": {}, "point": {}}) as (_, rig, tab):
            await tab.hello()
            turn = await tab.ask("How do I add data?")
            self.assertEqual(
                rig.last_run().answer.text,
                "Here is where you add data.\n\nThen press this button.\n\nThat is all.",
            )
            self.assertEqual([command["name"] for command in tab.commands], ["open", "point"])
            # A row for each command would break the answer in three; the page and the record hear of them.
            self.assertEqual([step.label for step in rig.last_run().steps], ["Opening Connections", "Pointing at Add data"])
            self.assertIn("Pointing at Add data", [state["label"] for state in turn.told("run")])
            # The page does not show the text, so the words are drawn before the pointer moves.
            self.assertEqual([message for _, message in turn.rows], ["Writing the answer", "", "", ""])
            names = [name for name in turn.replies[0].names if name != "screenState"]
            self.assertEqual(names[1:4], ["copilotMessageChunk", "copilotStatusUpdate", "screenCommand"])

            await tab.hello(live_text=True)
            turn = await tab.ask("How do I add data?")
            self.assertEqual(turn.rows, [("INFO", "")])  # behind the whole answer
            self.assertEqual(len([m for m in turn.messages if m["role"] == "ai"]), 1)

    async def test_the_step_after_a_command_begins_on_a_new_line(self) -> None:
        table = "| a | b |\n| --- | --- |\n| x [S7] | y |"
        turns = [
            {"text": "Here it is:", **call("screen_open", page="apps")},
            {"text": table, **call("screen_clear")},
            {"text": ">> And now?"},
        ]
        async with play(turns, screen={"open": {}, "clear": {}}) as (_, rig, tab):
            await tab.hello()
            turn = await tab.ask("Show me")
            self.assertEqual(rig.last_run().answer.text.strip(), "Here it is:\n\n" + table.replace(" [S7]", ""))
            self.assertEqual(turn.replies[-1].of("copilotPromptSuggestions"), [{"suggestions": ["And now?"]}])

    async def test_a_long_text_before_a_data_call_stays_in_the_answer(self) -> None:
        long = "The question has two parts, and I can answer the first one at once. " * 5
        turns = [{"text": long, **call("search_text", text="x")}, {"text": "The second part is open."}]
        async with play(turns) as (_, rig, tab):
            await tab.ask("Two things")
            self.assertEqual(rig.last_run().answer.text, f"{long.strip()}\n\nThe second part is open.")

    async def test_the_first_message_holds_the_question_and_what_is_around_it(self) -> None:
        turns = [call("read_data"), {"text": "It is $1,200.50 [S1]."}]
        request = {
            "widgets": {"primary": [{"name": "Trades", "uuid": "w-9", "widget_id": "trades", "origin": "Desk",
                                     "params": [{"name": "day", "current_value": "2026-12-28"}]}]},
            "selected_skills": [{"slug": "risk-check", "contentMarkdown": "Flag what is above 7.5%."}],
        }
        async with play(turns, tools=[reading(HOLDINGS)], request=request) as (model, _, tab):
            await tab.ask("How much Alder?")
            self.assertEqual(model.calls[0].system, model.calls[1].system)
            await tab.ask("And Birch?")
            first = said(model, 2)
            self.assertIn("(Europe/Paris)", first)
            self.assertIn("User: How much Alder?\nYou: It is $1,200.50.", first)
            self.assertIn("t1 “Holdings” [S1], 3 rows, read less than a minute ago: name, sector, value, weight", first)
            self.assertIn("- tab Risk (tab_id risk, open now): Net exposure (w-1)", first)
            self.assertIn('- Trades (uuid w-9, origin Desk, widget_id trades), set to day="2026-12-28"', first)
            self.assertIn("Flag what is above 7.5%.", first)
            self.assertTrue(first.endswith("<question>\nAnd Birch?\n</question>"))
            # Nothing of the request stands in the system text or in the tools.
            self.assertNotIn("Fund overview", model.calls[2].system)
            self.assertEqual(model.calls[0].system, model.calls[2].system)

    async def test_the_system_text_names_only_tools_that_are_offered(self) -> None:
        find, more = tool("find_data", None), tool("pin", None, group="build")
        for tools, fixed, named in (([], False, set()), ([find], False, {"find_data"}), ([more], False, {"more_tools"}),
                                    ([find, more, reading(HOLDINGS)], True, {"find_data", "read_data"})):
            async with play([{"text": "Yes."}], tools=tools, fixed=fixed) as (model, _, tab):
                await tab.ask("Hi")
                system = model.calls[0].system.replace("`mcp__agent__", "`")
                there = {name for name in ("find_data", "read_data", "more_tools") if f"`{name}`" in system}
                # The line on find_data and read_data counts on both.
                self.assertEqual(there, named if named != {"find_data"} else set())
                self.assertIn("`query`", system)

    async def test_every_figure_of_the_first_message_may_stand_in_the_answer(self) -> None:
        """Also one in the name of a widget, in a parameter or in a skill, and the scale a name states."""
        dashboard = {"id": "d-1", "name": "Fund 7000", "current_tab_id": "t", "tabs": [
            {"tab_id": "t", "tab_name": "Top $25K", "widgets": [
                {"widget_uuid": "w-1", "name": "Largest 1,500 trades"}, {"widget_uuid": "w-2", "name": "AUM (USD bn)"}]}]}
        request = {
            "workspace_state": {"current_dashboard_uuid": "d-1", "current_dashboard_info": dashboard},
            "widgets": {"primary": [{"name": "VaR 99.5%", "uuid": "w-3", "widget_id": "var", "origin": "Desk",
                                     "params": [{"name": "limit", "current_value": 2500.5}]}]},
            "selected_skills": [{"slug": "check", "contentMarkdown": "Flag what is above 7.25%."}],
        }
        answer = (
            "Fund 7,000 shows the 1,500 largest trades above $25K, a VaR at 99.5%, up to $2,500.50. A share above 7.25% is "
            "flagged. You said 3.4, that is USD 3.4 bn."
        )
        async with play([{"text": answer}], request=request) as (model, _, tab):
            self.assertEqual((await tab.ask("Is 3.4 right?")).text, answer)
            self.assertEqual(len(model.calls), 1)

    async def test_a_sentence_beside_a_call_that_cannot_be_read_is_a_step_row(self) -> None:
        unread = {"text": "I look at the holdings.", "calls": [{"name": "read_data", "args": "{not json"}]}
        async with play([unread, call("read_data"), {"text": "Done."}], tools=[reading(HOLDINGS)]) as (_, _, tab):
            turn = await tab.ask("How much?")
            self.assertEqual((steps(turn), turn.text), (["I look at the holdings.", "Reading Holdings"], "Done."))

    async def test_an_answer_in_several_messages_is_one_turn_in_the_note(self) -> None:
        async with play([{"text": "Yes."}]) as (model, _, tab):
            tab.messages = [
                {"role": "human", "content": "How much?"},
                {"role": "ai", "content": "Alder is $1,200.50."},
                {"role": "ai", "content": "\n\nBirch<citation className=\"c-1\"/> is $800.25."},
                {"role": "ai", "content": json.dumps({"function": "get_widget_data", "input_arguments": {}})},
                {"role": "ai", "content": "Cedar is open."},
            ]
            await tab.ask("Sure?")
            self.assertIn("User: How much?\nYou: Alder is $1,200.50. Birch is $800.25. Cedar is open.\n", said(model))

    async def test_the_note_is_right_for_every_recorded_history(self) -> None:
        cases = {
            "after-reload": "User: !noop after show\nYou: recorded.\n\nUser: !slow 30\nYou: (no answer)\n",
            "after-silent-stop": "User: !idle 40\nYou: (no answer)\n",
            "after-stop": "User: !slow 30\nYou: word1 word2 word3 word4 word5 word6 word7 word8\n",
            "after-hidden-rows": "User: !show hidden\nYou: First paragraph of the answer. Second paragraph, sent three "
                                 "seconds later. Third paragraph, the last one.\n",
            "after-artifacts": "User: !show show1\nYou: Total quantity is 4,850. Here is a chart. [shown: zz chart] "
                               "[shown: zz rows] After the warning.\n",
            "function-result": "",
        }
        for name, note in cases.items():
            body = json.loads((FIXTURES / f"{name}.json").read_text())["body"]
            question = wire.last_question(body["messages"])
            async with play([{"text": "Yes."}], request=body) as (model, _, tab):
                tab.messages = body["messages"][: question.index]
                await tab.ask(question.text)
                first = said(model)
                self.assertIn(note, first)
                self.assertEqual("You: " in first, bool(note), name)
                self.assertNotIn("get_skill_content", first)
                self.assertIn("zz-fixtures (dashboard_id 2a24d4e1-440d-4093-8a25-fa07805fb6e7)", first)
                self.assertTrue(first.endswith(f"<question>\n{question.text}\n</question>"))
                if body["widgets"]["primary"]:
                    self.assertIn("- zz-holdings.csv (attached file, origin the backend, widget_id file-0f1e", first)

    async def test_a_dashboard_without_tabs(self) -> None:
        tab_of_none = {"tab_id": "__no_tab__", "tab_name": "", "widgets": [{"widget_uuid": "w-1", "name": "Net exposure"}]}
        state = {"current_dashboard_uuid": "d-1", "current_dashboard_info": {
            "id": "d-1", "name": "Fund", "current_tab_id": "__no_tab__", "tabs": [tab_of_none]}}
        async with play([{"text": "Yes."}], request={"workspace_state": state}) as (model, _, tab):
            await tab.ask("Hi")
            self.assertIn("Fund (dashboard_id d-1)\n- widgets: Net exposure (w-1)", said(model))
            self.assertNotIn("__no_tab__", said(model))

    async def test_what_the_user_marked_in_a_widget_is_read_like_any_source(self) -> None:
        chart = {"uuid": "a", "name": "Our-chart", "description": "", "data": {"items": [{"content": '"<svg>"'}]}}
        marked = [{"uuid": "w-1", "name": "Trades", "metadata": {}, "data": {"content": text}}
                  for text in ("day,amount\n2026-12-28,4321.5\n2026-12-29,17", "Sold on advice of the committee.")]
        turns = [{"text": "The first was $4,321.50 [S1]."}]
        async with play(turns, request={"context": [chart, *marked]}) as (model, rig, tab):
            turn = await tab.ask("What is this?")
            first = said(model)
            self.assertIn("Trades, selection 2", first)
            self.assertIn("4321.5", first)
            self.assertIn("Sold on advice of the committee.", first)
            self.assertNotIn("svg", first)
            [cited] = turn.replies[-1].of("copilotCitationCollection")
            self.assertEqual(cited["citations"][0]["source_info"]["uuid"], "w-1")
            self.assertEqual(rig.last_run().answer.text, "The first was $4,321.50.")

    async def test_stop_closes_the_conversation(self) -> None:
        turns = [{"text": ["One. ", "Two. "] * 200, "chunk_ms": 10}]
        async with play(turns) as (model, rig, tab):
            asking = asyncio.create_task(tab.ask("Count"))
            await until(lambda: rig.runs.of(tab.user) and rig.last_run().answer.text)
            run = rig.last_run()
            await tab.event("stop", run.id)
            await asyncio.wait_for(asking, 2)
            await run.closed()
            self.assertEqual(run.state, "stopped")
            self.assertLess(len(run.answer.text), 1000)
            self.assertFalse([task for task in asyncio.all_tasks() if "_turn" in repr(task)])

    async def test_a_question_to_the_user_ends_the_run_and_the_next_one_goes_on(self) -> None:
        turns = [
            call("plan", steps=[{"text": "Choose the fund", "state": "doing"}, {"text": "Pin it"}]),
            call("more_tools", group="build"),
            {"text": "I found two funds.", **call("ask_user", question="Which one?", options=["Growth", "Income"])},
            {"text": "never sent"},
        ]
        pin = tool("pin", None, group="build", changes=True)
        async with play(turns, tools=[pin]) as (model, rig, tab):
            turn = await tab.ask("Pin my fund")
            self.assertEqual(rig.last_run().state, "asked")
            self.assertEqual(rig.last_run().answer.text, "I found two funds.\n\nWhich one?")
            self.assertEqual(turn.replies[-1].of("copilotPromptSuggestions"), [{"suggestions": ["Growth", "Income"]}])
            self.assertEqual(len(model.calls), 3)

            model.turns = [{"text": "Growth it is."}]
            await tab.ask("Growth")
            self.assertEqual(rig.last_run().state, "done")
            self.assertIn("Question before: Pin my fund\nYou asked the user something", said(model))
            self.assertIn("Plan: 1. Choose the fund (doing); 2. Pin it (todo)", said(model))
            self.assertIn("pin", offered(model))  # unlocked before the question, so it still is

            await tab.ask("Something else")
            self.assertNotIn("pin", offered(model))

    async def test_what_was_asked_for_before_the_question_is_done_first(self) -> None:
        """A function call that is out when the run ends would come back as a new question."""
        both = {"calls": [{"name": "param_options", "args": {"q": 1}},
                          {"name": "ask_user", "args": {"question": "Which?", "options": ["A", "B"]}},
                          {"name": "param_options", "args": {"q": 2}}]}
        async with play([both], tools=[in_the_browser()], functions={"get_params_options": ["x"]}) as (_, rig, tab):
            turn = await tab.ask("Go")
            self.assertEqual(rig.last_run().state, "asked")
            self.assertEqual((turn.text, len(turn.calls)), ("Which?", 2))
            self.assertEqual(len(rig.runs.of(tab.user)), 1)

    async def test_unlocking_a_group(self) -> None:
        async def nothing(ctx: Any, args: dict[str, Any]) -> Result:
            return Result(True, "done")

        pin, skill = (tool(name, nothing, group=group) for name, group in (("pin", "build"), ("save_analysis", "library")))
        turns = [call("pin"), call("more_tools", group="build"), call("pin"), call("more_tools", group="outside"),
                 {"text": "Done."}]
        async with play(turns, tools=[pin, skill]) as (model, _, tab):
            await tab.ask("Pin it")
            self.assertIn('Call more_tools with group "build" first', results(model, 1)[0])
            self.assertEqual(results(model, 2), ["You can use now: pin."])
            self.assertEqual(results(model, 3), ["done"])
            self.assertIn('no "outside" tools', results(model, 4)[0])
            self.assertEqual([("pin" in offered(model, at)) for at in range(5)], [False, False, True, True, True])

    async def test_a_failing_model(self) -> None:
        async with play([{"error": {"code": "overloaded", "message": "secret detail"}}]) as (_, rig, tab):
            turn = await tab.ask("Hello")
            self.assertEqual(turn.rows, [("ERROR", loop.FAILURES["overloaded"])])
            self.assertEqual(rig.last_run().state, "failed")
        async with play([{"error": {"code": "a_new_one", "message": "unexpected"}}]) as (_, _, tab):
            turn = await tab.ask("Hello")
            self.assertEqual(turn.rows, [("ERROR", loop.FAILED)])
        unknown = "The model service does not know the model that is set up here. Whoever runs this agent has to check its settings."
        for code, message in (("billing", loop.FAILURES["billing"]), ("not_found", unknown), ("a_new_one", "Ask again to retry.")):
            broken = [call("read_data"), {"error": {"code": code, "message": "org-77 has no credit"}}]
            async with play(broken, tools=[reading(HOLDINGS)]) as (_, rig, tab):
                turn = await tab.ask("Hello")
                run = rig.last_run()
                self.assertEqual(turn.rows[-1], ("ERROR", message))
                self.assertIn("**Done:** Reading Holdings\n- **At hand:** Holdings (3 rows)", run.answer.text)
                self.assertEqual(run.events[-1]["data"], {"state": "failed", "reason": code})
                # The provider's words can name an account: they stand in the record and nowhere in the chat.
                self.assertNotIn("org-77", json.dumps([reply.events for reply in turn.replies]))
                self.assertIn("org-77 has no credit", [event["data"].get("text") for event in run.events])
        async with play([{"stop": "refused"}]) as (_, rig, tab):
            turn = await tab.ask("Hello")
            self.assertEqual((turn.text, rig.last_run().state), (loop.FAILURES["refused"], "done"))

    async def test_at_the_limit_of_a_provider_the_user_reads_in_how_long_to_ask_again(self) -> None:
        for header, wait in (("45", "45 seconds"), ("90", "90 seconds"), ("91", "2 minutes"), ("3600", "60 minutes"),
                             ("5401", "2 hours"), ("0.4", "1 second"), ("0", None), ("", None)):
            answers = [(429, {"error": {"message": "org-77 is over its limit"}}, {"retry-after": header})] * 4
            service = Service(*answers)
            provider = AnthropicProvider("claude-fixture", api_key="k", transport=service.transport, sleep=service.sleep)
            with self.subTest(header=header), patch.object(loop, "resolve_model", lambda *_: "x"):
                with patch.object(loop, "get_provider", lambda *_: provider), self.assertLogs("server.model"):
                    async with Rig(loop.answer, tools=Registry(TOOLS)) as rig, rig.browser() as tab:
                        [*_, (kind, message)] = (await tab.ask("Hello")).rows
                expected = f"The limit of the model is reached. Ask again in about {wait}."
                self.assertEqual((kind, message), ("ERROR", expected if wait else loop.FAILURES["rate_limit"]))


    async def test_text_in_doubt_is_not_lost_when_the_time_is_up(self) -> None:
        async with play([{"text": ["It is $950.\nAnd", " more."], "chunk_ms": 30_000}], limits={"run_seconds": 0.5}) as played:
            _, rig, tab = played
            turn = await tab.ask("How much?")
            self.assertTrue(turn.text.startswith("It is $950 *(not verified)*.\nAnd\n\nI have to stop here"), turn.text)

    async def test_no_model(self) -> None:
        with patch.dict(os.environ, {"MODEL": "", "MODELS": ""}):
            async with Rig(loop.answer) as rig, rig.browser() as tab:
                self.assertEqual((await tab.ask("Hi")).rows, [("ERROR", loop.FAILURES["config"])])

    async def test_a_model_the_firm_no_longer_offers_is_answered_by_the_default(self) -> None:
        made: list[str] = []
        model = ScriptedProvider([call("param_options"), {"text": "Here it is."}])

        def provider(model_id: str) -> ScriptedProvider:
            made.append(model_id)
            return model

        with patch.dict(os.environ, {"MODEL": "openai:new", "MODELS": "openai:other"}):
            with patch.object(loop, "get_provider", provider), self.assertLogs("agent.loop", "WARNING") as logged:
                async with Rig(loop.answer, tools=Registry([in_the_browser(), *TOOLS])) as rig, rig.browser() as tab:
                    tab.request["model"] = "openai:old"  # sent again with what the browser found
                    turn = await tab.ask("Hello")
                    run = rig.last_run()
        self.assertEqual((made, run.state, turn.text), (["openai:new"], "done", "Here it is."))
        self.assertGreater(len(turn.replies), 1)  # the run took several requests, and there is one line
        [line] = logged.output
        self.assertIn(f"run {run.id} asked for the model 'openai:old', which is not offered: using openai:new", line)

    async def test_who_chose_a_model_reads_once_that_another_one_answers(self) -> None:
        two, one = {"MODEL": "openai:new", "MODELS": "openai:new=New One,openai:other"}, {"MODEL": "openai:new", "MODELS": ""}
        row = ("WARNING", "The model you chose is no longer offered here. New One answers instead.")
        for env, asked, rows in (
            (two, ["openai:old", "openai:old", "openai:older"], [[row], [], [row]]),
            (two, ["openai:other", None, {"id": "openai:old"}], [[], [], []]),
            (one, ["openai:old"], [[]]),
        ):
            turns = [turn for _ in asked for turn in (call("read_data"), {"text": "Here it is."})]
            with patch.dict(os.environ, env):
                resolve = loop.resolve_model
                async with play(turns, tools=[reading(HOLDINGS)]) as (model, rig, tab):
                    with patch.object(loop, "resolve_model", resolve):
                        for one_asked, expected in zip(asked, rows, strict=True):
                            tab.request["model"] = one_asked
                            turn = await tab.ask("Hello")
                            self.assertEqual(turn.rows[: len(expected) + 1], [*expected, ("INFO", "Reading Holdings")])
                            self.assertEqual([step.label for step in rig.last_run().steps], ["Reading Holdings"])
                            self.assertEqual(turn.text, "Here it is.")
                    self.assertNotIn("no longer offered", str([message for made in model.calls for message in made.messages]))

    async def test_an_answer_that_was_cut_off_says_so(self) -> None:
        async with play([{"text": "A long story about", "stop": "limit"}]) as (_, _, tab):
            turn = await tab.ask("Tell me")
            self.assertEqual(turn.text, "A long story about\n\n*The answer was too long for the model and is cut off here.*")
            self.assertEqual(turn.replies[-1].of("copilotPromptSuggestions"), [{"suggestions": [loop.GO_ON]}])


class WhatWasWorkedOut(unittest.IsolatedAsyncioTestCase):
    """What the data engine gave: `GET /v1/runs/<id>/work`."""

    async def test_query_names_the_data_and_leaves_out_the_models_table_names(self) -> None:
        turns = [
            call("read_data"),
            call("query", sql="SELECT name, value FROM t1", save_as="short_october"),
            call("query", sql="SELECT name FROM t1 JOIN short_october USING (name)", save_as="joined_names"),
            call("query", sql="SELECT name FROM t3 JOIN short_october USING (name)"),
            {"text": "Done."},
        ]
        async with play(turns, tools=[reading(HOLDINGS)]) as (_, rig, tab):
            turn = await tab.ask("Compare")
            self.assertTrue(all("result" in entry for entry in rig.last_run().work))
        self.assertEqual(steps(turn)[-2:], ["Calculating with Holdings and an earlier result",
                                           "Calculating with earlier results"])

    async def test_every_query_and_show_with_sql(self) -> None:
        turns = [
            call("read_data"),
            call("query", sql="SELECT SUM(value) AS total FROM t1"),
            call("show", **{"as": "table", "title": "All", "table": "t1"}),
            call("query", sql="SELECT nothing FROM t1"),
            call("show", **{"as": "bar", "title": "By name", "sql": "SELECT name, value FROM t1"}),
            call("show", **{"as": "bar", "title": "Wrong", "sql": "SELECT name, sector FROM t1"}),
            {"text": "That is all."},
        ]
        async with play(turns, tools=[reading(HOLDINGS)]) as (model, rig, tab):
            await tab.ask("How much?")
            run = rig.last_run()
            told = (await tab.call("GET", f"/v1/runs/{run.id}/work")).json()
            record = (await tab.call("GET", f"/v1/runs/{run.id}")).json()
            gone = (await tab.call("GET", "/v1/runs/r_none/work")).json()
            async with rig.browser(user=BOB) as other:
                refused = await other.call("GET", f"/v1/runs/{run.id}/work")
        self.assertEqual((told["ok"], told["run"]), (True, run.id))
        read = [results(model, at)[0] for at in (2, 4, 5, 6)]
        self.assertEqual(told["work"], [
            {"n": 2, "tool": "query", "sql": "SELECT SUM(value) AS total FROM t1", "sources": ["S1"], "result": read[0]},
            {"n": 4, "tool": "query", "sql": "SELECT nothing FROM t1", "sources": [], "error": read[1]},
            {"n": 5, "tool": "show", "sql": "SELECT name, value FROM t1", "sources": ["S1"], "result": read[2]},
            {"n": 6, "tool": "show", "sql": "SELECT name, sector FROM t1", "sources": [], "error": read[3]},
        ])
        self.assertEqual([(step["n"], step["tool"], step["state"]) for step in record["steps"]], [
            (1, "read_data", "done"), (2, "query", "done"), (3, "show", "done"), (4, "query", "failed"), (5, "show", "done"),
            (6, "show", "failed"),
        ])
        self.assertEqual((record["model"], record["typed_numbers"]), ("script", []))
        self.assertEqual((refused.status_code, refused.json()["ok"]), (403, False))
        self.assertEqual((gone["ok"], gone["error"]), (False, "unknown_run"))

    async def test_a_number_from_the_model_s_own_head(self) -> None:
        """Question 21 of full-1 typed 2500000.0, a hundredth of the fund, which no result had stated."""
        rows = [{"name": "Alder", "volume": 20000, "price": 123.45}]
        line = "\nNot from the data: 2500000.0. If it is your own assumption, say so in the answer."
        turns = [
            call("read_data"),
            call("query", sql="SELECT 20000 * price AS value, 2500000.0 * price AS scaled FROM t1 WHERE price > 0.08 * 360 LIMIT 5"),
            call("show", **{"as": "table", "title": "Again", "sql": "SELECT name, price / 2500000.0 AS part FROM t1"}),
            {"text": "It is above 8%, for 20,000 shares worth $2,469,000. The scale is 2,500,000."},
            {"text": "It is above 8%, for 20,000 shares worth $2,469,000."},
        ]
        async with play(turns, tools=[reading(rows)]) as (model, rig, tab):
            turn = await tab.ask("How much?")
            self.assertTrue(results(model, 2)[0].endswith(line), results(model, 2)[0])
            self.assertTrue(results(model, 3)[0].endswith(line), results(model, 3)[0])
            self.assertIn("match no tool result: “2,500,000”. ", said(model))
            self.assertIn("8%, for 20,000 shares worth $2,469,000.", turn.text)
            self.assertEqual(rig.last_run().record()["typed_numbers"], ["2500000.0"])


class TheEngineHasNoClock(unittest.IsolatedAsyncioTestCase):
    """SQLite would give the day of the machine in UTC, which is not the user's in their evening."""

    def test_what_asks_it_for_the_present(self) -> None:
        for sql in (
            "SELECT CURRENT_DATE", "select current_time from t1", "SELECT Current_Timestamp", "SELECT date('now')",
            "SELECT strftime('%Y', 'NOW', '-1 day')", "SELECT * FROM t1 WHERE d > ' now '", "SELECT date()", "SELECT TIME( )",
            "SELECT datetime(/* today */)", "SELECT julianday() - julianday(d) FROM t1", "SELECT unixepoch()",
            "SELECT strftime('%Y-%m-%d')", 'SELECT date("now", \'-7 days\')',
        ):
            with self.subTest(sql=sql):
                self.assertTrue(asks_the_clock(sql))
        for sql in (
            "SELECT now, t1.now, price AS now FROM t1", 'SELECT "now", [now], `now` AS "now" FROM t1', "SELECT date(now) FROM t1",
            "SELECT 'as of now' FROM t1 WHERE note LIKE '%now%' -- date('now')", "SELECT date(d, '+7 days'), datetime(d) FROM t1",
            "SELECT strftime('%Y-%m', d), strftime('%Y', date(d, '+1 day')) FROM t1", "SELECT julianday('2026-10-26') - julianday(d)",
            "SELECT t1.current_date, 'CURRENT_DATE' FROM t1", "SELECT \"date\", time, update_date FROM t1",
        ):
            with self.subTest(sql=sql):
                self.assertFalse(asks_the_clock(sql))

    async def test_the_model_reads_the_day_to_write(self) -> None:
        turns = [
            call("read_data"), call("query", sql="SELECT name FROM t1 WHERE date('now') > '2026-01-01'"),
            call("show", **{"as": "table", "title": "All", "sql": "SELECT name, CURRENT_DATE AS day FROM t1"}),
            call("query", sql="SELECT date('2026-10-27', '+7 days') AS then_, name FROM t1"), {"text": "Done."},
        ]
        late = datetime(2026, 10, 26, 16, 30, tzinfo=UTC)
        with patch.object(memory, "moment", lambda: late):
            async with play(turns, tools=[reading(HOLDINGS)], request={"timezone": "Asia/Tokyo"}) as (model, _, tab):
                await tab.ask("What is new?")
        told = ("The data engine does not know what day it is. Write the day as text, for example date('2026-10-27'): "
                "today is in <now> of the first message.")
        self.assertEqual([results(model, 2), results(model, 3)], [[told], [told]])
        self.assertIn("2026-11-03", results(model, 4)[0])


class Memory(unittest.TestCase):
    @staticmethod
    def talk(*steps: tuple[str, str]) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = [{"role": "user", "content": [{"type": "text", "text": "Go"}]}]
        for number, (name, content) in enumerate(steps):
            messages.append({"role": "assistant", "content": [
                {"type": "reasoning_content", "text": "hm"},
                {"type": "tool_use", "id": f"c{number}", "name": name, "input": {}}]})
            messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": f"c{number}", "content": content}]})
        return messages

    @staticmethod
    def contents(messages: list[dict[str, Any]]) -> list[str]:
        return [block["content"] for message in messages for block in message["content"] if "content" in block]

    def test_old_screen_results_keep_only_the_page(self) -> None:
        look = json.dumps({"ok": True, "page": {"path": "/app"}, "data": "x" * 3000})
        trimmed = memory.Trim()(self.talk(("screen_read", look), ("query", "3 rows"), ("query", "4 rows")))
        self.assertEqual(self.contents(trimmed), ['{"ok":true,"page":{"path":"/app"}}', "3 rows", "4 rows"])
        self.assertEqual(trimmed[1]["content"][0], {"type": "reasoning_content", "text": "hm"})
        # The results of the last two steps stay, and so do small ones: each cut costs the provider's cache.
        recent = self.talk(("screen_read", look), ("query", "3 rows"))
        self.assertEqual(memory.Trim()(self.talk(("screen_read", look), ("query", "3 rows"))), recent)
        small = self.talk(("screen_open", '{"ok":true,"page":{},"data":{}}'), ("a", ""), ("b", ""))
        self.assertIn('"data":{}', self.contents(memory.Trim()(small))[0])

    def test_a_long_conversation_is_cut_once_and_far(self) -> None:
        trim = memory.Trim()
        messages = trim(self.talk(*[("query", f"{n} " + "x" * 5990) for n in range(40)]))
        size = sum(map(len, self.contents(messages)))
        self.assertLess(size, memory.CUT_TO + 6000)
        self.assertEqual(len(self.contents(messages)[-1]), 5993)
        self.assertEqual(trim(json.loads(json.dumps(messages))), messages)

    def test_the_time_of_an_unknown_zone_is_utc(self) -> None:
        for zone in (None, "", "Mars/Base", "../etc", 7):
            self.assertIn("(UTC)", memory.now(zone))

    def test_one_function_says_what_counts_as_now(self) -> None:
        """A caller can put another one in its place from outside the server."""
        self.assertTrue(memory.now("Europe/Paris").startswith(memory.written_time(datetime.now(UTC), "Europe/Paris")))
        with patch.object(memory, "moment", lambda: datetime(2026, 10, 26, 10, tzinfo=UTC)):
            clock, weeks = memory.now("America/New_York").split("\n")
            self.assertEqual(clock, "Monday, 26 October 2026, 06:00 (America/New_York)")
            self.assertTrue(weeks.startswith("This week: Monday, 26 October to Friday, 30 October 2026. Next week: Monday, 2 November to Friday, 6 November 2026."))
            self.assertTrue(memory.now(None).startswith("Monday, 26 October 2026, 10:00 (UTC)\n"))
        self.assertIn("Next week: Monday, 4 January to Friday, 8 January 2027", memory.weeks(date(2027, 1, 3)))

    def test_what_the_page_reported(self) -> None:
        news = [{"name": "tour_ended", "data": {"finished": False, "at_step": 3, "of": 5}},
                {"name": "tour_ended", "data": {"finished": True}}]
        self.assertEqual(
            memory.page_news(news), "The user closed your tour at step 3 of 5.\nThe user went through your tour to its end."
        )

    def test_figures_nobody_verified_are_not_taken_over(self) -> None:
        rows = "| a | b |\n| --- | --- |\n| x | {} |\n| y | {} |\n"
        answer = (
            f"It is $77 *(not verified)*.\nAnd $88.\n\n{rows.format('$11', '$12')}\n*(figures not verified)*\n\n"
            f"{rows.format('$13', '$14 *(not verified)*')}\nThen 15, 16 and 17 *(figures not verified)*\n\n{rows.format('$18', '$19')}"
        )
        messages = [{"role": "human", "content": "Is it $66?"}, {"role": "ai", "content": answer}]
        ctx = SimpleNamespace(request={"messages": messages}, run=SimpleNamespace(human_index=2))
        self.assertEqual(re.findall(r"\d+", memory.verified(ctx)), ["66", "88", "13", "18", "19"])


if __name__ == "__main__":
    unittest.main()
