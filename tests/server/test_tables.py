"""Every item shape of their protocol becomes a typed table behind a short card."""

import base64
import json
import pathlib
import struct
import time
import unittest
from unittest import mock

from data_fixtures.child import run_child

from server.data import ChatData, DataError, render_cards
from server.data.tables import clean_name

FIXTURES = pathlib.Path(__file__).parent / "data_fixtures"


def fixture(name: str):
    text = (FIXTURES / name).read_text(encoding="utf-8")
    return json.loads(text) if name.endswith(".json") else text


def widget(name="Widget", widget_id=None, **extra):
    return {"kind": "widget", "name": name, "origin": "Reference backend",
            "widget_id": widget_id or name.lower().replace(" ", "_"), "input_args": {}, **extra}


def reply(content, **data_format):
    item = {"content": content}
    if data_format:
        item["data_format"] = data_format
    return {"items": [item]}


class Read(unittest.TestCase):
    def setUp(self):
        self.data = ChatData("chat-1")

    def read(self, content, name="Widget", **data_format):
        return self.data.ingest(reply(content, **data_format), widget(name))

    def columns(self, table):
        return {c.name: (c.type, c.unit) for c in self.data.table(table)[0]}

    def values(self, table, column):
        columns, rows = self.data.table(table)
        index = [c.name for c in columns].index(column)
        return [row[index] for row in rows]


