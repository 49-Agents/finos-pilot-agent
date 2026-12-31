"""The answer writer: citations at their place, figures checked before they go out, and how pieces are cut."""

from __future__ import annotations

import asyncio
import json
import random
import re
import time
import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from fake_browser import Rig, Turn, until
from test_loop import HOLDINGS, call, play, reading, results, said, steps, tool

from server import answer, loop, runs
from server.answer import Writer, in_words
from server.data import render_cards
from server.model import types as model_types
from server.registry import Result

SOURCE = {"kind": "widget", "origin": "Test", "dashboard_id": "d-1", "tab_id": "risk", "input_args": {}}
CHIP = r'<citation className="[^"]+"/>'


async def write(*steps: str | list[str], prepare: Any = None, then: Any = None) -> tuple[Turn, Any, Writer]:
    """Lets a writer write the steps, with Holdings as S1 and Prices as S2. Returns what the chat shows."""
    writers = []

    async def brain(ctx: Any) -> None:
        for name, rows in (("Holdings", HOLDINGS), ("Prices", [{"name": "Alder", "price": 48.2}])):
            about = SOURCE | {"name": name, "widget_id": name, "widget_uuid": f"w-{name}"}
            ctx.data.ingest({"items": [{"content": json.dumps(rows)}]}, about)
        for sid in ("S1", "S2"):
            ctx.sources.use(sid)
        if prepare is not None:
            prepare(ctx)
        writer = Writer(ctx)
        writers.append(writer)
        for step in steps:
            writer.begin_step()
            for delta in [step] if isinstance(step, str) else step:
                await writer.feed(delta)
            await writer.settle()
        if then is not None:
            await then(ctx, writer)
        writer.finish()

    async with Rig(brain) as rig, rig.browser() as tab:
        turn = await tab.ask("What do we hold?")
        return turn, rig.last_run(), writers[0]


def marked(turn: Turn) -> str:
    """The chat's text with `<>` for each group of citation chips."""
    return re.sub(f"(?:{CHIP})+", "<>", turn.text)


class Citations(unittest.IsolatedAsyncioTestCase):
    async def test_a_paragraph_carries_its_sources_once_behind_its_last_sentence(self) -> None:
        turn, run, _ = await write("It costs $48.20 [S2]. Alder is $1,200.50. [S1] Both [S1, S2] are fine\n- one [S1]\n- two")
        self.assertEqual(marked(turn), "It costs $48.20. Alder is $1,200.50. Both are fine<>\n- one\n- two\n\n<>")
        self.assertEqual(cited(turn), [["Prices", "Holdings"], ["Holdings"]])  # in the order they were named
        events = [name for name in turn.replies[0].names if name != "copilotStatusUpdate"]
        first = events.index("copilotMessageChunk")
        self.assertEqual(
            events[first : first + 6],
            ["copilotMessageChunk"] * 3 + ["copilotCitationCollection", "screenState", "copilotMessageChunk"],
        )
        places = turn.told("cites")
        self.assertEqual([place["widget"] for place in places[0]], ["w-Prices", "w-Holdings"])
        self.assertEqual(len(places), 2)

    async def test_the_marks_line_under_a_table(self) -> None:
        """Questions 10 and 11 of full-1: the chips stood in the table's last row."""
        table = "| Name | Value |\n| --- | --- |\n| Alder | $1,200.50 |"
        for under in ("\n[S1, S2]", "\n\n[S1, S2]", "\n  [S1] [S2]  "):
            text = f"By name:\n{table}{under}\n\n**Results** of $48.20 [S2]:\n- one"
            for deltas in (list(text), [text]):
                turn, _, _ = await write(deltas)
                self.assertEqual(marked(turn), f"By name:\n{table}\n\n<>\n\n**Results** of $48.20:\n- one\n\n<>", under)
                self.assertEqual(cited(turn), [["Holdings", "Prices"], ["Prices"]])
        # Marks in front of more text are not the table's.
        turn, _, _ = await write(f"{table}\n[S2] is another source.")
        self.assertEqual(cited(turn), [["Holdings"], ["Prices"]])

    async def test_a_calculated_source_stands_for_what_it_was_made_from(self) -> None:
        def join(ctx: Any) -> None:
            ctx.data.query("SELECT * FROM t1 JOIN t2 USING (name)", "joined")

        turn, _, _ = await write("Joined [S3]. Nowhere [S9]. Not a mark [1] or [link](https://a.b).", prepare=join)
        cited = turn.replies[0].of("copilotCitationCollection")
        self.assertEqual([[c["source_info"]["name"] for c in one["citations"]] for one in cited], [["Holdings", "Prices"]])
        self.assertEqual(marked(turn), "Joined. Nowhere. Not a mark [1] or [link](https://a.b).<>")

    async def test_a_table_is_cited_below_it(self) -> None:
        table = "| Name | Value |\n| --- | ---: |\n| Alder | $1,200.50 [S1] |\n| Birch | $800.25 [S1] |\n"
        turn, _, _ = await write(f"The two:\n\n{table}\nThat is all.")
        self.assertEqual(marked(turn), f"The two:\n\n{table.replace(' [S1]', '')}\n<>\n\nThat is all.")

    async def test_code_is_left_alone(self) -> None:
        code = "```sql\nSELECT a[S1] FROM t1 -- 999999\n| no table |\n\n>> no question\n```\n"
        turn, _, writer = await write(f"This query:\n{code}\nDone.")
        self.assertEqual(turn.text, f"This query:\n{code}\nDone.")
        self.assertEqual(writer.follow_ups, [])


