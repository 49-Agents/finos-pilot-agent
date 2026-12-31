"""The run engine, driven through a real socket by a browser that behaves like theirs."""

import asyncio
import json
import logging
import sys
import threading
import time
import types
import unittest
import weakref
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest import mock

import httpx
from fake_browser import BOB, Rig, until

from server import wire
from server.app import create_app
from server.config import Config, ConfigError, Limits
from server.registry import Registry
from server.runs import Chat, Run, Stream, pill_label
from server.screen_channel import Desk

HOLDINGS = [{"items": [{"content": '[{"company":"Alder Capital","quantity":1200}]'}]}]
SOURCES = [{"widget_uuid": "w-1", "origin": "Demo", "id": "holdings", "input_args": {}}]
SOURCE = {
    "sid": "S1",
    "kind": "widget",
    "name": "Holdings",
    "origin": "Demo",
    "widget_id": "holdings",
    "widget_uuid": "w-1",
    "dashboard_id": "d-1",
    "tab_id": "risk",
    "input_args": {"date": "2026-12-28"},
}


async def read_holdings(ctx, label="Reading Holdings"):
    return await ctx.browser.call("get_widget_data", {"data_sources": SOURCES}, label)


def rows_of(turn):
    """The rows of a turn, without the one that only says that the answer begins."""
    return [row for row in turn.rows if row != ("INFO", "Writing the answer")]


def count_to(number):
    return "".join(f"{n} " for n in range(1, number + 1))


class Clock:
    def __init__(self):
        self.now = 0
        self.during_sleep = None

    async def sleep(self, seconds):
        if self.during_sleep:
            act, self.during_sleep = self.during_sleep, None
            self.now += seconds / 2
            act()
        else:
            self.now += seconds

    def stream(self):
        return Stream(clock=lambda: self.now, sleep=self.sleep)


class Pace(unittest.IsolatedAsyncioTestCase):
    body = {"messages": [{"role": "human", "content": "Go"}]}

    def open_run(self, live=True, seconds=2):
        self.clock = Clock()
        limits = Limits(pace_seconds=seconds)
        self.desk = Desk(limits)
        if live is not None:
            self.desk._keep("me", "here", {"live_text": live})
        chat = Chat("me", "here", limits, lambda: self.desk.knows("me"))
        self.run = Run(chat, wire.Question(0, 1, "Go"), self.body, limits, self.desk.shows_text)
        self.stream = self.clock.stream()
        self.run._open(self.stream)
        return self.stream

    async def times(self, sizes, **options):
        stream = self.open_run(**options)
        for size in sizes:
            self.run.show(wire.text("x" * size))
        self.run.end("done", "answered")
        return [round(self.clock.now, 5) async for data in stream.read(15) if data.startswith(b"event: copilotMessageChunk")]

    async def test_a_block_shares_the_time_left_and_a_table_counts_as_one_long_sentence(self):
        for count, gap in ((3, .2), (20, .1), (40, .05)):
            self.assertEqual(await self.times([100] * count), [round(i * gap, 5) for i in range(count)])
        self.assertEqual(await self.times([1500, 10]), [0, .4])

    async def test_the_deadline_holds_when_more_comes_while_a_piece_waits(self):
        stream = self.open_run()
        written = []

        def block(sizes):
            for size in sizes:
                for event in (wire.text("x" * size), wire.row("Reading")):
                    stream.write(event)
                    written.append((self.clock.now, event.encode()))

        def more():
            block([1, 12, 200, 500] * 5)
            self.run.end("done", "answered")

        block([175, 80, 200, 1, 900, 65, 30])
        self.clock.during_sleep = more
        received = [(self.clock.now, data) async for data in stream.read(15) if not data.startswith(b"event: screenState")]
        self.assertGreater(written[-1][0], 0)
        for (start, event), (end, data) in zip(written, received, strict=True):
            self.assertEqual(event, data)
            self.assertLessEqual(end - start, 2)

    async def test_rows_and_sources_follow_their_text_and_slow_text_leaves_as_it_comes(self):
        stream = self.open_run()
        events = [wire.text("a" * 100), wire.text("b" * 50), wire.row("Reading"), wire.citations([SOURCE])]
        for event in events:
            stream.write(event)
        reader = stream.read(15)
        await anext(reader)  # run state
        for event, when in zip(events, [0, .2, .2, .2], strict=True):
            self.assertEqual(await anext(reader), event.encode())
            self.assertAlmostEqual(self.clock.now, when)
        for when in (.26, .32, .38):
            self.clock.now = when
            stream.write(wire.text("slow"))
            self.assertEqual(await anext(reader), wire.text("slow").encode())
            self.assertEqual(self.clock.now, when)
        self.run.end("done", "answered")

    async def test_stop_withdraws_waiting_text_and_citations_and_keeps_a_reply(self):
        for sent in (False, True):
            stream = self.open_run()
            reader = stream.read(15)
            stream.write(wire.text("first"))
            stream.write(wire.text("second"))
            stream.write(wire.citations([SOURCE]))
            stream.write(wire.screen_state(self.run.id, "cites", []))
            stream.write(wire.row("Checking"))
            await anext(reader)
            if sent:
                self.assertEqual(await anext(reader), wire.text("first").encode())
                self.clock.during_sleep = lambda: self.run.end("stopped", "user")
            else:
                self.run.end("stopped", "user")
            rest = [data async for data in reader]
            self.assertEqual(rest[0], wire.row("Checking").encode())
            self.assertIn(b'"state":"stopped"', rest[1])
            self.assertEqual(rest[2:], [] if sent else [wire.text("Stopped.").encode()])

    async def test_replay_is_immediate_and_new_text_follows_the_last_piece(self):
        self.open_run().left(whole=False)
        self.run.show(wire.row("Looking"))
        for _ in range(3):
            self.run.show(wire.text("x" * 100))
            self.run.show(wire.citations([SOURCE]))
        again = self.clock.stream()
        self.run.join(again, self.body, resumed=True)
        self.run.show(wire.text("new"))
        self.run.end("done", "answered")
        times = [self.clock.now async for data in again.read(15) if b'"delta"' in data]
        self.assertEqual(times, [0, 0, 0, .2])

    async def test_a_takeover_drains_the_old_stream_before_moved(self):
        old = self.open_run()
        new = self.clock.stream()
        for word in ("first", "second", "third"):
            self.run.show(wire.text(word))
        self.clock.during_sleep = lambda: self.run.join(new, self.body, resumed=True)
        sent = [(self.clock.now, data) async for data in old.read(15)]
        self.assertEqual([data for _, data in sent[-3:-1]], [wire.text("second").encode(), wire.text("third").encode()])
        self.assertEqual([round(t, 2) for t, _ in sent[-3:]], [.05, .05, .05])
        moved = json.loads(sent[-1][1].split(b"data: ")[1])
        self.assertEqual(moved["kind"], "run")
        self.run.end("done", "answered")
        again = [json.loads(data.split(b"data: ")[1]) async for data in new.read(15)]
        self.assertEqual(moved["data"], again[0]["data"] | {"moved": True})
        self.assertNotIn("moved", again[0]["data"])

    async def test_the_ended_state_follows_the_last_cites_on_the_original_stream_and_a_replay(self):
        first = self.open_run()
        self.run.show(wire.text("Here."))
        self.run.show(wire.citations([SOURCE]))
        self.run.end("done", "answered")
        again = self.clock.stream()
        self.run.join(again, self.body, resumed=True)
        for stream in (first, again):
            states = [json.loads(data.split(b"data: ")[1]) async for data in stream.read(15) if b"screenState" in data]
            self.assertEqual([state["kind"] for state in states[-2:]], ["cites", "run"])
            self.assertEqual(states[-1]["data"]["state"], "done")
            self.assertNotIn("moved", states[-1]["data"])

    async def test_only_a_page_showing_live_text_gets_the_pace(self):
        for options in ({"live": None}, {"live": False}, {"seconds": 0}):
            self.assertEqual(await self.times([100, 100], **options), [0, 0])
        stream = self.open_run()
        reader = stream.read(15)
        await anext(reader)
        for _ in range(2):
            stream.write(wire.text("a"))
        await anext(reader)
        self.desk._keep("me", "here", {"live_text": False})
        await anext(reader)
        self.assertEqual(self.clock.now, 0)
        stream.left(whole=False)
        self.assertEqual([data async for data in reader], [])
        self.assertIsNone(self.run.stream)
        self.run.end("stopped", "user")

    def test_the_setting(self):
        self.assertEqual((Config.from_env({}).limits.pace_seconds, Limits().pace_seconds), (2, 0))
        for value in ("0", "0.25", "5"):
            self.assertEqual(Config.from_env({"PACE_SECONDS": value}).limits.pace_seconds, float(value))
        for value in ("-1", "6", "fast", "nan"):
            with self.assertRaisesRegex(ConfigError, "PACE_SECONDS"):
                Config.from_env({"PACE_SECONDS": value})


