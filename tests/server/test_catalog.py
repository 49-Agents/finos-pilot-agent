"""`find_data`, `workspace_map` and `go_to` on W1's recorded requests and workspace answers."""

import asyncio
import json
import re
import time
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

from fake_browser import Rig

from server import wire
from server.registry import Registry
from server.tools import TOOLS
from server.tools.catalog import Catalog, Shelf, as_map, current_dashboard, tabs_of

FIXTURES = Path(__file__).parent / "fixtures"
FIXTURE_DASHBOARD = "2a24d4e1-440d-4093-8a25-fa07805fb6e7"
TOUR = "40451e27-9560-4a36-af7d-4af286211baf"  # the other dashboard of the recorded snapshot


def recorded(name, **more):
    body = json.loads((FIXTURES / "requests" / f"{name}.json").read_text())["body"]
    return {key: value for key, value in body.items() if key != "messages"} | more


def answers(folder, name):
    return json.loads((FIXTURES / "results" / folder / f"{name}.json").read_text())["data"]


def replay(table):
    """`execute_agent_tool` answered from W1's recordings, by tool name."""

    def answer(arguments):
        picked = table[arguments["tool_name"]]
        if callable(picked):
            picked = picked(arguments["parameters"])
        return answers("workspace", picked)

    return answer


class Brain:
    def __init__(self):
        self.script, self.results, self.seconds = [], [], []

    async def __call__(self, ctx):
        for name, args in self.script.pop(0):
            started = time.process_time()  # the work itself: this machine is shared
            self.results.append(await ctx.tools.run(ctx, name, args))
            self.seconds.append(time.process_time() - started)
        ctx.text("Done.")


@asynccontextmanager
async def workspace(request, **browser):
    brain = Brain()
    async with Rig(brain, tools=Registry(TOOLS)) as rig, rig.browser(request=request, **browser) as tab:

        async def ask(*calls, question="Go on"):
            brain.script.append(list(calls))
            brain.results, brain.seconds = [], []
            turn = await tab.ask(question)
            return brain.results, turn

        yield SimpleNamespace(ask=ask, rig=rig, tab=tab, brain=brain)


def find(query):
    return ("find_data", {"query": query})


def lines(result):
    return [line for line in result.text.split("\n") if line.startswith("- ")]


class DeletedTab(unittest.TestCase):
    def test_only_placed_widgets_are_listed_when_layout_is_known(self):
        tabs = [
            {"tab_id": "overview", "widgets": [{"widget_uuid": "live", "name": "Live"}],
             "layout": [{"widget_uuid": "live"}]},
            {"tab_id": "deleted", "widgets": [{"widget_uuid": "lost", "name": "Lost"}], "layout": []},
        ]
        dashboard = {"id": "d", "tabs": tabs}
        request = {"workspace_state": {"current_dashboard_uuid": "d", "current_dashboard_info": dashboard},
                   "widgets": {"secondary": [{"uuid": "live", "widget_id": "live", "name": "Live"},
                                              {"uuid": "lost", "widget_id": "lost", "name": "Lost"}]}}
        self.assertEqual([w.uuid for w in Catalog(request, Shelf()).instances], ["live"])
        for mapped in (as_map(dashboard), wire.open_dashboard(request)):
            self.assertEqual([w["uuid"] for tab in mapped["tabs"] for w in tab["widgets"]], ["live"])
        # An artifact that was moved is named on the tab it was made for and placed on the one it stands on.
        moved = {"id": "d", "current_tab_id": "week", "tabs": [
            {"tab_id": "risk", "tab_name": "Risk", "widgets": [{"widget_uuid": "limits"}, {"widget_uuid": "pinned"}],
             "layout": [{"widget_uuid": "limits"}]},
            {"tab_id": "week", "tab_name": "Week", "widgets": [], "layout": [{"widget_uuid": "pinned"}]},
        ]}
        self.assertEqual([[w["widget_uuid"] for w in tab["widgets"]] for tab in tabs_of(moved)], [["limits"], ["pinned"]])
        request = {"workspace_state": {"current_dashboard_uuid": "d", "current_dashboard_info": moved},
                   "widgets": {"secondary": [{"uuid": "pinned", "widget_id": "pinned", "name": "Pinned"}]}}
        pinned = next(w for w in Catalog(request, Shelf()).instances if w.uuid == "pinned")
        self.assertEqual((pinned.tab, pinned.current_tab), ("Week", True))
        unknown = {"id": "d", "tabs": [{k: v for k, v in tab.items() if k != "layout"} for tab in tabs]}
        self.assertEqual(sum(len(tab["widgets"]) for tab in tabs_of(unknown)), 2)
        no_tabs = {"id": "d", "tabs": [{"tab_id": "__no_tab__", "widgets": tabs[1]["widgets"], "layout": []}]}
        self.assertEqual(len(tabs_of(no_tabs)[0]["widgets"]), 1)


