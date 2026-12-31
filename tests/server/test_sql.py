"""Queries: read-only, stopped when they run away, exact with money, and traceable."""

import json
import time
import unittest
from unittest import mock

from data_fixtures.child import run_child

from server.data import ChatData, DataError

HOLDINGS = [
    {"company": "Alder Capital", "quantity": 1200, "price": "48.20", "weight": "31%", "value": "1,200"},
    {"company": "Birchfield Holdings", "quantity": 800, "price": "61.75", "weight": "26%", "value": "800"},
    {"company": "Cedarline Partners", "quantity": 1500, "price": "22.10", "weight": "18%", "value": "2,500"},
]
SECTORS = [
    {"company": "Alder Capital", "sector": "Asset management"},
    {"company": "Birchfield Holdings", "sector": "Insurance"},
    {"company": "Cedarline Partners", "sector": "Advisory"},
]


def load(data: ChatData, rows: list, name: str):
    source = {"kind": "widget", "name": name, "widget_id": name.lower(), "input_args": {}}
    return data.ingest({"items": [{"content": json.dumps(rows)}]}, source)


class Loaded(unittest.TestCase):
    def setUp(self):
        self.data = ChatData("chat", query_seconds=0.5)
        load(self.data, HOLDINGS, "Holdings")
        load(self.data, SECTORS, "Sectors")

    def rows(self, sql):
        return self.data.query(sql).rows

    def refused(self, sql, save_as=None):
        with self.assertRaises(DataError) as caught:
            self.data.query(sql, save_as)
        return caught.exception


class ExactNumbers(Loaded):
    def test_sums_of_text_columns_are_exact(self):
        self.assertEqual(self.rows("SELECT SUM(price), SUM(weight), SUM(value) FROM t1"), [[132.05, 75.0, 4500]])

    def test_no_binary_noise_where_float_addition_would_show_it(self):
        load(self.data, [{"v": 0.1}] * 10 + [{"v": 0.2}], "Tenths")
        self.assertEqual(self.rows("SELECT SUM(v), TOTAL(v) FROM t3"), [[1.2, 1.2]])
        self.assertEqual(self.rows("SELECT AVG(v) FROM t3"), [[0.109090909090909]])
        self.assertEqual(self.rows("SELECT SUM(price * quantity) FROM t1"), [[140390.0]])
        self.assertEqual(self.rows("SELECT 0.1 + 0.2"), [[0.3]])

    def test_sum_keeps_whole_numbers_whole_and_nothing_is_null(self):
        self.assertEqual(self.rows("SELECT SUM(quantity) FROM t1"), [[3500]])
        self.assertIsInstance(self.rows("SELECT SUM(quantity) FROM t1")[0][0], int)
        self.assertEqual(self.rows("SELECT SUM(quantity), AVG(quantity), TOTAL(quantity) FROM t1 WHERE 0"),
                         [[None, None, None]])
        self.assertEqual(self.rows("SELECT TOTAL(NULL) FROM t1"), [[0.0]])

    def test_grouped_and_window_sums(self):
        self.assertEqual(
            self.rows("SELECT company, SUM(price) OVER (ORDER BY company) FROM t1 ORDER BY company"),
            [["Alder Capital", 48.2], ["Birchfield Holdings", 109.95], ["Cedarline Partners", 132.05]],
        )
        self.assertEqual(
            self.rows("SELECT SUM(price) OVER (ORDER BY company ROWS 1 PRECEDING) FROM t1 ORDER BY company"),
            [[48.2], [109.95], [83.85]],
        )

    def test_a_value_that_is_not_a_number_is_named_not_counted_as_zero(self):
        load(self.data, [{"v": "12"}, {"v": "about ten"}], "Mixed")
        error = self.refused("SELECT SUM(v) FROM t3")
        self.assertEqual(error.code, "sql_error")
        self.assertIn("'about ten'", error.message)
        self.assertEqual(self.rows("SELECT SUM(v) FROM t3 WHERE v GLOB '[0-9]*'"), [[12]])