class ProtocolShapes(Read):
    def test_json_rows_as_text_get_numbers_from_strings(self):
        holdings, _, _ = fixture("widget_data_reply.json")
        (card,) = self.data.ingest(holdings, widget("HTML table widget"))
        self.assertEqual((card.sid, card.table, card.rows), ("S1", "t1", 5))
        self.assertEqual(
            self.columns("t1"),
            {"company": ("text", None), "sector": ("text", None), "quantity": ("integer", None),
             "price": ("number", None), "weight": ("number", "%")},
        )
        self.assertEqual(self.values("t1", "price")[0], 48.2)
        self.assertEqual(self.values("t1", "weight"), [31.0, 26.0, 18.0, 17.0, 8.0])
        self.assertIn('table t1 (source S1) "HTML table widget": 5 rows, 5 columns', card.text)
        self.assertIn("- price: number, 22.1 to 61.75", card.text)
        self.assertIn("- weight: number (%), 8 to 31", card.text)
        self.assertIn("Alder Capital | Asset management | 1200 | 48.2 | 31", card.text)

    def test_markdown_table_becomes_rows_and_keeps_the_header_unit(self):
        _, regions, _ = fixture("widget_data_reply.json")
        (card,) = self.data.ingest(regions, widget("Revenue by region", input_args={"year": "2024"}))
        self.assertEqual(self.values("t1", "region"), ["East", "West", "North"])
        self.assertEqual(self.values("t1", "revenue_usd_m"), [110, 90, 70])
        column = self.data.table("t1")[0][1]
        self.assertEqual((column.label, column.unit, column.scale), ("Revenue ($M)", "$", 10**6))
        self.assertIn("read with: year=2024", card.text)

    def test_an_error_entry_gives_an_error_card_and_no_source(self):
        _, _, error = fixture("widget_data_reply.json")
        (card,) = self.data.ingest(error, widget("Orders"))
        self.assertFalse(card.ok)
        self.assertIsNone(card.sid)
        self.assertIn("gateway_error", card.text)
        self.assertIn("HTTP 404", card.text)
        self.assertEqual(self.data.sources, {})

    def test_rows_already_parsed_by_their_workspace_tool(self):
        entry = fixture("workspace_reply.json")["data"][0]
        (card,) = self.data.ingest(entry, widget("Portfolio"))
        self.assertEqual(card.rows, 4)
        # "$124,563", "42" and "0.87" are unlike things: the column stays as written.
        self.assertEqual(self.columns("t1")["value"], ("text", None))
        self.assertEqual(self.values("t1", "value"), ["$124,563", "$8,421", "42", "0.87"])

    def test_the_whole_workspace_result_is_accepted_too(self):
        (card,) = self.data.ingest(fixture("workspace_reply.json"), widget("Portfolio"))
        self.assertEqual(card.rows, 4)

    def test_an_error_hidden_in_an_ok_result(self):
        (card,) = self.data.ingest(fixture("workspace_hidden_error.json"), widget("Flag"))
        self.assertEqual(card.kind, "error")
        self.assertIn("param_boolean not found", card.text)
        self.assertEqual(self.data.sources, {})

    def test_nested_objects_become_columns_and_inner_lists_stay_text(self):
        self.read(json.dumps(fixture("companies.json")), "Companies")
        columns = self.columns("t1")
        self.assertIn("performance", columns)
        self.assertEqual(columns["founded"], ("integer", None))
        self.read(json.dumps([{"a": {"b": {"c": "1.5"}}, "tags": ["x", "y"]}]), "Nested")
        self.assertEqual(self.data.table("t2")[1], [[1.5, "x, y"]])
        self.assertEqual([c.name for c in self.data.table("t2")[0]], ["a_b_c", "tags"])

    def test_an_object_with_lists_of_rows_gives_a_table_for_each(self):
        cards = self.read(json.dumps({
            "positions": [{"ticker": "ABC", "qty": 1}], "trades": [{"ticker": "ABC", "side": "buy"}],
            "as_of": "2026-12-28",
        }), "Book")
        self.assertEqual([c.table for c in cards], ["t1", "t1_2", "d1"])
        self.assertEqual(cards[0].name, "Book: positions")
        self.assertIn("as_of: 2026-12-28", cards[2].text)

    def test_columnar_split_and_keyed_objects(self):
        self.read(json.dumps({"date": ["2026-01-02", "2026-01-03"], "close": [10, 11.5]}), "Columnar")
        self.assertEqual(self.columns("t1"), {"date": ("date", None), "close": ("number", None)})
        self.read(json.dumps({"columns": ["a", "b"], "data": [[1, "x"], [2, "y"]]}), "Split")
        self.assertEqual(self.data.table("t2")[1], [[1, "x"], [2, "y"]])
        self.read(json.dumps({"alder": {"aum": 5}, "birch": {"aum": 7}}), "Keyed")
        self.assertEqual(self.data.table("t3")[1], [["alder", 5], ["birch", 7]])

    def test_a_list_of_lists_with_a_header_line(self):
        self.read(json.dumps([["company", "2024", "2025"], ["Alder", 1, 2]]), "Grid")
        self.assertEqual([c.name for c in self.data.table("t1")[0]], ["company", "c_2024", "c_2025"])

    def test_a_heading_alone_is_not_kept_beside_its_table(self):
        cards = self.read("# Holdings\n\n| a | b |\n|---|---|\n| 1 | 2 |\n", data_type="object", parse_as="text")
        self.assertEqual([c.kind for c in cards], ["table"])
        cards = self.read("<div><h2>T</h2><table><tr><th>a</th></tr><tr><td>1</td></tr></table><p>x</p></div>", "Page")
        self.assertEqual([c.kind for c in cards], ["text"])  # one column: that table only lays out

    def test_html_table_of_a_widget(self):
        cards = self.read(fixture("html_table_widget.html"), "HTML table", data_type="object", parse_as="html")
        self.assertEqual([c.kind for c in cards], ["table"])
        self.assertEqual(self.values("t1", "price"), [48.2, 61.75, 22.1, 35.4, 33.05])

    def test_html_without_a_table_is_text_without_scripts_or_styles(self):
        (card,) = self.read(fixture("html_cards_widget.html"), "Cards", data_type="object", parse_as="html")
        self.assertEqual(card.kind, "text")
        self.assertIn("Total value\n$124,563\n+5.4%", card.text)
        self.assertNotIn("secret", card.text)
        self.assertNotIn("display:grid", card.text)

    def test_csv_text(self):
        text = fixture("holdings.csv")
        (card,) = self.read(text, "Plain CSV", data_type="object", parse_as="text")
        self.assertEqual(self.columns(card.table)["weight"], ("number", "%"))
        (card,) = self.read(text, "Typed CSV", data_type="csv", filename="h.csv")
        self.assertEqual(card.rows, 5)
        self.assertEqual(self.values(card.table, "quantity"), [1200, 800, 1500, 950, 400])

    def test_prose_with_commas_is_not_mistaken_for_a_table(self):
        prose = "Alder, Birch, and Cedar.\nThey grew, all year, well.\nMore news, soon, we hope."
        (card,) = self.read(prose, "Note", data_type="object", parse_as="text")
        self.assertEqual(card.kind, "text")

    def test_news_bodies_become_a_searchable_table(self):
        (card,) = self.read(json.dumps(fixture("newsfeed.json")), "News")
        self.assertEqual(card.rows, 4)
        self.assertEqual(self.columns("t1")["date"], ("datetime", None))

    def test_a_link_to_a_file_is_listed_without_a_fetcher_and_read_with_one(self):
        entry = {"items": [{"url": "https://files.example/x.csv?sig=1",
                            "data_format": {"data_type": "csv", "filename": "x.csv"}}]}
        (card,) = self.data.ingest(entry, widget("Upload", kind="file"))
        self.assertEqual(card.kind, "note")
        self.assertIn("x.csv: listed, but its contents were not read", card.text)
        (card,) = self.data.ingest(entry, widget("Upload", kind="file"), fetch=lambda url: b"a,b\n1,2\n3,4\n")
        self.assertEqual((card.sid, card.rows), ("S1", 2))

        def broken(url):
            raise OSError("link expired")

        (card,) = self.data.ingest(entry, widget("Other", kind="file"), fetch=broken)
        self.assertEqual(card.kind, "error")
        self.assertIn("link expired", card.text)

    def test_images_and_embedded_pictures(self):
        (card,) = self.read("aGVsbG8=", "Chart", data_type="png", filename="c.png")
        self.assertEqual(card.kind, "note")
        self.assertIn("image", card.text)
        picture = "data:image/svg+xml;base64," + "A" * 5000
        (card,) = self.read(f"## Revenue\n\n![Revenue by company]({picture})", "Markdown with image")
        self.assertIn("[image: Revenue by company]", card.text)
        self.assertNotIn("AAAA", card.text)

    def test_a_plotly_figure_gives_the_numbers_behind_the_chart(self):
        figure = {
            "data": [
                {"type": "bar", "name": "Europe", "x": ["Jan", "Feb"], "y": [3, 4]},
                {"type": "bar", "name": "Asia", "x": ["Jan", "Feb"],
                 "y": {"dtype": "f8", "bdata": base64.b64encode(struct.pack("<2d", 1.5, float("nan"))).decode()}},
            ],
            "layout": {"title": {"text": "Sales by region"}, "yaxis": {"title": {"text": "Units"}},
                       "template": {"data": {"bar": [{}]}}},
        }
        (card,) = self.read(json.dumps(figure), "Chart")
        self.assertEqual(card.name, "Chart: Sales by region (Units)")
        self.assertEqual([c.name for c in self.data.table("t1")[0]], ["x", "europe", "asia"])
        self.assertEqual(self.data.table("t1")[1], [["Jan", 3, 1.5], ["Feb", 4, None]])

    def test_pies_candles_heatmaps_and_series_with_their_own_axis(self):
        grid = base64.b64encode(struct.pack("<4d", 1, 0.5, 0.5, 1)).decode()
        figure = {"layout": {}, "data": [
            {"type": "pie", "name": "mix", "labels": ["a", "b"], "values": [1, 2]},
            {"type": "candlestick", "x": ["2026-01-02"], "open": [1], "high": [3], "low": [0.5], "close": [2]},
            {"type": "heatmap", "x": ["a", "b"], "y": ["a", "b"], "z": {"dtype": "f8", "bdata": grid, "shape": "2, 2"}},
            {"type": "scatter", "name": "p", "x": [1, 2], "y": [5, 6]},
            {"type": "scatter", "name": "q", "x": [3], "y": [7]},
            {"type": "sankey"},
        ]}
        cards = self.read(json.dumps(figure), "Mixed")
        self.assertEqual([self.data.table(c.table)[1] for c in cards], [
            [["a", 1], ["b", 2]],
            [["2026-01-02", 1, 3, 0.5, 2]],
            [["a", 1.0, 0.5], ["b", 0.5, 1.0]],
            [[1, 5], [2, 6]],
            [[3, 7]],
        ])

    def test_typed_items_of_an_mcp_tool(self):
        items = json.dumps([
            {"$agent_kind": "sqlite_table", "name": "orders", "rows": [{"id": 1, "total": 10.5}]},
            {"$agent_kind": "model_context", "summary": "Fetched 1 order."},
            {"$agent_kind": "citation", "citation": {"type": "web", "url": "https://example.com"}},
        ])
        cards = self.data.ingest(reply(json.dumps([items])), {"kind": "tool", "name": "demo_run"})
        self.assertEqual([c.kind for c in cards], ["table", "text"])
        self.assertIn("Fetched 1 order.", cards[1].text)


