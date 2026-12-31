"""The research desk: risk figures for each name, filings as text, analyst notes and the weekly risk note.

One company drives the whole desk. The lists of all names stay whole and mark it, so that it is seen
beside the others and no list shrinks to one row; the texts are about it alone.
"""

from __future__ import annotations

import re

import calc
import pdf
from kit import Source, Widget, column, from_endpoint, pictures, place, table, tabs
from pack import Pack
from render import day, near_day
from rounding import rounded

from .common import ALL, as_of_note, chosen_ticker, ticker_options

QUESTIONS = [
    "Which short is our most volatile, and when does it report next?",
    "Summarise the latest results release of our largest risk and say what the analyst note tells us to watch.",
    "How much one-day value at risk sits in the names that report this week?",
]


def _disclaimer(pack: Pack) -> str:
    if pack.kind.startswith("made up"):
        return "The companies and what is said of them are invented for this demo."
    return "Invented for this demo, not a view on the real company."


def _ticker_param(description: str) -> dict:
    return from_endpoint("ticker", "Ticker", description, ALL, "tickers_or_all")


def risk_figures(pack: Pack, query: dict) -> list[dict]:
    ticker = chosen_ticker(pack, query, ALL, allow_all=True)
    rows = []
    for position in pack.positions:
        figures = pack.risk.get(position.ticker)
        if figures is None:
            continue
        rows.append(
            {
                "ticker": position.ticker,
                "company": pack.securities[position.ticker].name,
                "side": "long" if position.quantity > 0 else "short",
                "volatility": rounded(figures["volatility_1y"] * 100, 1),
                "beta": figures["beta_1y"],
                "var95": rounded(figures["var95_1d"] * 100, 2),
                "var95_value": rounded(figures["var95_1d_value"]),
                "max_drawdown": rounded(figures["max_drawdown_1y"] * 100, 1),
                "return_1m": rounded(figures["return_1m"] * 100, 1),
                "return_3m": rounded(figures["return_3m"] * 100, 1),
                "return_ytd": rounded(figures["return_ytd"] * 100, 1),
                "average_volume": rounded(figures["average_volume_20d"]),
                "days_to_liquidate": figures["days_to_liquidate"],
                "chosen": position.ticker == ticker,
            }
        )
    return sorted(rows, key=lambda r: (-r["volatility"], r["ticker"]))


def _risk_spec(pack: Pack) -> dict:
    return table(
        column("ticker", "Ticker"),
        column("company", "Company"),
        column("side", "Side"),
        column("volatility", "Volatility", "percent", 1),
        column("beta", "Beta", "number", 2),
        column("var95", "1 day VaR", "percent", 2),
        column("var95_value", "Position VaR", "money", 0, pack.currency),
        column("max_drawdown", "Max drawdown", "percent", 1),
        column("return_1m", "1 month", "percent", 1, change=True),
        column("return_3m", "3 months", "percent", 1, change=True),
        column("return_ytd", "Year to date", "percent", 1, change=True),
        column("average_volume", "Average volume", "number", 0),
        column("days_to_liquidate", "Days to sell", "number", 3),
        sort="volatility",
        mark="chosen",
    )


def _with_edges(text: str) -> str:
    """The pack keeps a table's rows as "a | b"; a Markdown view is surest of a table with its outer bars."""
    lines = text.split("\n")
    rows = set()
    for at, line in enumerate(lines):
        if at and re.fullmatch(r"---( \| ---)+", line):
            rows.update((at - 1, at))
            end = at + 1
            while end < len(lines) and " | " in lines[end]:
                rows.add(end)
                end += 1
    return "\n".join(f"| {line} |" if at in rows else line for at, line in enumerate(lines))


def _filings_of(pack: Pack, ticker: str) -> list[dict]:
    found = [f for f in pack.filings if ticker in (ALL, f["ticker"])]
    return sorted(found, key=lambda f: (f["filed"], f["ticker"]), reverse=True)


