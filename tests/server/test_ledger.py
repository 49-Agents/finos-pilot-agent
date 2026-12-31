"""The number check: what an answer states must be what the run produced."""

import json
import threading
import unittest

from server.data import ChatData, Ledger


def ledger(*values, percent=(), scaled=(), text=""):
    book = Ledger()
    for value in values:
        book.add(value)
    for value in percent:
        book.add(value, "%")
    for value, scale in scaled:
        book.add(value, "$", scale)
    book.add_text(text)
    return book


def unmatched(book: Ledger, answer: str) -> list[str]:
    return [claim.text for claim in book.check(answer)]


class TheExamplesOfThePlan(unittest.TestCase):
    def test_a_wrong_percentage_is_caught_and_a_right_one_passes_in_every_form(self):
        book = ledger(12.9, 1_234_567)
        self.assertEqual(unmatched(book, "The share was 12.4%."), ["12.4%"])
        for answer in ("12.9 %", "0.129", "$1.23M", "12.9 percent", "1,234,567", "1.2 million", "13%"):
            with self.subTest(answer=answer):
                self.assertEqual(unmatched(book, f"It was {answer} in all."), [])

    def test_a_column_of_percent_strings(self):
        data = ChatData("chat")
        data.ingest({"items": [{"content": '[{"w": "12.9%"}]'}]}, {"kind": "widget", "name": "W", "widget_id": "w"})
        self.assertEqual(unmatched(data.ledger, "Weight 12.9%, that is 0.129."), [])
        self.assertEqual(unmatched(data.ledger, "Weight 12.4%."), ["12.4%"])


class NumbersInNames(unittest.TestCase):
    """Numbers in a column name are distinguished from numerical claims."""

    def read(self, *headers):
        data = ChatData("chat")
        rows = [{"ticker": "INTC", **{header: 10.39 for header in headers}}]
        cards = data.ingest({"items": [{"content": json.dumps(rows)}]}, {"kind": "widget", "name": "Risk by name"})
        data.ledger.add_text(cards[0].text)  # as the loop does with what the model was given
        return data.ledger

    def test_a_label_of_the_data_passes_however_the_header_is_written(self):
        for header in ("var95", "var_95", "VaR 95", "VaR95", "var95_value", "one_day_var_95", "vol_30d_var95"):
            book = self.read(header)
            for said in ("The figure labelled VaR 95 is 10.39.", "**VaR 95:** 10.39", "| Name | VaR 95 |", "Its 95% VaR is 10.39.",
                         "Its **95%** one-day VaR is 10.39.", "Its VaR (95%) is 10.39.", "Its 95% value at risk is 10.39.",
                         "Value-at-risk (95%) is 10.39.", "Its one-day 95% value at risk is 10.39."):
                with self.subTest(header=header, said=said):
                    self.assertEqual(unmatched(book, said), [])
        self.assertEqual(unmatched(self.read("sma_200", "top10"), "Above its SMA 200, and in the top 10."), [])

    def test_a_value_beside_the_same_words_is_still_checked(self):
        book = self.read("var95", "price_2", "weight_12")
        for said, wrong in (
            ("Its VaR is 95.", "95"), ("Its VaR is 95%.", "95%"), ("Its value at risk is 95% of the limit.", "95%"),
            ("VaR at 95% of its limit.", "95%"), ("It has 95 names.", "95"), ("A 95% weight.", "95%"), ("95% of the fund.", "95%"),
            ("Its VaR 99 is high.", "99"), ("Its 99% VaR is high.", "99%"), ("VaR $95", "$95"), ("VaR 95 million", "95 million"),
            ("VaR 95.4", "95.4"), ("VaR 95,400", "95,400"), ("VaR -95", "-95"), ("a 2% price rise", "2%"), ("price 2%", "2%"),
            ("2 price targets", "2"), ("a weight 12.5", "12.5"), ("a 12% weight", "12%"),
        ):
            with self.subTest(said=said):
                self.assertEqual(unmatched(book, said), [wrong])

    def test_without_such_a_name_nothing_is_excused(self):
        for text in ("", "The desk's VaR and 5 names", "ISIN US0378331005, id x95, 1var95"):
            self.assertEqual(unmatched(ledger(text=text), "Its VaR 95 and its 95% VaR."), ["95", "95%"])


