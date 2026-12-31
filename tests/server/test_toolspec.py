"""What the model is offered at a step, what that costs, and the page's tools on their way."""

from __future__ import annotations

import asyncio
import inspect
import json
import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fake_browser import Rig
from test_loop import steps, tool

from server import memory, prompt, toolspec
from server.config import Config
from server.registry import Registry
from server.talk import TOOLS, screen
from server.tools import TOOLS as WORKSPACE

FILE = Config().screen_tools_file
PLANNED = {"find_data", "read_data", "param_options", "query", "search_text", "show", "plan", "ask_user",
           "workspace_map", "more_tools", "go_to", "use_skill"}
SCREEN = {"screen_read", "screen_open", "screen_point", "screen_tour", "screen_clear", "screen_dismiss",
          "screen_click", "screen_fill"}


class Budget(unittest.TestCase):
    def test_every_part_is_within_its_budget(self) -> None:
        preamble = toolspec.screen_file(FILE).preamble
        lines = toolspec.table(TOOLS, preamble, prompt.system_text(preamble=preamble).replace(preamble, ""))
        costs = {line.part: line.cost for line in lines}
        self.assertEqual([line.part for line in lines if line.over], [])
        self.assertEqual({line.part: line.budget for line in lines}, {
            "core": 1500, "screen": 1100, "build": 600, "library": 250, "outside": 350, "preamble": 250,
            "whole list": 4050, "system text": 1450,
        })
        # Six of the twelve core tools are here; the other six need their share.
        self.assertLess(costs["core"], 880)
        self.assertGreater(costs["screen"], 900)

    def test_the_command_fails_above_a_budget(self) -> None:
        wordy = Registry([tool("pin", None, group="build"), tool("x" * 2100, None, group="build")])
        with patch.object(Registry, "load", lambda _: wordy), patch("builtins.print") as printed:
            self.assertEqual(toolspec.main(), 1)
        self.assertTrue(any("build" in str(line) and "OVER" in str(line) for line in printed.mock_calls))

    def test_the_table_says_what_it_counts_and_what_a_model_reads(self) -> None:
        # The first run with a real model: five tools of 730, a system text of 831, and 3,364 tokens in the prompt.
        five = [one for one in TOOLS if one.name in {"ask_user", "plan", "query", "search_text", "show"}]
        [core, *_, whole, system] = toolspec.table(five, "", "x" * 831 * 4)
        self.assertEqual((core.real, whole.real, system.real), (2 * core.cost, 2 * core.cost, 831))
        # Check the estimate against the measured prompt with the tool sizes it had then. The schemas have grown.
        self.assertAlmostEqual(730 * toolspec.REAL_JSON + system.real + toolspec.CLI_ADDS, 3364, delta=150)
        with patch.object(Registry, "load", lambda _: Registry(TOOLS)), patch("builtins.print") as printed:
            toolspec.main()
        table = "\n".join(str(line.args[0]) for line in printed.mock_calls if line.args)
        self.assertIn("in characters / 4", table)
        self.assertRegex(table, r"part +tools +count +budget +real\n")
        self.assertRegex(table, r"about [\d,]+ tokens over HTTP, [\d,]+ through a CLI")

    def test_the_command_passes_within_the_budget(self) -> None:
        with patch.object(Registry, "load", lambda _: Registry(TOOLS)), patch("builtins.print"):
            self.assertEqual(toolspec.main(), 0)

    def test_a_long_list_of_screen_tools_stops_the_start(self) -> None:
        content = json.loads(FILE.read_text())
        content["tools"][0]["description"] += "More words. " * 60
        with self.assertRaisesRegex(ValueError, "the screen tools cost 1.* of 1100 tokens"):
            screen.tools_of(self.file(json.dumps(content)))
        with self.assertRaises(ValueError):
            self.file("{")

    def test_without_the_file_there_are_no_screen_tools(self) -> None:
        with self.assertLogs("agent.tools", "WARNING"):
            self.assertEqual(screen.tools_of(toolspec.screen_file(Path("/nowhere/tools.json"))), [])

    @staticmethod
    def file(text: str) -> toolspec.ScreenFile:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tools.json"
            path.write_text(text)
            return toolspec.screen_file(path)