class Plan(unittest.IsolatedAsyncioTestCase):
    async def test_now_advances_the_pill_and_says_which_step_once(self):
        steps = [{"text": word} for word in ("Read", "Check", "Compare", "Rank", "Draw", "Explain")]
        steps[3]["state"] = "doing"

        async def brain(ctx):
            await ctx.tools.run(ctx, "plan", {"steps": steps})
            for _ in range(2):
                await ctx.tools.run(ctx, "plan", {"now": 3})
            ctx.text("Done.")

        async with Rig(brain, tools=Registry.load(["server.talk"])) as rig, rig.browser() as tab:
            turn = await tab.ask("Go")
            plans = [event["data"]["items"] for event in rig.last_run().events if event["type"] == "plan"]
        self.assertEqual([item["state"] for item in plans[1]], ["done", "done", "doing", "todo", "todo", "todo"])
        self.assertEqual(plans[0][3]["state"], "doing")
        self.assertEqual(rows_of(turn), [("INFO", "Plan: 6 steps"), ("INFO", "Step 3 of 6: Compare")])
        self.assertEqual([(p["step"], p["of"], p["label"]) for p in turn.told("run")[1:3]],
                         [(1, 6, "Thinking"), (3, 6, "Thinking")])

    async def test_now_refuses_a_missing_or_short_plan(self):
        errors = []

        async def brain(ctx):
            for args in ({}, {"now": 1}, {"steps": [{"text": "One"}, {"text": "Two"}], "now": 3}):
                errors.append((await ctx.tools.run(ctx, "plan", args)).text)
            steps = [{"text": "One", "state": "skipped"}, {"text": "Two"}, {"text": "Three", "state": "skipped"}]
            await ctx.tools.run(ctx, "plan", {"steps": steps, "now": 2})
            ctx.text("Done.")

        async with Rig(brain, tools=Registry.load(["server.talk"])) as rig, rig.browser() as tab:
            turn = await tab.ask("Go")
        self.assertEqual(errors, ["Give `steps` or `now`.", "There is no plan yet: give `steps`.", "The plan has 2 steps."])
        self.assertEqual(rows_of(turn), [("INFO", "Step 2 of 3: Two")])
        self.assertEqual(turn.told("run")[-2]["step"], 2)
        self.assertEqual(rig.last_run().plan[0]["state"], "skipped")

    async def test_the_label_lasts_while_running_or_for_two_seconds_from_the_start(self):
        limits = Limits()
        chat = Chat("me", "here", limits, lambda: True)
        run = Run(chat, wire.Question(0, 1, "Go"), Pace.body, limits)
        stream = Stream()
        run._open(stream)
        with mock.patch("server.runs.time") as clock:
            run._loop = mock.Mock()
            reading = run.start_step("Reading", "read_data", "server")
            clock.monotonic.return_value = reading.began + 5
            run.start_step("Plan: 6 steps", "plan", "server")
            run.finish_step(reading, True)
            quick = run.start_step("Calculating", "query", "server")
            clock.monotonic.return_value = quick.began
            run.finish_step(quick, True)
            delay, wake = run._loop.call_later.call_args.args
            self.assertEqual(delay, 2)
            clock.monotonic.return_value += 1
            run.start_step("Step 3 of 6", "plan", "server")
            clock.monotonic.return_value += 1
            wake()
        run.end("done", "answered")
        labels = [json.loads(data.split(b"data: ")[1])["data"]["label"] async for data in stream.read(15) if b"screenState" in data]
        self.assertEqual(labels, ["Thinking", "Reading", "Reading", "Thinking", "Calculating", "Calculating",
                                  "Thinking", "Done"])


class TheFirstRow(unittest.IsolatedAsyncioTestCase):
    """agent-server.md, section 3a, rule 14: a chat that shows nothing yet gets one row that something is done."""

    SECONDS = 0.15
    THINKING, WRITING = ("INFO", "Thinking"), ("INFO", "Writing the answer")

    async def rows(self, *first, wait=SECONDS * 3, seconds=SECONDS, hello=None, **browser):
        """The rows of an answer that does `first`, thinks for `wait` seconds and then writes."""
        async def brain(ctx):
            for deed in first:
                deed(ctx)
            await asyncio.sleep(wait)
            ctx.text("Done.")

        async with Rig(brain, limits={"first_row_seconds": seconds}) as rig, rig.browser(**browser) as tab:
            if hello is not None:
                await tab.hello(**hello)
            turn = await tab.ask("Go")
            self.assertTrue(turn.text.endswith("Done."), turn.text)
            return turn.rows, rig.last_run()

    async def test_it_comes_when_nothing_was_shown_in_time(self):
        rows, run = await self.rows()
        self.assertEqual(rows, [self.THINKING, self.WRITING])
        self.assertEqual(run.steps, [])  # a row and no step: nothing was done yet
        # A page that shows the text itself changes nothing: the user still looks at the chat.
        rows, _ = await self.rows(hello={"live_text": True})
        self.assertEqual(rows, [self.THINKING, self.WRITING])

    async def test_it_does_not_come_when_something_was_shown_or_nobody_wants_rows(self):
        shown = {
            "row": lambda ctx: ctx.step("Reading"),
            "artifact": lambda ctx: ctx.artifact({"type": "html", "name": "All", "content": "<p>"}, kind="chart", how="html"),
        }
        rows, _ = await self.rows(shown["row"])
        self.assertEqual(rows, [("INFO", "Reading"), self.WRITING])
        rows, _ = await self.rows(shown["artifact"], hello={"live_text": True})
        self.assertNotIn(self.THINKING, rows)
        rows, _ = await self.rows(wait=0)
        self.assertEqual(rows, [self.WRITING])
        rows, _ = await self.rows(seconds=0)
        self.assertEqual(rows, [self.WRITING])
        rows, _ = await self.rows(request={"workspace_options": {"show-steps": False}})
        self.assertEqual(rows, [])

    async def test_a_step_without_a_row_is_nothing_shown(self):
        rows, _ = await self.rows(lambda ctx: ctx.step("Checking", row=False))
        self.assertEqual(rows, [self.THINKING, self.WRITING])

    async def test_it_comes_once_and_not_after_a_call_to_the_browser(self):
        async def brain(ctx):
            await ctx.browser.call("get_widget_data", {"data_sources": SOURCES}, "")
            await asyncio.sleep(self.SECONDS * 2)
            ctx.text("Done.")

        async def slow(_):
            await asyncio.sleep(self.SECONDS * 2)
            return HOLDINGS

        async with Rig(brain, limits={"first_row_seconds": self.SECONDS}) as rig:
            async with rig.browser(functions={"get_widget_data": slow}) as tab:
                self.assertNotIn(self.THINKING, (await tab.ask("Go")).rows)

    async def test_a_page_that_left_and_a_run_that_ended_get_none(self):
        async def brain(ctx):
            ctx.run.emit("notice", {"level": "info", "code": "x", "text": "x"})
            await asyncio.sleep(self.SECONDS * 3)
            ctx.text("Done.")

        async with Rig(brain, limits={"first_row_seconds": self.SECONDS}) as rig, rig.browser() as tab:
            await tab.hello()
            await tab.ask("Go", cut=lambda name, data: name == "screenState")
            await asyncio.sleep(self.SECONDS * 2)
            self.assertEqual((await tab.pick_up()).rows, [("INFO", "Picked up again"), self.WRITING])

    def test_the_setting(self):
        self.assertEqual((Config.from_env({}).limits.first_row_seconds, Limits().first_row_seconds), (1.5, 0))


