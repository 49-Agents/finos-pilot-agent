"""`show`: which form a table, a chart or figures take, and what cannot be drawn."""

from __future__ import annotations

import copy
import json
import re
import unittest
from datetime import date, timedelta
from html.parser import HTMLParser
from typing import Any
from unittest.mock import patch

import jsonschema
from fake_browser import Rig, Turn
from test_loop import call, play, reading, results, steps

from server import render
from server.config import ROOT
from server.data import Column
from server.registry import Registry, Result
from server.talk import TOOLS
from server.talk.show import MOST_KEPT, shown_in

SECTORS = [
    {"sector": "Tech <b>", "weight": "31.4%", "value": 1200.5, "day": "2026-12-28", "growth": 0.1234},
    {"sector": "Energy", "weight": "-2.3%", "value": 800.25, "day": "2026-12-29", "growth": -0.07},
]
CASH = {"sector": "Cash", "weight": "1.0%", "value": 40.0, "day": "2026-12-30", "growth": 0.0}
NEWEST = max(
    (ROOT / "plugin" / "agent-kit").glob("*/plugin.json"), key=lambda path: [int(n) for n in path.parent.name.split(".")]
)


def kit_of(manifest: Any) -> list[dict[str, Any]]:
    """The kit as a request lists it."""
    return [
        {"plugin": "agent-kit", "widget": widget["id"], "name": widget["id"], "description": "",
         "data_schema": widget["artifact"]["data"]}
        for widget in json.loads(manifest.read_text())["contributes"]["widgets"]
    ]


KIT = kit_of(NEWEST)


async def show(
    *calls: dict[str, Any], rows: list[dict[str, Any]] = SECTORS, kit: list[dict[str, Any]] | None = None
) -> tuple[list[Result], Turn, Any]:
    """Calls `show` on the rows (table t1) and returns the results and what the chat got."""
    found = []

    async def brain(ctx: Any) -> None:
        about = {"kind": "widget", "name": "Sectors", "widget_id": "sectors", "widget_uuid": "w-1", "input_args": {}}
        ctx.data.ingest({"items": [{"content": json.dumps(rows)}]}, about)
        for args in calls:
            found.append(await ctx.tools.run(ctx, "show", {"title": "By sector"} | args))
        ctx.text("End.")

    async with Rig(brain, tools=Registry(TOOLS)) as rig:
        async with rig.browser(request={"plugin_artifacts": kit or []}) as tab:
            turn = await tab.ask("Show me")
            return found, turn, rig.last_run()


def artifacts(turn: Turn) -> list[dict[str, Any]]:
    return [item for reply in turn.replies for item in reply.of("copilotMessageArtifact")]