class OneMarkForABlock(unittest.IsolatedAsyncioTestCase):
    """How many marks reach the user (agent-server.md, section 7)."""

    # Adapted from a recorded answer whose sentences and items carried 33 chips.
    RECORDED = """\
Sixteen of your 35 positions report this week (Tuesday 27 to Friday 30 October), and one of them, Medaquin Health, is over its limit. \
[S1, S2, S3, S4] The table above lists each one with its share of the fund, its limit and the headroom left. Together they are \
70.0% of the fund: 48.0% in 11 longs and 22.0% in 5 shorts. [S1, S2]

**Over a limit**
- **Medaquin Health** is 9.0% of the fund against a maximum of 8% for a long position, so about $2.5 million too large. It reports \
Wednesday after the close. [S1, S2, S3]
- **The Information Technology sector** is also over, at 32.2% net against a maximum of 30%. Two of its holdings report this \
week: Medaquin Health, and Gridaquin Power, a 3.8% short that lowers the sector's net figure. [S1, S2, S3]

**Close to a limit**
- **Brewquist** is a 4.8% short against a maximum of 5%, and it reports Tuesday before the open. A rise in its share price would \
move it closer to the limit. [S1, S2, S3]
- **VELQ** is next, a 4.3% short with the same 5% maximum, also reporting Tuesday before the open. [S1, S2, S3]

**Just outside the week**
- Aeroquist, 6.4% of the fund, reports on Monday 2 November. [S2, S6]
- Bardex Studios, Curavex and Pharaxis Labs have no reporting date in the calendar for the past or next 30 days. [S2, S6, S7]

I compared every long with the 8% maximum and every short with the 5% maximum. [S3] Position sizes are as of the close on \
Friday 23 October. [S4] I also opened the Risk tab and highlighted the Limits widget."""
    SHARES = (70.0, 48.0, 22.0, 9.0, 8, 32.2, 30, 3.8, 4.8, 5, 4.3, 6.4)
    FACTS = [{"reporting": 16, "positions": 35, "over": 2500000} | {f"share_{n}": f"{share}%" for n, share in enumerate(SHARES)}]

    async def test_the_answer_of_the_first_real_chat(self) -> None:
        dates = "Holdings: reporting dates"

        async def read(ctx: Any, args: dict[str, Any]) -> Result:
            for name, more in ((dates, {"window": "this_week"}), ("Positions", {}), ("Limits", {}), ("Fund summary", {}),
                               ("Prices", {}), (dates, {"window": "next_30_days"}), (dates, {"window": "last_30_days"})):
                about = SOURCE | {"name": name, "widget_id": name, "widget_uuid": f"w-{name}", "input_args": more}
                for card in ctx.data.ingest({"items": [{"content": json.dumps(self.FACTS)}]}, about):
                    ctx.sources.use(card.sid)
            return Result(True, "Read.")

        async with play([call("read_data"), {"text": self.RECORDED}], tools=[tool("read_data", read)]) as (model, rig, tab):
            turn = await tab.ask("Which of our positions report results this week?")
            self.assertTrue({"S6", "S7"} <= rig.last_run().cited)
            self.assertEqual(len(model.calls), 2, said(model))
        self.assertEqual(cited(turn), [
            [dates, "Positions", "Limits", "Fund summary"],
            [dates, "Positions", "Limits"],
            [dates, "Positions", "Limits"],
            ["Positions", dates],
            ["Limits", "Fund summary"],
        ])
        plain = re.sub(r" \[S[^\]]*\]", "", self.RECORDED)
        blocks = re.split(r"\n\n", plain)
        expected = [blocks[0] + "<>", *(f"{block}\n\n<>" for block in blocks[1:4]), blocks[4] + "<>"]
        self.assertEqual(marked(turn), "\n\n".join(expected))

    async def test_what_belongs_to_a_block(self) -> None:
        cases = {
            # The line above a list is a part of it when it ends with a colon, whatever stands between.
            "On Intel: [S1]\n- one [S2]\n\n- two [S1]": "On Intel:\n- one\n\n- two\n\n<S1 S2>",
            "On Intel. [S1]\n- one [S2]": "On Intel.<S1>\n- one\n\n<S2>",
            # A paragraph goes on in its next line, a list in an indented one.
            "One [S1].\nTwo [S2].\n\nThree [S1].": "One.\nTwo.<S1 S2>\n\nThree.<S1>",
            "1. one [S1]\n\n   more of it [S2]\n2. two": "1. one\n\n   more of it\n2. two\n\n<S1 S2>",
            "- one [S1]\nNo item. [S2]": "- one\n\n<S1>\n\nNo item.<S2>",
            # Marks alone on a line speak of what stands above, those of a heading of what stands under it.
            "- one\n- two\n\n[S2, S1]\n\nEnd.": "- one\n- two\n\n<S2 S1>\n\nEnd.",
            "One.\n\n[S1]\n\nTwo.": "One.<S1>\n\nTwo.",
            "## Costs [S1]\n\nThey are low [S2].": "## Costs\n\nThey are low.<S1 S2>",
            "**Costs** [S1]\n- low [S2]\n\n## Next": "**Costs**\n- low\n\n<S1 S2>\n\n## Next",
            # A table keeps its own line, also between two lists.
            "- one [S1]\n\n| a |\n| --- |\n| x [S2] |\n\n- two [S1]":
                "- one\n\n<S1>\n\n| a |\n| --- |\n| x |\n\n<S2>\n\n- two\n\n<S1>",
            # Right behind a closing fence the citation would open the code again.
            "```\nx\n```\n[S1]\n\nEnd.": "```\nx\n```\n\n<S1>\n\nEnd.",
            "```\nx\n```\n[S1]": "```\nx\n```\n\n<S1>",
            "> quoted [S1]\n> more [S2]\n\nEnd.": "> quoted\n> more<S1 S2>\n\nEnd.",
        }
        sids = {"Holdings": "S1", "Prices": "S2"}
        for text, expected in cases.items():
            for deltas in ([text], list(text)):
                turn, _, _ = await write(deltas)
                groups = iter(cited(turn))
                seen = re.sub("<>", lambda _: f"<{' '.join(sids[name] for name in next(groups))}>", marked(turn))
                self.assertEqual(seen, expected, (text, len(deltas)))
                chunks = [data["delta"] for reply in turn.replies for name, data in reply.events if name == "copilotMessageChunk"]
                self.assertTrue(all(chunk.strip() for chunk in chunks), chunks)

    async def test_an_item_leaves_when_the_next_line_begins(self) -> None:
        seen = []

        async def brain(ctx: Any) -> None:
            ctx.data.ingest({"items": [{"content": json.dumps(HOLDINGS)}]}, SOURCE | {"widget_uuid": "w"})
            writer = Writer(ctx)
            writer.begin_step(only_answer=True)
            for delta in ("- one [S1]", "\n", "-", " tw", "o\n", "\n", "E", "nd."):
                await writer.feed(delta)
                seen.append(ctx.run.answer.text)
            await writer.settle()

        async with Rig(brain) as rig, rig.browser() as tab:
            await tab.ask("Hi")
        self.assertEqual(seen, ["", "", "", "- one", "- one", "- one", "- one\n- two\n\n", "- one\n- two\n\n"])

    async def test_what_is_held_goes_out_before_anything_else(self) -> None:
        def artifact(ctx: Any) -> None:
            ctx.artifact({"type": "html", "name": "a", "content": "x"}, kind="chart", how="html")

        async def run(text: str, act: Any) -> tuple[Turn, Any]:
            async def brain(ctx: Any) -> None:
                ctx.data.ingest({"items": [{"content": json.dumps(HOLDINGS)}]}, SOURCE | {"widget_uuid": "w"})
                ctx.step("Reading")
                writer = Writer(ctx)
                writer.begin_step(only_answer=True)
                await writer.feed(text)
                act(ctx)
                await asyncio.sleep(0)  # an ended run stops here
                ctx.text(" More.")

            async with Rig(brain) as rig, rig.browser() as tab:
                turn = await tab.ask("Hi")
                await asyncio.sleep(0)
                return turn, rig.last_run()

        def stop(ctx: Any) -> None:
            ctx.run.end("stopped", "user")

        for text, shown in (("One [S1]. Two", "One.<>"), ("- one [S1]\n", "- one\n\n<>")):
            for act in (artifact, lambda ctx: ctx.cut(), stop):
                turn, run_ = await run(text, act)
                if act is stop:
                    # The writer still closes its block in the record. Stop withdraws it from the stream.
                    self.assertEqual((run_.answer.text, run_.cited), (shown.removesuffix("<>"), {"S1"}))
                    self.assertEqual((run_.state, turn.text, cited(turn)), ("stopped", "Stopped.", []))
                else:
                    self.assertTrue(marked(turn).startswith(shown), (text, marked(turn)))
                    self.assertEqual(len(cited(turn)), 1)
                    self.assertEqual(run_.state, "done")


def loading(**tables: list[dict[str, Any]]) -> Any:
    """`read_data` for several widgets at once: the first is S1, the next S2, and so on."""

    async def read(ctx: Any, args: dict[str, Any]) -> Result:
        cards = []
        for name, rows in tables.items():
            about = SOURCE | {"name": name, "widget_id": name, "widget_uuid": f"w-{name}"}
            cards += ctx.data.ingest({"items": [{"content": json.dumps(rows)}]}, about)
        for card in cards:
            ctx.sources.use(card.sid)
        return Result(True, render_cards(cards), sources=[card.sid for card in cards])

    return tool("read_data", read)


def cited(turn: Turn) -> list[list[str]]:
    """The names of the sources of each group of chips, in order."""
    return [
        [citation["source_info"]["name"] for citation in event["citations"]]
        for reply in turn.replies
        for event in reply.of("copilotCitationCollection")
    ]


