"""The round trip through the browser, and the tools that make it."""

import asyncio
import json
import pathlib
import sys
import tempfile
import types
import unittest

from fake_browser import Rig, until

from server.browser import workspace_result
from server.registry import Registry, Result, Tool, ToolError

ROWS = [{"items": [{"content": "[]"}]}]


def source(name):
    return {"data_sources": [{"id": name}]}


def tool(name, run, *, changes=False, properties=None):
    schema = {"type": "object", "properties": properties or {}, "additionalProperties": False}
    return Tool(name, "", schema, "browser", "core", changes, run)


def wrapped(answer):
    return [{"items": [{"content": json.dumps(answer)}]}]


class RoundTrips(unittest.IsolatedAsyncioTestCase):
    async def test_two_tasks_calling_at_once_get_one_response_each(self):
        order = []

        async def answer(arguments):
            name = arguments["data_sources"][0]["id"]
            order.append(name)
            await asyncio.sleep(0.02)
            return [name]

        async def brain(ctx):
            names = [f"w{number}" for number in range(4)]
            calls = [ctx.browser.call("get_widget_data", source(name), f"Reading {name}") for name in names]
            pointed = ctx.screen.send("point", {"target": "widget:w-1"}, 2000)
            *results, shown = await asyncio.gather(*calls, pointed)
            assert shown["ok"]
            ctx.text(" ".join(result[0] for result in results))

        async with Rig(brain) as rig, rig.browser(
            functions={"get_widget_data": answer}, screen={"point": {}}
        ) as browser:
            turn = await browser.ask("Read them")
        self.assertEqual(turn.text, "w0 w1 w2 w3")
        self.assertEqual(order, ["w0", "w1", "w2", "w3"])
        self.assertEqual([len(reply.of("copilotFunctionCall")) for reply in turn.replies], [1, 1, 1, 1, 0])
        for reply in turn.replies[:4]:
            self.assertEqual(reply.names[-1], "copilotFunctionCall")
        # The command waited for the stream after the last call.
        self.assertEqual(len(turn.replies[4].of("screenCommand")), 1)

    async def test_the_eleventh_round_trip_is_refused_without_a_request(self):
        refused = []

        async def read(ctx, number):
            try:
                await ctx.browser.call("get_widget_data", source(str(number)))
            except ToolError as error:
                refused.append((number, error.code))

        async def one_by_one(ctx):
            for number in range(12):
                await read(ctx, number)
            ctx.text("Done.")

        async def all_at_once(ctx):
            await asyncio.gather(*(read(ctx, number) for number in range(12)))
            ctx.text("Done.")

        for brain in (one_by_one, all_at_once):
            refused.clear()
            with self.subTest(brain.__name__):
                async with Rig(brain, limits={"round_trips": 10}) as rig, rig.browser(functions={"get_widget_data": ROWS}) as browser:
                    turn = await browser.ask("Read them")
                self.assertEqual(refused, [(10, "round_trips"), (11, "round_trips")])
                self.assertEqual((len(turn.calls), turn.text), (10, "Done."))

    async def test_a_function_their_app_does_not_know_never_leaves(self):
        async def brain(ctx):
            try:
                await ctx.browser.call("delete_everything", {})
            except ValueError:
                ctx.text("Refused.")

        async with Rig(brain) as rig, rig.browser() as browser:
            turn = await browser.ask("Go")
        self.assertEqual((turn.text, turn.calls), ("Refused.", []))

    async def test_a_change_is_never_sent_twice_after_a_reload(self):
        results = []

        async def add(ctx, args):
            await ctx.browser.call("add_widget_to_dashboard", source("w"), "Adding the widget")
            return Result(True, "Added.")

        async def brain(ctx):
            results.append(await ctx.tools.run(ctx, "add_widget", {}))
            ctx.text("Please check the dashboard.")

        tools = Registry([tool("add_widget", add, changes=True)])
        async with Rig(brain, tools=tools) as rig, rig.browser(functions={"add_widget_to_dashboard": ROWS}) as browser:
            await browser.hello()
            await browser.ask("Add it", cut=lambda name, _: name == "copilotFunctionCall")
            second = await browser.pick_up()
        self.assertFalse(results[0].ok)
        self.assertIn("may or may not have happened", results[0].text)
        self.assertEqual((second.calls, second.text), ([], "Please check the dashboard."))


