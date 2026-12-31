"""The channel to the page script."""

import asyncio
import unittest

from fake_browser import BOB, Rig, until

from server.config import Limits
from server.runs import RunEnded
from server.screen_channel import Desk


def dashboard(dashboard_id, name):
    return {"id": dashboard_id, "name": name, "tabs": []}


class Commands(unittest.IsolatedAsyncioTestCase):
    async def test_the_envelope_and_the_result(self):
        results = []

        async def brain(ctx):
            results.append(await ctx.screen.send("click", {"target": "Add data", "why": "You asked"}, 75000))
            results.append(await ctx.screen.send("point", {"target": "Nothing"}))
            ctx.text("Done.")

        refused = {"ok": False, "error": {"code": "not_found", "message": "No such control.", "candidates": ["Add"]}}
        async with Rig(brain) as rig, rig.browser(screen={"click": {"asked": "change"}, "point": refused}) as browser:
            turn = await browser.ask("Go")
            run = rig.last_run()
        command = browser.commands[0]
        self.assertEqual(
            {key: value for key, value in command.items() if key != "id"},
            {"v": 1, "run": run.id, "name": "click", "args": {"target": "Add data", "why": "You asked"},
             "reply_path": "/v1/screen", "timeout_ms": 75000},
        )
        self.assertNotEqual(command["id"], browser.commands[1]["id"])
        page = {"path": "/app/d-1", "name": "dashboard", "chat": "here"}
        self.assertEqual(results, [{"ok": True, "data": {"asked": "change"}, "page": page}, {**refused, "page": page}])
        self.assertEqual(len(turn.replies), 1)  # The stream stayed open.
        phases = [event["data"]["phase"] for event in run.events if event["type"] == "screen"]
        self.assertEqual(phases, ["sent", "result", "sent", "result"])

    async def test_the_map_goes_out_once_per_stream_before_the_first_command(self):
        async def brain(ctx):
            ctx.screen.know([dashboard("d-2", "Trades"), dashboard("d-1", "Old name")])
            await ctx.screen.send("point", {}, 1000)
            await ctx.screen.send("point", {}, 1000)
            await ctx.browser.call("get_widget_data", {})
            await ctx.screen.send("point", {}, 1000)
            ctx.text("Done.")

        async with Rig(brain) as rig, rig.browser(screen={"point": {}}, functions={"get_widget_data": []}) as browser:
            turn = await browser.ask("Go")
        for reply in turn.replies:
            kinds = [data["kind"] if name == "screenState" else name for name, data in reply.events]
            self.assertEqual(kinds.count("map"), 1)
            self.assertLess(kinds.index("map"), kinds.index("screenCommand"))
        dashboards = {item["id"]: item for item in turn.told("map")[0]["dashboards"]}
        # What the request says of the open dashboard is newer than any snapshot.
        self.assertEqual((dashboards["d-1"]["name"], dashboards["d-2"]["name"]), ("Fund overview", "Trades"))
        self.assertEqual(dashboards["d-1"]["tabs"][0]["widgets"], [{"uuid": "w-1", "name": "Net exposure"}])

    async def test_new_and_changed_dashboards_go_out_as_soon_as_they_are_known(self):
        trades = dashboard("d-2", "Trades")
        trades["tabs"].append({"id": "today", "name": "Today", "widgets": []})
        widget = {"uuid": "w-2", "name": "Prices"}

        async def brain(ctx):
            await ctx.screen.send("point")
            ctx.screen.know([trades])
            ctx.step("Reading trades")
            trades["tabs"][0]["widgets"].append(widget)
            ctx.screen.know([trades])
            ctx.screen.know([trades])
            await ctx.screen.send("point", {"target": "widget:w-2"})
            await ctx.browser.call("get_widget_data", {})
            await ctx.screen.send("point", {"target": "widget:w-2"})
            ctx.text("Done.")

        async with Rig(brain) as rig, rig.browser(screen={"point": {}}, functions={"get_widget_data": []}) as browser:
            turn = await browser.ask("Go")
        first, second = turn.replies
        kinds = [data["kind"] if name == "screenState" else name for name, data in first.events]
        self.assertEqual(kinds[:7], ["run", "map", "screenCommand", "map", "run", "copilotStatusUpdate", "map"])
        self.assertEqual(kinds[7], "screenCommand")
        opened, added, updated, again = [message["dashboards"] for message in turn.told("map")]
        self.assertEqual([item["id"] for item in opened], ["d-1"])
        self.assertEqual(added[0]["tabs"][0]["widgets"], [])
        self.assertEqual(updated, [trades])
        self.assertEqual(again, [*opened, trades])
        self.assertEqual(second.of("screenState")[1]["kind"], "map")
        self.assertLess(second.names.index("screenState", 1), second.names.index("screenCommand"))

    async def test_a_page_that_does_not_answer_switches_the_screen_off_for_the_run(self):
        results = []

        async def brain(ctx):
            for _ in range(2):
                results.append((await ctx.screen.send("point", {}, 50))["error"]["code"])
            results.append(ctx.screen.off)
            ctx.text("Without the screen.")

        async with Rig(brain, limits={"screen_grace": 0.05}) as rig, rig.browser() as browser:
            turn = await browser.ask("Go")
            late = await browser.tell({"type": "result", "id": browser.commands[0]["id"], "ok": True})
        self.assertEqual(results, ["no_page", "no_page", True])
        self.assertEqual((len(browser.commands), turn.text), (1, "Without the screen."))
        self.assertEqual((late["ok"], late["error"]), (False, "unknown_or_expired"))

    async def test_a_reload_during_a_command_is_told_to_the_model_and_the_next_one_waits_for_the_page(self):
        results = []

        async def brain(ctx):
            results.append(await ctx.screen.send("click", {}, 60000))
            results.append(await ctx.screen.send("read", {}, 1000))
            ctx.text("Read again.")

        async with Rig(brain) as rig, rig.browser(screen={"read": {"title": "Fund"}}) as browser:
            await browser.hello()
            await browser.ask("Go", cut=lambda name, _: name == "screenCommand")
            second = await browser.pick_up()
        self.assertEqual(results[0]["error"]["code"], "page_changed")
        self.assertEqual(results[1]["data"], {"title": "Fund"})
        self.assertEqual([command["name"] for command in second.replies[0].of("screenCommand")], ["read"])
        self.assertEqual(second.text, "Read again.")

    async def test_a_result_is_taken_from_the_right_user_and_once(self):
        async def brain(ctx):
            result = await ctx.screen.send("point", {}, 5000)
            ctx.text(result["data"]["by"])

        async with Rig(brain) as rig, rig.browser() as ann, rig.browser(user=BOB) as bob:
            asking = asyncio.create_task(ann.ask("Go"))
            await until(lambda: ann.commands)
            message = {"type": "result", "v": 1, "id": ann.commands[0]["id"], "ok": True}
            refused = await bob.call("POST", "/v1/screen", json=message | {"data": {"by": "bob"}})
            self.assertEqual((refused.status_code, refused.json()["error"]), (403, "not_yours"))
            self.assertEqual(await ann.tell(message | {"data": {"by": "ann"}}), {"ok": True})
            self.assertEqual((await ann.tell(message | {"data": {"by": "again"}}))["error"], "unknown_or_expired")
            self.assertEqual((await asking).text, "ann")