class WithoutAMark(unittest.IsolatedAsyncioTestCase):
    """What the model leaves without a mark, the server cites (agent-server.md, section 7)."""

    FUND = {
        "Summary": [{"label": "Net asset value", "value": 250000000}, {"label": "Month", "value": -3823728}],
        "Value": [{"date": "2026-09-24", "nav": 253823728}, {"date": "2026-10-23", "nav": 250000000}],
        "About": [{"line": "Prices are closing prices of 2026-10-23."}],
        "Rates": [{"currency": "EUR", "per_usd": 0.89342, "per_usd_month_ago": 0.87974}],
    }
    IN_EUROS = (
        "WITH v AS (SELECT (SELECT nav FROM t2 WHERE date='2026-10-23') u1, (SELECT nav FROM t2 WHERE date='2026-09-24') u0, "
        "per_usd a, per_usd_month_ago b FROM t4) SELECT u1*a AS eur_now, u0*b AS eur_then, u1*a-u0*b AS eur_change, "
        "100.0*(u1*a/(u0*b)-1) AS eur_pct, u1-u0 AS usd_change, 100.0*(1.0*u1/u0-1) AS usd_pct, 100.0*(a/b-1) AS fx_pct FROM v"
    )
    TABLE = (
        "| | 24 Sep | 23 Oct | Change |\n|---|---|---|---|\n"
        "| Value in USD | $253.8m | $250.0m | −$3.8m (−1.51%) |\n"
        "| Euros per dollar | 0.87974 | 0.89342 | +1.56% |\n"
        "| Value in EUR | €223.3m | €223.4m | +€0.06m (+0.03%) |"
    )

    async def ask(self, text: str, *queries: str, question: str = "How much?", **tables: Any) -> Turn:
        turns = [call("read_data"), *(call("query", sql=sql) for sql in queries), {"text": text}]
        async with play(turns, tools=[loading(**tables)]) as (model, _, tab):
            turn = await tab.ask(question)
            self.assertEqual(len(model.calls), len(turns))
            return turn

    async def test_a_table(self) -> None:
        """Question 05 of full-1: the table came from the fund's value and the rates, and showed no source."""
        text = f"The fund was worth about €223.4 million.\n\n{self.TABLE}\n\nThat is all."
        turn = await self.ask(text, self.IN_EUROS, **self.FUND)
        self.assertEqual(marked(turn), f"The fund was worth about €223.4 million.<>\n\n{self.TABLE}\n\n<>\n\nThat is all.")
        self.assertEqual(cited(turn), [["Value", "Rates"]] * 2)

    async def test_a_table_made_of_numbers_that_were_read_before(self) -> None:
        """Question 05 of full-2: `show` drew SQL that held nothing but the figures of the query before it. The model
        cited that result, S5, which had nothing behind it, so neither the table nor two sentences got a source."""
        tables = {
            "Fund value": self.FUND["Value"], "Fund summary": self.FUND["Summary"], "About this data": self.FUND["About"],
            "Exchange rates": [{"currency": "EUR", "date": "2026-10-23", "per_usd": 0.89342, "date_month_ago": "2026-09-24",
                                "per_usd_month_ago": 0.87974, "change": 1.56},
                               {"currency": "GBP", "date": "2026-10-23", "per_usd": 0.74804, "date_month_ago": "2026-09-24",
                                "per_usd_month_ago": 0.75645, "change": -1.11}],
        }
        by_day = (
            "SELECT n.date, n.nav AS nav_usd, f.per_usd, n.nav*f.per_usd AS nav_eur FROM t1 n JOIN (SELECT date, per_usd FROM t4 "
            "WHERE currency='EUR' UNION ALL SELECT date_month_ago, per_usd_month_ago FROM t4 WHERE currency='EUR') f "
            "ON n.date=f.date ORDER BY n.date"
        )
        drawn = (
            "WITH v AS (SELECT 250000000*0.89342 AS e1, 253823728*0.87974 AS e0) SELECT 'EUR' AS \"Currency\", e0 AS \"24 Sep\", "
            "e1 AS \"23 Oct\", e1-e0 AS \"Change\", 100.0*(e1-e0)/e0 AS \"Change %\" FROM v UNION ALL SELECT 'USD', 253823728, "
            "250000000, 250000000-253823728, 100.0*(250000000-253823728)/253823728"
        )
        title = "Fund value, 24 Sep to 23 Oct 2026"
        first = (
            "The fund was worth about **€223.4 million** at the close on 23 October 2026, virtually unchanged from €223.3 million "
            "on 24 September (up about €56,000, or 0.03%).{}\n\nThe flat euro figure hides a loss in dollars, the currency the "
            "fund reports in:\n\n- **In dollars:** the value fell from $253.8 million to $250.0 million, down about $3.8 million "
            "or 1.5%.{}\n- **Exchange rate:** one dollar went from 0.87974 to 0.89342 euros, a rise of 1.56% that offset the "
            "loss.{}"
        )
        shown = call("show", **{"as": "table", "title": title, "sql": drawn, "units": {"Change %": "%"}})
        for marks in ((" [S5]", " [S5]", " [S4]"), ("", "", "")):  # as it was recorded, and without any mark
            turns = [call("read_data"), call("query", sql=by_day), shown, {"text": first.format(*marks)}]
            async with play(turns, tools=[loading(**tables)]) as (model, rig, tab):
                turn = await tab.ask("What was the fund worth in euros?")
                self.assertEqual(len(model.calls), len(turns))
                work = rig.last_run().work
                kept = rig.last_run().chat.data.sources["S5"]
            self.assertEqual([entry["sources"] for entry in work], [["S1", "S4"]] * 2)
            self.assertEqual(kept["from"], ["S1", "S4"])
            both = ["Exchange rates", "Fund value"]
            self.assertEqual([sorted(names) for names in cited(turn)], [both] * 3, marks)  # the table, the paragraph, the list
            self.assertTrue(marked(turn).endswith(first.format("<>", "", "") + "\n\n<>"), marked(turn))

    async def test_a_number_out_of_nowhere_that_a_query_gives_back(self) -> None:
        turns = [call("read_data"), call("query", sql="SELECT 4217 AS target"), call("query", sql="SELECT 4217 * 2 AS both"),
                 {"text": "Twice the target is 8,434. The target is 4,217."}, {"text": "I took a target of my own."}]
        async with play(turns, tools=[loading(Alder=[{"name": "a", "value": 71.25}])]) as (model, rig, tab):
            turn = await tab.ask("What is the target?")
            self.assertIn("match no tool result: “4,217”. ", said(model))
            self.assertEqual(turn.text, "Twice the target is 8,434.\n\nI took a target of my own.")
            self.assertEqual(rig.last_run().record()["typed_numbers"], ["4217"])

    async def test_a_sentence_behind_a_marked_one(self) -> None:
        """Question 24 of full-1."""
        tables = {
            "Shock": [{"sector": "Financials", "move": 2.5}, {"sector": "Utilities", "move": -6.5}, {"sector": "Energy", "move": 1.5}],
            "Prices": [{"name": "Alder", "price": 48.2}],
            "Net": [{"sector": "Financials", "net": 36447752}, {"sector": "Utilities", "net": -11502210}, {"sector": "Energy", "net": 12997045}],
        }
        sql = "SELECT sector, net*move/100.0 AS pnl, SUM(net*move/100.0) OVER () AS total FROM t1 JOIN t3 USING (sector)"
        text = (
            "- **Offsets:** gains of $1.85 million offset part of that [S1, S3]. The largest are Financials (+$0.91 million) "
            "and Utilities (+$0.75 million).\n- **Prices:** Alder stands at $48.20."
        )
        turn = await self.ask(text, sql, **tables)
        self.assertEqual(
            marked(turn),
            "- **Offsets:** gains of $1.85 million offset part of that. The largest are Financials (+$0.91 million) "
            "and Utilities (+$0.75 million).\n- **Prices:** Alder stands at $48.20.\n\n<>",
        )
        self.assertEqual(cited(turn), [["Shock", "Net", "Prices"]])

    async def test_a_marked_lead_in_covers_its_list_or_table(self) -> None:
        rows = [{"item": "Revenue", "value": 15.8}, {"item": "Loss", "value": -4.71}, {"item": "Margin", "value": 38.25}]
        items = "- Revenue of 15.8\n  - and a margin of 38.25\n\n- A loss of 4.71"
        table = "| Item | Value |\n| --- | --- |\n| Revenue | 15.8 |"
        for lead_in in ("On Intel: [S1]", "**On Intel** [S1]:", "**On Intel: [S1]**"):
            shown = lead_in.replace(" [S1]", "")
            for under, seen in ((items, f"{shown}\n\n{items}\n\n<>"), (table, f"{shown}<>\n\n{table}")):
                turn = await self.ask(f"{lead_in}\n\n{under}\n\nThe margin was 38.25.", Intel=rows)
                self.assertEqual(marked(turn), f"{seen}\n\nThe margin was 38.25.<>")
        # Neither a line without marks nor one of another item covers anything: the server looks for those itself.
        tables = {"Intel": rows, "Costs": [{"item": "Loss", "value": -4.71}], "Margins": [{"item": "Margin", "value": 64.5}]}
        turn = await self.ask("On Intel:\n- Costs [S1]:\n  - A loss of 4.71\n- A margin of 64.5", **tables)
        self.assertEqual(marked(turn), "On Intel:\n- Costs:\n  - A loss of 4.71\n- A margin of 64.5\n\n<>")
        self.assertEqual(cited(turn), [["Intel", "Margins"]])

    async def test_what_gets_no_citation(self) -> None:
        two = {"Alder": [{"name": "a", "value": 71.25}], "Birch": [{"name": "b", "value": 71.25}]}
        turn = await self.ask("A limit of 62.5% is what you gave.", question="Is 62.5% a good limit?", **two)
        self.assertEqual(cited(turn), [])  # only the user stated it
        turn = await self.ask("The value is 71.25.", **two)
        self.assertEqual(cited(turn), [])  # two sources state it, and nothing tells which one is meant
        turn = await self.ask("The first is 71.25 [S2]. Again it is 71.25.", **two)
        self.assertEqual(cited(turn), [["Birch"]])
        turn = await self.ask("The first is 71.25 [S2].\n\nAgain it is 71.25.", **two)
        self.assertEqual(cited(turn), [["Birch"], ["Birch"]])  # the answer speaks of this one
        # It does so from the moment the sentence is shown, before its block has ended.
        turn = await self.ask("- The first is 71.25 [S2].\n- Again it is 71.25.", **two)
        self.assertEqual(cited(turn), [["Birch"]])
        for text in ("## Up to 71.25", "**Up to 71.25**", "Suppose it were 71.25.", "```\n71.25\n```", "There is 1 row.", "Nothing to say."):
            self.assertEqual(cited(await self.ask(text, Alder=two["Alder"])), [], text)
        self.assertEqual(cited(await self.ask("**It is 71.25.**", Alder=two["Alder"])), [["Alder"]])

    async def test_more_than_three_sources_are_no_answer_to_where_from(self) -> None:
        tables = {name: [{"name": name, "value": value}] for name, value in (("A", 71.25), ("B", 82.5), ("C", 93.75), ("D", 64.5))}
        self.assertEqual(cited(await self.ask("71.25, 82.50 and 93.75", **tables)), [["A", "B", "C"]])
        self.assertEqual(cited(await self.ask("71.25, 82.50, 93.75 and 64.50", **tables)), [])


