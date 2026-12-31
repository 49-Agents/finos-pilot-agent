"""The fund's portfolio system: what it holds, what that made or lost, and where it stands on its limits."""

from __future__ import annotations

import calc
from kit import Source, Widget, below, chart, choose, column, dropdown, from_endpoint, pictures, place, table, tabs
from pack import Pack
from render import day
from rounding import rounded

from .common import (
    ALL,
    as_of_note,
    calendar_rows,
    calendar_table,
    chosen_ticker,
    news_items,
    ticker_options,
    window_param,
)

SIDES = [("all", "Long and short"), ("long", "Long only"), ("short", "Short only")]
RANGES = [("1m", "1 month"), ("3m", "3 months"), ("ytd", "Year to date")]
PERIODS = [("all", "All trades"), ("30", "Last 30 trading days"), ("90", "Last 90 trading days")]
QUESTIONS = [
    "Which of our positions report results this week, and is any of them over a limit?",
    "Which short is our most volatile, and when does it report next?",
    "What have this week's reporters made or lost us over the last month?",
    "What is the fund worth in euros, and how has that changed in a month?",
    "What's our tech exposure?",
]


def _money(pack: Pack, key: str, label: str, change: bool = False) -> dict:
    return column(key, label, "money", 0, pack.currency, change)


def _sectors(pack: Pack) -> list[str]:
    return sorted({pack.securities[p.ticker].sector for p in pack.positions})


def fund_summary(pack: Pack, query: dict) -> list[dict]:
    s = calc.summary(pack)
    lines = calc.limits(pack)
    breached = sum(line["status"] == "breach" for line in lines)
    money = {"kind": "money", "currency": pack.currency, "decimals": 0}
    return [
        {"label": "Net asset value", "value": s["nav"], **money, "change": s["day_return"], "note": "vs. previous close"},
        {"label": "Last day's P&L", "value": s["day_pnl"], **money, "signed": True, "tone": True, "note": day(s["date"])},
        {"label": "P&L, one month", "value": s["month_pnl"], **money, "signed": True, "tone": True, "note": "last 21 trading days"},
        {"label": "P&L, year to date", "value": s["ytd_pnl"], **money, "signed": True, "tone": True, "change": s["ytd_return"], "note": "on starting capital"},
        {"label": "Gross exposure", "value": s["gross"], "kind": "percent", "decimals": 1, "note": "longs plus shorts"},
        {"label": "Net exposure", "value": s["net"], "kind": "percent", "decimals": 1, "note": "longs minus shorts"},
        {"label": "Positions", "value": s["longs"] + s["shorts"], "kind": "number", "note": f"{s['longs']} long, {s['shorts']} short"},
        {"label": "Limits breached", "value": breached, "kind": "number", "note": "see the Risk tab"},
    ]


def positions(pack: Pack, query: dict) -> list[dict]:
    side = choose(query, "side", [v for v, _ in SIDES], ALL)
    sector = choose(query, "sector", [ALL, *_sectors(pack)], ALL)
    return [
        row for row in calc.book(pack)
        if side in (ALL, row["side"]) and sector in (ALL, row["sector"])
    ]


def positions_spec(pack: Pack) -> dict:
    return table(
        column("ticker", "Ticker"),
        column("company", "Company"),
        column("weight", "Weight", "percent", 2),
        _money(pack, "market_value", "Market value"),
        _money(pack, "day_pnl", "Day P&L", change=True),
        _money(pack, "month_pnl", "1 month P&L", change=True),
        _money(pack, "ytd_pnl", "Year P&L", change=True),
        column("side", "Side"),
        column("sector", "Sector"),
        column("quantity", "Shares", "number", 0),
        column("price", "Price", "money", 2, pack.currency),
        column("average_price", "Average price", "money", 2, pack.currency),
        _money(pack, "unrealised_pnl", "Unrealised P&L", change=True),
        column("opened", "Opened", "date"),
        column("industry", "Industry"),
    )


def sector_exposure(pack: Pack, query: dict) -> list[dict]:
    return calc.sectors(pack)