class Units(Loaded):
    def setUp(self):
        super().setUp()
        load(self.data, [{"v": "5 EUR"}, {"v": "7 USD"}], "Cash")

    def values(self, aggregate, *literals):
        union = " UNION ALL ".join(f"SELECT {literal} AS v" for literal in literals)
        return self.rows(f"SELECT {aggregate}(v) FROM ({union})")

    def test_euros_and_dollars_are_not_added(self):
        for aggregate in ("SUM", "AVG", "TOTAL"):
            with self.subTest(aggregate=aggregate):
                error = self.refused(f"SELECT {aggregate}(v) FROM t3")
                self.assertEqual(error.code, "mixed_units")
                self.assertIn("EUR and USD", error.message)
                self.assertIn("GROUP BY", error.message)

    def test_what_the_message_advises_works(self):
        self.assertEqual(self.rows("SELECT SUM(v) FROM t3 WHERE instr(v, 'EUR') > 0"), [[5.0]])
        self.assertEqual(
            self.rows("SELECT substr(v, -3) AS unit, SUM(v), AVG(v) FROM t3 GROUP BY unit ORDER BY unit"),
            [["EUR", 5.0, 5.0], ["USD", 7.0, 7.0]],
        )

    def test_a_plain_number_is_unlike_one_with_a_unit_but_zero_and_missing_are_not(self):
        self.assertEqual(self.values("SUM", "'5 EUR'", "'0'", "0", "'n/a'", "NULL", "'6 EUR'"), [[11.0]])
        for plain in ("'7'", "7", "0.5"):
            with self.subTest(plain=plain), self.assertRaises(DataError) as caught:
                self.values("SUM", "'5 EUR'", plain)
            self.assertIn("EUR and plain numbers", caught.exception.message)

    def test_percent_and_basis_points_are_not_added(self):
        with self.assertRaises(DataError) as caught:
            self.values("SUM", "'5%'", "'25 bps'")
        self.assertIn("% and bps", caught.exception.message)

    def test_a_window_counts_only_what_is_in_its_frame(self):
        for frame in (
            "ROWS CURRENT ROW",
            "RANGE CURRENT ROW",
            "GROUPS CURRENT ROW",
            "ROWS BETWEEN 1 FOLLOWING AND 1 FOLLOWING",
        ):
            with self.subTest(frame=frame):
                found = self.rows(f"SELECT SUM(v) OVER (ORDER BY rowid {frame}) FROM t3")
                self.assertEqual([v for [v] in found if v is not None], [7.0] if "FOLLOWING" in frame else [5.0, 7.0])
        self.assertEqual(self.rows("SELECT SUM(v) OVER (PARTITION BY v) FROM t3"), [[5.0], [7.0]])
        for frame in ("", "ROWS 1 PRECEDING", "ROWS BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING"):
            with self.subTest(frame=frame):
                self.assertEqual(self.refused(f"SELECT SUM(v) OVER (ORDER BY rowid {frame}) FROM t3").code,
                                 "mixed_units")