class PageMessages(unittest.IsolatedAsyncioTestCase):
    async def test_hello_lists_what_is_still_to_be_delivered(self):
        async def brain(ctx):
            ctx.text("Some text.")
            if ctx.question == "Long":
                await asyncio.sleep(30)

        async with Rig(brain) as rig, rig.browser() as browser, rig.browser() as other, rig.browser(user=BOB) as bob:
            self.assertEqual((await browser.hello())["runs"], [])
            await browser.ask("Seen")
            asking = asyncio.create_task(other.ask("Long"))
            await until(lambda: other.run)
            answer = await browser.hello()
            self.assertEqual((answer["ok"], answer["protocol"]), (True, "1.0"))
            listed = [(run["run"], run["chat"], run["delivered"]) for run in answer["runs"]]
            self.assertEqual(listed, [(other.run, other.chat, False)])
            self.assertEqual((await bob.hello())["runs"], [])
            await other.event("stop")
            await asking

    async def test_what_the_page_said_reaches_the_tools_until_it_is_too_old(self):
        seen = []

        async def brain(ctx):
            seen.append(ctx.screen.hello and ctx.screen.hello["selfcheck"]["failed"])
            ctx.text("Done.")

        async with Rig(brain, limits={"hello_seconds": 0.2}) as rig, rig.browser() as browser:
            await browser.ask("Before")
            await browser.hello(selfcheck={"ok": False, "failed": ["chat.panel"]})
            await browser.ask("With")
            await asyncio.sleep(0.25)
            await browser.ask("Later")
        self.assertEqual(seen, [None, ["chat.panel"], None])

    async def test_every_message_of_the_page_keeps_it_known(self):
        async def brain(ctx):
            if ctx.question == "Point":
                await ctx.screen.send("point", {})
            ctx.text("known" if ctx.screen.hello else "forgotten")

        async with Rig(brain, limits={"hello_seconds": 0.4}) as rig, rig.browser(screen={"point": {}}) as browser:
            async def an_event():
                await browser.event("cite_shown", widget="w-1")

            async def an_event_of_a_run_nobody_knows():
                await browser.event("cite_shown", run="r_none", widget="w-1")

            async def a_result():
                await browser.ask("Point")

            async def a_resume():
                await browser.call("POST", f"/v1/runs/{browser.run}/resume")

            await browser.hello()
            await browser.ask("First")
            for speak in (an_event, an_event_of_a_run_nobody_knows, a_result, a_resume):
                await asyncio.sleep(0.25)
                await speak()
                await asyncio.sleep(0.25)
                self.assertEqual((await browser.ask("And now?")).text, "known", speak.__name__)
                await browser.hello()
            await asyncio.sleep(0.45)
            self.assertEqual((await browser.ask("And now?")).text, "forgotten")

    async def test_two_tabs_of_one_user_do_not_overwrite_each_other(self):
        async def brain(ctx):
            seen.append(ctx.screen.shows_text)
            ctx.text(ctx.screen.hello["layout"])

        seen = []
        async with Rig(brain) as rig, rig.browser() as desk, rig.browser() as phone, rig.browser() as new:
            await desk.hello(live_text=True)
            await phone.hello(layout="phone")
            self.assertEqual([(await tab.ask("Which?")).text for tab in (desk, phone, desk)],
                             ["desktop", "phone", "desktop"])
            self.assertEqual(seen, [True, False, True])
            # A chat that no page named yet: the user's page that spoke last.
            self.assertEqual((await new.ask("Which?")).text, "phone")
            # A page that names no chat may be any of them, so what it says last counts.
            await desk.hello(named=False, layout="phone")
            self.assertEqual((await desk.ask("Which?")).text, "phone")
            await desk.hello()
            self.assertEqual((await desk.ask("Which?")).text, "desktop")

    async def test_the_pages_of_a_user_are_kept_within_a_number(self):
        async def brain(ctx):
            ctx.text("Done.")

        async with Rig(brain) as rig:
            desk = Desk(Limits(chats_per_user=3, hello_seconds=0.1))
            for number in range(9):
                desk.receive(rig.runs, BOB, {"type": "hello", "n": number}, f"chat-{number}")
            self.assertEqual(sorted(desk._pages[BOB]), ["chat-5", "chat-6", "chat-7", "chat-8"])
            self.assertEqual(desk.hello_of(BOB, "chat-6")["n"], 6)
            await asyncio.sleep(0.12)
            desk.sweep()
            self.assertEqual((desk._pages, desk.knows(BOB)), ({}, False))

    async def test_hello_lists_the_newest_run_of_every_chat_and_this_tabs_own_first(self):
        async def brain(ctx):
            ctx.text("Some text.")
            await until(lambda: ctx.run.stream is None)

        async with Rig(brain) as rig, rig.browser() as browser:
            await browser.hello()
            for chat in ("first", "first", *(f"chat-{number}" for number in range(7))):
                browser.chat = chat
                await browser.ask(f"Asked in {chat}", cut=lambda name, _: name == "copilotMessageChunk")
                await until(lambda: not rig.last_run().live)
            browser.chat = "first"
            listed = (await browser.hello())["runs"]
            self.assertEqual([run["chat"] for run in listed],
                             ["first", *(f"chat-{number}" for number in reversed(range(7)))])
            newest = next(run for run in rig.runs.of(browser.user) if run.chat.id == "first")
            self.assertEqual(listed[0]["run"], newest.id)

    async def test_the_end_of_a_tour_is_news_for_the_next_question(self):
        news = []

        async def brain(ctx):
            news.append(ctx.page_news)
            ctx.text("Done.")

        async with Rig(brain) as rig, rig.browser() as browser:
            await browser.ask("Show me around")
            run = rig.last_run()
            await browser.event("cite_shown", widget="w-1")
            await browser.event("tour_ended", finished=False, at_step=3, of=5)
            await browser.ask("What was that?")
            await browser.ask("And now?")
        data = {"finished": False, "at_step": 3, "of": 5}
        self.assertEqual(news, [[], [{"name": "tour_ended", "data": data}], []])
        recorded = [event["data"] for event in run.events if event["type"] == "screen"]
        self.assertEqual([(item["name"], item["phase"], item["ok"]) for item in recorded],
                         [("cite_shown", "event", True), ("tour_ended", "event", False)])

    async def test_stop_before_the_page_knows_the_run_names_the_chat(self):
        async def brain(ctx):
            ctx.text("Some text.")
            await asyncio.sleep(30)

        def stop(run, chat):
            return {"type": "event", "v": 1, "run": run, "name": "stop", "data": {"chat": chat}}

        async with Rig(brain) as rig, rig.browser() as one, rig.browser() as two, rig.browser(user=BOB) as bob:
            asking = [asyncio.create_task(tab.ask("Go")) for tab in (one, two)]
            await until(lambda: one.run and two.run)
            first, second = (rig.runs.get(tab.user, tab.run) for tab in (one, two))

            refused = await bob.call("POST", "/v1/screen", json=stop(None, one.chat))
            self.assertEqual((refused.status_code, first.live), (403, True))
            # A run that is named counts, whatever the chat says.
            self.assertEqual(await one.tell(stop(second.id, one.chat)), {"ok": True})
            self.assertEqual((first.state, second.state), ("running", "stopped"))
            self.assertEqual(await one.tell(stop("r_none", one.chat)), {"ok": True})
            self.assertTrue(first.live)
            self.assertEqual(await one.tell(stop(None, one.chat)), {"ok": True})
            self.assertEqual((first.state, first.events[-1]["data"]["reason"]), ("stopped", "user"))
            await asyncio.gather(*asking)
            # Nothing runs there any more, or ever did.
            for chat in (one.chat, "another", None):
                self.assertEqual(await one.tell(stop(None, chat)), {"ok": True})

    async def test_nothing_goes_to_the_page_after_a_stop(self):
        """Also from a tool that works on in a task of its own."""
        tried = []

        async def brain(ctx):
            async def works_on():
                await until(lambda: not ctx.run.live)
                for name in ("open", "point", "read", "confirm"):
                    try:
                        await ctx.screen.send(name)
                    except RunEnded:
                        tried.append(name)

            brain.task = asyncio.create_task(works_on())
            ctx.text("Some text.")
            await asyncio.sleep(30)

        async with Rig(brain) as rig, rig.browser(screen=dict.fromkeys(("open", "point", "read", "confirm"), {})) as browser:
            await browser.hello()
            asking = asyncio.create_task(browser.ask("Go"))
            await until(lambda: browser.run)
            await browser.event("stop")
            await asyncio.gather(asking, brain.task)
        self.assertEqual((tried, browser.commands), (["open", "point", "read", "confirm"], []))

    async def test_only_the_last_news_wait_for_the_next_question(self):
        news = []

        async def brain(ctx):
            news.extend(item["data"]["at_step"] for item in ctx.page_news)
            ctx.text("Done.")

        async with Rig(brain) as rig, rig.browser() as browser:
            await browser.ask("Show me around")
            for step in range(15):
                await browser.event("tour_ended", at_step=step)
            await browser.ask("What was that?")
        self.assertEqual(news, list(range(5, 15)))

    async def test_messages_that_mean_nothing_do_no_harm(self):
        async def brain(ctx):
            ctx.text("Done.")

        async with Rig(brain) as rig, rig.browser() as browser:
            for message in ({}, {"type": "else"}, [], "hello"):
                self.assertEqual((await browser.tell(message))["error"], "bad_message")
            self.assertEqual(await browser.event("stop", run="r_none"), {"ok": True})
            self.assertEqual((await browser.tell({"type": "result"}))["error"], "unknown_or_expired")
            broken = await browser.call("POST", "/v1/screen", content=b"{")
            self.assertEqual((broken.status_code, broken.json()["error"]), (200, "bad_body"))

    async def test_screen_command_by_hand(self):
        async def brain(ctx):
            self.fail("a command never reaches the brain")

        opened = {"open": lambda args: {"path": f"/app/{args['page']}"}}
        async with Rig(brain, debug_commands=True) as rig, rig.browser(screen=opened) as browser:
            turn = await browser.ask('/screen open {"page":"connections"}')
        self.assertIn('"path": "/app/connections"', turn.text)
        self.assertEqual(browser.commands[0]["timeout_ms"], 10000)  # From page/tools.json.


