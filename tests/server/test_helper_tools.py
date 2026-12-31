"""The helper tools for the workspace's built-in agent: what they answer, and in which shape."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import unittest
import urllib.request
from fractions import Fraction
from pathlib import Path
from typing import Any

from fake_browser import serve
from mcp import Client

from helper_tools import exact
from helper_tools.server import PORT, make_app, make_server
from helper_tools.tools import check_numbers, exact_calc, make_chart, table_from_text

ROOT = Path(__file__).resolve().parents[2]
HOLDINGS = """\
Name,Sector,Value ($M),Weight,Opened
Alder,Tech,"1,200.5",48.02%,2026-03-12
Birch,Energy,800.25,32.01%,2026-04-01
Cedar,Tech,499.25,(3.2%),2026-05-20
"""
KINDS = {  # the keys of each item, as their typed.ts writes them
    "artifact": {"$agent_kind", "artifact"},
    "sqlite_table": {"$agent_kind", "name", "rows"},
    "model_context": {"$agent_kind", "summary"},
    "error": {"$agent_kind", "error"},
}


def read(items: list[Any]) -> dict[str, Any]:
    """The items by kind. Each must have exactly the shape their agent takes."""
    found: dict[str, Any] = {}
    for item in items:
        assert item.type == "text"
        value = json.loads(item.text)
        assert value.keys() == KINDS[value["$agent_kind"]], value.keys()
        found.setdefault(value.pop("$agent_kind"), []).append(value)
    return found


def summary(items: list[Any]) -> str:
    (one,) = read(items)["model_context"]
    return one["summary"]


class OverMcp(unittest.IsolatedAsyncioTestCase):
    async def test_the_server_lists_four_tools_and_answers_with_typed_items(self) -> None:
        async with serve(make_app()) as url, Client(f"{url}/mcp") as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            self.assertEqual(list(tools), ["table_from_text", "check_numbers", "make_chart", "exact_calc"])
            for tool in tools.values():
                self.assertTrue(tool.description and tool.annotations.read_only_hint)
                for name, field in tool.input_schema["properties"].items():
                    self.assertTrue(field.get("description"), f"{tool.name}.{name}")
                    self.assertFalse(name.startswith("x-agent-"))  # their agent would hide it from the model
            result = await client.call_tool("table_from_text", {"text": HOLDINGS, "name": "Holdings"})
            self.assertIsNone(result.structured_content)  # it would take the place of the items
            self.assertFalse(result.is_error)
            self.assertEqual(read(result.content)["sqlite_table"][0]["name"], "holdings")
            result = await client.call_tool("table_from_text", {})
            self.assertTrue(result.is_error)

    async def test_what_a_tool_refuses_is_their_error_item(self) -> None:
        result = await make_server().call_tool("exact_calc", {"steps": {"a": "1 / 0"}})
        (problem,) = read(result.content)["error"]
        self.assertEqual(problem["error"].keys(), {"code", "message", "retryable"})
        self.assertIn("divides by zero", problem["error"]["message"])


class TableFromText(unittest.TestCase):
    def test_values_are_read_as_numbers_and_the_model_learns_their_units(self) -> None:
        found = read(table_from_text(text=HOLDINGS, name="Our holdings"))
        (table,) = found["sqlite_table"]
        self.assertEqual(table["name"], "our_holdings")
        self.assertEqual([row["weight"] for row in table["rows"]], [48.02, 32.01, -3.2])
        first = table["rows"][0]
        self.assertEqual((first["name"], first["opened"]), ("Alder", "2026-03-12"))
        told = found["model_context"][0]["summary"]
        for part in ('Table "our_holdings", 3 rows', "in %", "1 stands for 1,000,000", "Birch"):
            self.assertIn(part, told)
        for name in table["rows"][0]:
            self.assertIn(f'"{name}"', told)  # the summary is all that the model reads of the result

    def test_every_form_of_a_table_gives_the_same_rows(self) -> None:
        rows = [{"name": "Alder", "value": 1200.5}, {"name": "Birch", "value": 800.25}]
        for text in (
            "name,value\nAlder,1200.5\nBirch,800.25",
            "name\tvalue\nAlder\t1200.5\nBirch\t800.25",
            "Here it is:\n\n| Name | Value |\n|---|---|\n| Alder | 1,200.50 |\n| Birch | 800.25 |\n\nThat is all.",
            "<p>x</p><table><tr><th>Name</th><th>Value</th></tr><tr><td>Alder</td><td>1200.5</td></tr>"
            "<tr><td>Birch</td><td>800.25</td></tr></table>",
            json.dumps(rows),
        ):
            with self.subTest(text[:20]):
                self.assertEqual([t["rows"] for t in read(table_from_text(text=text))["sqlite_table"]], [rows])

    def test_a_heading_with_one_row_is_a_table_and_prose_is_none(self) -> None:
        self.assertEqual(read(table_from_text(text="a,b\n1,2"))["sqlite_table"][0]["rows"], [{"a": 1, "b": 2}])
        for text in ("We sold Alder, Birch and Cedar.", "", "One line,\nand another one, with more commas, too."):
            self.assertEqual(list(read(table_from_text(text=text))), ["error"], text)

    def test_two_tables_get_two_names(self) -> None:
        one = "| a | b |\n|---|---|\n| 1 | 2 |\n"
        tables = read(table_from_text(text=f"{one}\nand\n\n{one}", name="pair"))["sqlite_table"]
        self.assertEqual(len({table["name"] for table in tables}), 2)


class CheckNumbers(unittest.TestCase):
    def test_it_names_what_the_sources_do_not_hold(self) -> None:
        answer = "Alder is worth $1,200.5 million, or 48% of the fund. It rose 7.7%."
        told = summary(check_numbers(answer=answer, sources=[HOLDINGS]))
        self.assertIn("1 figure of the text is not in the sources", told)
        self.assertIn("“7.7%” in “", told)
        told = summary(check_numbers(answer="Birch is worth $800.25 million and 32.01% of the fund.", sources=["", HOLDINGS]))
        self.assertEqual(told, "Every figure of the text is in the sources.")

    def test_it_is_the_check_of_our_own_answers(self) -> None:
        from server.data import ChatData

        answer, source = "It grew 12.5% to 3.4 billion and 99.1 points.", "Growth 12.5%, revenue $3,400 million"
        data = ChatData("t")
        data.ledger.add_text(source)
        ours = [claim.text for claim in data.ledger.check(answer)]
        told = summary(check_numbers(answer=answer, sources=[source]))
        self.assertEqual([text for text in ours if f"“{text}”" not in told], [])
        self.assertIn(f"{len(ours)} figure", told)

    def test_every_row_counts_not_only_the_first(self) -> None:
        rows = "name,value\n" + "\n".join(f"n{i},{i}.25" for i in range(1000, 1200))
        self.assertIn("Every figure", summary(check_numbers(answer="n1150 is at 1,150.25.", sources=[rows])))


class MakeChart(unittest.TestCase):
    def test_a_chart_is_an_html_artifact_and_the_model_knows_it_is_shown(self) -> None:
        found = read(make_chart(title="Value by name", data=HOLDINGS, x="name", y=["Value ($M)"]))
        (item,) = found["artifact"]
        self.assertEqual(item["artifact"].keys(), {"type", "uuid", "name", "description", "content"})
        self.assertEqual((item["artifact"]["type"], item["artifact"]["name"]), ("html", "Value-by-name"))
        self.assertIn("<svg", item["artifact"]["content"])
        self.assertIn("Alder", item["artifact"]["content"])
        self.assertIn("bar chart", found["model_context"][0]["summary"])

    def test_what_cannot_be_drawn_is_said(self) -> None:
        for more, code in (({}, "mixed_units"), ({"y": ["nope"]}, "no_column"), ({"y": ["sector"]}, "no_numbers")):
            (problem,) = read(make_chart(title="x", data=HOLDINGS, **more))["error"]
            self.assertEqual(problem["error"]["code"], code)
        for data, code in (("", "no_table"), ("nothing here", "no_numbers")):
            (problem,) = read(make_chart(title="x", data=data))["error"]
            self.assertEqual(problem["error"]["code"], code)


class ExactCalc(unittest.TestCase):
    def test_columns_and_steps(self) -> None:
        found = read(
            exact_calc(
                data="ticker,weight,beta\nA,8.6%,1.1\nB,-4.0%,3.05\nC,2.2%,\n",
                steps={"beta_part": "weight * beta / 100", "book": "sum(beta_part)", "gross": "sum(abs(weight))", "third": "1 / 3"},
            )
        )
        rows = {row["name"]: row for row in found["sqlite_table"][0]["rows"]}
        self.assertEqual((rows["book"]["exact"], rows["gross"]["exact"]), ("-0.0274", "14.8"))
        self.assertEqual(rows["third"]["exact"], "0.333333333333333")
        told = found["model_context"][0]["summary"]
        self.assertIn("book = -0.0274", told)
        self.assertIn("cut to 15 digits", told)
        self.assertIn("left out in: beta", told)

    def test_it_is_exact_where_floating_point_is_not(self) -> None:
        for expression, value in (
            ("0.1 + 0.2", "0.3"), ("1 / 3 * 3", "1"), ("7 / 2", "3.5"), ("round(2.675, 2)", "2.68"), ("round(-2.5)", "-3"),
            ("250_000_000 * 0.89342", "223355000"), ("9007199254740993 + 0", "9007199254740993"), ("1.05 ** 3", "1.157625"),
            ("round(1234, -2)", "1200"), ("-(3 - 5)", "2"),
        ):
            self.assertEqual(exact.written(exact.calculate(expression, {})), (value, True), expression)
        self.assertEqual(exact.calculate("median(x)", {"x": [Fraction(3), None, Fraction(1)]}), 2)

    def test_nothing_but_arithmetic_is_worked_out(self) -> None:
        for expression in (
            "__import__('os')", "x.y", "[1, 2]", "'a' * 3", "True + 1", "1 if 1 else 2", "lambda: 1", "9 ** 9 ** 9",
            "((9 ** 99) ** 99) ** 99", "1e999999", "2 ** 0.5", "sum()", "0 ** -1", "avg(x)", "1,200", "(" * 900,
        ):
            with self.subTest(expression[:30]), self.assertRaises(exact.CalcError):
                exact.calculate(expression, {"x": [None]})
        (problem,) = read(exact_calc(data="price\n1\n2\n3", steps={"a": "prices * 2"}))["error"]
        self.assertIn("does not know `prices`. It can use: price", problem["error"]["message"])


class Service(unittest.TestCase):
    COMMAND = [sys.executable, "-m", "helper_tools"]

    def test_it_stays_off_unless_it_is_switched_on(self) -> None:
        env = {key: value for key, value in os.environ.items() if key != "HELPER_TOOLS"}
        for value in ({}, {"HELPER_TOOLS": "0"}):
            done = subprocess.run(self.COMMAND, cwd=ROOT, env=env | value, capture_output=True, text=True, timeout=30)
            self.assertEqual((done.returncode, "switched off" in done.stdout), (0, True), done.stderr)

    def test_switched_on_it_serves(self) -> None:
        env = os.environ | {"HELPER_TOOLS": "1"}
        service = subprocess.Popen(self.COMMAND, cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(service.wait)
        self.addCleanup(service.terminate)
        until = time.monotonic() + 30
        while True:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=4) as answer:
                    self.assertTrue(json.load(answer)["ok"])
                return
            except OSError:
                self.assertIsNone(service.poll(), "the service ended")
                self.assertLess(time.monotonic(), until, "the service did not start")
                time.sleep(0.1)


if __name__ == "__main__":
    unittest.main()
