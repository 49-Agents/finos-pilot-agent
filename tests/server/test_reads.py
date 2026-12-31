"""`read_data`, `param_options` and attached files, against a browser that answers as W1 recorded theirs."""

import asyncio
import json
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fake_browser import Rig

from server.registry import Registry, ToolError
from server.tools import TOOLS, connections, reads, uploads
from server.tools.catalog import shelf_of

FIXTURES = Path(__file__).parent / "fixtures"
BACKEND = "Reference backend"


def recorded(name):
    """The body of a recorded request, without its messages, with the tools and the whole catalog that the
    first question carried (the other recordings were cut down to a few of each)."""
    body = json.loads((FIXTURES / "requests" / f"{name}.json").read_text())["body"]
    first = json.loads((FIXTURES / "requests" / "first-turn.json").read_text())["body"]
    widgets = body["widgets"] | {"extra": first["widgets"]["extra"] + body["widgets"].get("extra", [])}
    return {key: value for key, value in body.items() if key != "messages"} | {
        "tools": first["tools"], "widgets": widgets,
    }


def answers(folder, name):
    """The `data` of a recorded function result."""
    return json.loads((FIXTURES / "results" / folder / f"{name}.json").read_text())["data"]


def rows(*records):
    return {"items": [{"content": json.dumps(list(records))}]}


class Brain:
    """Calls the tools written for each question, as a model would; a list inside a list runs at once."""

    def __init__(self):
        self.script, self.results = [], []

    async def __call__(self, ctx):
        for step in self.script.pop(0):
            calls = step if isinstance(step, list) else [step]
            self.results += await asyncio.gather(*(ctx.tools.run(ctx, *call) for call in calls))
        ctx.text("Done.")


@asynccontextmanager
async def workspace(request, limits=None, **browser):
    brain = Brain()
    async with Rig(brain, tools=Registry(TOOLS), limits=limits) as rig, rig.browser(request=request, **browser) as tab:

        async def ask(*calls, question="Go on"):
            brain.script.append(list(calls))
            brain.results = []
            turn = await tab.ask(question)
            return brain.results, turn

        yield SimpleNamespace(ask=ask, rig=rig, tab=tab)


def read(*sources, **more):
    """One `read_data` call: ids, or (id, args) pairs."""
    listed = [{"id": s} if isinstance(s, str) else {"id": s[0], "args": s[1]} for s in sources]
    return ("read_data", {"sources": listed, **more})


def echo(arguments):
    """A table for every source, naming the parameters it was read with."""
    return [rows({"widget": s["id"], "args": json.dumps(s["input_args"])}) for s in arguments["data_sources"]]


def notices(rig, code):
    return [e for e in rig.last_run().events if e["type"] == "notice" and e["data"]["code"] == code]


class OneRoundTrip(unittest.IsolatedAsyncioTestCase):
    async def test_three_sources_are_one_call_and_each_card_shows_at_most_five_rows(self):
        many = rows(*({"name": f"item-{n:02d}", "amount": n * 10} for n in range(40)))
        recorded_answers = answers("native", "get_widget_data--three-sources")
        data = [many, recorded_answers[1], recorded_answers[0]]
        async with workspace(recorded("on-dashboard"), functions={"get_widget_data": data}) as w:
            results, turn = await w.ask(
                read(
                    f"{BACKEND}/html_table_widget",
                    (f"{BACKEND}/newsfeed_widget", {"category": "business"}),
                    f"{BACKEND}/param_number",
                )
            )

        self.assertEqual([c["function"] for c in turn.calls], ["get_widget_data"])
        sources = turn.calls[0]["input_arguments"]["data_sources"]
        self.assertEqual(
            [(s["origin"], s["id"], s["input_args"], s.get("widget_uuid", "")[:8]) for s in sources],
            [
                # On screen: named by its uuid, so that their app gives what the user sees.
                (BACKEND, "html_table_widget", {}, "910ebe18"),
                (BACKEND, "newsfeed_widget", {"category": "business"}, ""),
                (BACKEND, "param_number", {"count": 3}, "233b8997"),
            ],
        )
        [result] = results
        self.assertTrue(result.ok, result.text)
        self.assertEqual(result.sources, ["S1", "S2", "S3"])
        self.assertIn("item-00", result.text)
        for unseen in range(5, 39):
            self.assertNotIn(f"item-{unseen:02d}", result.text)
        self.assertLessEqual(len(result.text), 6000)
        self.assertEqual([e for e, _ in turn.rows if e == "WARNING"], [])

    async def test_reads_started_together_share_one_call(self):
        async with workspace(recorded("on-dashboard"), functions={"get_widget_data": echo}) as w:
            results, turn = await w.ask(
                [read(f"{BACKEND}/param_number"), read(f"{BACKEND}/html_table_widget", f"{BACKEND}/param_number")]
            )

        [call] = turn.calls
        self.assertEqual([s["id"] for s in call["input_arguments"]["data_sources"]], ["param_number", "html_table_widget"])
        self.assertTrue(all(result.ok for result in results))
        self.assertEqual(results[0].sources, ["S1"])
        self.assertEqual(sorted(results[1].sources), ["S1", "S2"])

    async def test_a_call_takes_sixteen_sources_and_the_rest_go_next(self):
        def counts(first):
            return read(*((f"{BACKEND}/param_number", {"count": n}) for n in range(first, first + 8)))

        async with workspace(recorded("on-dashboard"), functions={"get_widget_data": echo}) as w:
            results, turn = await w.ask([counts(1), counts(9), counts(17)])

        self.assertEqual([len(c["input_arguments"]["data_sources"]) for c in turn.calls], [16, 8])
        self.assertTrue(all(result.ok for result in results))