class Rounding(unittest.TestCase):
    def test_to_the_precision_that_is_written(self):
        book = ledger(48.2, 109.95, 2.555)
        self.assertEqual(unmatched(book, "48.20, 48, 110, 109.9, 110.0 and 2.56"), [])
        self.assertEqual(unmatched(book, "48.3 and 109.90 and 112"), ["48.3", "109.90", "112"])

    def test_magnitudes(self):
        book = ledger(1_234_567, 52_100_000, 3_400_000_000)
        self.assertEqual(unmatched(book, "1.23 million, $52.1M, 3.4bn, €3.4 billion, 1,235k, $1.2mm"), [])
        self.assertEqual(unmatched(book, "$1.3M and 5.21 million and 34bn"), ["$1.3M", "5.21 million", "34bn"])

    def test_values_of_a_column_in_millions(self):
        book = ledger(scaled=[(110, 10**6)])
        self.assertEqual(unmatched(book, "$110M, $110 million, $0.11bn and 110"), [])
        self.assertEqual(unmatched(book, "$110bn"), ["$110bn"])
        self.assertEqual(unmatched(ledger(110), "$110 million"), ["$110 million"])

    def test_approximations_are_allowed_to_be_rough_but_not_wrong(self):
        book = ledger(1_234, 98)
        self.assertEqual(unmatched(book, "about 1,200, roughly 100 and ~1,230"), [])
        self.assertEqual(unmatched(book, "1,200"), ["1,200"])
        self.assertEqual(unmatched(book, "about 1,500 and around 120"), ["1,500", "120"])

    def test_basis_points(self):
        self.assertEqual(unmatched(ledger(percent=[0.25]), "25 bps, 25bp or 25 basis points"), [])
        self.assertEqual(unmatched(ledger(0.0025), "25 bps"), [])
        self.assertEqual(unmatched(ledger(25), "25 bps"), [])
        self.assertEqual(unmatched(ledger(percent=[0.25]), "40 bps"), ["40 bps"])

    def test_a_fraction_is_not_matched_by_any_small_count(self):
        self.assertEqual(unmatched(ledger(5), "a ratio of 0.05"), ["0.05"])