class Tools(unittest.IsolatedAsyncioTestCase):
    async def run_tool(self, run, args=None, **more):
        """Runs one tool in a run of its own and returns its result, the run and the turn."""
        results = []

        async def brain(ctx):
            results.append(await ctx.tools.run(ctx, "read", args))
            ctx.text("Done.")

        tools = Registry([tool("read", run, properties={"name": {"type": "string"}, "rows": {"type": "integer"}})])
        async with Rig(brain, tools=tools) as rig, rig.browser(**more) as browser:
            turn = await browser.ask("Go")
            return results[0], rig.last_run(), turn

    async def test_a_tool_with_several_steps(self):
        async def read(ctx, args):
            ctx.step("Looking for the widget")
            await ctx.browser.call("get_widget_data", source(args["name"]), f"Reading {args['name']}")
            return Result(True, "12 rows", label="12 rows from Holdings")

        result, run, turn = await self.run_tool(read, {"name": "Holdings"}, functions={"get_widget_data": ROWS})
        self.assertTrue(result.ok)
        rows = ["Looking for the widget", "Reading Holdings", "Writing the answer"]
        self.assertEqual([message for _, message in turn.rows], rows)
        self.assertEqual([step.state for step in run.steps], ["done", "done"])
        last = run.steps[-1].event()
        self.assertEqual((last["tool"], last["where"]), ("read", "browser"))
        self.assertEqual(last["result_preview"], "12 rows from Holdings")
        self.assertEqual(last["args_preview"], '{"name": "Holdings"}')
        self.assertIsInstance(last["ms"], int)

    async def test_wrong_arguments_are_explained_to_the_model_and_not_shown_to_the_user(self):
        async def read(ctx, args):
            raise AssertionError("not reached")

        for args, hint in (({"rows": "ten"}, "`rows`"), ({"column": 1}, "column"), ([], "object")):
            result, run, turn = await self.run_tool(read, args)
            self.assertFalse(result.ok)
            self.assertIn(hint, result.text)
            self.assertEqual(turn.rows, [("INFO", "Writing the answer")])
            self.assertEqual([step.state for step in run.steps], ["failed"])

    async def test_the_record_holds_a_short_look_at_the_arguments_and_no_secret(self):
        async def fill(ctx, args):
            return Result(True, "Filled.", label="Filled the form")

        async def brain(ctx):
            for args in (
                {"title": "Connect\n a source", "why": "w" * 500, "submit": True, "api_key": "sk" "-live-1",
                 "fields": [{"target": "API key", "value": "sk" "-live-2"}], "options": {"password": "sk" "-live-3"}},
                # The model is told what is wrong, in words that quote its arguments.
                {"fields": [{"value": "sk" "-live-4"}]},
                ["sk" "-live-5"],
            ):
                told.append((await ctx.tools.run(ctx, "fill", args)).text)
            ctx.text("Done.")

        told = []
        field = {"type": "object", "required": ["target"]}
        tools = Registry([tool("fill", fill, properties={
            "title": {}, "why": {}, "submit": {}, "api_key": {}, "options": {}, "fields": {"items": field},
        })])
        async with Rig(brain, tools=tools) as rig, rig.browser() as browser:
            await browser.ask("Go")
            run = rig.last_run()
            record = json.dumps([run.events, run.record()], ensure_ascii=False)
        previews = [step.args_preview for step in run.steps]
        self.assertEqual(json.loads(previews[0]), {
            "title": "Connect a source", "why": "w" * 59 + "…", "submit": True, "api_key": "…",
            "fields": "(1 item)", "options": "(1 value)",
        })
        self.assertEqual(previews[1:], ['{"fields": "(1 item)"}', "(not an object)"])
        self.assertEqual([step.label for step in run.steps], ["Filled the form", *["Wrong arguments for fill"] * 2])
        self.assertNotIn("sk" "-live", record)
        self.assertIn("`fields.0`", told[1])

    async def test_a_tool_that_breaks_gives_the_model_a_plain_sentence(self):
        async def read(ctx, args):
            ctx.step("Reading")
            raise RuntimeError("a secret detail")

        with self.assertLogs("agent.tools", "ERROR"):
            result, run, turn = await self.run_tool(read)
        self.assertEqual((result.ok, "secret" in result.text), (False, False))
        self.assertEqual((run.steps[0].state, turn.text), ("failed", "Done."))

    async def test_nothing_goes_on_after_stop(self):
        went_on = []

        async def read(ctx, args):
            try:
                await ctx.browser.call("get_widget_data", source("w"), "Reading")
            finally:
                went_on.append(ctx.run.state)

        async def brain(ctx):
            # As a provider does whose tool calls come from a task of its own.
            outside = asyncio.get_running_loop().create_task(ctx.tools.run(ctx, "read", {}))
            ctx.on_end(lambda: went_on.append(outside))
            await asyncio.sleep(30)

        async def never(_):
            await asyncio.sleep(30)

        async with Rig(brain, tools=Registry([tool("read", read)])) as rig:
            async with rig.browser(functions={"get_widget_data": never}) as browser:
                asking = asyncio.create_task(browser.ask("Go"))
                await until(lambda: browser.run and rig.last_run().pending)
                await browser.event("stop")
                await until(lambda: len(went_on) == 2)
                outside = next(item for item in went_on if isinstance(item, asyncio.Task))
                await until(outside.done)
                self.assertTrue(outside.cancelled())
                asking.cancel()

    def test_only_a_package_that_is_absent_itself_is_skipped(self):
        async def run(ctx, args): ...

        here = sys.modules["pack_here"] = types.ModuleType("pack_here")
        self.addCleanup(sys.modules.pop, "pack_here")
        here.TOOLS = [tool("read", run)]
        with self.assertLogs("agent.tools", "WARNING") as logged:
            registry = Registry.load(["pack_here", "pack_absent", "pack_absent.inner"])
        self.assertEqual([found.name for found in registry], ["read"])
        self.assertEqual([record.args for record in logged.records], [("pack_absent",), ("pack_absent.inner",)])

        with tempfile.TemporaryDirectory() as folder:
            pathlib.Path(folder, "pack_broken.py").write_text("import a_library_that_is_missing\n")
            sys.path.insert(0, folder)
            self.addCleanup(sys.path.remove, folder)
            with self.assertRaisesRegex(ModuleNotFoundError, "a_library_that_is_missing"):
                Registry.load(["pack_broken"])

    def test_two_tools_with_one_name_are_a_mistake(self):
        async def run(ctx, args): ...

        with self.assertRaises(ValueError):
            Registry([tool("read", run), tool("read", run)])