class NamedWithTheirUnit(Loaded):
    """A query writes the scale of what it works out into the name of the column: `amount / 1e6 AS sales_usd_m`."""

    def setUp(self):
        super().setUp()
        load(self.data, [{"amount": 13_400_000, "b": 7, "Revenue ($M)": 12.5, "nav_eur_bn": 1.2}], "Revenue")

    def kept(self, columns):
        self.data.query(f"SELECT {columns} FROM t3", "kept")
        return [(column.name, column.unit, column.scale) for column in self.data.table("kept")[0]]

    def test_a_result_column_takes_the_scale_its_name_states(self):
        self.assertEqual(self.kept("amount / 1e6 AS sales_usd_m"), [("sales_usd_m", "USD", 10**6)])
        self.assertEqual(self.kept('amount / 1e9 AS "Sales (EUR bn)"'), [("sales_eur_bn", "EUR", 10**9)])
        self.assertEqual(self.kept("amount AS sales"), [("sales", None, 1)])
    def test_the_check_of_the_answer_hears_of_that_scale(self):
        data = ChatData("other")
        load(data, [{"amount": 6_100_000}, {"amount": 7_300_000}], "Sales")
        data.query("SELECT SUM(amount) / 1e6 AS sales_usd_m FROM t1")
        self.assertEqual(data.ledger.check("Sales were USD 13.4 million."), [])
        self.assertEqual([claim.text for claim in data.ledger.check("Sales were USD 13.4 billion.")], ["USD 13.4 billion"])

    def test_a_column_named_after_a_loaded_one_keeps_that_ones(self):
        self.assertEqual(self.kept("revenue_usd_m, nav_eur_bn, amount"),
                         [("revenue_usd_m", "$", 10**6), ("nav_eur_bn", "EUR", 10**9), ("amount", None, 1)])

    def test_without_a_name_of_its_own_it_is_what_it_was_taken_of(self):
        """SQLite calls such a column by its expression, and the `(b)` of `SUM(b)` is a column, no billions."""
        self.assertEqual(self.kept("SUM(b)"), [("sum_b", None, 1)])
        self.assertEqual(self.kept("SUM(revenue_usd_m), round(AVG(t3.nav_eur_bn), 2)"),
                         [("sum_revenue_usd_m", "$", 10**6), ("round_avg_t3_nav_eur_bn_2", "EUR", 10**9)])
        self.assertEqual(self.kept("COUNT(b)"), [("count_b", None, 1)])


    def test_the_level_in_a_name_is_no_unit(self):
        self.assertEqual(self.kept('amount AS "VaR 95%"'), [("va_r_95_pct", None, 1)])
        self.assertEqual(self.kept('amount AS "Share %"'), [("share_pct", "%", 1)])

    def test_a_name_the_query_gives_is_the_label_as_it_is_written(self):
        self.data.query('SELECT 1 AS "Share of fund", 2 AS [Month P&L], 3 AS VaR_95_pct, 4 + 5 FROM t3', "kept")
        columns = self.data.table("kept")[0]
        self.assertEqual([column.name for column in columns], ["share_of_fund", "month_p_and_l", "va_r_95_pct", "c_4_5"])
        self.assertEqual([column.label for column in columns], ["Share of fund", "Month P&L", "VaR_95_pct", "c_4_5"])