class Typing(Read):
    def test_missing_markers_in_a_numeric_column_are_empty(self):
        self.read(json.dumps([{"v": "1,200"}, {"v": "N/A"}, {"v": ""}, {"v": None}, {"v": "-"}, {"v": "300"}]))
        self.assertEqual(self.values("t1", "v"), [1200, None, None, None, None, 300])

    def test_suffixes_that_can_only_mean_millions_and_not_meaningful_marks(self):
        self.read(json.dumps([{"cap": "1,234M", "pe": "n/m"}, {"cap": "2.5bn", "pe": "14.0"}]))
        self.assertEqual(self.data.table("t1")[1], [[1.234e9, None], [2.5e9, 14.0]])

    def test_identifiers_and_ambiguous_values_stay_text(self):
        self.read(json.dumps([
            {"account": "123456", "code": "00123", "serial": "007", "tenor": "3M", "when": "03/04/2026"},
            {"account": "654321", "code": "00456", "serial": "009", "tenor": "6M", "when": "05/06/2026"},
        ]))
        self.assertEqual({kind for kind, _ in self.columns("t1").values()}, {"text"})
        self.assertEqual(self.values("t1", "serial"), ["007", "009"])

    def test_dates_are_written_one_way(self):
        self.read(json.dumps([
            {"eu": "31/12/2026", "us": "12/31/2026", "named": "2 Jan 2026", "long": "December 29, 2026"},
            {"eu": "01/02/2026", "us": "01/02/2026", "named": "15-Feb-2026", "long": "Jan 3 2027"},
        ]))
        self.assertEqual(self.values("t1", "eu"), ["2026-12-31", "2026-02-01"])
        self.assertEqual(self.values("t1", "us"), ["2026-12-31", "2026-01-02"])
        self.assertEqual(self.values("t1", "named"), ["2026-01-02", "2026-02-15"])
        self.assertEqual(self.values("t1", "long"), ["2026-12-29", "2027-01-03"])

    def test_money_percent_multiples_and_accounting_negatives(self):
        self.read(json.dumps([
            {"cash": "$1.5M", "change": "+5.4%", "loss": "(1,500)", "pe": "12.5x", "spread": "25 bps", "aum": "USD 1,200"},
            {"cash": "$200", "change": "-0.05%", "loss": "20", "pe": "8x", "spread": "-3 bps", "aum": "USD 80"},
        ]))
        columns, rows = self.data.table("t1")
        self.assertEqual(rows[0], [1500000.0, 5.4, -1500, 12.5, 25.0, 1200.0])
        self.assertEqual([c.unit for c in columns], ["$", "%", None, "x", "bps", "USD"])

    def test_semicolon_files_with_decimal_commas(self):
        entry = {"items": [{"url": "https://files.example/europe.csv", "data_format": {"data_type": "csv"}}]}
        (card,) = self.data.ingest(entry, widget("Europe"), fetch=lambda url: (FIXTURES / "europe.csv").read_bytes())
        columns, rows = self.data.table("t1")
        self.assertEqual([c.name for c in columns], ["name", "währung", "betrag", "valuta"])
        self.assertEqual(rows, [["Müller; AG", "EUR", 1200.5, "2026-12-31"], ["Söhne", "CHF", 80.0, "2026-02-01"]])

    def test_big_numbers_and_not_a_number(self):
        self.read('[{"id_like": 123456789012345678901234567890, "v": NaN}, {"id_like": 5, "v": 1.5}]')
        columns = self.columns("t1")
        self.assertEqual(columns["id_like"][0], "text")
        self.assertEqual(self.values("t1", "v"), [None, 1.5])

    def test_column_names_are_clean_unique_and_usable_in_sql(self):
        taken = set()
        names = [clean_name(label, taken) for label in
                 ["Revenue ($M)", "P&L", "% Change", "52-week high", "order", "Name", "name", "marketCap", "", "Kurs €"]]
        self.assertEqual(names, ["revenue_usd_m", "p_and_l", "pct_change", "c_52_week_high", "order_col",
                                 "name", "name_2", "market_cap", "column", "kurs_eur"])
        self.read(json.dumps([{"order": 1, "group": "a", "select": 2}]))
        result = self.data.query("SELECT order_col, group_col, select_col FROM t1")
        self.assertEqual(result.rows, [[1, "a", 2]])