class Kept(unittest.IsolatedAsyncioTestCase):
    async def test_the_same_read_again_makes_no_call_until_fresh_is_asked(self):
        async with workspace(recorded("on-dashboard"), functions={"get_widget_data": echo}) as w:
            await w.ask(read(f"{BACKEND}/param_number"))
            [again], turn = await w.ask(read(f"{BACKEND}/param_number"))
            self.assertEqual(turn.calls, [])
            self.assertIn("Already read, not asked again", again.text)
            self.assertIn("param_number", again.text)
            self.assertEqual(again.sources, ["S1"])

            [other], turn = await w.ask(read((f"{BACKEND}/param_number", {"count": 4})))
            self.assertEqual(len(turn.calls), 1, "other parameters are another read")

            [fresh], turn = await w.ask(read(f"{BACKEND}/param_number", fresh=True))
            self.assertEqual(len(turn.calls), 1)
            self.assertNotIn("Already read", fresh.text)

    async def test_a_loaded_table_is_answered_from_the_chat(self):
        async with workspace(recorded("on-dashboard"), functions={"get_widget_data": echo}) as w:
            await w.ask(read(f"{BACKEND}/param_number"))
            [result], turn = await w.ask(read("t1"))

        self.assertEqual(turn.calls, [])
        self.assertTrue(result.ok)
        self.assertIn("param_number", result.text)


class Failures(unittest.IsolatedAsyncioTestCase):
    async def test_partial_reads_are_kept_and_unread_sources_are_named(self):
        ids = ["markdown_widget", "markdown_widget_with_image", "markdown_widget_with_error", "html_widget",
               "html_table_widget", "newsfeed_widget", "pdf_widget"]
        refs = [f"{BACKEND}/{widget_id}" for widget_id in ids]
        calls = []

        async def fetch(ctx, want):
            calls.append(want.widget.widget_id)
            if want.widget.widget_id in ids[:3]:
                return rows({"widget": want.widget.widget_id})
            raise ToolError("round_trips", "limit")

        with mock.patch.object(reads, "_fetch", fetch):
            async with workspace(recorded("on-dashboard"), limits={"round_trips": 10}) as w:
                [first], _ = await w.ask(read(*refs))
                self.assertTrue(first.ok, first.text)
                self.assertEqual(len(first.sources), 3)
                for name in ("HTML widget", "HTML table widget", "News feed widget", "PDF widget"):
                    self.assertIn(name, first.text)
                self.assertIn("The limit of 10 browser calls", first.text)
                self.assertEqual(len(notices(w.rig, "read_failed")), 1)
                [again], _ = await w.ask(read(*refs))
                self.assertTrue(again.ok, again.text)
                self.assertEqual(len(again.sources), 3)
                self.assertEqual(calls.count(ids[0]), 1)
                self.assertEqual(len(calls), 11)

    async def test_lost_answer_and_limit_with_nothing_loaded_name_every_source(self):
        async def fail(ctx, want):
            raise ToolError(code, "failed")

        for code, phrase in (("round_trips", "limit of 10 browser calls"),
                             ("outcome_unknown", "page was reloaded")):
            with self.subTest(code=code), mock.patch.object(reads, "_fetch", fail):
                async with workspace(recorded("on-dashboard"), limits={"round_trips": 10}) as w:
                    [result], _ = await w.ask(read(f"{BACKEND}/html_widget", f"{BACKEND}/pdf_widget"))
                    self.assertFalse(result.ok)
                    self.assertIn("HTML widget", result.text)
                    self.assertIn("PDF widget", result.text)
                    self.assertIn(phrase, result.text)
                    self.assertEqual(len(notices(w.rig, "read_failed")), 1)

    async def test_an_error_inside_an_ok_result_is_a_failed_source_with_a_notice(self):
        data = answers("native", "get_widget_data--three-sources")
        self.assertEqual(data[2]["error_type"], "not_found")

        def answer(arguments):
            return [data[2] if source["id"] == "markdown_widget" else data[0]
                    for source in arguments["data_sources"]]

        with mock.patch.object(reads, "LOADING_SECONDS", (0.01, 0.01)):
            async with workspace(recorded("on-dashboard"), functions={"get_widget_data": answer}) as w:
                [result], turn = await w.ask(read(f"{BACKEND}/html_table_widget", f"{BACKEND}/markdown_widget"))

                self.assertTrue(result.ok, "one of two arrived")
                self.assertIn("could not be read: not_found", result.text)
                self.assertEqual(result.sources, ["S1"])
                self.assertEqual(len(notices(w.rig, "read_failed")), 1)
                self.assertIn("WARNING", [event for event, _ in turn.rows])

                w.tab.functions["get_widget_data"] = [data[2]]
                [failed], turn = await w.ask(read(f"{BACKEND}/markdown_widget"))
                self.assertEqual(len(turn.calls), 1, "a failure is not kept")
                self.assertFalse(failed.ok)
                self.assertEqual(failed.sources, [])

    async def test_an_argument_the_widget_does_not_declare_is_refused_before_any_round_trip(self):
        async with workspace(recorded("on-dashboard"), functions={"get_widget_data": echo}) as w:
            [unknown, value], turn = await w.ask(
                read(f"{BACKEND}/newsfeed_widget", (f"{BACKEND}/param_number", {"zz": 1})),
                read((f"{BACKEND}/param_dependent_dropdown", {"country": "narnia"})),
            )

        self.assertEqual(turn.calls, [])
        self.assertFalse(unknown.ok)
        self.assertIn("has no parameter zz. Its parameters: count.", unknown.text)
        self.assertFalse(value.ok)
        self.assertIn("Choose from: avalon, borealis.", value.text)

    async def test_an_unknown_id_does_not_stop_the_others(self):
        async with workspace(recorded("on-dashboard"), functions={"get_widget_data": echo}) as w:
            [result], turn = await w.ask(read(f"{BACKEND}/param_number", "no such widget"))

        self.assertEqual(len(turn.calls), 1)
        self.assertTrue(result.ok)
        self.assertIn("Not read: Nothing is called 'no such widget'", result.text)