class Citations(Loaded):
    def test_a_join_reports_both_sources(self):
        result = self.data.query(
            "SELECT s.sector, h.price * h.quantity AS value FROM t1 h JOIN t2 s USING (company) ORDER BY value"
        )
        self.assertEqual(result.sources, ["S1", "S2"])
        self.assertEqual(result.columns, ["sector", "value"])
        self.assertEqual(result.rows[0], ["Advisory", 33150.0])
        self.assertIn("3 rows from S1, S2:", result.text)
        self.assertIn("Advisory | 33150", result.text)

    def test_a_table_joined_by_using_or_natural_is_still_reported(self):
        # SQLite's authorizer says nothing about these; the source must not be lost.
        for sql in (
            "SELECT company FROM t1 JOIN t2 USING (company)",
            "SELECT quantity FROM t1 NATURAL JOIN t2",
            "SELECT COUNT(*) FROM t1 JOIN t2 USING (company)",
        ):
            with self.subTest(sql=sql):
                self.assertEqual(self.data.query(sql).sources, ["S1", "S2"])

    def test_only_the_tables_that_were_read(self):
        self.assertEqual(self.data.query("SELECT COUNT(*) FROM t2").sources, ["S2"])
        self.assertEqual(self.data.query("SELECT (SELECT MAX(price) FROM T1)").sources, ["S1"])
        self.assertEqual(self.data.query("WITH x AS (SELECT * FROM t2) SELECT COUNT(*) FROM x").sources, ["S2"])
        self.assertEqual(self.data.query("SELECT 1").sources, [])

    def test_a_saved_result_is_a_derived_source_that_stands_for_its_parents(self):
        result = self.data.query("SELECT company FROM t1 JOIN t2 USING (company)", save_as="Joined companies")
        self.assertEqual((result.table, result.sid, result.total), ("joined_companies", "S3", 3))
        source = self.data.sources["S3"]
        self.assertEqual((source["kind"], source["from"], source["rows"], source["table"]),
                         ("derived", ["S1", "S2"], 3, "joined_companies"))
        self.assertIn("kept as table joined_companies (source S3)", result.text)
        again = self.data.query("SELECT COUNT(*) FROM joined_companies")
        self.assertEqual(again.sources, ["S1", "S2"])
        self.assertEqual(self.data.base_sources(["S3", "S2"]), ["S1", "S2"])

    def test_saving_under_the_same_name_replaces_the_result(self):
        first = self.data.query("SELECT company FROM t1", save_as="pick")
        second = self.data.query("SELECT company FROM t1 LIMIT 1", save_as="pick")
        self.assertEqual((first.sid, second.sid), ("S3", "S3"))
        self.assertEqual(self.rows("SELECT COUNT(*) FROM pick"), [[1]])

    def test_a_kept_result_also_answers_to_the_number_of_its_source(self):
        """The real chat's call of 20:57: t1 to t10 were read, "top5 (source S11)" was kept, and the model wrote
        FROM t11."""
        self.data.query("SELECT company FROM t1 WHERE quantity > 1000", save_as="Top names")
        for named in ("top_names", "t3", "T3"):
            result = self.data.query(f"SELECT company FROM {named} JOIN t2 USING (company)")
            self.assertEqual((result.total, result.sources), (2, ["S1", "S2"]), named)
        for named in ("top_names", "t3", "Top names"):
            self.assertEqual(len(self.data.table(named)[1]), 2, named)
            self.assertEqual(self.data.card(named).sid, "S3", named)
        self.data.query("SELECT company, price FROM t1 LIMIT 1", save_as="Top names")
        self.assertEqual(self.rows("SELECT * FROM t3"), [["Alder Capital", 48.2]])
        self.data.query("SELECT company FROM t3", save_as="Top names")  # out of itself
        self.assertEqual(self.rows("SELECT * FROM t3"), [["Alder Capital"]])
        load(self.data, [{"n": n} for n in range(100)], "Long")
        self.assertEqual(self.data.query("SELECT n, n + 1 AS m FROM t4").table, "r5")
        self.assertEqual(self.rows("SELECT SUM(m) FROM t5"), [[5050]])

    def test_an_empty_name_saves_nothing(self):
        self.assertIsNone(self.data.query("SELECT company FROM t1", save_as="  ").table)

    def test_names_of_read_tables_cannot_be_taken(self):
        for name in ("t1", "T2", "d5", "r9"):
            self.assertEqual(self.refused("SELECT 1 AS a", save_as=name).code, "bad_name")
        self.assertEqual(self.rows("SELECT COUNT(*) FROM t1"), [[3]])

    def test_names_sqlite_keeps_for_itself_are_refused_before_anything_is_numbered(self):
        for name in ("sqlite_x", "SQLite Master", "sqliteSchema"):
            with self.subTest(name=name):
                self.assertEqual(self.refused("SELECT 1 AS a", save_as=name).code, "bad_name")
        self.assertEqual(list(self.data.sources), ["S1", "S2"])
        self.assertEqual(self.data.query("SELECT 1 AS a", save_as="sqlite").sid, "S3")