class StatedScales(unittest.TestCase):
    """"13.4" in a tile headed "USD million" is 13.4 million, although no number says so."""

    QUESTION = "Our quarterly revenue in USD million was Q1 12.1, Q2 13.4, Q3 15.0, Q4 14.2. Which quarter grew fastest?"

    def test_a_figure_may_carry_the_scale_that_was_stated(self):
        book = ledger(text=self.QUESTION)
        for figure in ("USD 13.4 million", "$13.4 million", "USD 13.4M", "13.4 million USD", "13.4 million", "$13.4mm"):
            with self.subTest(figure=figure):
                self.assertEqual(unmatched(book, f"Revenue was {figure} in the second quarter."), [])
        self.assertEqual(unmatched(book, "It rose from USD 13.4 million to 15.0 million."), [])

    def test_a_wrong_figure_or_a_scale_nobody_stated_is_still_caught(self):
        book = ledger(text=self.QUESTION)
        for figure in ("USD 13.4 billion", "14.3 million", "$14.3M", "USD 14.3", "13.4k", "USD 134 million", "EUR 1.34 bn"):
            with self.subTest(figure=figure):
                self.assertEqual(unmatched(book, f"Revenue was {figure}."), [figure])
        self.assertEqual(unmatched(ledger(text="Revenue was Q1 12.1, Q2 13.4."), "It was 13.4 million."), ["13.4 million"])

    def test_the_ways_a_scale_is_stated(self):
        stated = {
            "million": ("in USD million", "USD millions", "Revenue ($M)", "Revenue (USD m)", "AUM, EURm", "in $ mm", "(mn)",
                        "(m)", "£ mln", "total_usd_m", "Revenue-USD-million", "**in millions**", "up from 9.9 million"),
            "billion": ("in EUR billion", "AUM (EUR bn)", "€bn", "in US$ B", "(in b)", "usd_bn"),
            "thousand": ("in thousands", "($000s)", "USD '000", "$K", "(in k)", "GBP 000"),
            "trillion": ("in trillions", "JPY tn", "$T"),
        }
        for scale, headings in stated.items():
            for heading in headings:
                with self.subTest(heading=heading):
                    book = ledger(13.4, text=heading)
                    others = [f"13.4 {other}" for other in stated if other != scale]
                    self.assertEqual(unmatched(book, f"13.4 {scale}, {', '.join(others)}"), others)

    def test_what_only_looks_like_a_scale_states_none(self):
        for text in ("(a) first, (b) second", "a 401(k)", "3M and 18M tenors", "USD T-bills", "Team B in the MN office",
                     "tab t1 and k8s", "code 000123", "the EUR book", "USD base", "$TSLA and $MSFT",
                     "Global Equity USD B Acc", "Alder EUR T, Birch GBP K"):
            with self.subTest(text=text):
                self.assertEqual(
                    unmatched(ledger(13.4, text=text), "13.4 thousand, 13.4 million, 13.4 billion, 13.4 trillion"),
                    ["13.4 thousand", "13.4 million", "13.4 billion", "13.4 trillion"],
                )

    def test_a_text_that_states_its_scale_may_be_told_in_another_one(self):
        book = ledger(text="AUM (EUR m)\nAlder | 1,234\nBirch | 118.94")
        self.assertEqual(unmatched(book, "EUR 1.2 bn, EUR 1.234 billion, 118.94M and EUR 0.119 bn"), [])
        self.assertEqual(unmatched(book, "EUR 12 bn and EUR 1.2 trillion"), ["EUR 12 bn", "EUR 1.2 trillion"])
        # A figure that has its own scale is not in the scale of the heading.
        self.assertEqual(unmatched(ledger(text="In USD thousand. Peers: $52.1M"), "$52.1 billion"), ["$52.1 billion"])

    def test_the_scale_of_a_column_counts_for_a_sum_without_one(self):
        book = ledger(26.3, scaled=[(12.1, 10**6)])
        self.assertEqual(unmatched(book, "Together $26.3 million, not $26.3 billion."), ["$26.3 billion"])