class WhileThePageLoads(unittest.IsolatedAsyncioTestCase):
    """agent-server.md, section 3: their app learns the widgets of a connection some seconds after the page opens."""

    NUMBER, TABLE, WAITING = f"{BACKEND}/param_number", f"{BACKEND}/html_table_widget", "Waiting for the dashboard to finish loading"

    def setUp(self):
        waits = mock.patch.object(reads, "LOADING_SECONDS", (0.02, 0.03))
        waits.start()
        self.addCleanup(waits.stop)
        for name in ("FIRST_WAIT", "NEXT_WAIT"):
            wait = mock.patch.object(connections, name, 0.01)
            wait.start()
            self.addCleanup(wait.stop)

    @staticmethod
    def request():
        request = recorded("on-dashboard") | {"workspace_options": {"show-steps": True}}
        request["tools"] = [tool for tool in request["tools"] if tool["tool_name"] != "manage_backends"]
        return request

    async def test_connection_pending_then_ready_retries_a_catalog_widget(self):
        request = recorded("on-dashboard") | {"workspace_options": {"show-steps": True}}
        unknown = json.loads(answers("workspace", "get_widget_data--unknown-widget")[0]["items"][0]["content"])["data"][0]
        reads_given = iter([[unknown], [rows({"answer": 42})]])
        states = iter(["pending", "success"])

        def backend(_):
            status = next(states)
            return [{"items": [{"content": json.dumps({"ok": True, "data": {"backends": [
                {"name": BACKEND, "status": status, "widget_count": 0 if status == "pending" else 31}
            ]}})}]}]

        async with workspace(request, functions={"get_widget_data": lambda _: next(reads_given), "execute_agent_tool": backend}) as w:
            [result], turn = await w.ask(read(f"{BACKEND}/html_widget"))
            self.assertEqual(notices(w.rig, "read_failed"), [])
        self.assertTrue(result.ok, result.text)
        self.assertNotIn("Widget with id", result.text)
        self.assertIn("Waiting for your data connections to load", [message for _, message in turn.rows])
        self.assertEqual([c["function"] for c in turn.calls], ["get_widget_data", "execute_agent_tool", "execute_agent_tool", "get_widget_data"])

    async def test_unknown_parameter_is_final_without_checking_connections(self):
        request = recorded("on-dashboard")
        entry = json.loads(answers("workspace", "get_widget_data--unknown-param")[0]["items"][0]["content"])["data"][0]
        async with workspace(request, functions={"get_widget_data": [entry]}) as w:
            [result], turn = await w.ask(read(f"{BACKEND}/html_widget"))
        self.assertIn("Its params are", result.text)
        self.assertEqual([call["function"] for call in turn.calls], ["get_widget_data"])

    async def test_unknown_widget_is_final_when_connections_are_ready(self):
        request = recorded("on-dashboard") | {"workspace_options": {"show-steps": True}}
        entry = json.loads(answers("workspace", "get_widget_data--unknown-widget")[0]["items"][0]["content"])["data"][0]
        backend = answers("workspace", "manage_backends--list")
        async with workspace(request, functions={"get_widget_data": [entry], "execute_agent_tool": backend}) as w:
            [result], turn = await w.ask(read(f"{BACKEND}/html_widget"))
            self.assertEqual(notices(w.rig, "read_failed")[0]["data"]["text"],
                             "Could not read “HTML widget”: the workspace does not know this widget.")
        self.assertFalse(result.ok)
        self.assertIn("does not know this widget for this user", result.text)
        self.assertNotIn("Widget with id", result.text)
        self.assertNotIn("Waiting for your data connections to load", [message for _, message in turn.rows])
        self.assertEqual([c["function"] for c in turn.calls], ["get_widget_data", "execute_agent_tool"])

    @staticmethod
    def loading(*unknown, until=99):
        """Their app, which knows the widgets named only from call number `until` on."""
        asked = []

        def answer(arguments):
            asked.append([source["id"] for source in arguments["data_sources"]])
            return [
                {"error_type": "not_found", "content": f"Widget with id {source['id']} not found"}
                if source["id"] in unknown and len(asked) < until else entry
                for source, entry in zip(arguments["data_sources"], echo(arguments), strict=True)
            ]

        return asked, answer

    async def test_a_widget_that_is_there_a_moment_later_is_read_as_if_nothing_had_happened(self):
        asked, answer = self.loading("param_number", until=2)
        async with workspace(self.request(), functions={"get_widget_data": answer}) as w:
            [result], turn = await w.ask(read(self.TABLE, self.NUMBER))
            self.assertEqual(notices(w.rig, "read_failed"), [])

        self.assertEqual(asked, [["html_table_widget", "param_number"], ["param_number"]])
        self.assertEqual((result.ok, result.sources), (True, ["S1", "S2"]))
        self.assertNotIn("not_found", result.text)
        self.assertEqual([m for _, m in turn.rows if m == self.WAITING], [self.WAITING])
        self.assertNotIn("WARNING", [event for event, _ in turn.rows])

    async def test_one_that_stays_unknown_is_told_and_not_waited_for_again(self):
        asked, answer = self.loading("param_number")
        told = (
            "not_found: the workspace does not hand “Number parameter” to this browser now; {}. Either the page had not "
            "finished loading or this user cannot reach the widget's connection. It is not read: answer nothing from it, "
            "say that it could not be read, and that asking again in a moment may help."
        )
        async with workspace(self.request(), functions={"get_widget_data": answer}) as w:
            [result], turn = await w.ask(read(self.NUMBER))
            self.assertEqual((result.ok, len(asked)), (False, 3))
            self.assertIn(told.format("asked three times over 0.05 s"), result.text)
            self.assertEqual([m for event, m in turn.rows if event == "WARNING"], [
                "Could not read “Number parameter”: your data connections were still loading. Ask again in a moment."
            ])

            [again], turn = await w.ask(read(self.NUMBER))
            self.assertEqual(len(asked), 4)
            self.assertIn(told.format("asked several times before, and once more now"), again.text)
            self.assertNotIn(self.WAITING, [m for _, m in turn.rows])

            w.tab.functions["get_widget_data"] = echo  # it is there now, and may be waited for the next time
            [found], _ = await w.ask(read(self.NUMBER))
            self.assertTrue(found.ok)
            self.assertEqual(shelf_of(w.rig.last_run().chat).not_known, {})

    async def test_who_is_not_asked_for_again(self):
        widgets = recorded("on-dashboard")["widgets"]
        library = next(
            widget["widget_id"] for widget in widgets["extra"]
            if widget["origin"] == BACKEND and widget["widget_id"] not in json.dumps(widgets["secondary"])
        )
        closed = recorded("plugin-widgets")
        closed["tools"] = [tool for tool in closed["tools"] if tool["tool_name"] != "read_widget"]
        cases = (  # the request, the widget, its id, the limit of calls, how often it is asked for, what the model reads
            (self.request(), f"{BACKEND}/{library}", library, 10, 3, "asked three times over 0.05 s"),
            (closed, "zz-rows", None, 10, 1, "can only be read while its dashboard is open"),
            (self.request(), self.NUMBER, "param_number", 3, 1, "to this browser now; asked once. Either"),
            (self.request(), self.NUMBER, "param_number", 5, 2, "to this browser now; asked twice over 0.02 s. Either"),
        )
        for request, ref, unknown, most, calls, told in cases:
            with self.subTest(ref=ref, most=most):
                def answer(arguments):
                    return [{"error_type": "not_found", "content": f"Widget with id {unknown} not found"}]

                async with workspace(request, limits={"round_trips": most}, functions={"get_widget_data": answer}) as w:
                    [result], turn = await w.ask(read(ref))
                self.assertIn(told, result.text)
                self.assertEqual((len(turn.calls), self.WAITING in [m for _, m in turn.rows]), (calls, calls > 1))
        async with workspace(self.request(), limits={"run_seconds": 60}, functions={"get_widget_data": answer}) as w:
            [result], turn = await w.ask(read(self.NUMBER))
            self.assertEqual(len(turn.calls), 1, "no time is left for it")

    async def test_the_values_of_a_parameter_come_a_moment_later_too(self):
        looked_up = answers("native", "get_params_options--three-queries")[1]
        there = iter([{"error_type": "not_found", "content": "Widget not found"}, looked_up])
        async with workspace(self.request(), functions={"get_params_options": lambda _: [next(there)]}) as w:
            [result], turn = await w.ask(("param_options", {"id": "Dependent dropdowns", "param": "city"}))
        self.assertIn("riverside (Riverside)", result.text)
        self.assertEqual((len(turn.calls), [m for _, m in turn.rows].count(self.WAITING)), (2, 1))