class TypedNumbers(Loaded):
    """A number keeps its sources through SQL, and gains none there (agent-server.md, section 7)."""

    def setUp(self):
        super().setUp()
        load(self.data, [{"ticker": "FIN", "nav": 253823728, "rate": 0.87974}], "Fund")  # t3, S3
        load(self.data, [{"kind": "limit", "most": 8817.5}], "Limits")  # t4, S4
        load(self.data, [{"kind": "limit", "least": 8817.5}], "Floors")  # t5, S5

    def sources(self, sql, save_as=None):
        return self.data.query(sql, save_as).sources

    def in_doubt(self, answer):
        return [claim.text for claim in self.data.ledger.check(answer)]

    def test_a_known_number_brings_its_source(self):
        self.assertEqual(self.sources("SELECT 253823728 * 0.87974 AS eur"), ["S3"])
        self.assertEqual(self.sources("SELECT company, price * 0.87974 AS eur FROM t1"), ["S1", "S3"])
        self.assertEqual(self.sources("SELECT 100.0 * price / 252 AS x FROM t1 LIMIT 5"), ["S1"])
        self.assertEqual(self.sources("SELECT 100.0 / 252"), [])
        # A small whole number stands in many sources by chance: 800 is a quantity of S1.
        self.assertEqual(self.sources("SELECT nav FROM t3 WHERE nav > 800"), ["S3"])

    def test_when_two_could_be_meant_none_is(self):
        self.assertEqual(self.sources("SELECT 8817.5 / 2"), [])
        self.assertEqual(self.sources("SELECT most, 8817.5 / 2 AS half FROM t4"), ["S4"])  # the table that was read

    def test_a_kept_result_stands_for_the_sources_of_its_numbers(self):
        kept = self.data.query("SELECT 253823728 * 0.87974 AS eur", "in euros")
        self.assertEqual(self.data.sources[kept.sid]["from"], ["S3"])
        self.assertEqual(self.sources("SELECT eur / 2 FROM in_euros"), ["S3"])

    def test_a_number_from_nowhere_that_comes_back_is_not_recorded(self):
        for sql in ("SELECT 4217 AS target", "SELECT -4217.0 AS target, 'at 4217' AS note", "SELECT '4217' AS target"):
            result = self.data.query(sql)
            self.assertEqual((len(result.typed), result.own), (1, {4217}), sql)
            self.assertEqual(self.in_doubt("The target is 4,217."), ["4,217"], sql)
        self.data.query("SELECT 4217 * 2 AS both")
        self.assertEqual(self.in_doubt("Both are 8,434, twice 4,217."), ["4,217"])

    def test_nor_from_the_table_it_was_kept_in(self):
        kept = self.data.query("SELECT company, 4217 AS target, quantity * 3.37 AS more FROM t1", "targets")
        self.data.query("SELECT target, more FROM targets")
        self.assertEqual(self.in_doubt("A target of 4,217, and 4,044."), ["4,217"])
        self.assertEqual(self.data.own_numbers([kept.sid]), {4217, 3.37})
        self.assertEqual(self.data.own_numbers(["S1"]), frozenset())

    def test_a_guess_that_the_data_holds_was_found_there(self):
        rows = [{"v": i * 1000 + 7} for i in range(200)]  # the card shows the first ones only
        load(self.data, rows, "Many")
        self.data.query("SELECT v FROM t6 WHERE v = 150007")
        self.assertEqual(self.in_doubt("One is 150,007."), [])