class FundLanguage(unittest.TestCase):
    """How people in funds write, each after what the user or the data said."""

    CASES = [
        ("Revenue in USD million: Q1 12.1, Q2 13.4", "Revenue came in at USD 13.4 million."),
        ("Revenue in USD million: Q1 12.1, Q2 13.4", "Revenue came in at $13.4 million."),
        ("Revenue in USD million: Q1 12.1, Q2 13.4", "Revenue came in at USD 13.4M."),
        ("Revenue in USD million: Q1 12.1, Q2 13.4", "Revenue came in at 13.4 million USD."),
        ("AUM (EUR bn): 1.2", "The fund holds EUR 1.2 bn."),
        ("AUM (EUR m): 1,234", "The fund holds EUR 1.2 bn."),
        ("Net assets (USD m) | 118.94", "Net assets are 118.94M."),
        ("Net assets | 118,940,000", "Net assets are 118.94M."),
        ("Q1 12.1, Q2 13.4, Q3 15.0", "In Q2 13.4, after 12.1."),
        ("H1 27.5, H2 29.2", "The half-years were H1 27.5 and H2 29.2."),
        ("Growth: Q3 12.5%, Q4 9%", "Growth was Q3 12.5% and Q4 9%."),
        ("Top 20 holdings", "The top 20 holdings make up the fund."),
        ("Volatility, 24 months", "Volatility over 24 months is stable."),
        ("Invested: 100%", "It is invested to 100% of NAV."),
        ("What is our 99% VaR?", "The 99% VaR is the wider one."),
        ("Benchmark 60/40", "Against the 60/40 benchmark it is ahead."),
        ("Gross leverage | 3", "It runs at 3x."),
    ]

    def test_right_sentences_pass(self):
        for given, answer in self.CASES:
            with self.subTest(answer=answer, given=given):
                self.assertEqual(unmatched(ledger(text=given), answer), [])

    def test_wrong_sentences_do_not(self):
        for given, answer, wrong in (
            ("Revenue in USD million: Q2 13.4", "Revenue came in at USD 13.4 billion.", ["USD 13.4 billion"]),
            ("Revenue in USD million: Q2 13.4", "Revenue came in at USD 14.3 million.", ["USD 14.3 million"]),
            ("Revenue in USD million: Q2 13.4", "In Q2 14.3.", ["14.3"]),
            ("AUM (EUR m): 1,234", "The fund holds EUR 1.3 bn.", ["EUR 1.3 bn"]),
            ("Growth: Q3 12.5%", "Growth was Q3 15.2%.", ["15.2%"]),
            ("Gross leverage | 3", "It runs at 4x.", ["4x"]),
        ):
            with self.subTest(answer=answer):
                self.assertEqual(unmatched(ledger(text=given), answer), wrong)


class QuartersAndMonths(unittest.TestCase):
    def test_a_quarter_with_its_year_is_a_name(self):
        for name in ("Q3 2026", "Q3'26", "Q3 '26", "Q3 26", "q1 2027", "H1 2025", "FY26", "FY 2026", "FY2026"):
            with self.subTest(name=name):
                self.assertEqual(unmatched(Ledger(), f"In {name} it rose, more than in {name}."), [])

    def test_a_quarter_with_its_value_is_not(self):
        for text, figures in (
            ("Q2 13.4", ["13.4"]), ("Q2 13,400", ["13,400"]), ("Q2 134", ["134"]), ("Q2 1340", ["1340"]),
            ("Q3 12%", ["12%"]), ("Q3 12.5 %", ["12.5 %"]), ("Q2 13 million", ["13 million"]), ("H1 $27m", ["$27m"]),
            ("Q4 25 bps", ["25 bps"]), ("FY26 3.1", ["3.1"]), ("May 13 million", ["13 million"]), ("May 13.4", ["13.4"]),
        ):
            with self.subTest(text=text):
                self.assertEqual(unmatched(Ledger(), f"It was {text}."), figures)

    def test_a_value_that_reads_like_a_year_is_recorded(self):
        book = ledger(text="Revenue in USD million: Q1 12, Q2 13, Q3 15")
        self.assertEqual(unmatched(book, "It rose from USD 12 million to USD 13 million, not USD 14 million."), ["USD 14 million"])


class Signs(unittest.TestCase):
    def test_a_written_sign_must_be_the_value_s(self):
        book = ledger(percent=[5.4, -0.05])
        self.assertEqual(unmatched(book, "+5.4% and -0.05% and −0.05%"), [])
        self.assertEqual(unmatched(book, "-5.4% or +0.05%"), ["-5.4%", "+0.05%"])

    def test_words_of_direction(self):
        fell = ledger(percent=[-5.4])
        self.assertEqual(unmatched(fell, "It fell 5.4% and was down by 5.4%, a change of 5.4%."), [])
        self.assertEqual(unmatched(fell, "It rose 5.4%."), ["5.4%"])
        self.assertEqual(unmatched(fell, "It was up 5.4%."), ["5.4%"])
        rose = ledger(percent=[5.4])
        self.assertEqual(unmatched(rose, "It grew by 5.4% to 5.4%."), [])
        self.assertEqual(unmatched(rose, "It declined 5.4%."), ["5.4%"])

    def test_a_level_after_to_is_not_a_change(self):
        self.assertEqual(unmatched(ledger(412), "Revenue fell to 412."), [])