class HowAWidgetIsRead(unittest.IsolatedAsyncioTestCase):
    async def test_dashboard_instances_are_resolved_before_one_batched_read(self):
        request = recorded("on-dashboard")
        request["widgets"]["secondary"] = []  # as on a first visit
        widgets = [widget for tab in request["workspace_state"]["current_dashboard_info"]["tabs"] for widget in tab["widgets"]]
        refs = [f"widget:{widget['widget_uuid'][:8]}" for widget in widgets]
        numbers = {widget["widget_uuid"]: n for n, widget in enumerate(widgets)}

        def read_widget(arguments):
            n = numbers[arguments["parameters"]["widget_uuid"]]
            widget = {"origin": BACKEND, "widget_id": f"test-{n}", "name": widgets[n]["name"],
                      "params": [], "data_args": {}, "data": [{"number": n}] if n < 3 else None}
            return [{"items": [{"content": json.dumps({"ok": True, "data": {"widget": widget}})}]}]

        async with workspace(request, functions={"execute_agent_tool": read_widget, "get_widget_data": echo}) as w:
            [result], turn = await w.ask(read(*refs))
        self.assertTrue(result.ok, result.text)
        self.assertEqual(len(result.sources), 7)
        self.assertEqual([call["function"] for call in turn.calls], ["execute_agent_tool"] * 7 + ["get_widget_data"])
        self.assertEqual(len(turn.calls[-1]["input_arguments"]["data_sources"]), 4)

    async def test_dashboard_read_leaves_one_browser_call_for_rows(self):
        request = recorded("on-dashboard")
        request["widgets"]["secondary"] = []
        widgets = [widget for tab in request["workspace_state"]["current_dashboard_info"]["tabs"] for widget in tab["widgets"]]
        refs = [f"widget:{widget['widget_uuid'][:8]}" for widget in widgets]
        numbers = {widget["widget_uuid"]: n for n, widget in enumerate(widgets)}

        def read_widget(arguments):
            n = numbers[arguments["parameters"]["widget_uuid"]]
            widget = {"origin": BACKEND, "widget_id": f"test-{n}", "name": widgets[n]["name"],
                      "params": [], "data_args": {}}
            return [{"items": [{"content": json.dumps({"ok": True, "data": {"widget": widget}})}]}]

        async with workspace(request, limits={"round_trips": 5}, functions={"execute_agent_tool": read_widget, "get_widget_data": echo}) as w:
            [result], turn = await w.ask(read(*refs))
        self.assertTrue(result.ok, result.text)
        self.assertEqual(len(result.sources), 4)
        self.assertEqual([call["function"] for call in turn.calls], ["execute_agent_tool"] * 4 + ["get_widget_data"])
        for widget in widgets[4:]:
            self.assertIn(widget["name"], result.text)

    async def test_partial_dashboard_read_is_kept_even_at_the_call_limit(self):
        request = recorded("on-dashboard")
        request["widgets"]["secondary"] = []
        widgets = [widget for tab in request["workspace_state"]["current_dashboard_info"]["tabs"] for widget in tab["widgets"]]
        refs = [f"widget:{widget['widget_uuid'][:8]}" for widget in widgets]
        numbers = {widget["widget_uuid"]: n for n, widget in enumerate(widgets)}

        def read_widget(arguments):
            n = numbers[arguments["parameters"]["widget_uuid"]]
            widget = {"origin": BACKEND, "widget_id": f"test-{n}", "name": widgets[n]["name"],
                      "params": [], "data_args": {}, "data": [{"number": n}]}
            return [{"items": [{"content": json.dumps({"ok": True, "data": {"widget": widget}})}]}]

        options = [answers("native", "get_params_options--three-queries")[1]]
        async with workspace(request, limits={"round_trips": 4},
                             functions={"execute_agent_tool": read_widget, "get_params_options": options}) as w:
            [first, _, again], turn = await w.ask(
                read(*refs), ("param_options", {"id": f"{BACKEND}/param_dependent_dropdown", "param": "city"}),
                read(*refs))
        self.assertTrue(first.ok, first.text)
        self.assertTrue(again.ok, again.text)
        self.assertEqual((len(first.sources), len(again.sources)), (3, 3))
        self.assertEqual([c["function"] for c in turn.calls], ["execute_agent_tool"] * 3 + ["get_params_options"])
        for widget in widgets[3:]:
            self.assertIn(widget["name"], first.text)
            self.assertIn(widget["name"], again.text)

    async def test_dashboard_arguments_and_identity_are_refreshed_per_run(self):
        request = recorded("on-dashboard")
        request["widgets"]["secondary"] = []
        widget = request["workspace_state"]["current_dashboard_info"]["tabs"][0]["widgets"][2]
        ref = f"widget:{widget['widget_uuid'][:8]}"
        found = {"origin": BACKEND, "widget_id": "custom_dropdown", "name": widget["name"],
                 "params": [{"name": "country", "type": "text"}], "data_args": {"country": "old"},
                 "data": [{"country": "old"}]}
        response = [{"items": [{"content": json.dumps({"ok": True, "data": {"widget": found}})}]}]
        async with workspace(request, functions={"execute_agent_tool": response, "get_widget_data": echo}) as w:
            [base, changed, invalid], turn = await w.ask(
                read(ref), read((ref, {"country": "new"})), read((ref, {"unknown": "x"})))
            self.assertTrue(base.ok, base.text)
            self.assertTrue(changed.ok, changed.text)
            self.assertFalse(invalid.ok)
            self.assertIn("has no parameter unknown", invalid.text)
            self.assertEqual([c["function"] for c in turn.calls], ["execute_agent_tool", "get_widget_data"])
            self.assertEqual(turn.calls[-1]["input_arguments"]["data_sources"][0]["input_args"], {"country": "new"})

            [found_again, reread], later = await w.ask(("find_data", {"query": "custom dropdown"}), read(ref))
            self.assertTrue(reread.ok, reread.text)
            self.assertIn(f"{BACKEND}/custom_dropdown", found_again.text)
            self.assertNotIn(ref, found_again.text)
            self.assertEqual([c["function"] for c in later.calls], ["execute_agent_tool"])

    async def test_dashboard_instances_and_catalog_widget_share_one_batch(self):
        request = recorded("on-dashboard")
        request["widgets"]["secondary"] = []
        widgets = request["workspace_state"]["current_dashboard_info"]["tabs"][0]["widgets"][:2]
        refs = [f"widget:{widget['widget_uuid'][:8]}" for widget in widgets]

        def read_widget(arguments):
            uuid = arguments["parameters"]["widget_uuid"]
            widget = {"origin": BACKEND, "widget_id": uuid, "name": uuid, "params": [], "data_args": {}}
            return [{"items": [{"content": json.dumps({"ok": True, "data": {"widget": widget}})}]}]

        async with workspace(request, functions={"execute_agent_tool": read_widget, "get_widget_data": echo}) as w:
            [result], turn = await w.ask(read(*refs, f"{BACKEND}/pdf_widget"))
        self.assertTrue(result.ok, result.text)
        self.assertEqual(len(result.sources), 3)
        self.assertEqual([c["function"] for c in turn.calls], ["execute_agent_tool", "execute_agent_tool", "get_widget_data"])
        self.assertEqual(len(turn.calls[-1]["input_arguments"]["data_sources"]), 3)

    async def test_explicit_arguments_override_read_widget_rows(self):
        request = recorded("on-dashboard")
        request["widgets"]["secondary"] = []
        widget = request["workspace_state"]["current_dashboard_info"]["tabs"][0]["widgets"][2]
        ref = f"widget:{widget['widget_uuid'][:8]}"
        found = {"origin": BACKEND, "widget_id": "custom", "name": widget["name"],
                 "params": [{"name": "country", "type": "text"}], "data_args": {"country": "old"},
                 "data": [{"country": "old"}]}
        response = [{"items": [{"content": json.dumps({"ok": True, "data": {"widget": found}})}]}]
        async with workspace(request, functions={"execute_agent_tool": response, "get_widget_data": echo}) as w:
            [result], turn = await w.ask(read((ref, {"country": "new"})))
        self.assertTrue(result.ok, result.text)
        self.assertEqual([c["function"] for c in turn.calls], ["execute_agent_tool", "get_widget_data"])
        self.assertEqual(turn.calls[-1]["input_arguments"]["data_sources"][0]["input_args"], {"country": "new"})

    async def test_dashboard_name_uses_instance_but_catalog_id_uses_defaults(self):
        request = recorded("on-dashboard")
        # The recording's catalog is replaced by the full first-turn catalog in recorded(); empty secondary.
        request["widgets"]["secondary"] = []
        async with workspace(request, functions={
            "execute_agent_tool": answers("workspace", "read_widget--plugin-backend-open"),
            "get_widget_data": echo,
        }) as w:
            [instance, catalog], turn = await w.ask(read("Dependent dropdowns"), read(f"{BACKEND}/param_dependent_dropdown"))
        self.assertTrue(instance.ok, instance.text)
        self.assertTrue(catalog.ok, catalog.text)
        self.assertEqual([call["function"] for call in turn.calls], ["execute_agent_tool", "get_widget_data"])
        self.assertEqual(turn.calls[0]["input_arguments"]["parameters"]["widget_uuid"],
                         "2b97d38d-62aa-43d2-b4bd-886ffa19e71f")

    async def test_a_widget_of_a_dashboard_left_behind_is_not_named_by_its_uuid(self):
        request = recorded("on-dashboard")
        request["workspace_state"] = request["workspace_state"] | {
            "current_dashboard_uuid": None, "current_dashboard_info": None,
        }
        async with workspace(request, functions={"get_widget_data": echo}) as w:
            _, turn = await w.ask(read(f"{BACKEND}/param_number"))

        [source] = turn.calls[0]["input_arguments"]["data_sources"]
        self.assertNotIn("widget_uuid", source)
        self.assertEqual(source["input_args"], {"count": 3})

    async def test_on_an_empty_dashboard_the_last_ones_widgets_are_not_on_screen(self):
        request = recorded("on-dashboard")
        state = request["workspace_state"]
        empty = {"id": "new-1", "name": "Morning", "current_tab_id": None, "tabs": []}
        request["workspace_state"] = state | {"current_dashboard_uuid": "new-1", "current_dashboard_info": empty}
        async with workspace(request, functions={"get_widget_data": echo}) as w:
            [found, _], turn = await w.ask(("find_data", {"query": "number"}), read(f"{BACKEND}/param_number"))

        self.assertIn("on another dashboard", found.text)
        self.assertNotIn("on screen", found.text)
        [source] = turn.calls[0]["input_arguments"]["data_sources"]
        self.assertNotIn("widget_uuid", source)

    async def test_a_widget_made_from_an_artifact_is_read_with_read_widget(self):
        def tool(arguments):
            self.assertEqual(arguments["tool_name"], "read_widget")
            return answers("workspace", "read_widget--plugin-artifact-closed")

        async with workspace(recorded("plugin-widgets"), functions={"execute_agent_tool": tool}) as w:
            [result], turn = await w.ask(read("zz-rows"))

        [call] = turn.calls
        self.assertEqual(
            call["input_arguments"]["parameters"],
            {"widget_uuid": "5a123715-636b-42cb-b3b6-34cc2c86984d",
             "dashboard_id": "128e18a2-27c0-4070-a1c9-08d4ca2d5b0d"},
        )
        self.assertTrue(result.ok, result.text)
        self.assertIn("Alder Capital", result.text)

    async def test_a_backend_widget_of_a_plugin_type_is_read_by_its_parameters_not_its_uuid(self):
        data = answers("native", "get_widget_data--plugin-backend-closed")
        async with workspace(recorded("plugin-widgets"), functions={"get_widget_data": data}) as w:
            [result], turn = await w.ask(read("zz-w1-data/zz_rows"))

        [source] = turn.calls[0]["input_arguments"]["data_sources"]
        self.assertEqual(source, {"origin": "zz-w1-data", "id": "zz_rows", "input_args": {}})
        self.assertIn("Birchfield Holdings", result.text)