class FindData(unittest.IsolatedAsyncioTestCase):
    async def test_uncertified_widget_list_is_read_again_on_the_next_search(self):
        request = recorded("first-turn")
        request["widgets"]["extra"] = []
        request["tools"] = [tool for tool in request["tools"] if tool["tool_name"] == "list_available_widgets"]
        async with workspace(request, functions={
            "execute_agent_tool": replay({"list_available_widgets": "list_available_widgets--all"})
        }) as w:
            [first, second], turn = await w.ask(find("company"), find("city"))
        self.assertIn("Reference backend/", first.text)
        self.assertIn("Reference backend/", second.text)
        self.assertEqual([call["input_arguments"]["tool_name"] for call in turn.calls],
                         ["list_available_widgets", "list_available_widgets"])

    async def test_dashboard_widgets_missing_from_secondary_remain_searchable(self):
        request = recorded("on-dashboard")
        # The recording has a cut-down catalog; use the full catalog from first-turn and empty secondary.
        request["widgets"]["extra"] = recorded("first-turn")["widgets"]["extra"]
        request["widgets"]["secondary"] = []
        async with workspace(request) as w:
            [found, overview], _ = await w.ask(find("Dependent dropdowns"), find(""))
        self.assertIn("Reference backend/param_dependent_dropdown", found.text)
        self.assertIn("widget:2b97d38d", found.text)
        self.assertIn("on screen, tab Overview; read it by this id", found.text)
        self.assertIn("widget:2b97d38d", overview.text)
        catalog = Catalog(request, Shelf())
        self.assertEqual(catalog.resolve("Dependent dropdowns").uuid, "2b97d38d-62aa-43d2-b4bd-886ffa19e71f")
        self.assertFalse(catalog.resolve("Reference backend/param_dependent_dropdown").uuid)

    def test_recorded_dashboard_widgets_are_also_in_the_request(self):
        for path in (FIXTURES / "requests").glob("*.json"):
            request = recorded(path.stem)
            widgets = request.get("widgets") or {}
            present = {w.get("uuid") for group in ("primary", "secondary") for w in widgets.get(group) or []}
            for tab in tabs_of(current_dashboard(request)):
                for widget in tab["widgets"]:
                    self.assertIn(widget["widget_uuid"], present, path.name)

    async def test_two_thousand_widgets_answer_quickly_with_at_most_eight_hits(self):
        topics = ["yield", "exposure", "liquidity", "margin", "curve", "spread", "volume", "rating", "cash", "risk"]
        desks = ["rates", "credit", "equity", "commodity", "treasury"]
        widgets = [
            {
                "origin": f"Backend {n % 7}", "widget_id": f"{topics[n % 10]}_{desks[n % 5]}_{n}",
                "name": f"{topics[n % 10].title()} of the {desks[n % 5]} desk, view {n}",
                "description": f"Daily {topics[n % 10]} figures for {desks[n % 5]} by counterparty and currency",
                "category": "Markets", "widget_type": "table",
                "params": [{"name": "as_of", "type": "date", "default_value": "2026-12-28"}],
            }
            for n in range(2000)
        ]
        request = {"widgets": {"primary": [], "secondary": [], "extra": widgets}, "tools": []}
        times = []
        for _ in range(3):  # each in a chat of its own; the fastest counts, because the machine may be busy with others
            async with workspace(request) as w:
                [result], turn = await w.ask(find("credit spread exposure by currency"))
                times.append(w.brain.seconds[0])
        elapsed = min(times)

        self.assertEqual(turn.calls, [])
        self.assertLess(elapsed, 0.1, f"took {elapsed * 1000:.0f} ms")
        self.assertTrue(1 <= len(lines(result)) <= 8, result.text)
        self.assertLessEqual(len(result.text), 1200)
        self.assertIn("Backend ", lines(result)[0])
        self.assertIn("credit", lines(result)[0])
        self.assertIn("as_of=2026-12-28", lines(result)[0])
        self.assertRegex(
            result.text.split("\n")[-1],
            r"^Not shown: 28\d more of Backend \d(, 28\d of Backend \d){4}, 5\d\d of other sources\. Search again with ",
        )

    async def test_the_recorded_catalog_finds_a_widget_that_is_on_no_dashboard(self):
        async with workspace(recorded("first-turn"), functions={
            "execute_agent_tool": replay({"manage_backends": "manage_backends--list"})
        }) as w:
            [company, dependent, nothing, _], turn = await w.ask(
                find("company performance revenue"), find("choose a city"), find("zebra migration"), find("parrot migration")
            )

        self.assertEqual([call["input_arguments"]["tool_name"] for call in turn.calls], ["manage_backends"])
        self.assertTrue(lines(company)[0].startswith("- Reference backend/company_performance"), company.text)
        self.assertIn("company=alder (look up)", lines(company)[0])
        self.assertIn("param_dependent_dropdown", lines(dependent)[0])
        self.assertIn("country=", lines(dependent)[0])
        # The request still lists the widgets of a dashboard that is no longer open: none is on screen.
        self.assertNotIn("on screen", company.text + dependent.text)
        self.assertEqual(
            nothing.text,
            "Nothing matches 'zebra migration'.\nNot shown: 31 of Reference backend, 2 of Workspace. "
            "Search again with other words or with a source's name.",
        )

    async def test_a_search_finds_words_that_mean_the_same_and_says_what_it_left_out(self):
        """A search for a company's results finds filings among the closest matches."""
        research = {f"- Harbor Lane Research/{name}" for name in ("filings", "filing_text")}
        request = json.loads((Path(__file__).parent / "data_fixtures" / "catalog-demo.json").read_text())
        async with workspace(request) as w:
            [asked, release, profit, risk, rows, nothing], _ = await w.ask(
                find("Intel guidance third quarter earnings reporting date news"), find("8-K"), find("P&L"),
                find("VaR of each name"), find("book"), find("zebra migration"),
            )
        for result in (asked, release):
            heads = [re.match(r"- (?:Harbor Lane \w+/\w+|skill:[\w-]+)", line)[0] for line in lines(result)]
            self.assertTrue(research & set(heads), result.text)
        self.assertEqual(len(lines(asked)), 8)
        self.assertRegex(asked.text.split("\n")[-1], r"^Not shown: \d+ more of Harbor Lane Portfolio, 4 of Harbor Lane Market, ")
        self.assertIn("Portfolio/daily_pnl", lines(profit)[0])
        self.assertIn("Research/risk_figures", lines(risk)[0])
        self.assertIn("Portfolio/positions", rows.text)
        self.assertRegex(nothing.text, r"\nNot shown: \d+ of Harbor Lane Portfolio, \d of Harbor Lane Market, ")

    async def test_what_is_on_screen_says_so_with_its_tab_and_current_values(self):
        async with workspace(recorded("on-dashboard")) as w:
            [result], _ = await w.ask(find("dependent dropdown city"))

        first = lines(result)[0]
        self.assertIn("param_dependent_dropdown", first)
        self.assertIn("on screen", first)
        self.assertIn("tab ", first)
        self.assertIn("city=harborview", first)

    async def test_an_empty_query_gives_an_overview(self):
        async with workspace(recorded("first-turn")) as w:
            [result], _ = await w.ask(find(""))

        self.assertIn("Reference backend: 31", result.text)
        self.assertIn("Workspace: 2", result.text)
        self.assertLessEqual(len(result.text), 1200)

    async def test_skills_and_loaded_tables_are_found_too(self):
        data = answers("native", "get_widget_data--three-sources")
        async with workspace(recorded("first-turn"), functions={"get_widget_data": [data[0]]}) as w:
            _, turn = await w.ask(("read_data", {"sources": [{"id": "Reference backend/html_table_widget"}]}))
            [skill, table], _ = await w.ask(find("how to read a row table"), find("sector quantity weight"))

        self.assertEqual(len(turn.calls), 1)
        self.assertIn("skill:read-rows", skill.text)
        self.assertTrue(any(line.startswith("- t1") for line in lines(table)), table.text)