class SystemText(unittest.TestCase):
    def test_it_counts_on_planned_tools_only(self) -> None:
        self.assertLessEqual(prompt.tools_named(), PLANNED | SCREEN)

    def test_a_line_goes_when_its_tool_is_not_offered(self) -> None:
        """A model that reads of a tool it does not have looks for it, or calls it."""
        every = prompt.tools_named()
        whole = prompt.system_text(preamble="P").splitlines()
        self.assertEqual({name for name in every if f"`{name}`" in "\n".join(whole)}, every)
        for missing in sorted(every):
            lines = prompt.system_text(offered=every - {missing}, preamble="P").splitlines()
            self.assertEqual(lines, [line for line in whole if f"`{missing}`" not in line], missing)
        self.assertNotRegex(prompt.system_text(offered=()), r"`(?:%s)`" % "|".join(every))

    def test_what_show_draws_stands_above_the_answer(self) -> None:
        """Told that `show` belongs inside its answer, the model wrote the beginning of the answer into its thinking
        right before the call, and invented placeholders for the table."""
        text = prompt.system_text()
        [show] = [one for one in TOOLS if one.name == "show"]
        self.assertIn("Make every call first, `show` too, and write the answer only after the last result", text)
        self.assertIn("it stands above your answer, so call it before you write", text)
        self.assertIn("above the answer", show.description)
        for words in ("at that point", "at this point", "belongs inside"):
            self.assertNotIn(words, text + show.description)

    def test_when_to_ask_which_reading_is_meant(self) -> None:
        text = prompt.system_text()
        [ask] = [one for one in TOOLS if one.name == "ask_user"]
        self.assertIn("do not pick one and do not answer them all: look once to see what there is, then ask with `ask_user`", text)
        self.assertIn("Not when the question, the open dashboard or the chat so far settles it", text)
        self.assertIn("One exception: a single sector, alone or with companies often counted to it. Do not ask", text)
        self.assertTrue(ask.description.startswith("Ask which reading the user means: one short question with 2 to 4 answers"))
        self.assertLess(toolspec.tokens(text), toolspec.SYSTEM_BUDGET)

    def test_who_speaks_in_the_first_message(self) -> None:
        """The blocks the text names are those the first message has."""
        text = prompt.system_text()
        self.assertIn("with its `now`, beside your next call", text)
        named = set(re.findall(r"`([a-z_]+)`", text)) - prompt.tools_named() - {"now"}  # an argument of plan
        self.assertEqual(named, {"question", "skills_the_user_chose", "skills", "earlier_in_this_chat", "loaded"})
        for block in named:
            self.assertIn(f'"{block}"', inspect.getsource(memory))

    def test_names_carry_the_prefix_and_parts_come_with_their_tools(self) -> None:
        text = prompt.system_text(
            offered=(PLANNED | SCREEN) - {"more_tools"}, tool_prefix="mcp__agent__", preamble="A ref from screen_read."
        )
        self.assertIn("`mcp__agent__query`", text)
        self.assertNotIn("more_tools", text)
        self.assertIn("A ref from mcp__agent__screen_read.", text)
        plain = prompt.system_text(offered=PLANNED)
        self.assertIn("`more_tools`", plain)
        self.assertNotIn("user's screen", plain)
        self.assertNotIn("screen_read", plain)
        for one in (text, plain):
            self.assertNotRegex(one, r"\{\{|^\?|\}\}")


    def test_a_sentence_of_the_page_goes_when_its_tool_is_not_offered(self) -> None:
        """With "Act for me" off the model has no screen_click and no screen_fill, and must not read of them."""
        page = toolspec.screen_file(FILE).preamble
        off = prompt.system_text(offered=(PLANNED | SCREEN) - {"screen_click", "screen_fill"}, preamble=page)
        for name in ("screen_click", "screen_fill", "`declined`"):
            self.assertIn(name, page)
            self.assertNotIn(name, off)
        for rest in ("A target is one of: 'widget:<uuid>'; a ref from screen_read such as 'e12';",
                     "Reading, opening pages and pointing need no permission. Passwords, tokens and keys can never be read",
                     "act for them only when they asked you to do it."):
            self.assertIn(rest, off)
        self.assertIn(page, prompt.system_text(offered=PLANNED | SCREEN, preamble=page))
        # When every sentence counts on a tool that is missing, the line for the page goes with them.
        self.assertEqual(prompt.system_text(offered=(), preamble="Use screen_read."), prompt.system_text(offered=()))