class NotFigures(unittest.TestCase):
    def test_dates_years_references_and_names_are_not_checked(self):
        answer = (
            "[S1] [S2, S3] In 2026, on 2026-12-29 at 16:20, 29 December 2026, Dec 29, 12/29/2026, Q3 2026, "
            "FY26 and H1: the 1st, 2nd and 3rd tab. The 12-month and 52-week figures from the 10-K on "
            "COVID-19, S&P500 and t3 in version 0.1.0 (step 2, page 4, row 7) use 3M and 18M and 5Y tenors."
        )
        self.assertEqual(unmatched(Ledger(), answer), [])

    def test_list_numbers_fenced_code_and_addresses(self):
        answer = "1. First\n2) Second\n\n### 3. Third\n\n```sql\nSELECT 99 FROM t1\n```\nSee https://x.test/page/77."
        self.assertEqual(unmatched(Ledger(), answer), [])

    def test_index_names_plans_bold_list_numbers_and_rank_columns(self):
        answer = (
            "The S&P 500, FTSE 100, Russell 2000, Nikkei 225 and Euro Stoxx 50; a 401(k).\n"
            "**1.** First\n\n| Rank | Name |\n|---|---|\n| 1 | Alder |\n| 2 | Birch |"
        )
        self.assertEqual(unmatched(Ledger(), answer), [])
        self.assertEqual(unmatched(Ledger(), "The S&P 500% move and | 4 | in a plain table"), ["500%", "4"])

    def test_european_figures_are_checked_too(self):
        book = ledger(1_234.56, percent=[12.5])
        self.assertEqual(unmatched(book, "1.234,56 € und 12,5 %"), [])
        self.assertEqual(unmatched(book, "1.235,56 € und 13,5 %"), ["1.235,56", "13,5 %"])

    def test_what_looks_like_a_year_but_is_money_or_has_decimals_is_checked(self):
        self.assertEqual(unmatched(Ledger(), "$2000, 2,024, 2026.5 and 1999%"), ["$2000", "2,024", "2026.5", "1999%"])

    def test_counts_and_multiples_are_checked(self):
        self.assertEqual(unmatched(Ledger(), "7 companies trade at 12.5x."), ["7", "12.5x"])
        self.assertEqual(unmatched(ledger(7, 12.5), "7 companies trade at 12.5x."), [])


class InlineCode(unittest.TestCase):
    def test_figures_in_inline_code_are_checked(self):
        answer = "Revenue was `$5.2M` from `42` clients (`SUM(t1.price)`, `r12`)."
        self.assertEqual(unmatched(Ledger(), answer), ["$5.2M", "42"])
        self.assertEqual(unmatched(ledger(5_200_000, 42), answer), [])
        claim = Ledger().check("```\nLIMIT 5\n```\nThen `99`.")[0]
        self.assertEqual((claim.text, claim.start, claim.end), ("99", 22, 24))

    def test_only_a_fenced_block_is_left_alone(self):
        for block in (
            "```\n41\n```",
            "```python title\n41\n```",
            "~~~\n41\n~~~",
            "````\n```\n41\n````",
            "  - ```\n    41\n    ```",
            "1. ```sql\n   41\n   ```",
            "> ```\n> 41\n> ```",
            "```\r\n41\r\n```\r",
            "```\n41 and no closing fence",
        ):
            with self.subTest(block=block):
                self.assertEqual(unmatched(Ledger(), block), [])
                self.assertEqual(unmatched(Ledger(), f"{block}\n"), [])
        self.assertEqual(unmatched(Ledger(), "```\n41\n```\nSo 43."), ["43"])
        # Three backticks in a line of prose open no block.
        self.assertEqual(unmatched(Ledger(), "```41``` is inline, and so is ``` this: 43."), ["41", "43"])

    def test_the_id_of_a_widget_is_not_a_figure(self):
        answer = "Widget `b680a1c2-4045-9012-8def-1234567890ab` holds it."
        self.assertEqual(unmatched(Ledger(), answer), [])

    def test_marks_around_a_figure_do_not_change_what_it_says(self):
        fell = ledger(percent=[-5.4])
        for answer in ("It rose `5.4%`.", "It rose **5.4%**.", "**Rose** by *5.4%*"):
            with self.subTest(answer=answer):
                self.assertEqual(unmatched(fell, answer), ["5.4%"])
        self.assertEqual(unmatched(fell, "It fell **5.4%**."), [])
        self.assertEqual(unmatched(ledger(1_234), "about **1,200** or roughly `1,200`"), [])


