"""The guards: a run ends in time and never empty, repeats nothing, and shows the model little of a lot."""

from __future__ import annotations

import asyncio
import json
import unittest
from pathlib import Path
from typing import Any

from test_loop import HOLDINGS, call, in_the_browser, offered, play, reading, results, said, tool

from server import loop
from server.memory import ANSWER_NOW
from server.registry import Result, ToolError
from server.tools import TOOLS as WORKSPACE

RESULTS = Path(__file__).parent / "fixtures" / "results"

PREFIX = "mcp__agent__"


async def quick(ctx: Any, args: dict[str, Any]) -> Result:
    """A tool whose every call is a new one."""
    ctx.step(f"Working on part {args['n']}")
    return Result(True, f"part {args['n']} is done")


def parts(count: int, prefix: str = "") -> list[dict[str, Any]]:
    return [call(f"{prefix}quick", n=n) for n in range(count)]


class Limits(unittest.IsolatedAsyncioTestCase):
    async def test_no_result_in_a_model_call_is_longer_than_6000_characters(self) -> None:
        rows = [{"id": n, "name": f"Fund {n}", "note": "long words " * 8, "value": n * 1.5} for n in range(50_000)]
        turns = [
            call("read_data"),
            call("query", sql="SELECT * FROM t1"),
            call("query", sql="SELECT group_concat(note) AS notes FROM t1 WHERE id < 5000"),
            call("search_text", text="long words"),
            call("show", **{"as": "table", "title": "All", "table": "t1"}),
            {"text": "There are 50,000 of them [S1]."},
        ]
        async with play(turns, tools=[reading(rows)]) as (model, rig, tab):
            turn = await tab.ask("How many?")
            self.assertTrue(turn.text.endswith("/>"), turn.text[-200:])
            self.assertIn("There are 50,000 of them.", rig.last_run().answer.text)
            sizes = [len(text) for at in range(1, len(model.calls)) for text in results(model, at)]
            self.assertEqual(len(sizes), 5)
            self.assertLessEqual(max(sizes), 6000)
            # Nothing is hidden in another block either.
            self.assertLess(len(json.dumps(model.calls[-1].messages)), 30_000)

    async def test_the_cap_holds_whatever_a_tool_gives_and_the_server_adds(self) -> None:
        async def long(ctx: Any, args: dict[str, Any]) -> Result:
            return Result(True, "word " * 5000)

        turns = [call("long"), {"text": "It is $950.\n" + "And more. " * 20, **call("long")}, {"text": "Done."}]
        async with play(turns, tools=[tool("long", long)]) as (model, _, tab):
            await tab.ask("Go")
            self.assertEqual(len(results(model, 1)[0]), 6000)
            second = results(model, 2)[0]
            self.assertEqual(len(second), 6000)
            self.assertTrue(second.startswith("The same call as before"))
            self.assertIn("The server held back your answer", second)

    async def test_thirty_calls_end_in_a_forced_answer(self) -> None:
        turns = parts(21) + [{"text": "This is what I have.", **call("quick", n=99)}] + parts(8)
        async with play(turns, tools=[tool("quick", quick)]) as (model, rig, tab):
            turn = await tab.ask("Do it all")
            run = rig.last_run()
            self.assertEqual((run.state, run.usage["model_calls"]), ("done", 22))
            self.assertEqual(turn.text, "This is what I have.")
            self.assertEqual(offered(model, 21), set())
            self.assertIn("quick", offered(model, 20))
            self.assertIn(ANSWER_NOW, said(model, 21))
            self.assertNotIn(ANSWER_NOW, said(model, 20))
            self.assertEqual(len([step for step in run.steps if step.tool == "quick"]), 21)

    async def test_a_forced_answer_that_stays_empty_is_written_by_the_server(self) -> None:
        silent = {**call("quick", n=99), "no_tools": {"text": ""}}
        plan = call("plan", steps=[{"text": "Collect", "state": "done"}, {"text": "Compare"}])
        turns = [plan, call("read_data"), *parts(19), silent, silent, silent]
        async with play(turns, tools=[tool("quick", quick), reading(HOLDINGS)]) as (_, rig, tab):
            turn = await tab.ask("Do it all")
            run = rig.last_run()
            self.assertEqual((run.state, run.usage["model_calls"]), ("done", 23))
            self.assertTrue(run.answer.text.startswith("I have to stop here, because this took too many steps."))
            self.assertIn("- **At hand:** Holdings (3 rows)\n- **Still open:** Compare", run.answer.text)
            self.assertEqual(turn.replies[-1].of("copilotPromptSuggestions"), [{"suggestions": [loop.GO_ON]}])
            self.assertEqual([item["state"] for item in run.plan], ["done", "todo"], "it says itself what is still open")

    async def test_an_empty_end_gets_one_reminder(self) -> None:
        async with play([{"text": ""}, {"text": "Here you are."}]) as (model, _, tab):
            self.assertEqual((await tab.ask("Well?")).text, "Here you are.")
            self.assertEqual(said(model), loop.WRITE_IT)
        async with play([{"text": ""}, {"text": " \n"}]) as (_, rig, tab):
            self.assertIn("I have to stop here", (await tab.ask("Well?")).text)
            self.assertEqual(rig.last_run().state, "done")

    async def test_when_the_time_is_up_the_server_writes_the_ending(self) -> None:
        turns = [{"text": ["Tech is first.\nThen", " more"], "chunk_ms": 20_000}]
        async with play(turns, limits={"run_seconds": 0.5}) as (_, rig, tab):
            turn = await asyncio.wait_for(tab.ask("What do we hold?"), 5)
            self.assertEqual(rig.last_run().state, "done")
            self.assertEqual(
                turn.text,
                "Tech is first.\nThen\n\nI have to stop here, because the time for one question is used up.",
            )

    async def test_little_time_forces_the_answer(self) -> None:
        turns = [{"text": "In short: yes.", **call("quick", n=1)}]
        async with play(turns, tools=[tool("quick", quick)], limits={"run_seconds": 50}) as (model, _, tab):
            self.assertEqual((await tab.ask("Well?")).text, "In short: yes.")
            self.assertEqual(offered(model), set())