def _nav_window(pack: Pack, query: dict, default: str) -> list[tuple[str, float, float]]:
    span = choose(query, "range", [v for v, _ in RANGES], default)
    days = {"1m": calc.MONTH, "3m": calc.QUARTER, "ytd": len(pack.nav)}[span]
    return pack.nav[-days:]


def nav_history(pack: Pack, query: dict) -> list[dict]:
    return [{"date": day, "nav": rounded(value)} for day, value, _ in _nav_window(pack, query, "ytd")]


def daily_pnl(pack: Pack, query: dict) -> list[dict]:
    return [{"date": day, "pnl": rounded(amount)} for day, _, amount in _nav_window(pack, query, "1m")]


def trades(pack: Pack, query: dict) -> list[dict]:
    ticker = chosen_ticker(pack, query, ALL, allow_all=True)
    period = choose(query, "period", [v for v, _ in PERIODS], ALL)
    first = "" if period == ALL else pack.days[-min(int(period), len(pack.days))]
    return [
        {
            "id": t["id"],
            "date": t["date"],
            "ticker": t["ticker"],
            "action": t["action"],
            "quantity": t["quantity"],
            "price": t["price"],
            "value": rounded(t["quantity"] * t["price"]),
        }
        for t in reversed(pack.trades)
        if ticker in (ALL, t["ticker"]) and t["date"] >= first
    ]


def limits(pack: Pack, query: dict) -> list[dict]:
    return calc.limits(pack)


def about(pack: Pack, query: dict) -> str:
    sources = "\n".join(f"- {s['what']}: {s['name']}" for s in pack.sources)
    rolled = (
        f"\n\n**Dates are moved** so that the data's own date, {day(pack.original_as_of)}, reads as today. "
        "They are not the real dates of these events." if pack.rolled else ""
    )
    if pack.kind.startswith("made up"):
        return (f"**Everything in this data is invented**, including the fund, companies, prices, "
                f"news and filings. {as_of_note(pack)} Amounts are in {pack.currency}.{rolled}")
    return (
        f"**{pack.fund} is a made-up fund.** Its positions, trades, limits and analyst notes are invented. "
        f"{as_of_note(pack)} Amounts are in {pack.currency}.\n\nWhere the rest comes from:\n\n{sources}{rolled}"
    )