class OneQuestion(unittest.IsolatedAsyncioTestCase):
    async def test_two_reads_and_a_screen_command_take_three_requests(self):
        seen = []

        async def brain(ctx):
            seen.append(await read_holdings(ctx))
            seen.append(await ctx.screen.send("point", {"target": "widget:w-1"}, 2000))
            seen.append(await ctx.browser.workspace("get_workspace_snapshot", {}, "Looking around"))
            ctx.text("You hold ")
            ctx.text("1,200.")

        async with Rig(brain) as rig, rig.browser(
            functions={"get_widget_data": HOLDINGS},
            tools={"get_workspace_snapshot": {"dashboards": []}},
            screen={"point": {"pointed_at": "Net exposure"}},
        ) as browser:
            turn = await browser.ask("What do we hold?")
            run = rig.last_run()

        self.assertEqual(turn.text, "You hold 1,200.")
        self.assertEqual(seen[0], HOLDINGS)
        self.assertEqual(seen[1]["data"], {"pointed_at": "Net exposure"})
        self.assertEqual(seen[1]["page"]["chat"], "here")
        self.assertEqual(seen[2], {"dashboards": []})

        self.assertEqual(len(turn.replies), 3)
        self.assertEqual([len(reply.of("copilotFunctionCall")) for reply in turn.replies], [1, 1, 0])
        for reply in turn.replies:
            self.assertEqual(reply.names[0], "screenState")
        for number, reply in enumerate(turn.replies[:2], 1):
            self.assertEqual(reply.names[-1], "copilotFunctionCall")
            state = reply.events[-1][1]["extra_state"]
            self.assertEqual((state["run"], state["n"]), (run.id, number))
            self.assertTrue(state["call"])
        self.assertEqual(browser.unknown_events, [])

        self.assertEqual([s["state"] for s in turn.told("run")][-1], "done")
        self.assertEqual((run.state, run.delivered, run.round_trips), ("done", True, 2))

    async def test_the_time_zone_of_the_first_request_stays_known(self):
        seen = []

        async def brain(ctx):
            await read_holdings(ctx)
            seen.append((ctx.request["timezone"], ctx.request["urls"], len(ctx.request["messages"])))
            ctx.text("Done.")

        async with Rig(brain) as rig, rig.browser(functions={"get_widget_data": HOLDINGS}) as browser:
            await browser.ask("What do we hold?")
        self.assertEqual(seen, [("Europe/Paris", ["https://example.com/report"], 3)])

    async def test_white_space_is_nothing_that_waits(self):
        waits = []

        async def brain(ctx):
            ctx.text("\n\n")
            waits.append(ctx.waiting_since)
            ctx.cut()
            ctx.text("Alder.")
            waits.append(ctx.waiting_since)
            ctx.cut()
            ctx.cite(["S1"])

        async with Rig(brain) as rig, rig.browser() as browser:
            turn = await browser.ask("What do we hold?")
        self.assertEqual([since is None for since in waits], [True, False])
        self.assertEqual([message for _, message in turn.rows].count(""), 1)

    async def test_text_written_while_a_call_is_out_is_not_lost(self):
        async def brain(ctx):
            read = asyncio.create_task(read_holdings(ctx))
            await until(lambda: ctx.run.pending)
            ctx.text("Before the data. ")
            await read
            ctx.text("After it.")

        async with Rig(brain) as rig:
            async def slow(_):
                await asyncio.sleep(0.05)
                return HOLDINGS

            async with rig.browser(functions={"get_widget_data": slow}) as browser:
                turn = await browser.ask("What do we hold?")
        self.assertEqual(turn.text, "Before the data. After it.")

    async def test_steps_can_be_switched_off_but_stay_in_the_record(self):
        async def brain(ctx):
            ctx.step("Adding up")
            ctx.notice("stale", "Holdings is from yesterday")
            ctx.text("Done.")

        async def quiet(ctx):
            ctx.step("Checking", row=False)
            ctx.step("Adding up")
            ctx.text("Done.")

        async with Rig(quiet) as rig, rig.browser() as browser:
            turn = await browser.ask("What do we hold?")
            self.assertEqual(rows_of(turn), [("INFO", "Adding up")])
            self.assertEqual([step.label for step in rig.last_run().steps], ["Checking", "Adding up"])
        async with Rig(brain) as rig, rig.browser(request={"workspace_options": {"show-steps": False}}) as browser:
            turn = await browser.ask("What do we hold?")
            run = rig.last_run()
        self.assertEqual(turn.rows, [("WARNING", "Holdings is from yesterday")])
        self.assertEqual([(step.label, step.state) for step in run.steps], [("Adding up", "done")])

    async def test_a_question_to_the_user_ends_the_run_as_asked(self):
        async def brain(ctx):
            if ctx.question == "How big?":
                ctx.ask("By value or by count?", ["By value", "By count"])
            else:
                ctx.text(f"{ctx.question}: 7")

        async with Rig(brain) as rig, rig.browser() as browser:
            first = await browser.ask("How big?")
            self.assertEqual(rig.last_run().state, "asked")
            second = await browser.ask("By count")
        self.assertEqual(first.text, "By value or by count?")
        self.assertEqual(first.replies[0].of("copilotPromptSuggestions"), [{"suggestions": ["By value", "By count"]}])
        self.assertEqual(first.told("run")[-1]["state"], "done")
        self.assertEqual(second.text, "By count: 7")