class Pieces(unittest.IsolatedAsyncioTestCase):
    TEXT = (
        "# Holdings\n\nAlder is **$1,200.50** [S1], i.e. 48.02% of the fund [S1]. Birch, at approx. $800, is next! [S1] "
        "“Why?” Because.\n\n1. First point [S2]\n2. Second. Point.\n\n| a | b |\n|---|---|\n| 1 | 2 [S1] |\n\n"
        "> a quote\n\n```\ncode [S1]. More\n```\n\nThe end…\n\n>> What about Cedar?\n>> And Tech?"
    )

    async def test_the_answer_does_not_depend_on_how_the_text_arrives(self) -> None:
        whole, _, _ = await write(self.TEXT)
        self.assertIn("# Holdings\n\nAlder is **$1,200.50**, i.e. 48.02% of the fund. Birch, at approx. $800, is next! "
                      "“Why?” Because.<>\n\n1. First point\n2. Second. Point.\n\n<>\n\n| a | b |", marked(whole))
        self.assertTrue(marked(whole).endswith("```\ncode [S1]. More\n```\n\nThe end…"), marked(whole))
        rng = random.Random(7)
        cuts = [list(self.TEXT), re.findall(r"(?s).{1,3}", self.TEXT)]
        for _ in range(4):
            at = sorted(rng.sample(range(1, len(self.TEXT)), 30))
            cuts.append([self.TEXT[a:b] for a, b in zip([0, *at], [*at, len(self.TEXT)], strict=True)])
        for pieces in cuts:
            turn, _, writer = await write(pieces)
            self.assertEqual(turn.text, whole.text)
            self.assertEqual(writer.follow_ups, ["What about Cedar?", "And Tech?"])

    async def test_sentences_leave_as_soon_as_they_are_whole(self) -> None:
        seen = []

        async def brain(ctx: Any) -> None:
            writer = Writer(ctx)
            writer.begin_step(only_answer=True)
            for delta in ("One is", " here. T", "wo is [", "S1", "] here", ". \n", "- a point", "\n| a |\n", "| - |\n", "x"):
                await writer.feed(delta)
                seen.append(ctx.run.answer.text)
            await writer.settle()

        async with Rig(brain) as rig, rig.browser() as tab:
            await tab.ask("Hi")
        self.assertEqual(seen[:5], ["", "One is here.", "One is here.", "One is here.", "One is here."])
        self.assertEqual(seen[5], "One is here. Two is here.")
        self.assertTrue(seen[7].endswith("- a point"))
        self.assertTrue(seen[9].endswith("| a |\n| - |"))

    async def test_code_leaves_line_by_line(self) -> None:
        seen = []

        async def brain(ctx: Any) -> None:
            writer = Writer(ctx)
            writer.begin_step(only_answer=True)
            for delta in ("``", "`sql\nSEL", "ECT 950\n", "\n\nFROM t1\n``", "`\nOne", " is 1. "):
                await writer.feed(delta)
                seen.append(ctx.run.answer.text)
            await writer.settle()

        async with Rig(brain) as rig, rig.browser() as tab:
            turn = await tab.ask("Hi")
        self.assertEqual(seen[:3], ["", "```sql", "```sql\nSELECT 950"])
        self.assertEqual(seen[3], "```sql\nSELECT 950\n\n\nFROM t1")
        self.assertEqual(turn.text, "```sql\nSELECT 950\n\n\nFROM t1\n```\nOne is 1.")

    async def test_short_text_beside_a_data_call_is_a_step_row(self) -> None:
        long = "The question has two parts and the first is **easy**. " * 8
        cases = [
            ("I look at the holdings and then at what they cost [S1].", "I look at the holdings and then at what they cost."),
            ("## First, e.g. `t1`. Then\nthe rest.", "First, e.g. t1."),
            ("a" * 190, "a" * 119 + "…"),
        ]
        for text, row in cases:
            turns = [{"text": list(text), **call("read_data")}, {"text": "Done."}]
            async with play(turns, tools=[reading(HOLDINGS)]) as (_, _, tab):
                turn = await tab.ask("How much?")
                self.assertEqual((steps(turn), turn.text), ([row, "Reading Holdings"], "Done."))
        async with play([{"text": long, **call("read_data")}, {"text": "Done."}], tools=[reading(HOLDINGS)]) as (_, rig, tab):
            turn = await tab.ask("How much?")
            self.assertEqual((steps(turn), turn.text), ([], f"{long.strip()}\n\nDone."))
            self.assertEqual([step.label for step in rig.last_run().steps], ["Reading Holdings"])