class Options(unittest.IsolatedAsyncioTestCase):
    async def test_listed_values_cost_nothing_and_looked_up_ones_take_the_widgets_other_values(self):
        looked_up = [answers("native", "get_params_options--three-queries")[1]]
        async with workspace(recorded("on-dashboard"), functions={"get_params_options": looked_up}) as w:
            [listed], turn = await w.ask(
                ("param_options", {"id": f"{BACKEND}/param_dependent_dropdown", "param": "country"})
            )
            self.assertEqual(turn.calls, [])
            self.assertIn("avalon, borealis", listed.text)

            call = ("param_options", {"id": "Dependent dropdowns", "param": "city"})
            [first, second], turn = await w.ask(call, call)

        [sent] = turn.calls
        self.assertEqual(
            sent["input_arguments"],
            {"param_options_queries": [{
                "origin": BACKEND, "id": "param_dependent_dropdown", "param": "city",
                "options_endpoint_input_args": {"country": "borealis"},  # what that widget is set to
            }]},
        )
        self.assertEqual(first.text, second.text)
        self.assertIn("riverside (Riverside), eastbrook (Eastbrook)", first.text)

    async def test_an_undeclared_parameter_is_refused_without_a_call(self):
        async with workspace(recorded("on-dashboard")) as w:
            [result], turn = await w.ask(("param_options", {"id": f"{BACKEND}/param_number", "param": "city"}))

        self.assertEqual(turn.calls, [])
        self.assertIn("has no parameter city", result.text)