class Markup(HTMLParser):
    """Counts tags and fails on a document that does not close what it opens."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.open: list[str] = []
        self.count: dict[str, int] = {}
        self.data = ""
        self.feed(text)
        assert not self.open, self.open

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        self.count[tag] = self.count.get(tag, 0) + 1
        if tag != "meta":
            self.open.append(tag)

    def handle_startendtag(self, tag: str, attrs: Any) -> None:
        self.count[tag] = self.count.get(tag, 0) + 1

    def handle_endtag(self, tag: str) -> None:
        assert self.open.pop() == tag, tag

    def handle_data(self, data: str) -> None:
        self.data += data


class Forms(unittest.IsolatedAsyncioTestCase):
    async def test_a_small_table_is_markdown_with_its_source(self) -> None:
        sql = "SELECT sector, weight, value FROM t1"
        [result], turn, run = await show({"as": "table", "sql": sql})
        self.assertTrue(result.ok, result.text)
        self.assertEqual(
            run.answer.text,
            "**By sector**\n\n| Sector | Weight | Value |\n| --- | ---: | ---: |\n"
            "| Tech \\<b\\> | 31.4% | 1,200.50 |\n| Energy | -2.3% | 800.25 |\n\nEnd.",
        )
        cited = turn.replies[0].of("copilotCitationCollection")[0]["citations"]
        self.assertEqual([one["source_info"]["name"] for one in cited], ["Sectors"])
        self.assertEqual([e["data"]["how"] for e in run.events if e["type"] == "artifact"], ["markdown"])
        # The model had not seen these rows, so it reads them now.
        self.assertIn("1200.5", result.text)

    async def test_a_chart_is_an_html_document_that_needs_nothing(self) -> None:
        for args in ({"as": "bar", "x": "sector", "y": ["value"]}, {"as": "line", "y": ["value"]}, {"as": "area", "y": ["weight"]},
                     {"as": "bar", "x": "day", "y": ["value"]}):
            [result], turn, _ = await show(args | {"table": "t1"})
            self.assertTrue(result.ok, result.text)
            [item] = artifacts(turn)
            self.assertEqual((item["type"], item["name"]), ("html", "By-sector"))
            markup = Markup(item["content"])
            self.assertEqual(markup.count["svg"], 2)  # for a low frame and for a high one
            self.assertEqual(markup.count["tr"], 3)  # the values as a table
            self.assertNotRegex(item["content"], r"<script|https?://|<b>|url\(|nan")

    async def test_the_users_own_components_come_first(self) -> None:
        results, turn, run = await show(
            {"as": "table", "sql": "SELECT * FROM t1 UNION ALL SELECT 'Cash', 1.0, 40.0, '2026-12-30', 0.0"},
            {"as": "bar", "table": "t1", "x": "sector", "y": ["value"], "units": {"value": "USD"}},
            {"as": "figures", "sql": "SELECT SUM(value) AS total, MAX(growth) AS best FROM t1",
             "units": {"total": "EUR", "best": "fraction"}},
            {"as": "figures", "table": "t1", "x": "sector", "y": ["value", "growth"], "units": {"growth": "fraction"}},
            kit=KIT,
        )
        self.assertEqual([result.ok for result in results], [True] * 4, results)
        table, chart, one_row, rows = artifacts(turn)
        self.assertEqual({item["type"] for item in (table, chart, one_row, rows)}, {"plugin"})
        self.assertEqual(table["plugin"], {"id": "agent-kit", "widget": "table"})
        self.assertEqual(table["data"]["columns"][1], {"key": "weight", "label": "Weight", "kind": "percent"})
        self.assertEqual(table["data"]["rows"][0]["weight"], 31.4)
        self.assertEqual((chart["data"]["kind"], chart["data"]["currency"]), ("money", "USD"))
        self.assertEqual(chart["data"]["series"], [{"column": "value", "name": "Value"}])
        self.assertEqual(one_row["data"]["rows"], [
            {"label": "Total", "value": 2000.75, "kind": "money", "currency": "EUR"},
            {"label": "Best", "value": 12.34, "kind": "percent"},
        ])
        self.assertEqual(rows["data"]["rows"][1],
                         {"label": "Energy", "value": 800.25, "kind": "number", "change": -7.0, "change_kind": "percent"})
        self.assertEqual(len({item["name"] for item in (table, chart, one_row, rows)}), 4)
        self.assertEqual([e["data"]["how"] for e in run.events if e["type"] == "artifact"], ["plugin"] * 4)

    async def test_a_component_that_does_not_take_the_data_is_passed_over(self) -> None:
        strict = [entry | {"data_schema": {"type": "object", "required": ["something"]}} for entry in KIT]
        with self.assertLogs("agent.render", "WARNING"):
            [result], turn, _ = await show({"as": "table", "table": "t1"}, rows=[*SECTORS, CASH], kit=strict)
        self.assertTrue(result.ok)
        self.assertEqual(artifacts(turn), [])
        self.assertIn("| Sector |", turn.text)

    async def test_figures_without_the_component(self) -> None:
        _, turn, _ = await show({"as": "figures", "table": "t1", "x": "sector", "y": ["value", "weight"]})
        self.assertIn("| Figure | Value | Change |\n| --- | ---: | ---: |\n| Tech \\<b\\> | **1,200.5** | +31.4% |", turn.text)

    async def test_a_calculated_column_named_with_its_scale_is_drawn_in_it(self) -> None:
        rows = [{"quarter": "Q1", "amount": 12_100_000}, {"quarter": "Q2", "amount": 13_400_000}]
        sql = "SELECT quarter, amount / 1e6 AS revenue_usd_m FROM t1"
        _, turn, _ = await show({"as": "bar", "sql": sql}, rows=rows)
        self.assertIn(">In USD millions.</p>", artifacts(turn)[0]["content"])
        _, turn, _ = await show({"as": "bar", "sql": sql}, rows=rows, kit=KIT)
        self.assertEqual({key: artifacts(turn)[0]["data"][key] for key in ("kind", "currency", "y_label")},
                         {"kind": "money", "currency": "USD", "y_label": "USD million"})
        _, turn, _ = await show({"as": "figures", "sql": f"{sql} WHERE quarter = 'Q2'", "y": ["revenue_usd_m"]}, rows=rows)
        self.assertIn("| **13.4 USD million** |", turn.text)

    async def test_years_and_ids_are_written_without_separators(self) -> None:
        rows = [{"year": 2023 + n, "fund_id": 1001 + n, "value": 1200 + n} for n in range(3)]
        _, turn, _ = await show({"as": "table", "table": "t1"}, rows=rows)
        self.assertIn("| 2023 | 1001 | 1,200 |\n| 2024 | 1002 | 1,201 |", turn.text)
        _, turn, _ = await show({"as": "table", "table": "t1"}, rows=rows, kit=KIT)
        rows = rows[:2]
        [table] = artifacts(turn)
        self.assertEqual([column["kind"] for column in table["data"]["columns"]], ["text", "text", "number"])
        for form in ("bar", "line"):
            _, turn, _ = await show({"as": form, "table": "t1", "x": "year", "y": ["value"]}, rows=rows)
            document = artifacts(turn)[0]["content"]
            self.assertIn("<title>2023: 1,200</title>", document)
            self.assertNotIn("2,02", document)
        for kit in (None, KIT):  # the component for figures would write 2,024
            sql = "SELECT MAX(year) AS last_year, SUM(value) AS total FROM t1"
            _, turn, _ = await show({"as": "figures", "sql": sql}, rows=rows, kit=kit)
            self.assertIn("| Last year | **2024** |\n| Total | **2,401** |", turn.text)

    async def test_a_big_table_says_how_much_of_it_is_shown(self) -> None:
        many = [{"name": f"Fund {n}", "note": "x" * 900, "value": n} for n in range(1500)]
        [result], turn, _ = await show({"as": "table", "table": "t1"}, rows=many, kit=KIT)
        data = artifacts(turn)[0]["data"]
        self.assertLess(len(json.dumps(data)), 256 * 1024)
        self.assertEqual(data["title"], f"By sector (first {len(data['rows'])} of 1,500 rows)")
        _, turn, _ = await show({"as": "table", "table": "t1"}, rows=many)
        document = artifacts(turn)[0]["content"]
        shown = Markup(document).count["tr"] - 1
        self.assertIn(f"The first {shown} of 1,500 rows.", document)
        self.assertLess(len(document), 100_000)

    async def test_what_was_shown_is_kept_to_be_pinned(self) -> None:
        kept, results, later = {}, [], []

        async def brain(ctx: Any) -> None:
            ctx.data.ingest({"items": [{"content": json.dumps(SECTORS)}]}, {"kind": "widget", "name": "Sectors"})
            for form in ("table", "bar", "bar"):
                args = {"as": form, "title": "By sector", "sql": "SELECT sector, value FROM t1"}
                results.append((await ctx.tools.run(ctx, "show", args)).text)
            kept.update(shown_in(ctx.run.chat))
            for number in range(MOST_KEPT):
                await ctx.tools.run(ctx, "show", {"as": "table", "title": f"n{number}", "table": "t1"})
            later.extend(shown_in(ctx.run.chat))

        async with Rig(brain, tools=Registry(TOOLS)) as rig, rig.browser() as tab:
            await tab.ask("Show me")
        kinds = {"By-sector": "table", "By-sector-2": "chart", "By-sector-3": "chart"}
        self.assertEqual({name: item.kind for name, item in kept.items()}, kinds)
        self.assertEqual({result.partition(" now.")[0] for result in results}, {"“By sector” stands above your answer"})
        again = render.html_artifact(kept["By-sector-3"].shown)["content"]
        self.assertGreater(Markup(again).count["path"], 1)
        self.assertEqual(later, [f"n{number}" for number in range(MOST_KEPT)])

    async def test_the_result_says_where_the_drawing_stands(self) -> None:
        """Above an answer that is not begun, or in the middle of one. A table that `show` wrote is no answer yet."""
        table = {"as": "table", "title": "All  of it", "sql": "SELECT sector, value FROM t1"}
        chart = {"as": "bar", "title": "Bars", "table": "t1", "x": "sector", "y": ["value"]}
        long = "Tech is by far the larger of the two sectors that this small portfolio holds. " * 3
        remark = "The table is ready. I'm drawing the chart, which failed on its column names."
        turns = [call("read_data"), call("show", **table), {"text": remark, **call("show", **chart)},
                 {"text": long, **call("show", **chart | {"title": "More bars"})},
                 {"text": "Here they are once more.", **call("show", **chart | {"title": "Last bars"})}, {"text": "Done."}]
        async with play(turns, tools=[reading(SECTORS)]) as (model, _, tab):
            turn = await tab.ask("Show me")
            first, second, third, fourth = (results(model, at)[0] for at in (2, 3, 4, 5))
        above = (
            "“{}” stands above your answer now. Nothing of your answer is written yet: begin with the sentence that "
            "answers the question, and do not write its rows again."
        )
        self.assertTrue(first.startswith(above.format("All of it") + "\n2 rows from S1, kept as table"), first)
        self.assertEqual(second, above.format("Bars"))
        here = "“{} bars” stands at this point of your answer. Go on from there; do not write its rows again."
        self.assertEqual([third, fourth], [here.format("More"), here.format("Last")])
        # A sentence beside `show` says what is being done, until the answer has begun: then it belongs to it.
        self.assertIn(("INFO", "The table is ready."), turn.rows)
        self.assertNotIn("The table is ready", turn.text)
        self.assertIn("Here they are once more.", turn.text)

    async def test_names_are_unique_in_the_chat_and_survive_their_markers(self) -> None:
        chart = {"as": "bar", "table": "t1", "x": "sector", "y": ["value"], "title": 'P&L: "Q3" / _net_ <x>'}
        _, turn, _ = await show(chart, chart, chart | {"title": "日本"})
        names = [item["name"] for item in artifacts(turn)]
        self.assertEqual(names, ["P-L-Q3-net-x", "P-L-Q3-net-x-2", "shown"])
        for name in names:
            self.assertRegex(name, r"^[A-Za-z0-9_.:-]+$")  # SAFE_AI_MARKER_ID_REGEX of their app

    async def test_a_chart_of_an_earlier_question_keeps_its_name(self) -> None:
        async def brain(ctx: Any) -> None:
            ctx.data.ingest({"items": [{"content": json.dumps(SECTORS)}]}, {"kind": "widget", "name": "S"})
            await ctx.tools.run(ctx, "show", {"as": "bar", "title": "Chart", "table": "t1", "x": "sector", "y": ["value"]})

        async with Rig(brain, tools=Registry(TOOLS)) as rig, rig.browser() as tab:
            tab.messages += [{"role": "human", "content": "a"}, {"role": "ai", "content": '<artifact className="Chart"/>'}]
            names = [artifacts(await tab.ask("Again"))[0]["name"] for _ in range(2)]
            self.assertEqual(names, ["Chart-2", "Chart-3"])


class Looks(unittest.IsolatedAsyncioTestCase):
    """What makes a table easy to read: colours, columns that stay, rows that stand out (agent-server.md, section 8)."""

    LIMITS = [
        {"company": "Gridaquin Power", "limit_status": "breach", "pnl": 120.5, "above": 1, "day": "2026-10-28"},
        {"company": "Brewquist", "limit_status": "Near ", "pnl": -40.0, "above": 0, "day": "2026-10-29"},
        {"company": "Meta", "limit_status": "ok", "pnl": 12.0, "above": 0, "day": "2026-10-30"},
    ]
    LOOK = {"pnl": "gain", "company": "keep", "above": "mark"}

    async def table(self, args: dict[str, Any], rows: Any = None, kit: Any = KIT) -> dict[str, Any]:
        [result], turn, _ = await show({"as": "table", "table": "t1"} | args, rows=rows or self.LIMITS, kit=kit)
        self.assertTrue(result.ok, result.text)
        [item] = artifacts(turn)
        return item["data"] if item["type"] == "plugin" else item

    async def test_the_words_of_a_verdict_are_coloured_by_the_server(self) -> None:
        company, status, pnl, *_ = (await self.table({}))["columns"]
        self.assertEqual((status["tones"], status["keep"]), ({"breach": "bad", "Near ": "warn"}, True))
        self.assertEqual(company, {"key": "company", "label": "Company", "kind": "text"})
        self.assertEqual(pnl, {"key": "pnl", "label": "Pnl", "kind": "number"}, "no colour by its sign unless asked")

    def test_which_words_are_a_verdict(self) -> None:
        text = Column("status", "Status")
        for values, tones in (
            (["AT  RISK", "within", None, ""], {"AT  RISK": "warn"}),
            (["Failed", "Violation", "exceeded"], {"Failed": "bad", "Violation": "bad", "exceeded": "bad"}),
            (["ok", "clear", "passed"], {}), (["breach", "ok", "not measured"], {}), ([None, ""], {}), ([], {}),
        ):
            with self.subTest(values=values):
                self.assertEqual(render._tones(text, values), tones)
        self.assertEqual(render._tones(Column("n", "n", type="integer"), [1, 2]), {})

    async def test_the_look_the_model_gives(self) -> None:
        data = await self.table({"look": self.LOOK})
        columns = {column["key"]: column for column in data["columns"]}
        self.assertEqual(list(columns), ["company", "limit_status", "pnl", "day"], "the mark is no column")
        self.assertEqual((columns["pnl"]["signed"], columns["pnl"]["tone"]), (True, True))
        self.assertIs(columns["company"]["keep"], True)
        self.assertEqual((data["mark"], [row["above"] for row in data["rows"]]), ("above", [True, False, False]))
        # By the name the query wrote, and a boolean as well as 1 and 0.
        rows = [row | {"above": row["above"] == 1} for row in self.LIMITS]
        data = await self.table({"table": "t1", "look": {"Above": "mark"}}, rows=rows)
        self.assertEqual([row["above"] for row in data["rows"]], [True, False, False])
        data = await self.table({}, rows=rows)
        self.assertEqual([row["above"] for row in data["rows"]], ["yes", "no", "no"], "a column of its own is words")

    async def test_a_chart_takes_no_look_and_is_drawn_all_the_same(self) -> None:
        chart = {"as": "bar", "table": "t1", "x": "company", "y": ["pnl"], "look": {"pnl": "gain"}}
        [result], turn, _ = await show(chart, rows=self.LIMITS, kit=KIT)
        self.assertIn("above your answer now. ", result.text)
        self.assertIn("`look` is for tables and was left out.", result.text)
        self.assertEqual(len(artifacts(turn)), 1)

    async def test_an_older_kit_gets_nothing_it_does_not_know(self) -> None:
        old = copy.deepcopy(KIT)  # as kit 1.0.0 was: its table knew neither `tones` nor `keep` nor `mark`
        [table] = [component["data_schema"]["properties"] for component in old if component["widget"] == "table"]
        del table["mark"], table["columns"]["items"]["properties"]["tones"], table["columns"]["items"]["properties"]["keep"]
        data = await self.table({"look": self.LOOK}, kit=old)
        self.assertEqual(sorted({key for column in data["columns"] for key in column}), ["key", "kind", "label", "signed", "tone"])
        self.assertNotIn("mark", data)
        self.assertEqual([column["key"] for column in data["columns"]], ["company", "limit_status", "pnl", "day"])

    async def test_what_cannot_look_so(self) -> None:
        cases = (
            ({"price": "gain"}, "There is no column `price`. The columns are: company, limit_status"),
            ({"company": "gain"}, "`company` holds text"),
            ({"pnl": "mark"}, "`pnl` holds something else than true or false"),
            ({"company": "mark"}, "`company` holds something else than true or false"),
            ({"above": "mark", "again": "mark"}, "One column can mark rows, not `above` and `again`"),
            ({"above": "red"}, "Wrong arguments"),
        )
        sql = "SELECT *, 1 - above AS again FROM t1"
        found, turn, _ = await show(
            *({"as": "table", "sql": sql, "look": look} for look, _ in cases),
            {"as": "table", "sql": "SELECT above FROM t1", "look": {"above": "mark"}}, rows=self.LIMITS, kit=KIT,
        )
        for (look, words), result in zip((*cases, ({}, "needs another column")), found, strict=True):
            with self.subTest(look=look):
                self.assertFalse(result.ok)
                self.assertIn(words, result.text)
        self.assertEqual(artifacts(turn), [])

    async def test_without_the_kit_the_rows_are_bold(self) -> None:
        look = {"look": self.LOOK}
        _, turn, _ = await show({"as": "table", "table": "t1"} | look, rows=self.LIMITS)
        self.assertIn(
            "| Company | Limit status | Pnl | Day |\n| --- | --- | ---: | --- |\n"
            "| **Gridaquin Power** | breach | 120.5 | Oct 28, 2026 |\n| Brewquist | Near | -40.0 | Oct 29, 2026 |\n", turn.text,
        )
        many = [row | {"company": f"{row['company']} {n}"} for n in range(10) for row in self.LIMITS]
        document = (await self.table(look, rows=many, kit=None))["content"]
        self.assertEqual((Markup(document).count["strong"], Markup(document).count["th"]), (10, 4))
        self.assertIn("<td><strong>Gridaquin Power 3</strong></td><td>breach</td>", document)
        self.assertIn(">Oct 28, 2026</td>", document)

    async def test_one_or_two_rows_are_text_even_beside_the_kit(self) -> None:
        for rows, columns, drawn in ((2, 5, False), (1, 5, False), (3, 5, True), (2, 6, True)):
            wide = [{f"c{n}": f"v{row}" for n in range(columns)} for row in range(rows)]
            [result], turn, run = await show({"as": "table", "table": "t1"}, rows=wide, kit=KIT)
            with self.subTest(rows=rows, columns=columns):
                self.assertEqual(bool(artifacts(turn)), drawn)
                self.assertEqual("| v0 |" in turn.text, not drawn)
                [how] = [event["data"]["how"] for event in run.events if event["type"] == "artifact"]
                self.assertEqual(how, "plugin" if drawn else "markdown")

    def test_dates_have_their_month_as_a_word(self) -> None:
        day, time = Column("day", "Day", type="date"), Column("at", "At", type="datetime")
        for column, value, wanted in (
            (day, "2026-10-08", "Oct 8, 2026"), (time, "2026-10-28T16:30:00", "Oct 28, 2026, 04:30 PM"),
            (time, "2026-10-28T06:30:00Z", "Oct 28, 2026, 06:30 AM UTC"), (day, None, ""), (day, "2026-10", "2026-10"),
        ):
            with self.subTest(value=value):
                self.assertEqual(render._cell(value, column, 0), wanted)


class AsTheModelWrites(unittest.IsolatedAsyncioTestCase):
    """Calls of `show` that failed in full-1 and in the real chat, each a lost model call."""

    POSITIONS = [
        {"ticker": "MEDQ", "company": "Medaquin Health", "side": "long", "market_value": 21500000, "weight": 8.6, "month_pnl": 1050000},
        {"ticker": "BRWQ", "company": "Brewquist", "side": "short", "market_value": -11750000, "weight": -4.7, "month_pnl": 550000},
    ]

    async def test_the_recorded_calls(self) -> None:
        top5 = (
            'SELECT company AS Company, market_value AS "Market value", weight AS "Weight", month_pnl AS "1m P&L" FROM {} '
            "ORDER BY market_value DESC"
        )
        units = {"Market value": "USD", "Weight": "%", "1m P&L": "USD"}
        calls = {
            "Share of fund": {  # question 01
                "sql": 'SELECT ticker AS "Ticker", weight AS "Share of fund", CASE ticker WHEN \'MEDQ\' THEN \'Over\' ELSE \'\' END '
                       'AS "Limit" FROM t1 ORDER BY ABS(weight) DESC', "units": {"Share of fund": "%"}},
            "Gross value": {  # question 15
                "sql": 'SELECT ticker AS "Ticker", side AS "Side", ABS(market_value) AS "Gross value", '
                       'ROUND(100.0*ABS(market_value)/250000000,1) AS "% of NAV" FROM t1 ORDER BY ABS(market_value) DESC',
                "units": {"Gross value": "USD", "% of NAV": "%"}},
            "Market value": {"sql": top5.format("t2"), "units": units},  # 20:57, FROM t11 then
            "1m P&L": {"sql": top5.format("top5"), "units": units},  # 20:57, the next try
        }
        found = []

        async def brain(ctx: Any) -> None:
            ctx.data.ingest({"items": [{"content": json.dumps(self.POSITIONS)}]}, {"kind": "widget", "name": "Positions"})
            ctx.data.query("SELECT * FROM t1", "top5")
            for title, args in calls.items():
                found.append(await ctx.tools.run(ctx, "show", {"as": "table", "title": title, **args}))

        async with Rig(brain, tools=Registry(TOOLS)) as rig, rig.browser() as tab:
            turn = await tab.ask("Show me")
        self.assertEqual([result.ok for result in found], [True] * 4, found)
        for lines in (
            "| Ticker | Share of fund | Limit |\n| --- | ---: | --- |\n| MEDQ | 8.6% | Over |\n| BRWQ | -4.7% |  |",
            "| Ticker | Side | Gross value | % of NAV |\n| --- | --- | ---: | ---: |\n| MEDQ | long | 21,500,000 USD | 8.6% |",
            "| Company | Market value | Weight | 1m P&L |\n| --- | ---: | ---: | ---: |\n| Medaquin Health | 21,500,000 USD | 8.6% | 1,050,000 USD |",
        ):
            self.assertIn(lines, turn.text)

    async def test_x_y_and_units_take_both_names(self) -> None:
        sql = 'SELECT company AS "The company", month_pnl AS "Month P&L" FROM t1'
        wanted = [("The company", "Month P&L"), ("the_company", "month_p_and_l"), ("the  company", "MONTH P&L")]
        calls = [{"as": "bar", "title": "P", "sql": sql, "x": x, "y": [y], "units": {y: "USD"}} for x, y in wanted]
        found, turn, _ = await show(*calls, {**calls[0], "y": ["Month"]}, rows=self.POSITIONS, kit=KIT)
        self.assertEqual([result.ok for result in found], [True, True, True, False], found)
        for item in artifacts(turn):
            self.assertEqual((item["data"]["currency"], item["data"]["series"][0]["name"]), ("USD", "Month P&L"))
        self.assertIn(
            "There is no column `Month`. The columns are: the_company (“The company”), month_p_and_l (“Month P&L”).",
            found[-1].text,
        )


class Refusals(unittest.IsolatedAsyncioTestCase):
    async def test_what_cannot_be_shown_says_what_to_do(self) -> None:
        rows = [{"name": f"n{n}", "day": "2026-12-28", "value": n, "weight": f"{n}%"} for n in range(1, 41)]
        cases = [
            ({"as": "table"}, "Give either"),
            ({"as": "table", "table": "t1", "sql": "SELECT 1"}, "Give either"),
            ({"as": "table", "table": "t9"}, "Nothing loaded is called 't9'"),
            ({"as": "table", "sql": "SELECT * FROM t1 WHERE value > 99"}, "no rows"),
            ({"as": "table", "sql": "DELETE FROM t1"}, "read"),
            ({"as": "bar", "table": "t1", "y": ["price"]}, "There is no column `price`. The columns are: name, day"),
            ({"as": "bar", "table": "t1", "y": ["name"]}, "`name` holds text, not numbers"),
            ({"as": "bar", "table": "t1", "y": ["value", "weight"]}, "Draw them as two charts"),
            ({"as": "bar", "table": "t1", "x": "name", "y": ["value"]}, "40 bars cannot be read; 30 is the most"),
            ({"as": "line", "table": "t1", "x": "day", "y": ["value"]}, "same value in several rows"),
            ({"as": "line", "table": "t1", "x": "value", "y": ["value"]}, "cannot be both"),
            ({"as": "figures", "table": "t1", "y": ["value"]}, "At most 8 figures"),
            ({"as": "table", "table": "t1", "units": {"name": "USD"}}, "takes no unit"),
            ({"as": "table", "table": "t1", "units": {"value": "dollars"}}, "Wrong arguments"),
        ]
        results, turn, _ = await show(*[args for args, _ in cases], rows=rows)
        for (args, words), result in zip(cases, results, strict=True):
            self.assertFalse(result.ok, args)
            self.assertIn(words, result.text, args)
        self.assertEqual(turn.text, "End.")
        self.assertEqual(steps(turn), [])


class Drawing(unittest.TestCase):
    @staticmethod
    def chart(kind: str, rows: list[list[Any]], *units: str | None, x: str = "date") -> render.Chart:
        columns = [Column("x", "x", type=x)] + [Column(f"y{n}", f"y{n}", type="number", unit=u) for n, u in enumerate(units or [None])]
        return render.Chart("C", kind, 0, list(range(1, len(columns))), render.Table("C", columns, rows, len(rows)))

    def test_every_shape_of_data_gives_a_whole_document(self) -> None:
        day = [(date(2026, 1, 1) + timedelta(days=n)).isoformat() for n in range(400)]
        cases = [
            self.chart("line", [[day[0], 5.0]]),
            self.chart("line", [[day[n], None if n % 3 else 1.5] for n in range(9)]),
            self.chart("line", [[day[n], 7.0] for n in range(9)]),
            self.chart("line", [[day[n], n, -n] for n in range(400)], "%", "%"),
            self.chart("line", [[f"2026-01-01T{n:02d}:30:00", n] for n in range(24)], x="datetime"),
            self.chart("line", [[f"Q{n}", 1e-7 * n] for n in range(1, 5)], x="text"),
            self.chart("area", [[day[n], -5 - n] for n in range(5)]),
            self.chart("bar", [["a", 0], [None, 0]], x="text"),
            self.chart("bar", [["a" * 90, -1e12], ["b", 3e15]], "$", x="text"),
            self.chart("bar", [["a", 1, None], ["b", None, 2]], None, None, x="text"),
            self.chart("bar", [[day[n], (-1) ** n * n] for n in range(60)]),
        ]
        for number, chart in enumerate(cases):
            with self.subTest(number):
                content = render.html_artifact(chart)["content"]
                Markup(content)
                self.assertNotRegex(content, r"nan|inf\b|None|e[+-]\d\d")

    def test_a_line_under_a_chart_or_a_table_stands_inside_its_card(self) -> None:
        shown = self.chart("bar", [["a", 1], ["b", 2]], x="text")
        for one in (shown, shown.data):
            plain, footed = (render.html_artifact(one, *line)["content"] for line in ((), ("Taken <today> & kept",)))
            self.assertEqual(plain, footed.replace('<p class="foot">Taken &lt;today&gt; &amp; kept</p>', ""))
            self.assertTrue(footed.endswith("&amp; kept</p></div></body></html>"), footed[-120:])
            Markup(footed)

    def test_a_chart_stands_whole_in_a_frame_of_150_pixels(self) -> None:
        """Their app leaves the frame of a document at 150 pixels while it allows scripts. So the drawing a browser
        shows first is a low one, and the high one comes only where the frame grows with it, or is high."""
        day = [(date(2026, 1, 1) + timedelta(days=n)).isoformat() for n in range(60)]
        names = [f"Holding {n}" for n in range(30)]
        charts = {
            "line": self.chart("line", [[d, n % 7] for n, d in enumerate(day)]),
            "lines in USD": self.chart("line", [[d, n % 7, n % 5] for n, d in enumerate(day)], "USD", "USD"),
            "area": self.chart("area", [[d, -n] for n, d in enumerate(day)], "%"),
            "dated bars": self.chart("bar", [[d, n - 30] for n, d in enumerate(day)], "%"),
            "4 bars": self.chart("bar", [[name, 12.5 + n] for n, name in enumerate(names[:4])], "USD", x="text"),
            "10 bars": self.chart("bar", [[name, 7.4 - n / 2] for n, name in enumerate(names[:10])], "%", x="text"),
            "14 bars": self.chart("bar", [[name, 7 - n] for n, name in enumerate(names[:14])], "$", x="text"),
            "30 bars": self.chart("bar", [[name, n] for n, name in enumerate(names)], x="text"),
            "groups": self.chart("bar", [[name, n, -n] for n, name in enumerate(names[:4])], "%", "%", x="text"),
        }
        for what, chart in charts.items():
            with self.subTest(what):
                content = render.html_artifact(chart)["content"]
                [low, high] = re.findall(r"<svg.*?</svg>", content)
                height = float(re.match(r'<svg class="squat" height="(\d+)"', low)[1])
                # Of the 150 the padding takes 16 and the title 21, and 18 more when there is a legend or a unit.
                key = any(mark in content for mark in ('class="legend"', '<p class="only">'))
                self.assertEqual(height, 150 - 16 - 21 - 1 - (18 if key else 0))
                self.assertIn('<svg class="tall" viewBox="0 0 320 ', high)
                for svg, room in ((low, height), (high, float(re.search(r'viewBox="0 0 320 ([\d.]+)"', high)[1]))):
                    ys = [float(y) for y in re.findall(r' (?:y|cy|y1|y2)="(-?[\d.]+)"', svg)]
                    self.assertTrue(0 <= min(ys) and max(ys) <= room, (min(ys), max(ys)))
                # Nothing is missing in the low one: a mark, with what a pointer over it reads, for every value.
                [seen_low, seen_high] = [re.findall(r"<title>([^<]+: [^<]+)</title>", svg) for svg in (low, high)]
                self.assertEqual(sorted(seen_low), sorted(seen_high))
                self.assertEqual(len(seen_low), len(chart.data.rows) * len(chart.series))
        style, _, grown = render._STYLE.partition("@media (scripting:none),(min-height:240px){")
        self.assertIn(".chart .tall{display:none}", style)
        self.assertIn(".chart .tall{display:block", grown)
        self.assertIn(".chart .squat{display:none}", grown)
        self.assertIn("max-width:640px", grown)  # full screen is 1,380 wide: ten bars must not run out of it
        self.assertIn("justify-self:auto", grown)  # browsers heed it in a plain block too: "Values" stood at the right

    def test_names_in_a_low_frame(self) -> None:
        def names_of(count: int, *units: str | None) -> list[str]:
            rows = [[f"Position {n}", *[n + 1.0] * max(1, len(units))] for n in range(count)]
            content = render.html_artifact(self.chart("bar", rows, *units, x="text"))["content"]
            low = re.search(r"<svg.*?</svg>", content)[0]
            return re.findall(r">(Posi[^<]*)<", re.sub(r"<title>.*?</title>", "", low))

        self.assertEqual(names_of(4), [f"Position {n}" for n in range(4)])
        self.assertEqual(len(names_of(10)), 10)  # in two columns, all with their names
        self.assertEqual(len(names_of(16)), 16)
        many = names_of(30)  # too many for names below each other: some of them, uncut
        self.assertTrue(3 <= len(many) <= 10, many)
        self.assertRegex(" ".join(many), r"^(?:Position \d+ ?)+$")
        self.assertEqual(len(names_of(5, "%", "%")), 5)

    def test_thinning_keeps_the_peak(self) -> None:
        rows = [[f"2020-01-01T{n:05d}", 1.0] for n in range(5000)]
        rows[3333][1], rows[4444][1] = 99.0, -99.0
        kept = render._thinned(self.chart("line", rows), 240)
        self.assertLessEqual(len(kept), 240)
        self.assertEqual((kept[0], kept[-1]), (rows[0], rows[-1]))
        self.assertIn(rows[3333], kept)
        self.assertIn(rows[4444], kept)

    def test_ticks_are_round_and_hold_all_values(self) -> None:
        for values in ([3, 97], [0.0012, 0.0019], [-5, 1234567], [42], [0], []):
            scale = render._scale([float(v) for v in values], 0, 100, zero=False)
            self.assertTrue(3 <= len(scale.ticks) <= 8, (values, scale.ticks))
            for value in values:
                self.assertTrue(scale.low <= value <= scale.high, (values, scale.ticks))
        self.assertEqual(render._scale([3.0, 97.0], 0, 100, zero=True).ticks, [0, 25, 50, 75, 100])

    def test_numbers_as_a_reader_wants_them(self) -> None:
        cases = [(1234567.891, "$", "$1,234,567.89"), (-0.001, "%", "-0.001%"), (-0.00001, "%", "-0.00001%"), (0.123456, None, "0.1235"), (12.0, "%", "12%"), (7, "USD", "7 USD"),
                 (True, None, "1"), (None, "$", ""), (float("nan"), None, "")]
        for value, unit, text in cases:
            self.assertEqual(render.written(value, Column("a", "a", type="number", unit=unit)), text)
        self.assertEqual([render.short(v) for v in (0, 2000, 15000, -1.25e6, 3e9, 0.05)], ["0", "2,000", "15K", "-1.25M", "3B", "0.05"])
        labels = {
            ("net_asset_value", 1): "Net asset value", ("Revenue ($M)", 10**6): "Revenue ($M)", ("nav", 10**6): "Nav (millions)",
            # A plain name is made readable, and nothing inside a word is touched; what was written in quotes stands.
            ("VaR_95_pct", 1): "VaR 95 %", ("pct_of_nav", 1): "% of nav", ("GRMX", 1): "GRMX", ("dayPnl", 1): "DayPnl",
            ("weight_percent", 1): "Weight %", ("Month P&L", 1): "Month P&L", ("1m price", 1): "1m price", ("_", 1): "A",
        }
        for (label, scale), title in labels.items():
            self.assertEqual(render.heading(Column("a", label, type="number", scale=scale)), title)

    def test_which_numbers_are_names(self) -> None:
        """By the name of the column, and for a year by all of its values: a sum of money may be called after one."""
        cases = [
            ("year", [2023, 2024], "2023 2024"), ("fund_id", [1001, None], "1001 "), ("sector_code", [10_101_010.0], "10101010"),
            ("account_no", [7_000_123], "7000123"), ("order_number", [12_345], "12345"), ("id", [-1001], "-1001"),
            ("fiscal_year_end", [2023, 2024], "2023 2024"), ("fy", [2024], "2024"), ("yr", [1999, 2001], "1999 2001"),
            # An amount, whatever its column is called after.
            ("sales_last_year", [1950, 1_234_567], "1,950 1,234,567"), ("fy_sales", [1950, 2300], "1,950 2,300"),
            ("payroll", [1950, 2050], "1,950 2,050"), ("paid", [1001], "1,001"), ("value", [2024], "2,024"),
            ("yearly_fee", [1999.5], "1,999.5"), ("fund_id", [1001.5], "1,001.5"),
        ]
        for name, values, texts in cases:
            column = Column(name, name, type="number" if any(isinstance(value, float) for value in values) else "integer")
            rows = render.markdown_table(render.Table("", [column], [[value] for value in values], len(values))).splitlines()[2:]
            self.assertEqual(" ".join(row[2:-2] for row in rows), texts, name)
        money = Column("fy_sales", "FY sales", type="number", unit="$")
        self.assertEqual(render.written(2000, money), "$2,000")
        self.assertEqual(render.written(1001, Column("fund_id", "Fund", type="integer", unit="USD")), "1001")

    def test_a_setting_that_cannot_be_read_is_not_used(self) -> None:
        for given in ("chart=mine/line", "[]"):
            with self.assertLogs("agent.render", "ERROR"):
                self.assertEqual(render.components({"CHAT_COMPONENTS": given}), render.COMPONENTS)

    def test_the_setting_for_other_components(self) -> None:
        self.assertEqual(render.components({"CHAT_COMPONENTS": '{"chart":"mine/line"}'}), {"chart": "mine/line"})
        entry = {"plugin": "mine", "widget": "line", "data_schema": {}}
        with patch.dict("os.environ", {"CHAT_COMPONENTS": '{"chart":"mine/line"}'}):
            chart = self.chart("line", [["2026-01-01", 1]])
            self.assertEqual(render.plugin_artifact({"plugin_artifacts": [entry]}, chart)["plugin"], {"id": "mine", "widget": "line"})
            self.assertIsNone(render.plugin_artifact({"plugin_artifacts": KIT}, chart.data))

    def test_every_shape_fits_the_schema_of_its_component(self) -> None:
        schemas = {entry["widget"]: entry["data_schema"] for entry in KIT}
        wide = [Column("n" * 90, "N" * 200, type="text"), Column("n" * 89 + "x", "v", type="number", unit="bps", scale=1000)]
        table = render.Table("T" * 300, wide, [["s" * 5000, float("inf")]] * 3, 3)
        jsonschema.validate(render._table_data(table, 500), schemas["table"])
        chart = render.Chart("T" * 300, "line", 0, [1], table)
        jsonschema.validate(render._chart_data(chart, 1000), schemas["chart"])


if __name__ == "__main__":
    unittest.main()