class Figures(unittest.IsolatedAsyncioTestCase):
    async def test_a_wrong_figure_makes_the_model_write_the_rest_again(self) -> None:
        turns = [
            call("read_data"),
            {"text": "Alder is $1,200.50 [S1]. Birch is $950 [S1]. Cedar is 12.5% of it.\n\n>> More?"},
            call("query", sql="SELECT value FROM t1 WHERE name = 'Birch'"),
            {"text": "Alder is $1,200.50 [S1]. Birch is $800.25 [S1].\n\n>> And Cedar?"},
        ]
        async with play(turns, tools=[reading(HOLDINGS)]) as (model, rig, tab):
            turn = await tab.ask("How much?")
            asked = said(model, 2)
            self.assertIn("from “Birch is $950 [S1]. Cedar is 12.5% of it. >> More?” on", asked)
            self.assertIn("match no tool result: “$950”, “12.5%”. The user has read your answer up to: “…Alder is", asked)
            # Text stood in the chat already: neither the check nor the query makes a row, which would break it in two.
            self.assertEqual(steps(turn), ["Reading Holdings"])
            self.assertEqual([step.label for step in rig.last_run().steps],
                             ["Reading Holdings", "Checking $950 against the data", "Calculating with Holdings"])
            names = turn.replies[-1].names
            chunks = [at for at, name in enumerate(names) if name == "copilotMessageChunk"]
            self.assertNotIn("copilotStatusUpdate", names[chunks[0] : chunks[-1]])
            # The model began again at the start: that is not shown twice.
            self.assertEqual(marked(turn), "Alder is $1,200.50.<>\n\nBirch is $800.25.<>")
            self.assertEqual(turn.replies[-1].of("copilotPromptSuggestions"), [{"suggestions": ["And Cedar?"]}])
            self.assertEqual(rig.last_run().usage["model_calls"], 4)

    async def test_only_what_the_last_step_wrote_can_be_repeated(self) -> None:
        turns = [
            {"text": "Look here.", **call("screen_open", page="apps")},
            {"text": "This is new. It is $950."},
            {"text": "This is new. It is not in the data."},
        ]
        async with play(turns, screen={"open": {}}) as (_, _, tab):
            await tab.hello()
            turn = await tab.ask("How much?")
            self.assertEqual(turn.text, "Look here.\n\nThis is new.\n\nIt is not in the data.")

    async def test_what_is_still_wrong_is_marked(self) -> None:
        turns = [{"text": "It is $950."}, {"text": "It is **$950**, or `v. 9.51` or so."}, {"text": "never asked"}]
        async with play(turns) as (model, rig, tab):
            turn = await tab.ask("How much?")
            self.assertEqual(turn.text, "It is **$950** *(not verified)*, or `v. 9.51` *(not verified)* or so.")
            self.assertEqual(len(model.calls), 2)
            notices = [event["data"] for event in rig.last_run().events if event["type"] == "notice"]
            self.assertEqual(notices, [{"level": "info", "code": "not_verified", "text": "Not found in the data: $950, 9.51"}])

    async def test_a_table_of_wrong_figures_gets_one_mark(self) -> None:
        table = "| a |\n| --- |\n| 9.51 |\n| 9.52 |\n| 9.53 |\n"
        async with play([{"text": table}, {"text": table}]) as (_, _, tab):
            self.assertEqual((await tab.ask("How much?")).text, f"{table}\n*(figures not verified)*")

    async def test_what_needs_no_check(self) -> None:
        turn, run, writer = await write(
            "The 3 largest since 2024 are all of it. Suppose you had $5,000 and lost 20%. In Q3 2026 it rose."
            " Alder is about $1,200, or $1.2K, and 48% [S1]."
        )
        self.assertFalse(writer.in_doubt)
        self.assertNotIn("not verified", turn.text)

    async def test_figures_as_funds_write_them_after_their_data(self) -> None:
        """The scale stands in the name of the widget or in the question, and the answer writes it out."""
        facts = [{"fact": "Net assets", "value": 118.94}, {"fact": "Revenue", "value": 13.4}, {"fact": "Leverage", "value": 3}]
        question = (
            "What stands behind these? Q1 12.1, Q2 13.4; H1 27.5; growth in Q3 12.5%; Top 20 holdings, 24 months, 99% VaR, "
            "against a 60/40 mix, in EUR bn 1.2"
        )
        sentences = (
            "Revenue is USD 13.4 million [S1].", "It is $13.4 million.", "It is USD 13.4M.", "It is 13.4 million USD.",
            "The other fund has EUR 1.2 bn.", "Net assets are 118.94M [S1].", "In Q2 13.4.", "The half-year: H1 27.5.",
            "Growth was Q3 12.5%.", "Top 20 holdings.", "Measured over 24 months.", "That is 100% of NAV.", "The 99% VaR rose.",
            "Set against 60/40.", "Leverage is 3x [S1].",
        )
        answer = "\n".join(f"- {sentence}" for sentence in sentences)
        turns = [call("read_data"), {"text": answer}]
        async with play(turns, tools=[reading(facts, "Fund facts (USD m)")]) as (model, rig, tab):
            turn = await tab.ask(question)
            self.assertEqual((marked(turn), len(model.calls)), (answer.replace(" [S1]", "") + "\n\n<>", 2))
            notices = [event["data"]["text"] for event in rig.last_run().events if event["type"] == "notice"]
            self.assertEqual(notices, ["Not found in the data: 100%"])
        for right, wrong in (("USD 13.4 million", "USD 13.4 trillion"), ("$13.4 million", "$14.3 million"), ("Q2 13.4", "Q2 14.3")):
            turns = [call("read_data"), {"text": answer.replace(right, wrong)}, {"text": "Nothing."}]
            async with play(turns, tools=[reading(facts, "Fund facts (USD m)")]) as (model, _, tab):
                await tab.ask(question)
                self.assertIn(f"no tool result: “{wrong.removeprefix('Q2 ')}”. ", said(model))

    async def test_the_language_of_funds_costs_no_second_pass(self) -> None:
        """Counts, terms and names that stand nowhere in the data go out as they are, and into the record."""
        fine = (
            "The top 20 holdings make up most of it.", "It is stable over 24 months.", "It is invested to 100% of NAV.",
            "It holds 100 % of the shares, or 100 percent.", "Against a 60/40 mix it is ahead.", "The ISIN list has 412 names.",
            "The 95 and 99 levels differ.", "It has 999 positions.",
        )
        async with play([{"text": " ".join(fine)}]) as (model, rig, tab):
            turn = await tab.ask("How is the fund placed?")
            self.assertEqual((turn.text, len(model.calls)), (" ".join(fine), 1))
            [notice] = [event["data"] for event in rig.last_run().events if event["type"] == "notice"]
            self.assertEqual((notice["level"], notice["code"]), ("info", "not_verified"))
            self.assertIn("20, 24, 100%", notice["text"])
        wrong = ("$20", "+20", "-20", "20%", "100.5%", "20 million", "20x", "1,000", "1000", "20.0", "99%", "25 bps")
        table = "| a |\n| --- |\n" + "".join(f"| {figure} |\n" for figure in wrong)
        async with play([{"text": table}, {"text": "Not in the data."}]) as (model, _, tab):
            self.assertEqual((await tab.ask("How much?")).text, "Not in the data.")
            self.assertIn(f"no tool result: {', '.join(f'“{figure}”' for figure in wrong)}. The user", said(model))

    async def test_the_answer_of_the_first_real_run_goes_out_at_once(self) -> None:
        """A right answer was held back and lost two figures and a column, because the scale stood in the question."""
        values = "(VALUES ('Q1',12.1),('Q2',13.4),('Q3',15.0),('Q4',14.2))"
        growth = f"WITH r(q,v) AS {values} SELECT q, v, 100.0*(v/LAG(v) OVER (ORDER BY q)-1) AS growth_pct FROM r"
        answer = (
            "**Q3 grew fastest, up 11.9% on Q2** (USD 13.4 million to 15.0 million), based on the figures you gave.\n\n"
            "| Quarter | Revenue (USD million) | Change on previous quarter |\n|---|---|---|\n| Q1 | 12.1 | not available |\n"
            "| Q2 | 13.4 | +10.7% |\n| Q3 | 15.0 | +11.9% |\n| Q4 | 14.2 | −5.3% |"
        )
        question = (
            "Our quarterly revenue in USD million was Q1 12.1, Q2 13.4, Q3 15.0, Q4 14.2. Which quarter grew fastest over "
            "the one before, in percent?"
        )
        async with play([call("query", sql=growth), {"text": answer}]) as (model, _, tab):
            self.assertEqual((await tab.ask(question)).text, answer)
            self.assertEqual(len(model.calls), 2)
        wrong = answer.replace("13.4 million", "13.4 billion")
        async with play([call("query", sql=growth), {"text": wrong}, {"text": answer}]) as (model, _, tab):
            self.assertEqual((await tab.ask(question)).text, answer)
            self.assertIn("match no tool result: “USD 13.4 billion”. The user has read nothing", said(model))

    async def test_a_doubt_beside_a_tool_call_travels_with_its_result(self) -> None:
        turns = [
            {"text": "First the sum. It is $950 in all.\n" + "Now the rest. " * 15, **call("read_data")},
            {"text": "It is $800.25 [S1]. " + "The rest follows. " * 12,
             **call("show", **{"as": "table", "title": "All", "table": "t1"})},
            {"text": "Done."},
        ]
        async with play(turns, tools=[reading(HOLDINGS)]) as (model, _, tab):
            turn = await tab.ask("How much?")
            self.assertRegex(results(model, 1)[0], r"(?s)^table .*The server held back your answer from “It is \$950")
            self.assertEqual(len(model.calls), 3)
            self.assertRegex(marked(turn), r"^First the sum\.\n\nIt is \$800\.25\.(?: The rest follows\.){12}<>\n\n\*\*All\*\*\n\n\| Name \|")

    async def test_a_chart_waits_until_the_text_before_it_is_right(self) -> None:
        chart = call("show", **{"as": "bar", "title": "All", "sql": "SELECT name, value FROM t1"})
        more = "The two parts of it are told one after the other. " * 5
        turns = [call("read_data"), {"text": more + "It is $950 in all.", **chart},
                 {"text": more + "Birch is $800.25.", **chart}, {"text": "Done."}]
        async with play(turns, tools=[reading(HOLDINGS)]) as (model, _, tab):
            turn = await tab.ask("How much?")
            self.assertTrue(results(model, 2)[0].startswith("Not done yet"))
            self.assertEqual(marked(turn), f'{more.strip()}\n\nBirch is $800.25.<><artifact className="All"/><>\n\nDone.')