class Repeats(unittest.IsolatedAsyncioTestCase):
    async def test_the_second_call_gets_the_kept_result_and_the_third_is_refused(self) -> None:
        same = call("param_options", q="day", n=1)
        turned = {"calls": [{"name": "param_options", "args": '{"n": 1, "q": "day"}'}]}  # the same, in another order
        turns = [same, turned, same, call("param_options", q="day", n=2), {"text": "Done."}]
        asked = []

        def options(args: dict[str, Any]) -> list[str]:
            asked.append(args)
            return ["2026-12-28"]

        functions = {"get_params_options": options}
        async with play(turns, tools=[in_the_browser()], functions=functions) as (model, _, tab):
            await tab.ask("Which days?")
            self.assertEqual(results(model, 1), ['["2026-12-28"]'])
            self.assertTrue(results(model, 2)[0].startswith("The same call as before"))
            self.assertTrue(results(model, 2)[0].endswith('["2026-12-28"]'))
            self.assertIn("twice already", results(model, 3)[0])
            self.assertEqual(asked, [{"q": "day", "n": 1}, {"q": "day", "n": 2}])

    async def test_two_equal_calls_at_once_run_once(self) -> None:
        ran = []

        async def slow(ctx: Any, args: dict[str, Any]) -> Result:
            ran.append(1)
            await asyncio.sleep(0.05)
            return Result(True, "slow and done")

        both = {"calls": [{"name": "slow"}, {"name": "slow"}]}
        async with play([both, {"text": "Done."}], tools=[tool("slow", slow, where="browser")]) as (model, _, tab):
            await tab.ask("Go")
            self.assertEqual(len(ran), 1)
            self.assertTrue(all(text.endswith("slow and done") for text in results(model)))

    async def test_a_failed_call_may_be_tried_once_more(self) -> None:
        ran = []

        async def shaky(ctx: Any, args: dict[str, Any]) -> Result:
            ran.append(1)
            raise ValueError("not for the model")

        turns = [call("shaky")] * 3 + [{"text": "I could not do it."}]
        async with play(turns, tools=[tool("shaky", shaky)]) as (model, _, tab):
            with self.assertLogs("agent.tools", "ERROR"):
                await tab.ask("Go")
            self.assertEqual(len(ran), 2)
            self.assertNotIn("not for the model", str(model.calls[-1].messages))
            self.assertIn("twice already", results(model, 3)[0])

    async def test_the_same_query_after_new_data_runs_again(self) -> None:
        count = call("query", sql="SELECT COUNT(*) AS n FROM t1")
        rows = [[{"a": 1}], [{"a": 1}, {"a": 2}]]
        reads = [reading(rows[0]), reading(rows[1])]

        async def read(ctx: Any, args: dict[str, Any]) -> Result:
            return await reads[args["n"]].run(ctx, args)

        turns = [call("read_data", n=0), count, call("read_data", n=1), count, count, {"text": "Two."}]
        async with play(turns, tools=[tool("read_data", read, where="browser")]) as (model, _, tab):
            await tab.ask("How many?")
            self.assertRegex(results(model, 2)[0], r"\n1$")
            self.assertRegex(results(model, 4)[0], r"\n2$")
            self.assertTrue(results(model, 5)[0].startswith("The same call as before"))

    async def test_after_a_result_that_says_it_changed_something_every_read_is_new(self) -> None:
        """`call_tool` is not marked as a tool that changes, because most of its calls only look."""
        ran = []

        async def read(ctx: Any, args: dict[str, Any]) -> Result:
            ran.append("read")
            return Result(True, f"state {len(ran)}")

        async def outside(ctx: Any, args: dict[str, Any]) -> Result:
            ran.append(args["what"])
            if args["what"] == "break":
                raise ToolError("outcome_unknown", "It may or may not have happened. Look first.", changed=True)
            return Result(True, "done", changed=args["what"] == "change")

        look = call("look_up")
        both = [tool("look_up", read, where="browser"), tool("call_tool", outside, where="browser")]
        for what, anew in (("look", False), ("change", True), ("break", True)):
            ran.clear()
            async with play([look, call("call_tool", what=what), look, {"text": "Done."}], tools=both) as (model, _, tab):
                await tab.ask("Go")
                self.assertEqual(ran, ["read", what, "read"] if anew else ["read", what])
                self.assertEqual(results(model, 3)[0].startswith("The same call as before"), not anew)

    async def test_a_search_that_waits_for_the_browser_holds_no_other_tool_up(self) -> None:
        """Without a catalog in the request `find_data` asks their app for the list, and a hidden tab answers late."""
        listed, order = asyncio.Event(), []
        recorded = json.loads((RESULTS / "workspace" / "list_available_widgets--all.json").read_text())

        async def their(arguments: Any) -> Any:
            order.append(arguments["tool_name"])
            await asyncio.wait_for(listed.wait(), 10)
            return recorded["data"]

        async def fast(ctx: Any, args: dict[str, Any]) -> Result:
            while not order:
                await asyncio.sleep(0.01)
            order.append("quick")
            listed.set()
            return Result(True, "ok")

        [find_data] = [one for one in WORKSPACE if one.name == "find_data"]
        theirs = {"server_id": "workspace", "name": "list_available_widgets", "tool_name": "list_available_widgets",
                  "description": "", "url": "", "input_schema": {"type": "object", "properties": {}}}
        turns = [
            {"calls": [{"name": "find_data", "args": {"query": "company"}}, {"name": "find_data", "args": {"query": "city"}},
                       {"name": "quick", "args": {}}]},
            {"text": "Done."},
        ]
        browser = {"request": {"tools": [theirs], "widgets": {}}, "functions": {"execute_agent_tool": their}}
        async with play(turns, tools=[find_data, tool("quick", fast)], **browser) as (model, _, tab):
            await tab.ask("Which companies are there?")
            self.assertEqual(order, ["list_available_widgets", "quick"], "and two searches ask for the list once")
            for text in results(model)[:2]:
                self.assertIn("- Reference backend/", text)

    async def test_every_look_at_the_page_is_a_new_look(self) -> None:
        """The page changes by itself: a widget that was loading a second ago holds its rows now."""
        look = call("screen_read", detail="full")
        screen = {"read": lambda _: {"text": next(looks)}}
        twice = {"calls": look["calls"] * 2}
        turns = [look, look, twice, {"text": "It is 412.5 in all."}]
        for fixed, prefix in ((False, ""), (True, PREFIX)):
            looks = iter(["loading", "still loading", "412.5 in all", "the same"])
            named = [turn | {"calls": [one | {"name": prefix + one["name"]} for one in turn["calls"]]} for turn in turns[:3]]
            async with play([*named, turns[3]], screen=screen, fixed=fixed) as (model, _, tab):
                await tab.hello()
                self.assertEqual((await tab.ask("Is it there?")).text, "It is 412.5 in all.")
                seen = [json.loads(text)["data"]["text"] for at in (1, 2, 3) for text in results(model, at)]
                self.assertEqual(seen, ["loading", "still loading", "412.5 in all", "the same"])

    async def test_the_same_command_after_a_move_is_a_new_command(self) -> None:
        here, there = call("screen_open", page="apps"), call("screen_open", page="connections")
        async with play([here, here, there, here, {"text": "Done."}], screen={"open": {}}) as (model, _, tab):
            await tab.hello()
            await tab.ask("Show me both")
            self.assertTrue(results(model, 2)[0].startswith("The same call as before"))
            self.assertEqual([one["args"]["page"] for one in tab.commands], ["apps", "connections", "apps"])

    async def test_a_no_is_final_for_that_deed(self) -> None:
        declined = {"ok": False, "error": {"code": "declined", "message": "The user said no."}}
        press, again = (call("screen_click", target="button:Delete", why=why) for why in ("To tidy up", "You asked for it"))
        silent, other = call("screen_click", target="button:Delete"), call("screen_click", target="button:Rename", why="To tidy up")
        turns = [press, press, again, silent, other, {"text": "I leave it."}]
        async with play(turns, screen={"click": declined}) as (model, _, tab):
            await tab.hello()
            await tab.ask("Delete it")
            self.assertIn("Do not try this deed again", results(model, 1)[0])
            for at in (2, 3, 4):  # other words for the same deed are the same deed
                self.assertIn("said no to exactly this", results(model, at)[0])
            self.assertEqual([one["args"]["target"] for one in tab.commands], ["button:Delete", "button:Rename"])