class SharedBetweenThreads(unittest.TestCase):
    def test_the_ledger_waits_for_the_chats_lock(self):
        data = ChatData("chat")
        for name, call in (
            ("add", lambda: data.ledger.add(5)),
            ("add_text", lambda: data.ledger.add_text("5 clients")),
            ("check", lambda: data.ledger.check("5 clients")),
        ):
            with self.subTest(name):
                done = threading.Event()
                thread = threading.Thread(target=lambda: (call(), done.set()))
                with data._lock:
                    thread.start()
                    self.assertFalse(done.wait(0.2), "it did not wait")
                thread.join(5)
                self.assertTrue(done.is_set())


class WhereTheyAre(unittest.TestCase):
    def test_claims_say_where_in_the_answer_they_stand(self):
        answer = "Total **$141.2k** [S1], up 3.1% [S2]."
        claims = Ledger().check(answer)
        self.assertEqual([answer[c.start:c.end] for c in claims], ["$141.2k", "3.1%"])
        self.assertEqual([c.value for c in claims], [141_200.0, 3.1])

    def test_a_range_of_days_states_no_figure(self):
        for days in (
            "between 12 and 26 October", "27–30 October", "12 to 26 Oct 2026", "from 12th to 26th October", "October 12–26",
            "Oct 12 to 26, 2026", "between October 12 and 26", "Monday 26 to Friday 30 October", "12 - 26 October",
        ):
            for text in (f"The nine reported {days}.", f"| {days} | b |"):
                self.assertEqual(unmatched(Ledger(), text), [], text)
        self.assertEqual(unmatched(Ledger(), "It rose 12 and 26 October is next."), ["12"])
        self.assertEqual(unmatched(Ledger(), "We paid $12 – 26 October is next, and in October 12–26% of it."), ["$12", "26%"])

    def test_in_a_markdown_table_and_ranges(self):
        self.assertEqual(unmatched(ledger(1, 2), "| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 2 |"), ["3"])
        self.assertEqual(unmatched(ledger(20, percent=[30]), "between 20-30% and 20–30%"), [])