class Sources(Read):
    def test_each_read_is_a_source_with_what_it_was_read_with(self):
        self.data.ingest(reply("[]"), widget("Trades", widget_uuid="u-1", dashboard_id="d-1", tab_id="main",
                                             input_args={"date": "2026-12-28"}))
        source = self.data.sources["S1"]
        self.assertEqual(
            {k: source[k] for k in ("sid", "kind", "name", "widget_id", "widget_uuid", "dashboard_id", "tab_id",
                                    "input_args", "rows", "table", "url")},
            {"sid": "S1", "kind": "widget", "name": "Trades", "widget_id": "trades", "widget_uuid": "u-1",
             "dashboard_id": "d-1", "tab_id": "main", "input_args": {"date": "2026-12-28"}, "rows": 0,
             "table": None, "url": None},
        )
        self.assertRegex(source["fetched"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_a_failed_read_drops_the_old_rows(self):
        self.read('[{"v": 1}]')
        (card,) = self.data.ingest({"error_type": "gateway_error", "content": "HTTP 502"}, widget("Widget"))
        self.assertEqual(card.kind, "error")
        self.assertEqual(self.data.listing(), [])
        self.assertEqual((self.data.sources["S1"]["rows"], self.data.sources["S1"]["table"]), (None, None))
        self.assertEqual(self.read('[{"v": 2}]')[0].sid, "S1")

    def test_no_data_is_said_with_the_parameters(self):
        (card,) = self.data.ingest(reply("[]"), widget("Trades", input_args={"date": "2026-12-25"}))
        self.assertIn("returned no data (read with: date=2026-12-25)", card.text)

    def test_reading_again_keeps_the_id_and_replaces_the_data(self):
        first = self.read('[{"v": 1}, {"v": 2}]')[0]
        other = self.data.ingest(reply('[{"v": 9}]'), widget("Widget", input_args={"date": "2026-01-01"}))[0]
        again = self.read('[{"v": 3}]')[0]
        self.assertEqual((first.sid, other.sid, again.sid), ("S1", "S2", "S1"))
        self.assertEqual((again.table, self.values("t1", "v")), ("t1", [3]))
        self.assertEqual([entry["id"] for entry in self.data.listing()], ["t2", "t1"])


class Budgets(Read):
    def test_50000_rows_load_quickly_and_the_card_stays_short(self):
        rows = [{"id": i, "date": f"2026-{1 + i % 12:02d}-{1 + i % 28:02d}", "desk": ["rates", "fx", "credit"][i % 3],
                 "notional": f"{1000 + i * 7:,}", "pnl": (i % 997) / 7, "note": "ok"} for i in range(50_000)]
        payload = json.dumps(rows)
        started = time.monotonic()
        (card,) = self.read(payload, "Trades")
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 3.0)
        self.assertEqual(card.rows, 50_000)
        self.assertLess(len(card.text), 1500)
        self.assertEqual(self.data.query("SELECT count(*) FROM t1").rows, [[50_000]])

    def test_a_table_over_the_limit_is_refused_not_cut(self):
        data = ChatData("small", max_rows=10)
        (card,) = data.ingest(reply(json.dumps([{"v": i} for i in range(11)])), widget("Big"))
        self.assertEqual(card.kind, "error")
        self.assertIn("more than 10 rows, so none were loaded", card.text)
        self.assertEqual(data.listing(), [])

    def test_very_wide_tables_and_long_cells_stay_within_the_card(self):
        wide = [{f"a_rather_long_column_name_{i}": "x" * 500 for i in range(300)} for _ in range(8)]
        (card,) = self.read(json.dumps(wide), "Wide")
        self.assertLessEqual(len(card.text), 1500)
        self.assertIn("pragma_table_info('t1')", card.text)
        self.assertEqual(self.data.query("SELECT count(*) FROM pragma_table_info('t1')").rows, [[300]])
        medium = [{f"column_{i}": f"value {i}" for i in range(30)}]
        self.assertLessEqual(len(self.read(json.dumps(medium), "Medium")[0].text), 1500)

    def test_columns_past_the_limit_are_dropped_and_said_so(self):
        (card,) = self.read(json.dumps([{f"c{i}": i for i in range(510)}]), "Huge")
        self.assertIn("500 columns (10 more columns of the source were not loaded)", card.text)

    def test_data_that_cannot_be_parsed_fails_that_item_only(self):
        entry = {"items": [{"content": "a,b\n1," + "x" * 200_000, "data_format": {"data_type": "csv"}},
                           {"content": '[{"v": 1}]'}]}
        cards = self.data.ingest(entry, widget("Half"))
        self.assertEqual([c.kind for c in cards], ["error", "table"])
        self.assertIn("unreadable_data", cards[0].text)

    def test_eight_cards_share_one_tool_result(self):
        cards = []
        for i in range(8):
            rows = [{f"column_{c}": f"some text value {r}-{c}" for c in range(12)} for r in range(20)]
            cards += self.read(json.dumps(rows), f"Source {i}")
        cards += self.read("A short note.", "Note")
        text = render_cards(cards, 6000)
        self.assertLessEqual(len(text), 6000)
        for i in range(8):
            self.assertIn(f"(source S{i + 1})", text)
        self.assertIn("A short note.", text)


# A process whose SQLite heap holds 24 MB: what does not fit must be said, and leave no trace.
FULL = """
import json
from server.data import ChatData, DataError, sql

sql.HEAP_BYTES = 24 << 20
data = ChatData("chat")

def read(content, name, **data_format):
    item = {"content": content, **({"data_format": data_format} if data_format else {})}
    (card,) = data.ingest({"items": [item]}, {"kind": "widget", "name": name, "widget_id": name})
    return card

def seen(card):
    return [card.kind, card.sid, "too_large" in card.text]

found = {}
read(json.dumps([{"n": n, "s": "x" * 500} for n in range(12000)]), "fits")
rows = json.dumps([{"n": n, "s": "y" * 1000} for n in range(40000)])
found["table"] = seen(read(rows, "big"))
text = ("word " * 100 + "\\n\\n") * 60000
found["text"] = seen(read(text, "long", data_type="object", parse_as="text"))
try:
    data.query("SELECT a.n, a.s FROM t1 a, t1 b LIMIT 60000", save_as="doubled")
    found["saved"] = "kept"
except DataError as error:
    found["saved"] = error.code

found["sources"] = {sid: [s["table"], s["rows"]] for sid, s in data.sources.items()}
found["loaded"] = [one["id"] for one in data.listing()]
found["small"] = seen(read(json.dumps([{"n": 1}]), "small"))
found["note"] = seen(read("The office opened.", "note", data_type="object", parse_as="text"))
found["search"] = [p.doc for p in data.search("office")]
found["query"] = data.query("SELECT COUNT(*) FROM t1").rows
print(json.dumps(found))
"""


class FullMemory(unittest.TestCase):
    def test_a_read_that_finds_no_memory_is_a_refusal(self):
        data = ChatData("chat")
        data.ingest(reply('[{"n": 1}]'), widget("N"))
        full = mock.Mock(**{"execute.side_effect": MemoryError, "search.side_effect": MemoryError})
        for name, patched, call in (
            ("table", mock.patch.object(data._database, "connection", full), lambda: data.table("t1")),
            ("search", mock.patch.object(data, "_index", full), lambda: data.search("anything")),
        ):
            with self.subTest(name), patched, self.assertRaises(DataError) as caught:
                call()
            self.assertEqual(caught.exception.code, "too_big")

    def test_what_does_not_fit_is_said_and_the_chat_goes_on(self):
        self.assertEqual(run_child(FULL), {
            "table": ["error", "S2", True],
            "text": ["error", "S3", True],
            "saved": "too_big",
            "sources": {"S1": ["t1", 12000], "S2": [None, None], "S3": [None, None]},
            "loaded": ["t1"],
            "small": ["table", "S5", False],
            "note": ["text", "S6", False],
            "search": ["d6"],
            "query": [[12000]],
        })


if __name__ == "__main__":
    unittest.main()