def filings(pack: Pack, query: dict) -> list[dict]:
    ticker = chosen_ticker(pack, query, ALL, allow_all=True)
    return [
        {"filed": f["filed"], "ticker": f["ticker"], "title": f["title"], "form": f["form"], "id": f["id"],
         "chosen": f["ticker"] == ticker}
        for f in _filings_of(pack, ALL)
    ]


def filing_text(pack: Pack, query: dict) -> str:
    ticker = chosen_ticker(pack, query, ALL, allow_all=True)
    found = _filings_of(pack, ticker)
    if not found:
        return f"No filing of {ticker} is on file."
    newest = found[0]
    # Count the words shown below the header, including the release title, without Markdown table markers.
    text = _with_edges(pack.filing_text(newest))
    words = len(re.findall(r"\b[\w]+(?:[’'-][\w]+)*\b", f"{newest['title']}\n{text}"))
    length = max(100, ((words + 50) // 100) * 100)
    # Whose release this is comes first: with no company chosen, the reader did not pick it.
    line = f"**{pack.securities[newest['ticker']].name} ({newest['ticker']})** · {newest['form']} · {day(newest['filed'])}"
    line += f" · about {length:,} words"
    if newest.get("url"):
        line += f" · [Source document]({newest['url']})"
    return f"{line}\n\n### {newest['title']}\n\n{text}"


def analyst_notes(pack: Pack, query: dict) -> str:
    ticker = chosen_ticker(pack, query, ALL, allow_all=True)
    notes = [n for n in pack.notes if ticker in (ALL, n["ticker"])]
    if not notes:
        return f"No analyst note on {ticker}."
    if ticker == ALL:
        # A list, not a table: it reads well at any width. (Workspace sets no space around a paragraph
        # that holds bold words, but it does around an item of a list.)
        return f"{len(notes)} notes. {_disclaimer(pack)}\n\n" + "\n".join(f"- {_head(pack, n)}. {n['thesis']} **Watch:** {n['watch']}" for n in notes)
    return "\n\n".join(
        f"{_head(pack, n)} · {day(n['date'])}\n\n{n['thesis']}\n\n**What to watch:** {n['watch']}\n\n"
        f"{_position_facts(pack, ticker)}\n\n*{_disclaimer(pack)}*"
        for n in notes
    )


def _head(pack: Pack, note: dict) -> str:
    return f"**{pack.securities[note['ticker']].name} ({note['ticker']})** · {note['position']}, {note['conviction'].lower()} conviction"


def _position_facts(pack: Pack, ticker: str) -> str:
    """What the fund has at stake in the company, beside the note about it."""
    held = next(row for row in calc.book(pack) if row["ticker"] == ticker)
    risk = next(row for row in risk_figures(pack, {}) if row["ticker"] == ticker)
    ahead = min((e for e in pack.earnings if e["ticker"] == ticker and e["date"] >= pack.as_of), key=lambda e: e["date"], default=None)
    reports = f"{near_day(ahead['date'], pack.as_of)}, {ahead['when']}" if ahead else "no date yet"
    return (
        "| Weight | Volatility | Beta | Position VaR | Reports next |\n|---|---|---|---|---|\n"
        f"| {held['weight']:.2f}% | {risk['volatility']:.1f}% | {risk['beta']:.2f} | ${_money(risk['var95_value'])} | {reports} |"
    )


def _money(value: float) -> str:
    return f"{'-' if value < 0 else ''}{abs(value):,.0f}"


def risk_report(pack: Pack, query: dict) -> bytes:
    s = calc.summary(pack)
    document = pdf.Document(f"{pack.fund} · weekly risk note · {day(pack.as_of)}")
    document.line(f"{pack.fund}: weekly risk note", size=14, bold=True, gap=8)
    figures = "its prices and risk figures are invented" if pack.kind.startswith("made up") else "risk figures from public prices"
    document.line(f"{as_of_note(pack)} A made-up fund; {figures}.")
    document.space()

    document.line("The fund", size=11, bold=True, gap=6)
    document.line(f"Net asset value: {pack.currency} {_money(s['nav'])}")
    document.line(f"Gross exposure {s['gross']:.1f}%, net exposure {s['net']:.1f}%, {s['longs']} long and {s['shorts']} short.")
    document.line(f"One-day 95% value at risk: {rounded(calc.value_at_risk(pack), 2):.2f}% of the fund (historical, one year).")
    document.space()

    document.line("Limits", size=11, bold=True, gap=6)
    document.table(
        ["Limit", "Applies to", "Current", "Maximum", "Status"],
        [
            [x["limit"], x["applies_to"], f"{x['current']:.2f}", f"{x['maximum']:.2f}", x["status"]]
            for x in calc.limits(pack)
        ],
        right=(2, 3),
    )
    document.space()

    document.line("The ten most volatile names held", size=11, bold=True, gap=6)
    document.table(
        ["Name", "Side", "Volatility", "Beta", "Position VaR", "Drawdown"],
        [
            [f"{r['ticker']} {r['company']}", r["side"], f"{r['volatility']:.1f}%", f"{r['beta']:.2f}",
             _money(r["var95_value"]), f"{r['max_drawdown']:.1f}%"]
            for r in risk_figures(pack, {})[:10]
        ],
        right=(2, 3, 4, 5),
    )
    document.space()
    document.line(
        "Volatility and drawdown are over the past year. Value at risk is the loss that a day like the worst "
        "one in twenty would bring.",
        size=7.5,
    )
    return document.bytes()


def _widgets() -> tuple[Widget, ...]:
    return (
        Widget("risk_figures", "Risk by name", "Volatility, beta, value at risk, drawdown, returns and liquidity of each name held. Percent figures. "
               "The list always holds every name; the chosen company is marked.",
               "table", risk_figures, (40, 12), spec=_risk_spec,
               params=lambda pack: [_ticker_param("The company the desk is about: marked here, read below")]),
        Widget("filings", "Filings", "The results releases on file, newest first. The list always holds every release; the chosen company's is marked.",
               "table", filings, (20, 10),
               spec=lambda pack: table(
                   column("filed", "Filed", "date"),
                   column("ticker", "Ticker"),
                   column("title", "Title", keep=True),
                   sort="filed",
                   mark="chosen",
               ),
               params=lambda pack: [_ticker_param("The company whose release is marked")]),
        Widget("filing_text", "Filing text", "The text of the chosen company's latest results release; without a company, the newest of all.",
               "markdown", filing_text, (24, 16),
               params=lambda pack: [_ticker_param("The company; all shows the newest release")]),
        Widget("analyst_notes", "Analyst notes", "Our analysts' thesis and what to watch for each name (invented).",
               "markdown", analyst_notes, (20, 10),
               params=lambda pack: [_ticker_param("One company or all")]),
        Widget("risk_report", "Weekly risk note", "The week's risk note as a PDF: the fund, its limits and the most volatile names.",
               "pdf", risk_report, (16, 18)),
    )


def _apps(pack: Pack) -> list[dict]:
    return [
        {
            "name": "Research desk",
            "description": "Risk by name, the latest results releases, analyst notes and the weekly risk note.",
            "templateId": "harbor-lane-research-desk",
            **pictures("research", pack),
            "prompts": QUESTIONS,
            "groups": [
                {
                    "name": "Company",
                    "type": "endpointParam",
                    "paramName": "ticker",
                    "defaultValue": ALL,
                    "widgetIds": ["risk_figures", "filings", "analyst_notes", "filing_text"],
                }
            ],
            "tabs": tabs(
                ("research", "Research", [
                    place("risk_figures", 0, 0, 40, 12),
                    place("filings", 0, 12, 20, 9),
                    place("analyst_notes", 20, 12, 20, 9),
                    # Half the desk each: a page of the PDF is 595 px wide.
                    place("filing_text", 0, 21, 20, 24),
                    place("risk_report", 20, 21, 20, 24),
                ]),
            ),
        }
    ]


SOURCE = Source(
    path="research",
    name="Harbor Lane Research",
    widgets=_widgets(),
    apps=_apps,
    options={
        "tickers_or_all": lambda pack, query: ticker_options(pack, with_all=True),
    },
)