class Endings(unittest.IsolatedAsyncioTestCase):
    async def test_a_brain_that_fails_or_says_nothing_still_gives_a_readable_end(self):
        async def fails(ctx):
            raise KeyError("a secret detail")

        async def silent(ctx):
            ctx.step("Thinking about it")

        for brain, reason in ((fails, "internal"), (silent, "empty")):
            with self.subTest(reason), self.assertLogs("agent", "ERROR") if brain is fails else self.subTest():
                async with Rig(brain) as rig, rig.browser() as browser:
                    turn = await browser.ask("Go")
                    run = rig.last_run()
                level, message = turn.rows[-1]
                self.assertEqual(level, "ERROR")
                self.assertNotIn("secret", message)
                self.assertEqual((run.state, run.events[-1]["data"]["reason"]), ("failed", reason))

    async def test_stop_ends_the_run_within_a_second(self):
        for how in ("the page", "the route"):
            with self.subTest(how):
                reached, closed = [], []

                async def brain(ctx):
                    ctx.on_end(lambda: closed.append(ctx.run.state))
                    ctx.step("Working")
                    await asyncio.sleep(30)
                    reached.append("the end")

                async with Rig(brain) as rig, rig.browser() as browser:
                    asking = asyncio.create_task(browser.ask("Go"))
                    await until(lambda: browser.run)
                    began = time.monotonic()
                    if how == "the page":
                        self.assertEqual(await browser.event("stop"), {"ok": True})
                    else:
                        self.assertTrue((await browser.call("POST", f"/v1/runs/{browser.run}/stop")).json()["ok"])
                    turn = await asking
                    self.assertLess(time.monotonic() - began, 1)
                    run = rig.last_run()
                    await until(lambda: closed)
                    self.assertTrue(run._task.done())
                    # A stopped answer does not come back after a reload.
                    self.assertEqual((await browser.hello())["runs"], [])
                self.assertEqual((run.state, reached, closed), ("stopped", [], ["stopped"]))
                self.assertEqual(turn.text, "Stopped.")
                self.assertEqual(turn.told("run")[-1]["state"], "stopped")
                self.assertEqual(run.steps[0].state, "failed")

    async def test_a_result_that_comes_after_stop_does_not_start_the_question_again(self):
        asked = []

        async def brain(ctx):
            asked.append(ctx.question)
            await read_holdings(ctx)

        async with Rig(brain) as rig:
            async def slow(_):
                await browser.event("stop")
                return HOLDINGS

            async with rig.browser(functions={"get_widget_data": slow}) as browser:
                turn = await browser.ask("What do we hold?")
                self.assertEqual((len(rig.runs.of(browser.user)), rig.last_run().state), (1, "stopped"))
        self.assertEqual((asked, turn.text), (["What do we hold?"], "Stopped."))

    async def test_a_new_question_stops_the_one_before(self):
        async def brain(ctx):
            if ctx.question == "First":
                await asyncio.sleep(30)
            ctx.text(f"{ctx.question} answered.")

        async with Rig(brain) as rig, rig.browser() as browser:
            first = asyncio.create_task(browser.ask("First"))
            await until(lambda: rig.runs.of(browser.user))
            older = rig.last_run()
            second = await browser.ask("Second")
            await first
        self.assertEqual((older.state, older.events[-1]["data"]["reason"]), ("stopped", "new_question"))
        self.assertIn("Second answered.", second.text)

    async def test_a_run_nobody_comes_back_for_expires(self):
        async def brain(ctx):
            await read_holdings(ctx)
            ctx.text("Read after all.")

        async with Rig(brain, limits={"wait_seconds": 0.1}) as rig:
            async def late(_):
                await asyncio.sleep(0.4)
                return HOLDINGS

            async with rig.browser(functions={"get_widget_data": late}) as browser:
                asking = asyncio.create_task(browser.ask("What do we hold?"))
                await until(lambda: rig.runs.of(browser.user) and not rig.last_run().live)
                run = rig.last_run()
                self.assertEqual((run.state, run.events[-1]["data"]["reason"]), ("expired", "no_browser"))
                # The result comes late and finds the ending, not a new run.
                turn = await asking
                self.assertEqual((turn.text, turn.rows[-1][0]), ("", "ERROR"))
                self.assertIn("Ask again", turn.rows[-1][1])
                self.assertEqual((rig.runs.of(browser.user), run.delivered), ([run], True))

    async def test_a_run_that_ended_while_a_call_was_out_answers_the_result_with_its_ending(self):
        async def fails(ctx):
            raise RuntimeError("a secret detail")

        async def answers(ctx):
            ctx.text("Without the data: 7.")

        for then, state, text, last_row in (
            (fails, "failed", "", ("ERROR", "Something went wrong on my side. Ask again to retry.")),
            (answers, "done", "Without the data: 7.", ("INFO", "Reading Holdings")),
        ):
            asked = []

            async def brain(ctx):
                asked.append(ctx.question)
                reading = asyncio.create_task(read_holdings(ctx))
                await until(lambda: ctx.run.pending)
                ctx.on_end(reading.cancel)
                await then(ctx)

            with self.subTest(state), self.assertLogs("agent", "ERROR") if then is fails else self.subTest():
                async with Rig(brain) as rig:
                    async def late(_):
                        await until(lambda: not rig.last_run().live)
                        return HOLDINGS

                    async with rig.browser(functions={"get_widget_data": late}) as browser:
                        turn = await browser.ask("What do we hold?")
                        [run] = rig.runs.of(browser.user)
                self.assertEqual((asked, len(turn.replies)), (["What do we hold?"], 2))
                self.assertEqual((run.state, run.delivered), (state, True))
                self.assertEqual((turn.text, rows_of(turn)[-1]), (text, last_row))

    async def test_the_run_time_counts_only_while_a_stream_is_open(self):
        left = []

        async def brain(ctx):
            left.append(ctx.seconds_left)
            await read_holdings(ctx)
            left.append(ctx.seconds_left)
            ctx.text("Half of the answer.")
            await asyncio.sleep(30)

        async def slow(_):
            await asyncio.sleep(0.3)
            return HOLDINGS

        async with Rig(brain, limits={"run_seconds": 0.5, "overrun_seconds": 0.1}) as rig:
            async with rig.browser(functions={"get_widget_data": slow}) as browser:
                turn = await browser.ask("What do we hold?")
                run = rig.last_run()
        self.assertLess(left[0] - left[1], 0.25)
        self.assertEqual((run.state, run.events[-1]["data"]["reason"]), ("failed", "time"))
        self.assertEqual(turn.text, "Half of the answer.")
        self.assertEqual(turn.rows[-1][0], "ERROR")

    async def test_the_request_loop_of_their_app_ends_with_one_error_row(self):
        async def brain(ctx):
            await read_holdings(ctx)
            ctx.text("Never reached, the data does not arrive.")

        async with Rig(brain) as rig, rig.browser(functions={"get_widget_data": HOLDINGS}) as browser:
            browser.loses_widget_data = True
            turn = await browser.ask("What do we hold?")
            self.assertEqual(len(turn.replies), 21)
            self.assertEqual([row for row in turn.rows if row[0] == "ERROR"], [turn.rows[-1]])
            self.assertEqual(len(turn.calls), 20)
            self.assertFalse(any(run.live for run in rig.runs.of(browser.user)))
            # Four more make 25: refused as well, without starting anything.
            runs = len(rig.runs.of(browser.user))
            for _ in range(4):
                again = await browser.submit()
                self.assertEqual(([row[0] for row in again.rows], again.calls), (["ERROR"], []))
            self.assertEqual(len(rig.runs.of(browser.user)), runs)
            # Another chat of the same user goes on.
            async with rig.browser() as other:
                self.assertEqual(len((await other.ask("What do we hold?")).calls), 1)

    async def test_many_different_calls_are_work_and_the_same_one_over_and_over_is_a_loop(self):
        def reads(source_of):
            async def brain(ctx):
                for number in range(25):
                    await ctx.browser.call("get_widget_data", {"data_sources": [{"id": source_of(number)}]})
                ctx.text("Read 25 times.")

            return brain

        for source_of, answers, levels in ((str, "Read 25 times.", []), (lambda _: "holdings", "", ["ERROR"])):
            async with Rig(reads(source_of), limits={"round_trips": 30}) as rig:
                async with rig.browser(functions={"get_widget_data": HOLDINGS}) as browser:
                    turn = await browser.ask("What do we hold?")
            self.assertEqual((turn.text, [level for level, _ in rows_of(turn)]), (answers, levels))
            self.assertEqual(len(turn.calls), 25 if answers else 21)