def _widgets() -> tuple[Widget, ...]:
    return (
        Widget("fund_summary", "Fund summary", "Headline figures of the fund: value, profit and loss, gross and net exposure, limits.",
               "kpi", fund_summary, (40, 8)),
        Widget("positions", "Positions", "Every position with its weight in percent of the fund (short positions are negative) and its profit and loss.",
               "table", positions, (40, 18), spec=positions_spec,
               params=lambda pack: [
                   dropdown("side", "Side", "Long, short or both", ALL, SIDES),
                   dropdown("sector", "Sector", "One sector or all", ALL,
                            [(ALL, "All sectors"), *((s, s) for s in _sectors(pack))]),
               ]),
        Widget("sector_exposure", "Exposure by sector", "Long, short, net and gross exposure of each sector, in percent of the fund.",
               "table", sector_exposure, (20, 14),
               spec=lambda pack: table(
                   column("sector", "Sector"),
                   column("net", "Net", "percent", 1),
                   column("long", "Long", "percent", 1),
                   column("short", "Short", "percent", 1),
                   column("gross", "Gross", "percent", 1),
                   column("names", "Names", "number", 0),
                   sort="net",
               )),
        Widget("sector_chart", "Exposure by sector: chart", "Long and short exposure of each sector, in percent of the fund.",
               "chart", sector_exposure, (20, 14),
               spec=lambda pack: chart("bar", "sector", [("long", "Long"), ("short", "Short")], kind="percent", decimals=1, horizontal=True)),
        Widget("nav_history", "Fund value", "The fund's net asset value at each close.",
               "chart", nav_history, (24, 14),
               spec=lambda pack: chart("line", "date", [("nav", "Net asset value")], kind="money", currency=pack.currency),
               params=lambda pack: [dropdown("range", "Range", "How far back", "ytd", RANGES)]),
        Widget("daily_pnl", "Daily profit and loss", "What the fund made or lost on each trading day.",
               "chart", daily_pnl, (24, 12),
               spec=lambda pack: chart("bar", "date", [("pnl", "Profit and loss")], kind="money", currency=pack.currency),
               params=lambda pack: [dropdown("range", "Range", "How far back", "1m", RANGES)]),
        Widget("trades", "Trades", "The trades that built the current positions, newest first.",
               "table", trades, (20, 14),
               spec=lambda pack: table(
                   column("date", "Date", "date"),
                   column("ticker", "Ticker"),
                   column("action", "Action", keep=True),
                   _money(pack, "value", "Value"),
                   column("quantity", "Shares", "number", 0),
                   column("price", "Price", "money", 2, pack.currency),
                   column("id", "Trade"),
               ),
               params=lambda pack: [
                   from_endpoint("ticker", "Ticker", "One company or all", ALL, "tickers_or_all"),
                   dropdown("period", "Period", "How far back", ALL, PERIODS),
               ]),
        Widget("limits", "Limits", "The fund's risk limits, where it stands against each, and which are broken (status breach) or close (near).",
               "table", limits, (40, 9),
               spec=lambda pack: table(
                   column("limit", "Limit"),
                   column("applies_to", "Applies to"),
                   column("status", "Status", keep=True, tones={"breach": "bad", "near": "warn"}),
                   column("used", "Used", "percent", 0, keep=True),
                   column("current", "Current", "number", 2),
                   column("maximum", "Maximum", "number", 2),
                   column("minimum", "Minimum", "number", 2),
                   column("unit", "Unit"),
               )),
        Widget("holdings_calendar", "Holdings: reporting dates", "When the companies the fund holds report their results.",
               "table", calendar_rows, (20, 18), spec=lambda pack: calendar_table(),
               params=lambda pack: [window_param()]),
        Widget("holdings_news", "Holdings: news", "Recent filings and announcements of the companies the fund holds.",
               "news", lambda pack, query: news_items(pack, chosen_ticker(pack, query, ALL, allow_all=True)), (20, 18),
               params=lambda pack: [below(from_endpoint("ticker", "Ticker", "One company or all", ALL, "tickers_or_all"))]),
        Widget("about_data", "About this data", "What is real and what is made up in this demo, and where the data comes from.",
               "markdown", about, (40, 7)),
    )


def _apps(pack: Pack) -> list[dict]:
    return [
        {
            "name": "Fund overview",
            "description": f"{pack.fund}: value, positions, risk against limits, and what is coming up.",
            "templateId": "harbor-lane-fund-overview",
            **pictures("portfolio", pack),
            "prompts": QUESTIONS,
            "tabs": tabs(
                ("overview", "Overview", [
                    place("fund_summary", 0, 0, 40, 8),
                    place("nav_history", 0, 8, 22, 14),
                    place("sector_chart", 22, 8, 18, 14),
                    place("positions", 0, 22, 40, 16),
                    place("about_data", 0, 38, 40, 7),
                ]),
                ("positions", "Positions", [
                    place("positions", 0, 0, 40, 20),
                    place("daily_pnl", 0, 20, 20, 14),
                    place("trades", 20, 20, 20, 14),
                ]),
                ("risk", "Risk", [
                    place("limits", 0, 0, 40, 9),
                    place("sector_chart", 0, 9, 20, 13),
                    place("sector_exposure", 20, 9, 20, 13),
                ]),
                ("calendar", "Calendar and news", [
                    place("holdings_calendar", 0, 0, 21, 22),
                    place("holdings_news", 21, 0, 19, 22),
                ]),
            ),
        }
    ]


SOURCE = Source(
    path="portfolio",
    name="Harbor Lane Portfolio",
    widgets=_widgets(),
    apps=_apps,
    options={
        "tickers_or_all": lambda pack, query: ticker_options(pack, with_all=True),
    },
)