class Maps(unittest.IsolatedAsyncioTestCase):
    async def test_the_map_is_read_once_and_goes_to_the_page(self):
        tools = replay({"get_workspace_snapshot": "get_workspace_snapshot--with-tabs"})
        # The page was loaded with our agent already chosen, so their list of options lacks `mcp-tools`:
        # the tools themselves decide.
        request = recorded("on-dashboard", tools=recorded("first-turn")["tools"])
        request["workspace_options"].pop("mcp-tools", None)
        async with workspace(request, functions={"execute_agent_tool": tools}) as w:
            [first], turn = await w.ask(("workspace_map", {}))
            [second], again = await w.ask(("workspace_map", {}))
            known = w.rig.runs.chat("ann@example.com", w.tab.chat).dashboards

        self.assertEqual([c["input_arguments"]["tool_name"] for c in turn.calls], ["get_workspace_snapshot"])
        self.assertEqual(again.calls, [], "kept for five minutes")
        self.assertEqual(first.text, second.text)
        self.assertIn('Open now: "zz-fixtures"', first.text)
        self.assertIn("tab zz pin", first.text)
        self.assertIn("Company performance (375afa5f-35e7-4ca9-a89a-9a1a44abb25b)", first.text)
        self.assertIn(f"Reference backend tour (id {TOUR}): 15 widgets, 3 tabs", first.text)
        self.assertIn("The user is Admin and may add data connections.", first.text)
        overview, pinned = known[FIXTURE_DASHBOARD]["tabs"]
        self.assertEqual(overview["name"], "Overview")
        self.assertEqual(pinned["widgets"][0]["name"], "Company performance")
        self.assertIn("uuid", pinned["widgets"][0])

    async def test_another_dashboard_is_read_and_its_widgets_can_then_be_named(self):
        tools = replay(
            {
                "get_workspace_snapshot": "get_workspace_snapshot--with-tabs",
                "manage_dashboard": "manage_dashboard--read-tabs",
                "read_widget": "read_widget--markdown",
            }
        )
        request = recorded("first-turn")
        async with workspace(request, functions={"execute_agent_tool": tools}) as w:
            [mapped], turn = await w.ask(("workspace_map", {"dashboard": "Reference backend tour"}))
            names = [c["input_arguments"]["tool_name"] for c in turn.calls]
            [read], turn = await w.ask(("read_data", {"sources": [{"id": "zz-dependent renamed"}]}))

        self.assertEqual(names, ["get_workspace_snapshot", "manage_dashboard"])
        self.assertIn("zz-dependent renamed (9f56aa7e", mapped.text)
        [call] = turn.calls
        self.assertEqual(
            call["input_arguments"]["parameters"],
            {"widget_uuid": "9f56aa7e-3d95-4b67-b26e-9db524d1927f", "dashboard_id": TOUR},
        )
        self.assertTrue(read.ok, read.text)

    async def test_without_workspace_tools_only_the_open_dashboard_is_known(self):
        request = recorded("on-dashboard", tools=[])
        async with workspace(request) as w:
            [mapped, unknown], turn = await w.ask(
                ("workspace_map", {}), ("workspace_map", {"dashboard": "Somewhere else"})
            )

        self.assertEqual(turn.calls, [])
        self.assertIn("only the open one is known", mapped.text)
        self.assertIn("zz-native-note", mapped.text)
        self.assertFalse(unknown.ok)
        self.assertIn("No dashboard is called 'Somewhere else'. There are: zz-fixtures.", unknown.text)