class CutStreams(unittest.IsolatedAsyncioTestCase):
    async def test_an_answer_cut_in_the_middle_comes_back_exactly_once(self):
        async def brain(ctx):
            ctx.run.chat.data = SimpleNamespace(sources={"S1": SOURCE})
            ctx.step("Counting")
            ctx.text(count_to(30))
            ctx.cite(["S1", "S9"])
            ctx.step("Counting on")
            for number in range(31, 61):
                ctx.text(f"{number} ")
                await asyncio.sleep(0.01)
            page = {"type": "html", "uuid": "a-1", "name": "Numbers", "content": "<p>60</p>"}
            ctx.artifact(page, kind="table", how="html")
            ctx.text("That is all.")
            ctx.suggest(["Count on"])

        async with Rig(brain) as rig, rig.browser() as browser:
            await browser.hello()
            first = await browser.ask("Count", cut=lambda name, data: data.get("delta") == "45 ")
            self.assertNotIn("45", first.text)  # The open bubble is lost with the page.
            run = rig.last_run()
            # The run goes on by itself and ends while nobody looks.
            await until(lambda: not run.live)
            self.assertEqual((run.state, run.delivered), ("done", False))
            second = await browser.pick_up()
            self.assertTrue(run.delivered)
            self.assertIsNone(await browser.pick_up())

        whole = first.text + second.text
        cited = first.replies[0].of("copilotCitationCollection")[0]["citations"][0]["id"]
        expected = (
            count_to(30) + f'<citation className="{cited}"/>' + "".join(f"{n} " for n in range(31, 61))
            + '<artifact className="Numbers"/>That is all.'
        )
        self.assertEqual("".join(whole.split()), "".join(expected.split()))
        self.assertEqual(second.rows, [("INFO", "Picked up again, 2 steps done")])
        self.assertEqual(second.replies[0].of("copilotPromptSuggestions"), [{"suggestions": ["Count on"]}])
        self.assertEqual(len(rig.runs.of(browser.user)), 1)
        place = {"widget": "w-1", "dashboard_id": "d-1", "tab_id": "risk", "label": "Holdings"}
        self.assertEqual(first.told("cites"), [[place]])

    async def test_a_stream_picked_up_while_the_answer_runs_goes_on_live(self):
        async def brain(ctx):
            for number in range(1, 101):
                ctx.text(f"{number} ")
                await asyncio.sleep(0.005)

        async with Rig(brain) as rig, rig.browser() as browser:
            await browser.hello()
            first = await browser.ask("Count", cut=lambda name, data: data.get("delta") == "20 ")
            second = await browser.pick_up()
            self.assertEqual(len(rig.runs.of(browser.user)), 1)
        self.assertEqual(first.text + second.text, count_to(100))

    async def test_without_a_page_script_a_cut_stream_stops_the_run(self):
        async def brain(ctx):
            ctx.text("Some text. ")
            await asyncio.sleep(30)

        async with Rig(brain, limits={"no_page_seconds": 0.1}) as rig, rig.browser() as browser:
            await browser.ask("Go", cut=lambda name, _: name == "copilotMessageChunk")
            await until(lambda: not rig.last_run().live)
            run = rig.last_run()
        self.assertEqual((run.state, run.events[-1]["data"]["reason"]), ("stopped", "stream_cut"))

    async def test_a_page_that_says_hello_soon_after_the_cut_keeps_the_run(self):
        async def brain(ctx):
            ctx.text("Some text. ")
            await asyncio.sleep(0.5)
            ctx.text("The rest.")

        async with Rig(brain, limits={"no_page_seconds": 0.3}) as rig, rig.browser() as browser:
            await browser.ask("Go", cut=lambda name, _: name == "copilotMessageChunk")
            await browser.hello()
            # The page waits until their chat stands before it picks the run up.
            await until(lambda: not rig.last_run().live)
            self.assertEqual(rig.last_run().state, "done")
            self.assertEqual((await browser.pick_up()).text, "Some text. The rest.")

    async def test_rows_that_found_no_stream_come_with_the_next_one(self):
        async def while_a_call_is_out(ctx):
            reading = asyncio.create_task(read_holdings(ctx))
            await until(lambda: ctx.run.pending)
            ctx.step("Adding up")
            ctx.notice("stale", "Holdings is from yesterday")
            await reading
            ctx.text("1,200.")

        async def while_the_page_is_away(ctx):
            ctx.step("Reading")
            await until(lambda: ctx.run.stream is None)
            ctx.step("Adding up")
            ctx.notice("stale", "Holdings is from yesterday")
            ctx.text("1,200.")

        async def slow(_):
            await asyncio.sleep(0.05)
            return HOLDINGS

        late = [("INFO", "Adding up"), ("WARNING", "Holdings is from yesterday")]
        async with Rig(while_a_call_is_out) as rig, rig.browser(functions={"get_widget_data": slow}) as browser:
            turn = await browser.ask("How many?")
            self.assertEqual((rows_of(turn), turn.text), ([("INFO", "Reading Holdings"), *late], "1,200."))
        async with Rig(while_the_page_is_away) as rig, rig.browser() as browser:
            await browser.hello()
            first = await browser.ask("How many?", cut=lambda name, _: name == "copilotStatusUpdate")
            await until(lambda: not rig.last_run().live)
            second = await browser.pick_up()
            self.assertEqual(first.rows, [("INFO", "Reading")])
            self.assertEqual(rows_of(second), [("INFO", "Picked up again, 2 steps done"), *late])
            self.assertEqual(second.text, "1,200.")

    async def test_alone_a_run_makes_one_more_model_call_and_waits_for_the_page(self):
        turns = []

        async def brain(ctx):
            for number in range(1, 5):
                await ctx.model_turn()
                turns.append(number)
                ctx.text(f"{number} ")
                await asyncio.sleep(0.05)

        async with Rig(brain) as rig, rig.browser() as browser:
            await browser.hello()
            await browser.ask("Go", cut=lambda name, _: name == "copilotMessageChunk")
            run = rig.last_run()
            await until(lambda: run.wait == "page")
            await asyncio.sleep(0.1)
            self.assertEqual((run.state, turns), ("waiting", [1, 2]))
            second = await browser.pick_up()
        self.assertEqual(second.text, "1 2 3 4 ")
        self.assertEqual((run.state, run.usage["model_calls"]), ("done", 4))

    async def test_a_reload_during_a_read_sends_the_call_again(self):
        async def brain(ctx):
            self.assertEqual(await read_holdings(ctx), HOLDINGS)
            ctx.text("You hold 1,200.")

        async with Rig(brain) as rig, rig.browser(functions={"get_widget_data": HOLDINGS}) as browser:
            await browser.hello()
            first = await browser.ask("What do we hold?", cut=lambda name, _: name == "copilotFunctionCall")
            self.assertEqual(rig.last_run().wait, "browser")
            second = await browser.pick_up()
        self.assertEqual(second.text, "You hold 1,200.")
        self.assertEqual([call["extra_state"] for call in second.calls], [call["extra_state"] for call in first.calls])

    async def test_a_reload_after_the_result_arrived_does_not_fetch_it_twice(self):
        async def brain(ctx):
            await read_holdings(ctx)
            ctx.text("You hold 1,200.")

        async with Rig(brain) as rig, rig.browser(functions={"get_widget_data": HOLDINGS}) as browser:
            await browser.hello()
            first = await browser.ask("What do we hold?", cut=lambda name, _: name == "copilotFunctionCall")
            call = first.calls[0]
            browser._http, http = _Broken(browser._http), browser._http
            with self.assertRaises(ConnectionError):
                await browser._function_call(call, [], None)
            browser._http = http
            second = await browser.pick_up()
        self.assertEqual((second.text, second.calls), ("You hold 1,200.", []))

    async def test_a_second_tab_takes_the_answer_over(self):
        async def brain(ctx):
            ctx.step("Waiting")
            await asyncio.sleep(0.2)
            ctx.text("Here it is.")

        async with Rig(brain) as rig, rig.browser() as one, rig.browser(chat=one.chat) as two:
            await one.hello()
            first = asyncio.create_task(one.ask("Go"))
            await until(lambda: one.run)
            two.messages = [dict(message) for message in one.messages if message["role"] == "human"]
            second = await two.pick_up()
            self.assertEqual(second.text, "Here it is.")
            old = await first
            self.assertEqual(old.text, "This answer goes on in another tab.")
            self.assertEqual(old.replies[0].names[-2:], ["screenState", "copilotMessageChunk"])
            self.assertEqual(old.told("run")[-1], second.told("run")[0] | {"moved": True})
            self.assertTrue(all("moved" not in state for state in second.told("run")))
            self.assertTrue(rig.last_run().delivered)

    async def test_after_a_restart_a_result_already_in_the_chat_is_used(self):
        async def brain(ctx):
            data = await read_holdings(ctx)
            ctx.text(f"You hold {json.loads(data[0]['items'][0]['content'])[0]['quantity']}.")

        async with Rig(brain) as old, old.browser(functions={"get_widget_data": HOLDINGS}) as browser:
            first = await browser.ask("What do we hold?", cut=lambda name, _: name == "copilotFunctionCall")
        async with Rig(brain) as new, new.browser(functions={"get_widget_data": HOLDINGS}, chat=browser.chat) as again:
            again.messages = [message for message in browser.messages if message["role"] == "human"]
            replies = []
            await again._function_call(first.calls[0], replies, None)
            self.assertEqual([reply.of("copilotFunctionCall") for reply in replies], [[]])
            self.assertEqual(again.messages[-1]["content"], "You hold 1200.")