class AttachedFiles(unittest.IsolatedAsyncioTestCase):
    async def upload(self, w, *files):
        response = await w.tab.call(
            "POST", "/v1/files", files=[("files", file) for file in files], headers={"X-Trace-Id": w.tab.chat}
        )
        self.assertEqual(response.status_code, 200)
        return response.json()

    def attached(self, request, entries):
        """The next request as their app sends it: each file in `primary`, without address or bytes."""
        shown = json.loads((FIXTURES / "upload" / "next-request.json").read_text())
        body = shown.get("body", shown)
        shape = next(w for w in body["widgets"]["primary"] if w["widget_id"].startswith("file-"))
        primary = [
            shape | {"widget_id": f"file-{e['stored_file_uuid']}", "name": e["original_file_name"]}
            for e in entries
        ]
        return request | {"widgets": request["widgets"] | {"primary": primary}}

    async def test_two_files_one_unreadable_give_two_entries_one_failed(self):
        async with workspace(recorded("on-dashboard")) as w:
            entries = await self.upload(
                w, ("limits.csv", b"desk,limit\nrates,100\ncredit,50\n"), ("dump.bin", bytes(range(256)) * 4)
            )
            self.assertEqual([e["original_file_name"] for e in entries], ["limits.csv", "dump.bin"])
            self.assertEqual([e["failed"] for e in entries], [False, True])
            self.assertEqual([e["extension"] for e in entries], ["csv", "bin"])
            self.assertEqual({e["url"] for e in entries}, {""})
            self.assertEqual(len({e["stored_file_uuid"] for e in entries}), 2)
            chat = w.rig.runs.chat("ann@example.com", w.tab.chat)
            kept = shelf_of(chat).files[entries[0]["stored_file_uuid"]]
            self.assertFalse(
                [value for value in vars(kept).values() if isinstance(value, (bytes, bytearray, memoryview))],
                "its tables and texts are all that stays of a file",
            )

            w.tab.request = self.attached(w.tab.request, entries)
            [by_name, found, dump], turn = await w.ask(
                read("limits.csv"), ("find_data", {"query": "limits"}), read("dump.bin")
            )
            [notice] = notices(w.rig, "read_failed")

        self.assertFalse(dump.ok)
        self.assertEqual(dump.label, "Could not read dump.bin")
        self.assertIn("cannot be read", dump.text)
        self.assertIn("Could not read “dump.bin”", notice["data"]["text"])
        self.assertEqual(turn.calls, [], "an attached file is never a round trip")
        self.assertIn("rates", by_name.text)
        self.assertEqual(by_name.sources, ["S1"])
        self.assertIn("limits.csv", found.text)
        self.assertIn("attached file", found.text)

    async def test_a_file_the_server_forgot_is_a_failed_source_that_asks_for_it_again(self):
        gone = [{"stored_file_uuid": "0b6ad5a4-0000-4000-8000-000000000000", "original_file_name": "old.csv"}]
        request = self.attached(recorded("on-dashboard"), gone)
        async with workspace(request) as w:
            [result], turn = await w.ask(read("old.csv"))

            self.assertEqual(turn.calls, [])
            self.assertFalse(result.ok)
            self.assertIn("attach it again", result.text)
            self.assertEqual(len(notices(w.rig, "file_gone")), 1)
            self.assertEqual(result.label, "Could not read old.csv")

    async def test_a_file_over_the_limit_is_refused_and_the_others_are_read(self):
        async with workspace(recorded("on-dashboard")) as w:
            with mock.patch.object(uploads, "MAX_FILE_BYTES", 40):
                entries = await self.upload(w, ("big.csv", b"a,b\n" * 20), ("first.csv", b"desk,limit\nrates,100\n"))
            w.tab.request = self.attached(w.tab.request, entries)
            [big, first], turn = await w.ask(read("big.csv"), read("first.csv"))

        self.assertEqual([entry["failed"] for entry in entries], [True, False])
        self.assertIn("larger than 64 MB", big.text)
        self.assertIn("rates", first.text)
        self.assertEqual(turn.calls, [])


if __name__ == "__main__":
    unittest.main()