class Offers(unittest.IsolatedAsyncioTestCase):
    HELLO = {"protocol": "1.0", "layout": "desktop", "selfcheck": {"ok": True, "failed": []}}

    async def offer(self, hello: dict[str, Any] | None, *, fixed: bool = False, unlocked: tuple[str, ...] = (),
                    **options: bool) -> set[str]:
        """The names on offer for one page and one set of the user's settings."""
        others = [tool("go_to", None, where="browser"), tool("pin", None, group="build", changes=True),
                  tool("call_tool", None, group="outside")]
        found: set[str] = set()

        async def brain(ctx: Any) -> None:
            offer = toolspec.Offer(ctx, fixed=fixed)
            offer.unlocked |= set(unlocked)
            found.update(one.name for one in offer.now())
            ctx.text("ok")

        async with Rig(brain, tools=Registry([*others, *TOOLS])) as rig:
            async with rig.browser(request={"workspace_options": options}) as tab:
                if hello is not None:
                    await tab.hello(**hello)
                await tab.ask("Hi")
        return found

    async def test_screen_tools_need_a_page_that_can_do_them(self) -> None:
        core = {"query", "search_text", "show", "plan", "ask_user", "more_tools"}
        without = core | {"go_to"}
        failed = {"selfcheck": {"ok": False, "failed": ["page.router"]}}
        none, page, old, phone, broken, off, look_only = await asyncio.gather(
            self.offer(None),
            self.offer(self.HELLO),
            self.offer(self.HELLO | {"protocol": "0.9"}),
            self.offer(self.HELLO | {"layout": "narrow"}),
            self.offer(self.HELLO | failed),
            self.offer(self.HELLO, **{"lead-on-screen": False}),
            self.offer(self.HELLO, **{"act-for-me": False}),
        )
        self.assertEqual(none, without)
        self.assertEqual(page, core | SCREEN)
        self.assertEqual(old, without)
        self.assertEqual(phone, without)
        self.assertEqual(broken, without | SCREEN - {"screen_open", "screen_tour"})
        self.assertEqual(off, without)
        self.assertEqual(look_only, core | SCREEN - {"screen_click", "screen_fill"})

    async def test_groups(self) -> None:
        locked, build, both, no_changes, fixed = await asyncio.gather(
            self.offer(None),
            self.offer(None, unlocked=("build",)),
            self.offer(None, unlocked=("build", "outside")),
            self.offer(None, unlocked=("build",), **{"act-for-me": False}),
            self.offer(None, fixed=True),
        )
        self.assertEqual({"pin", "call_tool", "more_tools"} & locked, {"more_tools"})
        self.assertEqual({"pin", "call_tool", "more_tools"} & build, {"pin", "more_tools"})
        self.assertEqual({"pin", "call_tool", "more_tools"} & both, {"pin", "call_tool"})  # nothing left to unlock
        self.assertEqual({"pin", "call_tool", "more_tools"} & no_changes, {"more_tools"})
        self.assertEqual({"pin", "call_tool", "more_tools"} & fixed, {"pin", "call_tool"})


    async def test_a_tool_that_needs_what_the_request_does_not_bring(self) -> None:
        """It is not offered, its group is not unlocked for it, and `more_tools` does not speak of it."""
        servers = replace(tool("call_tool", None, group="outside"), needs=lambda request: bool(request.get("tools")))
        web, save = tool("read_web", None, group="outside"), tool("save_analysis", None, group="library", changes=True)
        look = []

        async def brain(ctx: Any) -> None:
            offer = toolspec.Offer(ctx, fixed=False)
            [more] = [one for one in offer.now() if one.name == "more_tools"]
            usable = [one.name for one in toolspec.usable(ctx, "outside")]
            answer = await ctx.tools.run(ctx, "more_tools", {"group": "outside"})
            offer.unlocked.add("outside")
            look.append((more, usable, answer, {one.name for one in offer.now()}, offer.refusal(servers)))
            ctx.text("ok")

        async def ask(*others: Any, tools: list[Any]) -> tuple[Any, ...]:
            async with Rig(brain, tools=Registry([*others, *TOOLS])) as rig, rig.browser(request={"tools": tools}) as tab:
                await tab.ask("Hi")
            return look.pop()

        more, usable, answer, offered, refusal = await ask(servers, save, tools=[])
        self.assertEqual((usable, answer.ok, "call_tool" in offered), ([], False, False))
        self.assertIn("nothing that call_tool works with", refusal)
        self.assertEqual(more.input_schema["properties"]["group"]["enum"], ["library"])
        self.assertNotIn("outside", more.description)
        self.assertNotIn("switched", answer.text, "no setting of the user would help")

        more, usable, answer, offered, refusal = await ask(servers, save, tools=[{"name": "x"}])
        self.assertEqual((usable, answer.ok, "call_tool" in offered, refusal), (["call_tool"], True, True, None))
        self.assertEqual(more.input_schema["properties"]["group"]["enum"], ["library", "outside"])
        self.assertIn("MCP", more.description)
        self.assertNotIn("web page", more.description, "there is no read_web on this server")

        more, usable, *_ = await ask(servers, web, tools=[])
        self.assertEqual(usable, ["read_web"])
        self.assertIn("web page", more.description)
        self.assertNotIn("MCP", more.description)

    def test_the_tools_say_what_the_model_cannot_guess(self) -> None:
        """Without these words the first real run put a widget on the wrong dashboard, and asked for ids it had."""
        build = {one.name: json.dumps(one.input_schema) + one.description for one in WORKSPACE if one.group == "build"}
        for name in ("pin", "add_widget"):
            self.assertIn("default: the open one", build[name])
            self.assertIn("made if missing", build[name])
        self.assertIn("does not update", build["pin"])
        self.assertIn("live", build["add_widget"])
        for name in ("edit_dashboard", "change_widget"):
            self.assertIn("workspace_map", build[name])