class WorkspaceAnswers(unittest.TestCase):
    """The shapes of Workspace tool responses."""

    def test_the_data_comes_out(self):
        self.assertEqual(workspace_result("t", wrapped({"ok": True, "data": [{"items": [1]}]})), [{"items": [1]}])
        self.assertIsNone(workspace_result("t", wrapped({"ok": True, "message": "Switched tab."})))

    def test_a_failure_is_found_at_every_depth(self):
        cases = {
            "not_found": wrapped({"ok": True, "data": [{"error_type": "not_found", "content": "No such widget"}]}),
            "command_failed": wrapped(
                {"ok": False, "message": "No", "error": {"code": "command_failed", "message": "No such widget"}}
            ),
            "unexpected_error": wrapped({"error_type": "unexpected_error", "content": "No such widget"}),
            "gateway_error": [{"error_type": "gateway_error", "content": "No such widget"}],
            "failed": wrapped({"ok": False, "message": "No such widget"}),
        }
        for code, data in cases.items():
            with self.subTest(code), self.assertRaises(ToolError) as caught:
                workspace_result("t", data)
            self.assertEqual((caught.exception.code, caught.exception.message), (code, "No such widget"))

    def test_an_answer_nobody_can_read(self):
        page, number = [{"items": [{"content": "<html>"}]}], [{"items": [{"content": "3"}]}]
        for data in ([], [None], [{"items": []}], page, number):
            with self.subTest(data), self.assertRaises(ToolError) as caught:
                workspace_result("t", data)
            self.assertEqual(caught.exception.code, "no_result")


class DebugCommands(unittest.IsolatedAsyncioTestCase):
    async def brain(self, ctx):
        ctx.text("The model answers.")

    async def test_tool_runs_one_workspace_tool(self):
        async with Rig(self.brain, debug_commands=True) as rig, rig.browser(
            tools={"get_widget_schema": lambda parameters: {"asked": parameters}}
        ) as browser:
            turn = await browser.ask('/tool get_widget_schema {"widget_id": "w"}')
            self.assertIn('"widget_id": "w"', turn.text)
            self.assertEqual(turn.calls[0]["input_arguments"]["server_id"], "workspace")
            self.assertIn("(failed): Unknown tool nothing", (await browser.ask("/tool nothing")).text)
            self.assertIn("bad_args", (await browser.ask("/tool x {")).text)
            self.assertIn("bad_args", (await browser.ask("/tool")).text)
            self.assertEqual((await browser.ask("/toolbox")).text, "The model answers.")

    async def test_slow_counts(self):
        async with Rig(self.brain, debug_commands=True) as rig, rig.browser() as browser:
            turn = await browser.ask("/slow 0.4")
            self.assertEqual(turn.text, "1 2 \n\nCounted to 2.")
            self.assertIn("bad_args", (await browser.ask("/slow nan")).text)

    async def test_they_are_off_unless_switched_on(self):
        async with Rig(self.brain) as rig, rig.browser() as browser:
            self.assertEqual((await browser.ask("/slow 5")).text, "The model answers.")


if __name__ == "__main__":
    unittest.main()