class OneAnswerWrittenOnce(unittest.IsolatedAsyncioTestCase):
    """agent-server.md, section 3a, the order of an answer: every call first, then the answer, whole."""

    async def test_finding_before_show_is_checked_and_shown_first(self) -> None:
        chart = call("show", **{"as": "bar", "title": "By name", "sql": "SELECT name, value FROM t1"})
        opening = "Alder is $1,200.50, the largest holding."
        async with play([call("read_data"), {"text": opening, **chart}, {"text": "Done."}],
                        tools=[reading(HOLDINGS)]) as (model, _, tab):
            turn = await tab.ask("What is largest?")
            self.assertTrue(marked(turn).startswith(opening + "<>"))
            self.assertIn('<artifact className="By-name"/>', marked(turn))
            self.assertNotIn(opening, steps(turn))
        async with play([call("read_data"), {"text": "Alder is $999.99.", **chart},
                         {"text": opening, **chart}, {"text": "Done."}],
                        tools=[reading(HOLDINGS)]) as (model, _, tab):
            turn = await tab.ask("What is largest?")
            self.assertNotIn("$999.99", turn.text)
            self.assertTrue(results(model, 2)[0].startswith("Not done yet"))
        for remark in ("Now the table.", "Let me draw this.", "Now the chart of $1,200.50 and the rest."):
            async with play([call("read_data"), {"text": remark, **chart}, {"text": "Done."}],
                            tools=[reading(HOLDINGS)]) as (_, _, tab):
                turn = await tab.ask("Show it")
                self.assertIn(remark, steps(turn))
                self.assertNotIn(remark, turn.text)

    async def test_a_line_that_is_only_a_placeholder_goes_nowhere(self) -> None:
        recorded = ("::shown", "mcp__agent__show_placeholder", "mcp-table-placeholder")  # questions 01, 07 and 15
        for line in (*recorded, "[mcp-table-placeholder]", "<<placeholder>>", "  ::table::  "):
            turn, _, _ = await write(list(f"Alder is $1,200.50 [S1].\n\n{line}\n\nThe largest are named above."))
            self.assertEqual(marked(turn), "Alder is $1,200.50.<>\n\nThe largest are named above.", line)
            turn, _, _ = await write(f"{line}\nIt fell.\n{line}")
            self.assertEqual(turn.text, "It fell.", line)
        prose = (
            "The placeholder for the table is empty.\n\n- placeholder\n- mcp-table\n\nmcp\n\nUse mcp-server here.\n\n"
            "| a |\n| --- |\n| placeholder |\n\n```\n::shown\n```"
        )
        turn, _, _ = await write(prose)
        self.assertEqual(turn.text, prose)

    async def test_a_placeholder_beside_a_call_makes_no_row(self) -> None:
        turns = [{"text": "::shown", **call("read_data")}, {"text": "Done."}]
        async with play(turns, tools=[reading(HOLDINGS)]) as (_, _, tab):
            self.assertEqual(steps(await tab.ask("How much?")), ["Reading Holdings"])