class LongResults(Loaded):
    def setUp(self):
        super().setUp()
        load(self.data, [{"n": i, "label": f"row {i}"} for i in range(100)], "Long")

    def test_more_than_forty_rows_become_a_table_and_a_card(self):
        result = self.data.query("SELECT * FROM t3")
        self.assertEqual((result.total, len(result.rows), result.table, result.sid), (100, 40, "r4", "S4"))
        self.assertLess(len(result.text), 2000)
        self.assertIn("100 rows from S3, kept as table r4 (source S4).", result.text)
        self.assertEqual(self.rows("SELECT SUM(n) FROM r4"), [[4950]])

    def test_forty_rows_are_shown_as_they_are(self):
        result = self.data.query("SELECT * FROM t3 LIMIT 40")
        self.assertEqual((result.table, result.card, len(result.rows)), (None, None, 40))
        self.assertIn("39 | row 39", result.text)

    def test_few_but_very_wide_rows_stay_under_the_cap(self):
        load(self.data, [{f"c{i}": "y" * 300 for i in range(20)} for _ in range(10)], "Wide")
        result = self.data.query("SELECT * FROM t4")
        self.assertEqual((result.table, result.total), ("r5", 10))
        self.assertLess(len(result.text), 6000)

    def test_a_result_larger_than_a_table_may_hold_is_marked(self):
        data = ChatData("small", max_rows=50)
        load(data, [{"n": i} for i in range(50)], "N")
        result = data.query("SELECT a.n FROM t1 a, t1 b")
        self.assertTrue(result.cut)
        self.assertEqual(result.total, 50)
        self.assertIn("Only the first 50 rows were kept.", result.text)


class Refusals(Loaded):
    def test_nothing_can_be_changed_or_opened(self):
        for sql in (
            "DROP TABLE t1",
            "DELETE FROM t1",
            "UPDATE t1 SET price = 0",
            "INSERT INTO t2 VALUES ('x', 'y')",
            "CREATE TABLE z (a)",
            "CREATE TEMP VIEW v AS SELECT 1",
            "ALTER TABLE t1 RENAME TO other",
            "ATTACH DATABASE ':memory:' AS other",
            "ATTACH '/etc/passwd' AS p",
            "DETACH DATABASE main",
            "PRAGMA journal_mode = WAL",
            "PRAGMA writable_schema = 1",
            "BEGIN",
            "VACUUM",
            "SELECT load_extension('x')",
            "SELECT zeroblob(1000000000)",
            "SELECT randomblob(10)",
            "EXPLAIN SELECT * FROM t1",
        ):
            with self.subTest(sql=sql):
                self.assertEqual(self.refused(sql).code, "not_allowed")
        self.assertEqual(self.rows("SELECT COUNT(*) FROM t1"), [[3]])

    def test_one_statement_at_a_time(self):
        self.assertEqual(self.refused("SELECT 1; DROP TABLE t1").code, "not_allowed")
        self.assertEqual(self.rows("SELECT COUNT(*) FROM t1;"), [[3]])
        self.assertEqual(self.refused("").code, "not_allowed")

    def test_a_runaway_join_is_stopped(self):
        load(self.data, [{"n": i} for i in range(5000)], "Big")
        started = time.monotonic()
        error = self.refused("SELECT COUNT(*) FROM t3 a, t3 b, t3 c WHERE a.n + b.n > c.n")
        self.assertEqual(error.code, "timeout")
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM t3"), [[5000]])

    def test_an_endless_recursion_is_stopped(self):
        error = self.refused("WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT COUNT(*) FROM r")
        self.assertEqual(error.code, "timeout")

    def test_a_value_cannot_grow_without_end(self):
        error = self.refused(
            "WITH RECURSIVE r(s, n) AS (SELECT 'x', 0 UNION ALL SELECT s || s, n + 1 FROM r WHERE n < 40) "
            "SELECT LENGTH(s) FROM r ORDER BY n DESC LIMIT 1"
        )
        self.assertIn(error.code, ("too_big", "timeout"))

    def test_mistakes_name_what_there_is(self):
        self.assertIn("t1(company, quantity, price, weight, value)", self.refused("SELECT nope FROM t1").message)
        self.assertIn("The tables are: t1, t2.", self.refused("SELECT * FROM nowhere").message)
        self.assertEqual(self.refused("SELEC 1").code, "sql_error")