class GoTo(unittest.IsolatedAsyncioTestCase):
    async def test_a_tab_is_opened_by_its_name_and_an_unknown_one_is_refused_first(self):
        tools = replay({"navigate_workspace": "navigate_workspace--tab"})
        request = recorded("on-dashboard", tools=recorded("first-turn")["tools"])
        async with workspace(request, functions={"execute_agent_tool": tools}) as w:
            [opened, refused], turn = await w.ask(("go_to", {"tab": "Overview"}), ("go_to", {"tab": "Nowhere"}))

        [call] = turn.calls
        self.assertEqual(
            call["input_arguments"]["parameters"],
            {"operation": "tab", "dashboard_id": FIXTURE_DASHBOARD, "tab_id": "overview"},
        )
        self.assertIn('tab Overview of "zz-fixtures"', opened.text)
        self.assertIn("Its tabs: Overview, zz pin.", refused.text)

    async def test_a_dashboard_is_found_by_name_through_the_snapshot(self):
        tools = replay(
            {
                "get_workspace_snapshot": "get_workspace_snapshot--with-tabs",
                "navigate_workspace": "navigate_workspace--dashboard",
            }
        )
        async with workspace(recorded("first-turn"), functions={"execute_agent_tool": tools}) as w:
            [opened], turn = await w.ask(("go_to", {"dashboard": "reference backend tour"}))

        self.assertEqual(
            turn.calls[-1]["input_arguments"]["parameters"], {"operation": "dashboard", "dashboard_id": TOUR}
        )
        self.assertTrue(opened.ok, opened.text)

    async def test_without_their_tool_the_model_is_told_to_say_where_to_click(self):
        async with workspace(recorded("on-dashboard", tools=[])) as w:
            [result], turn = await w.ask(("go_to", {"tab": "Overview"}))

        self.assertEqual(turn.calls, [])
        self.assertIn("Tell the user where to click", result.text)


if __name__ == "__main__":
    unittest.main()