class WhileItIsWritten(unittest.IsolatedAsyncioTestCase):
    """agent-server.md, section 3a: one answer is one message, and cuts are the last resort."""

    BLOCKS = (
        "Alder is the largest position [S1].", "Birch follows [S1].\n- one\n- two\n\n- three", "1. first\n\n2. second",
        "| a | b |\n| --- | --- |\n| x | y |", "```\nSELECT x\n\nFROM t1\n```", "> quoted\n\n    indented",
        "## Costs", "They are low [S2].", "**Risk:**", "It is even.", "So much for that.",
    ) * 3

    async def paced(self, seconds: float, *, hello: dict[str, Any] | None = None) -> Turn:
        """An answer of all kinds of blocks that takes `seconds` on a scripted clock."""
        text = "\n\n".join(self.BLOCKS)
        late = 0.0

        async def brain(ctx: Any) -> None:
            nonlocal late
            for name in ("Holdings", "Prices"):
                ctx.data.ingest({"items": [{"content": json.dumps(HOLDINGS)}]}, SOURCE | {"name": name, "widget_uuid": name})
            ctx.step("Reading")
            writer = Writer(ctx)
            writer.begin_step()
            for at in range(0, len(text), 4):
                await writer.feed(text[at : at + 4])
                late += seconds * 4 / len(text)
            await writer.settle()
            writer.finish()

        clock = SimpleNamespace(monotonic=lambda: time.monotonic() + late)
        with patch.object(answer, "time", clock), patch.object(runs, "time", clock):
            async with Rig(brain) as rig, rig.browser() as tab:
                if hello is not None:
                    await tab.hello(**hello)
                return await tab.ask("What do we hold?")

    async def test_nothing_that_draws_stands_between_the_first_chunk_and_the_last(self) -> None:
        for seconds, hello in ((60, {"live_text": True}), (3, {}), (3, None)):
            turn = await self.paced(seconds, hello=hello)
            names = turn.replies[0].names
            after = [name for name in names[names.index("copilotMessageChunk") :] if name != "screenState"]
            self.assertEqual(set(after[:-1]), {"copilotMessageChunk", "copilotCitationCollection"}, (seconds, hello))
            self.assertEqual([m for _, m in turn.rows], ["Reading", "Writing the answer", ""])  # and closed at its end
            self.assertEqual(after[-1], "copilotStatusUpdate")
            self.assertEqual(marked(turn), "\n\n".join(self.BLOCKS).replace(" [S1]", "").replace(" [S2]", "")
                             .replace("position.", "position.<>").replace("follows.", "follows.<>").replace("low.", "low.<>"))

    async def test_a_long_answer_is_cut_between_blocks(self) -> None:
        for seconds, cuts in ((14, (2,)), (60, range(4, 10))):
            turn = await self.paced(seconds)
            pieces = [m["content"].strip() for m in turn.messages if m["role"] == "ai"]
            self.assertIn(len(pieces) - 1, cuts, pieces)
            self.assertEqual([m for _, m in turn.rows], ["Reading", "Writing the answer"] + [""] * len(pieces))
            for before, piece in zip(pieces, pieces[1:], strict=False):
                # It begins with one of the blocks that may begin a message, and what came before is whole.
                self.assertRegex(piece, r"^(?:Alder|Birch|## Costs|\*\*Risk|So much)")
                self.assertNotRegex(before, r"(?:## Costs|\*\*Risk:\*\*)$")
                self.assertEqual(before.count("```") % 2, 0)
                self.assertFalse(before.endswith(("position.", "follows.", "low.")), "a citation was torn off")

    async def test_a_chart_does_not_wait_for_the_model(self) -> None:
        """Their chat draws what it was sent only at a row, a cut or the end. So the chart is cut off from the text
        that the next model call writes, before that call has written any."""
        chart = call("show", **{"as": "bar", "title": "All", "sql": "SELECT name, value FROM t1"})
        drawn: list[bool] = []

        async def ask(hello: dict[str, Any], *turns: dict[str, Any]) -> Turn:
            async with play([call("read_data"), *turns], tools=[reading(HOLDINGS)]) as (model, rig, tab):
                class Calls(list):
                    def append(self, model_call: Any) -> None:
                        drawn.append(rig.last_run().waiting_since is None)
                        super().append(model_call)

                model.calls = Calls()
                await tab.hello(**hello)
                return await tab.ask("How much?")

        for hello in ({}, {"live_text": True}):  # the page can show the text, and not the chart
            drawn.clear()
            turn = await ask(hello, chart, {"text": "Alder is the largest [S1]."})
            pieces = [m["content"] for m in turn.messages if m["role"] == "ai"]
            self.assertEqual(marked(turn), '<artifact className="All"/><>Alder is the largest.<>')
            self.assertEqual((len(pieces), drawn), (2, [True, True, True]))
            self.assertEqual([m for _, m in turn.rows].count(""), 2)
        # Each chart of a step is cut off when its own result goes back, and text that waits for a correction is not.
        turn = await ask({}, {"calls": chart["calls"] + call("show", **{"as": "bar", "title": "Two", "table": "t1", "y": ["value"]})["calls"]},
                         {"text": "Alder is $1,200.50. Birch is $950."}, {"text": "Birch is $800.25."})
        self.assertEqual([marked(Turn([], [m])).strip() for m in turn.messages if m["role"] == "ai"],
                         ['<artifact className="All"/><>', '<artifact className="Two"/><>',
                          "Alder is $1,200.50.<>\n\nBirch is $800.25.<>"])
        # A table in markdown is part of the text, and waits as little as a chart.
        turn = await ask({}, call("show", **{"as": "table", "title": "All", "table": "t1"}), {"text": "That is all."})
        self.assertEqual([m["content"].strip()[:7] for m in turn.messages if m["role"] == "ai"], ["**All**", "That is"])

    async def test_a_chart_is_cut_off_before_the_server_hears_of_the_next_model_call(self) -> None:
        """A CLI tells of a model call with its first byte, 0.9 s after the result went back to it."""
        chart = call("show", **{"as": "bar", "title": "All", "sql": "SELECT name, value FROM t1"})
        drawn: list[bool] = []
        async with play([call("read_data"), chart, {"text": "Alder is the largest [S1]."}], tools=[reading(HOLDINGS)]) as played:
            model, rig, tab = played
            opened = model.open

            async def open_late(*given: Any) -> Any:
                talk = await opened(*given)
                send = talk.send

                async def late(message: Any) -> Any:
                    async for event in send(message):
                        if event.type == "step":
                            await asyncio.sleep(0.02)
                            drawn.append(rig.last_run().waiting_since is None)
                        yield event

                talk.send = late
                return talk

            model.open = open_late
            turn = await tab.ask("How much?")
        self.assertEqual(drawn, [True, True, True])
        self.assertEqual(marked(turn), '<artifact className="All"/><>Alder is the largest.<>')

    async def test_behind_a_chart_the_steps_show_again(self) -> None:
        """Nothing of a message is open after the cut, so a row splits nothing, and the page says what is being done."""
        chart = call("show", **{"as": "bar", "title": "All", "sql": "SELECT name, value FROM t1"})
        count = call("query", sql="SELECT COUNT(*) AS n FROM t1")
        writing, steps = "Writing the answer", ["Reading Holdings", "Drawing “All”", "Calculating with Holdings"]
        for hello, before in (({}, [writing]), ({"live_text": True}, [])):
            async with play([call("read_data"), chart, count, {"text": "There are two."}], tools=[reading(HOLDINGS)]) as played:
                _, rig, tab = played
                await tab.hello(**hello)
                turn = await tab.ask("How many?")
                self.assertEqual([m for _, m in turn.rows], [steps[0], "", steps[2], writing, ""])
                labels = [state["label"] for state in turn.told("run") if state["state"] == "running"]
                drawing = "Drawing All"  # as the pill has room for it
                self.assertEqual(labels[labels.index(drawing) :], [drawing, writing, drawing, "Calculating", writing])
            async with play([call("read_data"), chart, {"text": "There are two."}], tools=[reading(HOLDINGS)]) as (_, _, tab):
                await tab.hello(**hello)
                self.assertEqual([m for _, m in (await tab.ask("How many?")).rows], [steps[0], "", *before, ""])

    async def test_the_answer_is_closed_when_it_is_whole(self) -> None:
        """agent-server.md, section 3a, rule 15: their chat draws it while the follow-ups are still being written."""
        closed: list[bool] = []

        async def brain(ctx: Any) -> None:
            ctx.data.ingest({"items": [{"content": json.dumps(HOLDINGS)}]}, SOURCE | {"widget_uuid": "w"})
            writer = Writer(ctx)
            writer.begin_step()
            for delta in ("Alder is $1,200.50 [S1]. ", "It is the largest. " * 12, "\n\n>", "> And", " Birch?", "\n>> Why?"):
                await writer.feed(delta)
                closed.append(ctx.run.written and ctx.waiting_since is None)
            await writer.settle()
            writer.finish()

        async with Rig(brain) as rig, rig.browser() as tab:
            for hello in ({}, {"live_text": True}):
                closed.clear()
                await tab.hello(**hello)
                turn = await tab.ask("How much?")
                self.assertEqual(closed, [False, False, False, True, True, True])
                names = [name for name in turn.replies[-1].names if name != "screenState"]
                begun = names.index("copilotMessageChunk")
                self.assertEqual(set(names[begun:-2]), {"copilotMessageChunk", "copilotCitationCollection"})
                self.assertEqual(names[-2:], ["copilotStatusUpdate", "copilotPromptSuggestions"])
                self.assertEqual(turn.rows[-1], ("INFO", ""))
        # What is held for the figure check is no whole answer, and where nothing is out nothing is closed.
        turns = [{"text": "Hello there. It is $950 in all.\n\n>> More?"}, {"text": "It is a lot.\n\n>> More?"}]
        async with play(turns) as (_, _, tab):
            turn = await tab.ask("How much?")
            self.assertEqual([m for _, m in turn.rows], ["Writing the answer", ""])
            self.assertEqual(turn.text, "Hello there.\n\nIt is a lot.")

    async def test_the_row_before_the_answer(self) -> None:
        plain, closed = [{"text": "Hello. " * 40}], ("INFO", "")
        async with play(plain) as (_, _, tab):
            self.assertEqual((await tab.ask("Hi")).rows, [("INFO", "Writing the answer"), closed])
        async with play(plain) as (_, rig, tab):
            await tab.hello(live_text=True)
            self.assertEqual((await tab.ask("Hi")).rows, [closed])
            self.assertEqual(rig.last_run().steps, [])
        quiet = {"workspace_options": {"show-steps": False}}
        async with play([call("read_data"), *plain], tools=[reading(HOLDINGS)], request=quiet) as (_, _, tab):
            self.assertEqual((await tab.ask("Hi")).rows, [closed])
        async with play([call("read_data"), *plain], tools=[reading(HOLDINGS)]) as (_, _, tab):
            await tab.hello(live_text=True)
            self.assertEqual([m for _, m in (await tab.ask("Hi")).rows], ["Reading Holdings", "Writing the answer", ""])

    async def test_what_waits_after_a_reload_is_what_was_sent_again(self) -> None:
        waits = []

        async def brain(ctx: Any) -> None:
            ctx.cut()  # nothing waits, so nothing is sent
            ctx.text("One. ")
            waits.append(ctx.waiting_since)
            ctx.cut()
            waits.append(ctx.waiting_since)
            ctx.text("Two. ")
            await ctx.browser.call("get_params_options", {}, "Asking")
            waits.append(ctx.waiting_since)
            first = ctx.run.stream
            ctx.text("Three.")
            await until(lambda: ctx.run.stream not in (None, first))
            waits.append(ctx.waiting_since)

        async with Rig(brain) as rig, rig.browser(functions={"get_params_options": ["x"]}) as tab:
            await tab.ask("Go", cut=lambda name, data: data.get("delta") == "Three.")
            turn = await tab.pick_up()
            self.assertEqual([m for _, m in turn.rows], ["Picked up again"])
            self.assertEqual(turn.text.strip(), "Three.")
            self.assertEqual([m["content"].strip() for m in tab.messages if m["role"] == "ai" and not m.get("hidden")],
                             ["One.", "Two.", "Three."])
        self.assertEqual([since is None for since in waits], [False, True, True, False])

    async def test_a_model_call_that_is_made_again_is_not_shown_twice(self) -> None:
        """The CLI repeats a call whose stream broke. Only a call that ended tells its usage."""
        first = "Alder is the largest position of them all. " * 6
        doubtful = "It is $950 in all. More of it"
        usage = model_types.Usage(1, 1)

        class Talk:
            trim = None

            async def send(self, message: Any) -> Any:
                yield model_types.Step()
                yield model_types.Text(first + "Birch is the sec")
                yield model_types.Step()
                yield model_types.Text(first + doubtful)
                yield model_types.Step()
                yield model_types.Text(first + "Birch is the second.")
                yield usage
                yield model_types.TurnEnd("end")

            async def close(self) -> None:
                pass

        class Provider:
            fixed_tools, tool_prefix = True, "mcp__agent__"

            async def open(self, *_: Any) -> Talk:
                return Talk()

        with patch.object(loop, "get_provider", lambda *_: Provider()), patch.object(loop, "resolve_model", lambda *_: "x"):
            async with Rig(loop.answer) as rig, rig.browser() as tab:
                turn = await tab.ask("Which?")
                self.assertEqual(turn.text, f"{first.strip()}\n\nBirch is the second.")
                self.assertEqual(rig.last_run().usage["model_calls"], 3)