class ShortMessages(Loaded):
    def test_a_quoted_value_is_clipped(self):
        load(self.data, [{"v": "x" * 50_000}], "Long")
        message = self.refused("SELECT SUM(v) FROM t3").message
        self.assertLess(len(message), 200)
        self.assertIn("'xxxxxxxxxx", message)
        self.assertIn("…'. Filter those rows out", message)

    def test_no_refusal_is_long(self):
        long = "x" * 15_000
        for name in range(200):
            self.data.query("SELECT 1 AS a", save_as=f"a_saved_result_with_a_long_name_{name}")
        for label, call in (
            ("column", lambda: self.data.query(f"SELECT {long} FROM t1")),
            ("table", lambda: self.data.query(f"SELECT * FROM {long}")),
            ("function", lambda: self.data.query(f"SELECT {long}(1)")),
            ("json path", lambda: self.data.query(f"SELECT json_extract('{{}}', '{long}')")),
            ("save_as", lambda: self.data.query("SELECT 1", save_as="sqlite_" + long)),
            ("card", lambda: self.data.card(long)),
            ("rows", lambda: self.data.table(long)),
            ("within", lambda: self.data.search("price", within=long)),
        ):
            with self.subTest(label), self.assertRaises(DataError) as caught:
                call()
            self.assertLessEqual(len(caught.exception.message), 2000)
            self.assertEqual(str(caught.exception), caught.exception.message)
        self.assertLessEqual(len(DataError("any", "y" * 100_000).message), 2000)

    def test_a_long_list_of_tables_still_leaves_the_reason_first(self):
        for name in range(200):
            self.data.query("SELECT 1 AS a", save_as=f"a_saved_result_with_a_long_name_{name}")
        message = self.refused("SELECT nope FROM t1").message
        self.assertTrue(message.startswith("no such column: nope. The tables are: t1(company,"), message[:100])


# A process that may not write one byte to any file, with a heap small enough to fill at once.
# The time limit is long, so that what ends the queries is memory.
RUNAWAY = """
import json, resource, signal, tempfile
from server.data import ChatData, DataError, sql

sql.HEAP_BYTES = 64 << 20
data = ChatData("chat", query_seconds=40)
rows = [{"n": n, "s": "x" * 50} for n in range(5000)]
data.ingest({"items": [{"content": json.dumps(rows)}]}, {"kind": "widget", "name": "N", "widget_id": "n"})

probe = tempfile.TemporaryFile(buffering=0)
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
resource.setrlimit(resource.RLIMIT_FSIZE, (0, resource.getrlimit(resource.RLIMIT_FSIZE)[1]))
found = {"disk": "open"}
try:
    probe.write(b"x")
except OSError:
    found["disk"] = "shut"

for name, statement in (
    ("sort", "SELECT a.n, b.n FROM t1 a, t1 b ORDER BY a.s || b.s || b.n"),
    ("distinct", "SELECT COUNT(*) FROM (SELECT DISTINCT a.n * 100000 + b.n, a.s FROM t1 a, t1 b)"),
    ("group", "SELECT a.n * 100000 + b.n AS k, MAX(a.s) FROM t1 a, t1 b GROUP BY k"),
    ("recursion", "WITH RECURSIVE r(n, s) AS (SELECT 1, printf('%500s', '') UNION SELECT n + 1, s FROM r)"
                  " SELECT COUNT(*) FROM r"),
):
    try:
        data.query(statement)
        found[name] = "finished"
    except DataError as error:
        found[name] = error.code

found["after"] = data.query("SELECT COUNT(*) FROM t1 ORDER BY 1").rows
print(json.dumps(found))
"""