class ScreenTools(unittest.IsolatedAsyncioTestCase):
    async def run_tool(self, name: str, args: dict[str, Any], answer: Any, **limits: Any) -> tuple[Any, list[str]]:
        found = []

        async def brain(ctx: Any) -> None:
            found.append(await ctx.tools.run(ctx, name, args))
            ctx.text("ok")

        async with Rig(brain, tools=Registry(TOOLS), limits=limits) as rig:
            async with rig.browser(screen={name.removeprefix("screen_"): answer}) as tab:
                await tab.hello()
                turn = await tab.ask("Hi")
        return found[0], steps(turn)

    async def test_point_and_tour_refuse_figures_missing_from_data(self) -> None:
        for name, args in (
            ("screen_point", {"target": "Save", "note": "The limit is 8%."}),
            ("screen_tour", {"title": "Limits", "steps": [{"note": "Welcome."}, {"note": "The limit is 8%."}]}),
        ):
            result, rows = await self.run_tool(name, args, {})
            self.assertFalse(result.ok)
            self.assertIn("match no tool result: “8%”", result.text)
            self.assertEqual(rows, [])

    async def test_a_result_is_json_and_never_too_long(self) -> None:
        result, rows = await self.run_tool("screen_read", {}, {"text": 'say "hi" \\ ' * 3000})
        self.assertTrue(result.ok)
        self.assertLessEqual(len(result.text), screen.RESULT_CHARS)
        self.assertGreater(len(result.text), screen.RESULT_CHARS * 0.75)
        read = json.loads(result.text)
        self.assertEqual((read["ok"], read["cut"], read["page"]["path"]), (True, True, "/app/d-1"))
        self.assertEqual(rows, ["Looking at the page"])

    async def test_nothing_is_pressed_or_filled_in_without_the_time_for_it(self) -> None:
        """They may take 90 s, and the answer needs 15 more."""
        click, fill = {"target": "button:Save"}, {"fields": [{"target": "Name", "value": "x"}]}
        for seconds, sent in ((104, False), (110, True)):
            for name, args in (("screen_click", click), ("screen_fill", fill)):
                result, rows = await self.run_tool(name, args, {}, run_seconds=seconds)
                self.assertEqual((result.ok, bool(rows)), (sent, sent), (name, seconds))
                if not sent:
                    told = json.loads(result.text)
                    self.assertEqual(told["error"]["code"], "no_time")
                    self.assertIn("time for this answer is nearly used up", told["error"]["message"])
        result, _ = await self.run_tool("screen_point", {"target": "Save"}, {}, run_seconds=30)
        self.assertTrue(result.ok, "leading asks nobody, so it takes no time")

    async def test_a_no_of_the_user(self) -> None:
        declined = {"ok": False, "error": {"code": "declined", "message": "You said no"}}
        result, rows = await self.run_tool("screen_click", {"target": "button:Delete"}, declined)
        self.assertFalse(result.ok)
        self.assertEqual(json.loads(result.text)["hint"], screen.DECLINED)
        self.assertEqual(rows, ["Pressing Delete", "Pressing Delete: you said no"])
        failed = {"ok": False, "error": {"code": "gone"}}
        _, rows = await self.run_tool("screen_fill", {"fields": [{"target": "Name", "value": "x"}]}, failed)
        self.assertEqual(rows, ["Filling in 1 field", "Filling in 1 field: not done"])

    async def test_waiting_for_the_users_ok_is_shown(self) -> None:
        async def later(_: Any) -> dict[str, Any]:
            await asyncio.sleep(0.2)
            return {"done": True}

        with patch.object(screen, "ASKS_AFTER_SECONDS", 0.05):
            _, rows = await self.run_tool("screen_click", {"target": "@sidebar.connections"}, later)
        self.assertEqual(rows, ["Pressing Connections", "Waiting for the page, or for your answer"])

    async def test_steps_name_things_as_the_user_knows_them(self) -> None:
        cases = [
            ("open", {"page": "connections"}, "Opening Connections"),
            ("open", {"page": "admin.users"}, "Opening Users in Admin"),
            ("open", {"dashboard_id": "d-1", "tab_id": "risk"}, "Opening Fund overview, tab Risk"),
            ("open", {"dashboard_id": "d-1"}, "Opening Fund overview"),
            ("open", {"dashboard_id": "d-7"}, "Opening a dashboard"),
            ("point", {"target": "widget:w-1", "text": "x"}, "Pointing at Net exposure"),
            ("point", {"target": "widget:w-7", "text": "x"}, "Pointing at a widget"),
            ("point", {"target": "e12", "text": "x"}, "Pointing at a control"),
            ("point", {"target": "Add data", "text": "x"}, "Pointing at Add data"),
            ("clear", {}, ""),
        ]
        specs = {spec.command: spec for spec in toolspec.screen_file(FILE).tools.values()}
        labels = []

        async def brain(ctx: Any) -> None:
            labels.extend(screen._label(ctx, specs[command], args) for command, args, _ in cases)
            ctx.text("ok")

        async with Rig(brain) as rig, rig.browser() as tab:
            await tab.ask("Hi")
        self.assertEqual(labels, [label for _, _, label in cases])


if __name__ == "__main__":
    unittest.main()