class WhiteSpace(unittest.IsolatedAsyncioTestCase):
    """agent-server.md, section 3a, rule 13: blank lines travel in front of what they are for, never alone."""

    CHART = {"as": "bar", "title": "All", "sql": "SELECT name, value FROM t1"}

    def order(self, turn: Turn) -> list[str]:
        """What the chat got of the answer, one word or text for each event. No chunk may be white space alone."""
        order = []
        for name, data in (event for reply in turn.replies for event in reply.events):
            match name:
                case "copilotMessageChunk":
                    self.assertTrue(data["delta"].strip(), turn.replies[-1].events)
                    order.append(data["delta"])
                case "copilotMessageArtifact":
                    order.append("<artifact>")
                case "copilotStatusUpdate" if data.get("hidden"):
                    order.append("<cut>")
        return order

    async def test_text_behind_a_chart(self) -> None:
        turns = [call("read_data"), call("show", **self.CHART), {"text": "Alder is the largest."}]
        for hello in ({}, {"live_text": True}):
            async with play(turns, tools=[reading(HOLDINGS)]) as (_, rig, tab):
                await tab.hello(**hello)
                self.assertEqual(self.order(await tab.ask("How much?")),
                                 ["<artifact>", "<cut>", "Alder is the largest.", "<cut>"])
                self.assertEqual(rig.last_run().answer.text.strip(), "Alder is the largest.")

    async def test_text_before_and_behind_a_step(self) -> None:
        first = "Alder is by far the largest position of the two that this portfolio holds. " * 3
        async with play([{"text": first} | call("read_data"), {"text": "Birch follows."}], tools=[reading(HOLDINGS)]) as (_, rig, tab):
            turn = await tab.ask("How much?")
            *text, last, closed = self.order(turn)
            self.assertEqual("".join(text) + last, f"{first.strip()}\n\nBirch follows.")
            self.assertEqual((last[:7], closed), ("\n\nBirch", "<cut>"))
            self.assertEqual(rig.last_run().answer.text, f"{first.strip()}\n\nBirch follows.")

    async def test_a_table_with_a_source(self) -> None:
        table = "| Name | Value |\n| --- | --- |\n| Alder | 1,200.50 |"
        turn, run, _ = await write(f"{table} [S1]\n\nThat is all.")
        self.assertEqual(self.order(turn), [f"{table}\n\n", "\n\nThat is all.", "<cut>"])
        self.assertEqual(marked(turn), f"{table}\n\n<>\n\nThat is all.")

    async def test_a_table_and_a_chart_that_begin_the_answer(self) -> None:
        """`show` writes a small table itself, with room around it."""
        shown = [call("show", **{"as": "table", "title": "All", "table": "t1"}), call("show", **self.CHART)]
        async with play([call("read_data"), *shown, {"text": "Done."}], tools=[reading(HOLDINGS)]) as (_, _, tab):
            table, *others = self.order(await tab.ask("How much?"))
        self.assertTrue(table.startswith("**All**\n\n|"), table)
        self.assertEqual(others, ["<cut>", "<artifact>", "<cut>", "\n\nDone.", "<cut>"])

    async def test_a_question_behind_a_chart(self) -> None:
        question = {"question": "By value or by count?", "options": ["Value", "Count"]}
        turns = [call("read_data"), {"calls": call("show", **self.CHART)["calls"] + call("ask_user", **question)["calls"]}]
        async with play(turns, tools=[reading(HOLDINGS)]) as (_, _, tab):
            self.assertEqual(self.order(await tab.ask("How much?")), ["<artifact>", "\n\nBy value or by count?"])
        async with play([call("ask_user", **question)], tools=[reading(HOLDINGS)]) as (_, _, tab):
            self.assertEqual(self.order(await tab.ask("How much?")), ["By value or by count?"])

    async def test_text_behind_a_chart_that_found_no_page(self) -> None:
        """What was drawn while the page was away goes out in one piece with what follows it."""
        chart = {"type": "html", "name": "All", "content": "<p>"}

        async def brain(ctx: Any) -> None:
            ctx.step("Drawing")
            await until(lambda: ctx.run.stream is None)
            ctx.artifact(chart, kind="chart", how="html")
            answer.say(ctx, "\n\nAlder is the largest.")
            await until(lambda: ctx.run.stream is not None)

        async with Rig(brain) as rig, rig.browser() as tab:
            await tab.hello(live_text=True)
            await tab.ask("How much?", cut=lambda name, data: data.get("message") == "Drawing")
            self.assertEqual(self.order(await tab.pick_up()), ["<artifact>", "\n\nAlder is the largest."])


class Notes(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def fail(ctx: Any) -> None:
        ctx.notice("read_failed", "Could not read “Trades”: the backend did not answer.")

    async def test_that_it_waited_in_line_is_no_note_under_the_answer(self) -> None:
        waited = "Other answers are being written; this one is next in line."
        turn, _, _ = await write("Alder is the largest.", prepare=lambda ctx: ctx.notice("queue", waited))
        self.assertIn(("WARNING", waited), turn.rows)
        self.assertNotIn("next in line", turn.text)

    async def test_the_server_names_what_is_missing_when_the_model_does_not(self) -> None:
        turn, _, _ = await write("Alder is the largest.", prepare=self.fail)
        self.assertIn(("WARNING", "Could not read “Trades”: the backend did not answer."), turn.rows)
        self.assertTrue(
            turn.text.endswith("largest.\n\n*Note: Could not read “Trades”: the backend did not answer.*"), turn.text
        )
        turn, _, _ = await write("Alder is the largest. The trades could not be read.", prepare=self.fail)
        self.assertNotIn("Note:", turn.text)
        turn, _, _ = await write("Alder is the largest. Nothing about costs is available, no data.", prepare=self.fail)
        self.assertIn("Note:", turn.text)

    async def test_old_data_is_named(self) -> None:
        def older(ctx: Any) -> None:
            then = (datetime.now(UTC) - timedelta(minutes=43)).strftime("%Y-%m-%dT%H:%M:%SZ")
            ctx.data.sources["S1"]["fetched"] = then
            ctx.sources.use("S1")

        turn, _, _ = await write("Alder is the largest.", prepare=older)
        self.assertTrue(turn.text.endswith("*Note: “Holdings” was read 43 minutes ago. Ask me to read it again for current figures.*"))
        turn, _, _ = await write("Alder is the largest, as of 9:30.", prepare=older)
        self.assertNotIn("Note:", turn.text)

    def test_ages_in_words(self) -> None:
        self.assertEqual([in_words(s) for s in (3, 60, 3000, 7300)], ["less than a minute", "1 minute", "50 minutes", "2 hours"])


if __name__ == "__main__":
    unittest.main()