class WhoStartsARun(unittest.IsolatedAsyncioTestCase):
    """agent-server.md, section 5: no request starts an answer that nobody asked for."""

    LOST = "The model stopped answering in the middle of this."

    @staticmethod
    async def brain(ctx):
        if len(ctx.run.chat.runs) > 1:
            return ctx.text("Begun anew.")
        await read_holdings(ctx)
        ctx.text("So far. ")
        await asyncio.Event().wait()

    @asynccontextmanager
    async def lost(self, state):
        """A chat whose model died, reported from outside."""
        cuts = {"stream open": None, "call out": lambda name, _: name == "copilotFunctionCall",
                "no stream": lambda name, _: name == "copilotMessageChunk"}
        async with Rig(self.brain) as rig, rig.browser(functions={"get_widget_data": HOLDINGS}) as browser:
            await browser.hello()
            asking = asyncio.create_task(browser.ask("What do we hold?", cut=cuts[state]))
            await until(lambda: rig.runs.of(browser.user))
            [run] = rig.runs.of(browser.user)
            await until(lambda: run.pending if state == "call out" else run.answer.text)
            if state != "stream open":
                await asking
                await until(lambda: run.stream is None)
            run.end("failed", "model_lost", self.LOST)
            yield rig, browser, (await asking).calls[0]

    async def test_a_model_that_died_starts_no_second_run(self):
        async def result(browser, call):
            before = len(browser.messages)
            await browser._function_call(call, [], None)
            return browser.messages[before:]

        async def again(browser, _):
            return (await browser.submit()).messages

        async def resumed(browser, _):
            turn = await browser.pick_up()
            return turn.messages if turn else None

        for state, request, what, runs in (
            ("stream open", result, "joined", 1),
            ("stream open", again, "new run", 2),  # the ending came through, so this is the user's own resend
            ("stream open", resumed, None, 1),  # and there is nothing to pick up
            ("call out", result, "joined", 1),
            ("call out", again, "joined", 1),
            ("call out", resumed, "re-attached", 1),
            ("no stream", result, "joined", 1),
            ("no stream", again, "joined", 1),
            ("no stream", resumed, "re-attached", 1),
        ):
            with self.subTest(f"{state}, {request.__name__}"):
                async with self.lost(state) as (rig, browser, call):
                    first = rig.last_run()
                    last = "tool" if request is result else [m["role"] for m in browser.messages if m["role"] != "system"][-1]
                    last += f" for run {first.id}" if last == "tool" else ""
                    with self.assertLogs("uvicorn.error", "INFO") as logged:
                        logging.getLogger("uvicorn.error").info("begun")
                        messages = await request(browser, call)
                    self.assertEqual(len(rig.runs.of(browser.user)), runs)
                    if what is None:
                        self.assertIsNone(messages)
                        self.assertEqual(len(logged.output), 1)
                        continue
                    self.assertIn(f": {what} {rig.last_run().id}", logged.output[-1])
                    self.assertIn(f"in chat {browser.chat}, last message {last}, question at 0: ", logged.output[-1])
                    self.assertNotIn("hold", logged.output[-1])
                    errors = [m["content"]["message"] for m in messages if m["role"] == "system" and m["content"]["eventType"] == "ERROR"]
                    self.assertEqual(errors, [self.LOST] if runs == 1 else [])
                    # Its ending has come through now. Whoever sends the question again wants an answer.
                    self.assertTrue(first.delivered)
                    self.assertIn("Begun anew.", (await browser.submit()).text)


    async def test_a_result_for_a_run_the_server_does_not_know(self):
        call = {"function": "get_widget_data", "input_arguments": {"data_sources": SOURCES},
                "extra_state": {"run": "r_gone\nrun r_1: forged", "call": "b_1", "n": 1}}
        async with self.lost("no stream") as (rig, browser, _):
            # It holds the run of that very question: this one's ending.
            await browser._function_call(call, [], None)
            self.assertEqual(browser.messages[-1]["content"]["message"], self.LOST)
            self.assertEqual(len(rig.runs.of(browser.user)), 1)
            # It holds only runs of other questions: none is started, and none is stopped.
            await browser.ask("And then?")
            asked = browser.messages
            browser.messages = [{"role": "human", "content": "Something from before"}]
            with self.assertLogs("uvicorn.error", "INFO") as logged:
                await browser._function_call(call, [], None)
            self.assertIn("for run r_gone?run?r_1:?forged, question at 0: refused", logged.output[-1])
            self.assertIn("no longer hold", browser.messages[-1]["content"]["message"])
            self.assertEqual(len(rig.runs.of(browser.user)), 2)
            browser.messages = asked

    async def test_the_same_words_in_a_new_message_are_a_new_question(self):
        async with self.lost("no stream") as (rig, browser, _):
            self.assertEqual((await browser.ask("What do we hold?")).text, "Begun anew.")
            self.assertEqual(len(rig.runs.of(browser.user)), 2)


class _Broken:
    """The network goes away before a request leaves."""

    def __init__(self, http):
        self._http = http

    def stream(self, *_, **__):
        raise ConnectionError