class WhatIsRecorded(unittest.TestCase):
    def test_numbers_written_in_a_text(self):
        book = ledger(text="Americas: 18 clients, $52.1M under management, up 4.5% on 2026-12-01.")
        self.assertEqual(unmatched(book, "18 clients with $52.1 million, +4.5%"), [])
        self.assertEqual(unmatched(book, "12 clients"), ["12"])  # not the month of the date

    def test_a_fall_in_words_is_a_negative_change(self):
        """Question 10 of full-1: two right figures were marked as not verified."""
        book = ledger(text="Investment Banking fees were up 14% YoY, down 8% QoQ; revenue fell by $2.5 million.")
        right = "Fees rose 14%, down 8% QoQ. They fell 8%, a change of -8%, while they were up 14%. Revenue dropped $2.5m."
        self.assertEqual(unmatched(book, right), [])
        self.assertEqual(unmatched(book, "Fees were down 14%."), ["14%"])

    def test_numbers_typed_into_a_query(self):
        book = ledger(-62400, percent=[31.1], text="Average volume: 39,200 shares. Rate 0.87974.")
        book.add(13.4, "$", 1_000_000)
        known, typed = book.typed(
            "SELECT (123.45-125.25)*39200 AS \"over 750\", 2500000.0*w, 62400, .311, 13400000, 1e6, 7.5e6, '4321' -- 9999\n"
            "FROM t1 WHERE d >= '2026-09-24' AND name LIKE '%1500%' AND [q 333] > 0.08 AND var95 > 100.0 / 360 /* 888 */ LIMIT 5"
        )
        self.assertEqual(typed, ["123.45", "125.25", "2500000.0", "7.5e6", "4321"])
        self.assertEqual([value for value, _ in known], [39200, 62400, 0.311, 13400000, 1e6, 0.08, 100, 360, 5])
        self.assertEqual(book.typed("SELECT 252, 365, 30.0, 0.0001, 12, 1000, 0.5")[1], [])
        self.assertEqual(book.typed("SELECT 123, 500")[1], ["123", "500"])
        # Question 10 of full-1: the places in a text are no assumption, nor is how many rows are wanted.
        places = "SELECT substr(body,1,5000), SUBSTR(body, instr(body,'Q3 (x') - 200, 900), substring(f(b, 1), 1800) FROM t1"
        self.assertEqual(book.typed(f"{places} LIMIT 250 OFFSET 1250"), ([(1, set())], []))
        self.assertEqual(book.typed("SELECT substr(x, 1, 5000) * 7123, substr(printf(8123), 1500)")[1], ["7123", "8123"])

    def test_a_typed_number_says_where_it_was_known_from(self):
        book = ledger(4217)  # the user's own
        book.add(4217, sources=["S2"])
        book.add(4217, sources=["S1", "S4"])
        book.add(8.15, "%", sources=["S3"])
        known, typed = book.typed("SELECT 4217, 0.0815, 100.0, 252, 5120")
        one, both = frozenset(["S2"]), frozenset(["S1", "S4"])
        self.assertEqual(known, [(4217, {one, both}), (0.0815, {frozenset(["S3"])}), (100, set()), (252, set())])
        self.assertEqual(typed, ["5120"])

    def test_a_value_without_a_source_does_not_hide_one_with_a_source(self):
        """Both 8.15 from the user and 0.0815 from a source stand behind the figure."""
        book = ledger(8.15)
        book.add(0.0815, sources=["S3"])
        [(_, ways)] = book.origins("It is 8.15%.")
        self.assertEqual(ways, {frozenset(["S3"])})

    def test_parameters_of_a_read_and_row_counts(self):
        data = ChatData("chat")
        data.ingest({"items": [{"content": '[{"a": "x"}, {"a": "y"}, {"a": "z"}]'}]},
                    {"kind": "widget", "name": "W", "widget_id": "w", "input_args": {"top": 25}})
        self.assertEqual(unmatched(data.ledger, "Of the top 25, there are 3 rows."), [])

    def test_only_what_the_model_was_shown_passes(self):
        data = ChatData("chat")
        rows = ",".join(f'{{"v": {i * 1000 + 7}}}' for i in range(1000))
        data.ingest({"items": [{"content": f"[{rows}]"}]}, {"kind": "widget", "name": "W", "widget_id": "w"})
        self.assertEqual(unmatched(data.ledger, "from 7 to 999,007 over 1,000 rows"), [])
        self.assertEqual(unmatched(data.ledger, "one value is 500,007"), ["500,007"])
        data.query("SELECT v FROM t1 WHERE v = 500007")
        self.assertEqual(unmatched(data.ledger, "one value is 500,007"), [])

    def test_anything_that_is_not_a_finite_number_is_ignored(self):
        book = Ledger()
        for value in (None, True, "12", float("nan"), float("inf"), 10**400):
            book.add(value)
        self.assertEqual(unmatched(book, "12"), ["12"])


if __name__ == "__main__":
    unittest.main()