class AfterARestart(unittest.IsolatedAsyncioTestCase):
    """The page said hello to the server before this one, and says it again only minutes later."""

    async def brain(self, ctx):
        hello = ctx.screen.hello
        ctx.text(hello["layout"] if hello else "no page")
        if ctx.question == "Long":
            await asyncio.sleep(0.5)
            ctx.text(", the rest")

    async def test_the_page_is_asked_whether_it_is_there(self):
        async with Rig(self.brain, limits={"meet_seconds": 5, "no_page_seconds": 0.1}) as rig:
            async with rig.browser(screen={"where": {}}) as browser:
                turn = await browser.ask("Go")
                self.assertEqual(turn.text, "desktop")
                [command] = browser.commands
                self.assertEqual((command["name"], command["args"]), ("where", {}))
                kinds = [data["kind"] if name == "screenState" else name for name, data in turn.replies[0].events]
                self.assertEqual(kinds[:3], ["run", "map", "screenCommand"])

                # It is known from now on: asked once, and a reload does not stop the run.
                await browser.ask("Long", cut=lambda name, _: name == "copilotMessageChunk")
                await until(lambda: not rig.last_run().live)
                self.assertEqual((len(browser.commands), rig.last_run().state), (1, "done"))

    async def test_the_answer_of_the_page_is_its_hello(self):
        async def brain(ctx):
            seen.append((ctx.screen.hello, ctx.screen.shows_text))
            ctx.text("Done.")

        # What `where` answers: all that hello says but its `type` and its `page`, which stands beside `data`.
        said = {"protocol": "1.1", "build": "7", "layout": "phone", "live_text": True, "theme": "dark",
                "selfcheck": {"ok": False, "failed": ["chat.panel"]}, "tour": None, "dropped": 0}
        page = {"path": "/app/d-1", "name": "dashboard", "chat": "here"}
        for data, shows_text in ((said, True), (said | {"live_text": False}, False)):
            seen = []
            async with Rig(brain, limits={"meet_seconds": 5}) as rig, rig.browser(screen={"where": data}) as browser:
                await browser.ask("Go")
                await browser.ask("And now?")
                self.assertEqual(seen, [({"type": "hello", "v": 1, **data, "page": page}, shows_text)] * 2)
                self.assertEqual(len(browser.commands), 1)

    async def test_an_older_page_answers_where_without_saying_what_it_can_do(self):
        async def brain(ctx):
            seen.append((ctx.screen.hello["protocol"], ctx.screen.hello["layout"], ctx.screen.shows_text))
            ctx.text("Done.")

        for data in ({}, None, [], {"live_text": True}, {"protocol": None, "live_text": True}):
            seen = []
            async with Rig(brain, limits={"meet_seconds": 5}) as rig, rig.browser(screen={"where": data}) as browser:
                await browser.ask("Go")
            self.assertEqual(seen, [("1.0", "desktop", False)], data)

    async def test_a_page_that_runs_no_commands_is_a_phone(self):
        refused = {"ok": False, "error": {"code": "unsupported", "message": "No screen tools on a phone."}}
        async with Rig(self.brain, limits={"meet_seconds": 5}) as rig:
            async with rig.browser(screen={"where": refused}) as browser:
                self.assertEqual((await browser.ask("Go")).text, "phone")
                # What a page says of itself counts more than what was guessed.
                await browser.hello()
                self.assertEqual((await browser.ask("Go")).text, "desktop")

    async def test_an_answer_that_comes_late_counts_from_then_on(self):
        async def brain(ctx):
            before = ctx.screen.hello
            await until(lambda: ctx.screen.hello)
            ctx.text(f"{before}, then {ctx.screen.hello['layout']}")

        async def slow(_):
            await asyncio.sleep(0.3)
            return {}

        async with Rig(brain, limits={"meet_seconds": 0.05}) as rig, rig.browser(screen={"where": slow}) as browser:
            self.assertEqual((await browser.ask("Go")).text, "None, then desktop")

    async def test_without_a_page_script_one_question_waits_a_moment_and_the_next_do_not(self):
        async with Rig(self.brain, limits={"meet_seconds": 0.1}) as rig, rig.browser() as browser:
            for _ in range(3):
                turn = await browser.ask("Go")
                self.assertEqual(turn.text, "no page")
                # A page that is not there says nothing about the screen tools of the run.
                self.assertFalse(rig.last_run().screen_off)
            self.assertEqual([command["name"] for command in browser.commands], ["where"])

    async def test_a_page_that_said_hello_is_not_asked(self):
        async with Rig(self.brain, limits={"meet_seconds": 5}) as rig, rig.browser() as browser:
            await browser.hello()
            self.assertEqual((await browser.ask("Go")).text, "desktop")
            self.assertEqual(browser.commands, [])


if __name__ == "__main__":
    unittest.main()