class TooLarge(unittest.TestCase):
    """What the model is told to do about a source that was not loaded depends on where it came from."""

    def cards(self, data: ChatData):
        csv = "a,b\n" + "1,2\n" * 20
        [widget] = data.ingest({"items": [{"content": json.dumps([{"a": 1, "b": 2}] * 20)}]}, {"name": "Holdings"})
        [attached] = data.ingest_file(csv.encode(), "limits.csv", {"origin": "Attached file"})
        return widget, attached

    def test_too_many_rows(self):
        widget, attached = self.cards(ChatData("chat", max_rows=10))
        self.assertIn("Narrow the widget's parameters", widget.body)
        self.assertEqual(
            attached.body,
            "too_large: more than 10 rows, so none were loaded. "
            "Attach a smaller file, or only the sheet or the rows you need.",
        )

    def test_no_memory_left(self):
        data = ChatData("chat")
        with mock.patch.object(data, "_store_table", side_effect=MemoryError):
            widget, attached = self.cards(data)
        with mock.patch.object(data, "_store_text", side_effect=MemoryError):
            [text] = data.ingest_file(b"A letter about the limits of the desk.", "letter.txt")
        self.assertIn("Narrow the widget's parameters", widget.body)
        for card in (attached, text):
            self.assertIn("memory for data is full", card.body)
            self.assertIn("Attach a smaller file", card.body)
            self.assertNotIn("widget", card.body)


class Runaway(Loaded):
    def test_a_runaway_query_ends_by_a_limit_and_writes_nothing(self):
        self.assertEqual(
            run_child(RUNAWAY),
            {"disk": "shut", "sort": "too_big", "distinct": "too_big", "group": "too_big",
             "recursion": "too_big", "after": [[5000]]},
        )

    def test_a_result_too_large_to_hold_is_stopped_as_it_arrives(self):
        # Each value leaves SQLite's heap when Python takes it, so the heap limit cannot see these.
        with mock.patch("server.data.sql.MAX_RESULT_BYTES", 1_000_000):
            error = self.refused(
                "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) "
                "SELECT printf('%.*c', 100000, 'x') FROM r"
            )
            self.assertEqual(error.code, "too_big")
            self.assertEqual(self.rows("SELECT COUNT(*) FROM t1"), [[3]])


class Recorded(Loaded):
    def test_every_result_number_passes_the_check_and_an_invented_one_does_not(self):
        self.data.query("SELECT SUM(price * quantity) AS total, AVG(weight) AS mean FROM t1")
        self.assertEqual(self.data.ledger.check("The book is worth $140,390 and the average weight is 25%."), [])
        claims = self.data.ledger.check("The book is worth $141,200.")
        self.assertEqual([c.text for c in claims], ["$141,200"])

    def test_sums_of_a_column_in_millions_may_be_written_in_millions(self):
        source = {"kind": "widget", "name": "Revenue", "widget_id": "revenue", "input_args": {}}
        self.data.ingest({"items": [{"content": "| Region | Revenue ($M) |\n|---|---|\n| East | 110 |\n| West | 90 |"}]},
                         source)
        self.data.query("SELECT SUM(revenue_usd_m) AS total FROM t3")
        self.assertEqual(self.data.ledger.check("Revenue was $200 million, or $200M, shown as 200 in the table."), [])
        self.assertEqual(self.data.ledger.check("East made $110 million."), [])
        self.assertEqual(len(self.data.ledger.check("East made $120 million.")), 1)


class ForDrawing(Loaded):
    def test_rows_and_columns_of_a_table(self):
        columns, rows = self.data.table("t1", limit=2)
        self.assertEqual([c.name for c in columns], ["company", "quantity", "price", "weight", "value"])
        self.assertEqual(rows[1], ["Birchfield Holdings", 800, 61.75, 26.0, 800])
        with self.assertRaises(DataError):
            self.data.table("t9")

    def test_no_more_than_a_thousand_rows_unless_asked(self):
        load(self.data, [{"n": n} for n in range(1500)], "Many")
        self.assertEqual(len(self.data.table("t3")[1]), 1000)
        self.assertEqual(len(self.data.table("t3", limit=1200)[1]), 1200)
        self.assertEqual(len(self.data.table("t3", limit=None)[1]), 1500)

    def test_the_card_of_a_table(self):
        self.assertIn("table t2", self.data.card("t2").text)
        with self.assertRaises(DataError) as caught:
            self.data.card("t9")
        self.assertIn("t1, t2", caught.exception.message)


if __name__ == "__main__":
    unittest.main()