class Routes(unittest.IsolatedAsyncioTestCase):
    async def brain(self, ctx):
        states = {1: "doing", 2: "todo", 3: "skipped"}
        ctx.plan([{"n": n, "text": f"Step {n}", "state": state} for n, state in states.items()])
        ctx.step("Reading")
        ctx.usage(input_tokens=10, output_tokens=2)
        ctx.text("Done.")

    async def test_the_record_and_its_numbered_events(self):
        async with Rig(self.brain, limits={"keep_alive": 0.05}) as rig, rig.browser() as browser:
            turn = await browser.ask("Go")
            [summary] = (await browser.call("GET", "/v1/runs", params={"chat": browser.chat})).json()["runs"]
            self.assertEqual((summary["question"], summary["state"], summary["human_index"]), ("Go", "done", 0))
            self.assertNotIn("steps", summary)
            self.assertEqual((await browser.call("GET", "/v1/runs", params={"chat": "other"})).json()["runs"], [])

            record = (await browser.call("GET", f"/v1/runs/{browser.run}")).json()
            self.assertEqual((record["ok"], record["run"], record["answer"]), (True, browser.run, "Done."))
            self.assertEqual(record["steps"][0]["label"], "Reading")
            # The model shows its plan once: what it left open is done when the answer is.
            self.assertEqual([item["state"] for item in record["plan"]], ["done", "done", "skipped"])
            self.assertEqual(record["usage"], {"model_calls": 0, "input_tokens": 10, "output_tokens": 2})

            path = f"/v1/runs/{browser.run}/events"
            events = _parse((await browser.call("GET", path)).text)
            self.assertEqual([number for number, _, _ in events], list(range(1, record["seq"] + 1)))
            self.assertEqual(events[0][1:], ("state", {"state": "running", "wait": None}))
            self.assertEqual(events[-1][1:], ("end", {"state": "done", "reason": "answered"}))
            self.assertEqual(_parse((await browser.call("GET", path, params={"after": 3})).text), events[3:])
            later = await browser.call("GET", path, headers={"Last-Event-ID": "5"})
            self.assertEqual(_parse(later.text), events[5:])
        self.assertEqual(turn.told("run")[1:3], [
            {"state": "running", "label": "Thinking", "step": 2, "of": 3},
            {"state": "running", "label": "Reading", "step": 2, "of": 3},
        ])

    async def test_quiet_streams_are_kept_alive(self):
        async def brain(ctx):
            await asyncio.sleep(0.3)
            ctx.text("Done.")

        async with Rig(brain, limits={"keep_alive": 0.05}) as rig, rig.browser() as browser:
            turn = await browser.ask("Go")
        self.assertGreaterEqual(turn.replies[0].comments, 3)
        self.assertEqual(turn.text, "Done.")

    async def test_a_run_belongs_to_its_user(self):
        async with Rig(self.brain) as rig, rig.browser() as ann, rig.browser(user=BOB, chat=ann.chat) as bob:
            await ann.ask("Go")
            for method, path in (("GET", ""), ("GET", "/events"), ("POST", "/stop"), ("POST", "/resume")):
                answer = await bob.call(method, f"/v1/runs/{ann.run}{path}")
                self.assertEqual((answer.status_code, answer.json()["error"]), (403, "not_yours"), path)
            self.assertEqual((await bob.call("GET", "/v1/runs")).json()["runs"], [])

    async def test_what_cannot_be_resumed(self):
        async with Rig(self.brain) as rig, rig.browser() as browser:
            await browser.ask("Go")
            delivered = await browser.call("POST", f"/v1/runs/{browser.run}/resume")
            self.assertEqual(delivered.json(), {"ok": False, "reason": "delivered"})
            gone = await browser.call("POST", "/v1/runs/r_none/resume")
            self.assertEqual(gone.json(), {"ok": False, "reason": "gone"})
            unknown = await browser.call("GET", "/v1/runs/r_none")
            self.assertEqual((unknown.status_code, unknown.json()["error"]), (200, "unknown_run"))

    async def test_a_request_without_a_question_gets_a_readable_answer(self):
        async with Rig(self.brain) as rig, rig.browser() as browser:
            for body in (b"{", b"[]", b'{"messages":[]}', b'{"messages":[{"role":"ai","content":"x"}]}'):
                answer = await browser.call("POST", "/v1/query", content=body)
                self.assertEqual(answer.status_code, 200)
                self.assertIn('"eventType":"ERROR"', answer.text, body)
            self.assertEqual(rig.runs.of(browser.user), [])

    async def test_a_chat_belongs_to_the_user_who_used_it_first(self):
        async def brain(ctx):
            ctx.text("Secret.")

        async with Rig(brain) as rig, rig.browser() as ann, rig.browser(user=BOB) as bob:
            await ann.ask("Mine")
            asked = {
                "headers": {"x-trace-id": ann.chat},
                "json": {"messages": [{"role": "human", "content": "Yours?"}]},
            }

            async def refused():
                for method, path, more in (
                    ("POST", "/v1/query", asked),
                    ("GET", f"/v1/runs?chat={ann.chat}", {}),
                ):
                    answer = await bob.call(method, path, **more)
                    self.assertEqual((answer.status_code, answer.json()["error"]), (403, "not_yours"), path)

            await refused()
            self.assertEqual(rig.runs.of(BOB), [])
            # Files of a chat may live longer than its runs, so its owner is remembered as well.
            rig.runs._chats[ann.chat].used -= 7200
            rig.runs.sweep()
            self.assertEqual(rig.runs.of(ann.user), [])
            await refused()

    async def test_attached_files_go_to_the_handler_and_its_list_comes_back(self):
        taken = []

        async def receive(chat, files):
            taken.extend([(chat.user, chat.id, file.filename, await file.read()) for file in files])
            return [{"original_file_name": file.filename, "failed": False} for file in files]

        handler = types.ModuleType("fake_uploads")
        handler.receive = receive
        sys.modules[handler.__name__] = handler
        self.addCleanup(sys.modules.pop, handler.__name__)
        files = [("files", ("a.csv", b"x,y", "text/csv")), ("files", ("b.pdf", b"%PDF", "application/pdf"))]

        async with Rig(self.brain, uploads="fake_uploads:receive") as rig, rig.browser() as ann:
            chat = {"x-trace-id": ann.chat}
            answer = await ann.call("POST", "/v1/files", files=files, headers=chat)
            self.assertEqual([item["original_file_name"] for item in answer.json()], ["a.csv", "b.pdf"])
            self.assertEqual(taken, [(ann.user, ann.chat, "a.csv", b"x,y"), (ann.user, ann.chat, "b.pdf", b"%PDF")])
            [agent] = (await ann.call("GET", "/agents.json")).json().values()
            self.assertEqual((agent["endpoints"]["upload_docs"], agent["features"]["file-upload"]), ("/v1/files", True))
            async with rig.browser(user=BOB) as bob:
                refused = await bob.call("POST", "/v1/files", files=files, headers=chat)
                self.assertEqual((refused.status_code, len(taken)), (403, 2))

    async def test_files_are_measured_while_they_come_in_and_read_beside_the_open_answers(self):
        async def receive(chat, files):
            sizes = [len(await file.read()) for file in files]
            reading.set()
            # As a large PDF does: no pause for anything else.
            time.sleep(0.6)
            return sizes

        async def sent_without_a_length(size):
            yield b'--cut\r\nContent-Disposition: form-data; name="files"; filename="a.csv"\r\n\r\n'
            for _ in range(size // 100_000):
                yield b"x" * 100_000
            yield b"\r\n--cut--\r\n"

        reading = threading.Event()
        handler = types.ModuleType("fake_slow_uploads")
        handler.receive = receive
        sys.modules[handler.__name__] = handler
        self.addCleanup(sys.modules.pop, handler.__name__)
        limits = {"body_bytes": 3_000_000}
        async with Rig(self.brain, uploads="fake_slow_uploads:receive", limits=limits) as rig, rig.browser() as browser:
            def send(size):
                kind = {"content-type": "multipart/form-data; boundary=cut"}
                return browser.call("POST", "/v1/files", content=sent_without_a_length(size), headers=kind)

            refused = await send(3_100_000)
            self.assertEqual((refused.status_code, refused.json()["error"]), (200, "bad_body"))
            self.assertFalse(reading.is_set())
            # Above 1 MB the upload lies on disk, and is read from there.
            sending = asyncio.create_task(send(2_000_000))
            await until(reading.is_set)
            began = time.monotonic()
            self.assertEqual((await browser.ask("Go")).text, "Done.")
            self.assertLess(time.monotonic() - began, 0.4)
            self.assertFalse(sending.done())
            self.assertEqual((await sending).json(), [2_000_000])

    async def test_without_a_handler_no_files_are_offered_or_taken(self):
        async with Rig(self.brain, uploads="fake_absent:receive") as rig, rig.browser() as browser:
            [agent] = (await browser.call("GET", "/agents.json")).json().values()
            self.assertNotIn("upload_docs", agent["endpoints"])
            self.assertNotIn("file-upload", agent["features"])
            answer = await browser.call("POST", "/v1/files", files=[("files", ("a.csv", b"x"))])
            self.assertEqual(answer.json()["error"], "no_uploads")

    async def test_chats_are_forgotten_after_their_time_and_above_their_number(self):
        async with Rig(self.brain, limits={"chat_seconds": 0.05, "chats": 2}) as rig:
            for _ in range(3):
                async with rig.browser() as browser:
                    await browser.ask("Go")
            self.assertEqual(len(rig.runs.of(browser.user)), 2)
            self.assertEqual(rig.last_run().chat.id, browser.chat)
            await asyncio.sleep(0.1)
            rig.runs.sweep()
            self.assertEqual(rig.runs.of(browser.user), [])

    async def test_a_user_with_many_chats_takes_nothing_from_others(self):
        async def brain(ctx):
            ctx.text(f"{len(ctx.data.sources)} sources.")
            if ctx.question == "Long":
                await asyncio.sleep(30)

        def kept(user):
            return [run.chat.id for run in rig.runs.of(user)]

        async with Rig(brain, limits={"chats_per_user": 3, "chats": 5}) as rig:
            async with rig.browser(user=BOB) as bob, rig.browser() as ann:
                await bob.ask("Go")
                for chat in ("a", "b", "c", "a", "d"):
                    ann.chat = chat
                    await ann.ask("Go")
                # `a` was used again after `b` and `c`, so `b` was the one to go.
                self.assertEqual(kept(ann.user), ["d", "a", "c", "a"])
                self.assertEqual(kept(BOB), [bob.chat])

                # A chat at work outlives those at rest. When all are at work, the oldest is told why it ends.
                working = []
                for number in range(4):
                    tab = rig.browser(chat=f"long-{number}")
                    self.addAsyncCleanup(tab.__aexit__)
                    working.append(asyncio.create_task(tab.ask("Long")))
                    await until(lambda: tab.run)
                self.assertEqual(kept(ann.user), ["long-3", "long-2", "long-1"])
                level, message = (await working[0]).rows[-1]
                self.assertEqual((level, "More than 3 of your chats" in message), ("ERROR", True))

                # Above the number of all, the chat at rest that was not used for longest goes, whoever has it.
                for user, chat in (("cy@example.com", "e"), ("cy@example.com", "f")):
                    async with rig.browser(user=user, chat=chat) as other:
                        await other.ask("Go")
                self.assertEqual((kept(BOB), kept("cy@example.com"), len(kept(ann.user))), ([], ["f", "e"], 3))
                for run in rig.runs.of(ann.user):
                    run.end("stopped", "user")
                await asyncio.gather(*working)

    async def test_what_is_forgotten_leaves_the_memory(self):
        async def brain(ctx):
            tables.append(weakref.ref(ctx.data))
            ctx.text("Done.")

        tables = []
        async with Rig(brain, limits={"chats_per_user": 2, "owners": 3}) as rig, rig.browser() as browser:
            for number in range(6):
                browser.chat = f"chat-{number}"
                await browser.ask("Go")
            self.assertEqual([table() is None for table in tables], [True] * 4 + [False] * 2)
            self.assertEqual(list(rig.runs._owners), ["chat-3", "chat-4", "chat-5"])
            self.assertEqual(len(rig.runs._by_id), 2)
            # A chat that is still held belongs to its user, whatever the list says.
            rig.runs._owners.clear()
            async with rig.browser(user=BOB, chat="chat-5") as bob:
                self.assertEqual((await bob.call("GET", "/v1/runs?chat=chat-5")).status_code, 403)
            # What is no chat id of their app is not kept.
            await browser.call("POST", "/v1/query", json={"messages": [{"role": "human", "content": "Go"}]},
                               headers={"x-trace-id": "x" * 5000})
            self.assertLess(max(map(len, rig.runs._owners)), 100)

    async def test_an_error_does_not_end_the_tidying_up(self):
        with mock.patch("server.app.SWEEP_SECONDS", 0.02), self.assertLogs("agent.app", "ERROR"):
            async with Rig(self.brain, limits={"chat_seconds": 0.05}) as rig, rig.browser() as browser:
                sweep, rounds = rig.runs.sweep, []

                def fails_once():
                    rounds.append(1)
                    if len(rounds) == 1:
                        raise RuntimeError("one bad round")
                    sweep()

                rig.runs.sweep = fails_once
                await browser.ask("Go")
                await until(lambda: not rig.runs.of(browser.user))
                self.assertGreater(len(rounds), 1)

    async def test_the_descriptor_offers_only_what_is_there(self):
        async with Rig(self.brain, model="script") as rig, rig.browser() as browser:
            [agent] = (await browser.call("GET", "/agents.json")).json().values()
            health = (await browser.call("GET", "/v1/health")).json()
        self.assertEqual(agent["endpoints"]["query"], "/v1/query")
        self.assertTrue(agent["features"]["widget-global-search"])
        self.assertTrue(agent["features"]["lead-on-screen"]["default"])
        self.assertEqual("file-upload" in agent["features"], "upload_docs" in agent["endpoints"])
        self.assertEqual((health["ok"], health["model"], health["pdf_text"]), (True, "script", True))

    async def test_health_says_whether_a_pdf_can_be_read(self):
        for setting, there, able in (("", True, True), ("on", True, True), ("off", True, False), ("", False, False)):
            config = Config.from_env({"PDF_TEXT": setting, "IDENTITY_CHECK": "off", "BRAIN": "server.debug:answer"})
            with mock.patch.dict(sys.modules, {} if there else {"pypdf": None}):
                app = create_app(config)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://agent") as http:
                self.assertIs((await http.get("/v1/health")).json()["pdf_text"], able, (setting, there))

    async def test_the_name_is_one_setting(self):
        """In `agents.json` and in what the page is told; test_loop.py has the system text."""
        for named, name in (({}, "49 Pilot"), ({"agent_name": "Northgate Desk"}, "Northgate Desk")):
            async with Rig(self.brain, **named) as rig, rig.browser() as browser:
                [agent] = (await browser.call("GET", "/agents.json")).json().values()
                self.assertEqual((agent["name"], (await browser.hello())["agent"]["name"]), (name, name))


class PillLabel(unittest.IsolatedAsyncioTestCase):
    """The step on the page's pill, which holds 23 characters (agent-server.md, section 6)."""

    def test_the_first_words_of_the_row(self):
        for row, label in {
            "Reading 4 widgets of the overview dashboard": "Reading 4 widgets",
            "Added “Earnings week” to Earnings week": "Added Earnings week",
            "Ran get_close_price on Prices": "Ran get_close_price",
            "Writing the answer": "Writing the answer",
            "Thinking": "Thinking",
            "Waiting for your OK": "Waiting for your OK",
            "Looked something up on": "Looked something up on",  # it is whole
            "Looking for “the firm's” limits": "Looking",
            "Read Prices (last 30 days)": "Read Prices",
            "Pointing at Holdings: reporting dates": "Pointing at Holdings",
            "Calculating…": "Calculating",
            "Running get_company_fundamentals_by_ticker on Prices": "Running",
            "get_company_fundamentals_by_ticker": "get_company_fundamenta…",
            "": "",
        }.items():
            with self.subTest(row=row):
                self.assertEqual(pill_label(row), label)
                self.assertLess(len(label), 24)

    def test_short_labels_end_cleanly(self):
        self.assertEqual(pill_label("Calculating with an earlier result"), "Calculating")
        self.assertEqual(pill_label("Reading 5 widgets of a very long dashboard"), "Reading 5 widgets")
        self.assertEqual(pill_label("Now the sums across the entire portfolio", ours=False), "Now the sums…")
        self.assertEqual(pill_label("Now the sums in the entire portfolio", ours=False), "Now the sums…")

    async def test_the_chat_keeps_the_whole_row(self):
        row = "Reading 4 widgets of the overview dashboard"

        async def brain(ctx):
            ctx.step(row)
            ctx.text("Done.")

        async with Rig(brain) as rig, rig.browser() as browser:
            turn = await browser.ask("Go")
            [step] = rig.last_run().steps
        self.assertIn(("INFO", row), turn.rows)
        self.assertEqual(step.label, row)
        self.assertIn("Reading 4 widgets", [state["label"] for state in turn.told("run")])


def _parse(stream):
    events = []
    for block in stream.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if not line.startswith(":"))
        if fields:
            events.append((int(fields["id"]), fields["event"], json.loads(fields["data"])))
    return events


if __name__ == "__main__":
    unittest.main()