class Screen(unittest.IsolatedAsyncioTestCase):
    async def test_screen_tools_come_with_hello_and_go_with_no_page(self) -> None:
        turns = [call("screen_open", page="connections"), call("query", sql="SELECT 1 AS one"), {"text": "Done."}]
        go_to = tool("go_to", None, where="browser")
        async with play(turns, tools=[go_to], limits={"screen_grace": -7.9}) as (model, _, tab):
            await tab.ask("Open the connections")
            self.assertFalse([name for name in offered(model, 0) if name.startswith("screen_")])
            self.assertNotIn("The user's screen", model.calls[0].system)
            self.assertIn("The page does not take this now", results(model, 1)[0])
            self.assertIn("go_to", offered(model, 0))

            await tab.hello()
            await tab.ask("Now open them")
            self.assertIn("screen_open", offered(model, 3))
            self.assertNotIn("go_to", offered(model, 3))
            self.assertIn("The user's screen", model.calls[3].system)
            self.assertIn('"code":"no_page"', results(model, 4)[0])
            self.assertFalse([name for name in offered(model, 4) if name.startswith("screen_")])
            self.assertIn("go_to", offered(model, 4))

    async def test_a_page_that_comes_later_waits_for_the_next_question(self) -> None:
        async def appear(ctx: Any, args: dict[str, Any]) -> Result:
            await tabs[0].hello()
            return Result(True, "here")

        tabs: list[Any] = []
        async with play([call("appear"), {"text": "Hi."}], tools=[tool("appear", appear)]) as (model, _, tab):
            tabs.append(tab)
            await tab.ask("Hi")
            self.assertFalse([name for name in offered(model, 1) if name.startswith("screen_")])
            await tab.ask("Hi")
            self.assertIn("screen_open", offered(model, 2))

    async def test_the_model_hears_once_what_the_page_cannot_do(self) -> None:
        async with play([{"text": "Hi."}]) as (model, _, tab):
            await tab.hello(selfcheck={"ok": False, "failed": ["page.router"]})
            await tab.ask("Hi")
            self.assertIn("These functions of the page do not work now: page.router.", said(model))


class FixedTools(unittest.IsolatedAsyncioTestCase):
    """A provider that takes its list once and calls tools by itself: the guards act through the results."""

    async def test_two_calls_at_once_one_here_and_one_in_the_browser(self) -> None:
        both = {"calls": [{"name": f"{PREFIX}quick", "args": {"n": 1}}, {"name": f"{PREFIX}param_options", "args": {"q": 1}},
                          {"name": f"{PREFIX}param_options", "args": {"q": 2}}]}
        functions = {"get_params_options": lambda args: [args["q"]]}
        tools = [tool("quick", quick), in_the_browser(), tool("pin", quick, group="build")]
        async with play([both, {"text": "Done."}], tools=tools, functions=functions, fixed=True) as (model, _, tab):
            turn = await tab.ask("Go")
            self.assertEqual(results(model), ["part 1 is done", "[1]", "[2]"])
            self.assertEqual([len(reply.of("copilotFunctionCall")) for reply in turn.replies], [1, 1, 0])
            self.assertEqual(turn.text, "Done.")
            self.assertIn("pin", offered(model))
            self.assertNotIn("more_tools", offered(model))
            self.assertIn(f"`{PREFIX}query`", model.calls[0].system)
            self.assertNotIn("more_tools", model.calls[0].system)

    async def test_calls_after_the_limit_are_refused_and_the_server_ends_it(self) -> None:
        async with play(parts(30, PREFIX), tools=[tool("quick", quick)], fixed=True) as (model, rig, tab):
            await tab.ask("Do it all")
            run = rig.last_run()
            self.assertEqual(results(model, 21), ["part 20 is done"])
            self.assertEqual(results(model, 22), [loop.LIMIT])
            self.assertEqual((run.state, run.usage["model_calls"]), ("done", 24))
            self.assertEqual(len(model.calls), 23)
            self.assertTrue(run.answer.text.startswith("I have to stop here, because this took too many steps."))
            self.assertIn("Working on part 20", run.answer.text)

    async def test_a_screen_call_after_no_page_is_refused(self) -> None:
        turns = [call(f"{PREFIX}screen_open", page="connections"), call(f"{PREFIX}screen_open", page="apps"), {"text": "Done."}]
        async with play(turns, fixed=True, limits={"screen_grace": -7.9}) as (model, _, tab):
            await tab.hello()
            await tab.ask("Open them")
            self.assertIn('"code":"no_page"', results(model, 1)[0])
            self.assertIn("The page does not take this now", results(model, 2)[0])
            self.assertEqual(len(tab.commands), 1)


if __name__ == "__main__":
    unittest.main()
