"""The market data service: prices, the reporting calendar, news and exchange rates. It knows nothing
about what the fund holds how much of."""

from __future__ import annotations

import calc
from kit import Source, Widget, below, chart, choose, column, dropdown, from_endpoint, table
from pack import Pack
from rounding import rounded

from .common import (
    ALL,
    HISTORY,
    calendar_rows,
    calendar_table,
    chosen_ticker,
    news_items,
    recent_days,
    ticker_options,
    window_param,
)

RANGES = [("1m", "1 month"), ("3m", "3 months"), ("6m", "6 months"), ("1y", "1 year")]
CURRENCY_NAMES = {"EUR": "Euro", "GBP": "British pound", "JPY": "Japanese yen", "CHF": "Swiss franc"}


def most_traded(pack: Pack) -> str:
    """The name that changes hands the most: where the charts start."""
    return max(
        (p.ticker for p in pack.positions),
        key=lambda t: pack.closes[t][pack.last_close] * pack.volumes[t][pack.last_close],
    )


def quotes(pack: Pack, query: dict) -> list[dict]:
    rows = []
    days = recent_days(pack, calc.YEAR)
    for ticker in sorted([*(p.ticker for p in pack.positions), pack.benchmark]):
        security = pack.securities.get(ticker)
        closes = [pack.closes[ticker][d] for d in days if d in pack.closes[ticker]]
        rows.append(
            {
                "ticker": ticker,
                "company": security.name if security else "Benchmark",
                "sector": security.sector if security else "",
                "price": pack.closes[ticker][pack.last_close],
                "day_change": rounded(calc.change(pack, ticker, 1), 2),
                "month_change": rounded(calc.change(pack, ticker, calc.MONTH), 2),
                "quarter_change": rounded(calc.change(pack, ticker, calc.QUARTER), 2),
                "high_1y": max(closes),
                "low_1y": min(closes),
                "volume": pack.volumes[ticker][pack.last_close],
            }
        )
    return rows


def _history(pack: Pack, query: dict) -> tuple[str, list[str]]:
    ticker = chosen_ticker(pack, query, most_traded(pack), extra=(pack.benchmark,))
    span = choose(query, "range", list(HISTORY), "6m")
    return ticker, [d for d in recent_days(pack, HISTORY[span]) if d in pack.closes[ticker]]


def price_history(pack: Pack, query: dict) -> list[dict]:
    ticker, days = _history(pack, query)
    return [{"date": d, "ticker": ticker, "close": pack.closes[ticker][d]} for d in days]


def relative_performance(pack: Pack, query: dict) -> list[dict]:
    ticker, days = _history(pack, query)
    bench = pack.closes[pack.benchmark]
    base, bench_base = pack.closes[ticker][days[0]], bench[days[0]]
    return [
        {
            "date": d,
            "ticker": ticker,
            "stock": rounded(pack.closes[ticker][d] / base * 100, 2),
            "benchmark": rounded(bench[d] / bench_base * 100, 2),
        }
        for d in days
    ]


def news(pack: Pack, query: dict) -> list[dict]:
    return news_items(pack, chosen_ticker(pack, query, ALL, allow_all=True))


def fx_rates(pack: Pack, query: dict) -> list[dict]:
    history = [row for row in pack.fx if row["date"] <= pack.last_close]
    latest, before = history[-1], history[max(0, len(history) - 1 - calc.MONTH)]
    return [
        {
            "currency": code,
            "name": CURRENCY_NAMES.get(code, code),
            "date": latest["date"],
            "per_usd": latest[code],
            "date_month_ago": before["date"],
            "per_usd_month_ago": before[code],
            "change": rounded((latest[code] / before[code] - 1) * 100, 2),
        }
        for code in latest
        if code != "date"
    ]


def _ticker_param(pack: Pack) -> dict:
    return from_endpoint("ticker", "Ticker", "The company, or the benchmark", most_traded(pack), "tickers")


def _range_param(pack: Pack) -> dict:
    return dropdown("range", "Range", "How far back", "6m", RANGES)


def _widgets() -> tuple[Widget, ...]:
    return (
        Widget("quotes", "Quotes", "Last price and recent changes of every name followed and of the benchmark. Changes are in percent.",
               "table", quotes, (32, 18),
               spec=lambda pack: table(
                   column("ticker", "Ticker"),
                   column("company", "Company"),
                   column("price", "Price", "money", 2, pack.currency),
                   column("day_change", "Day", "percent", 2, change=True),
                   column("month_change", "1 month", "percent", 1, change=True),
                   column("quarter_change", "3 months", "percent", 1, change=True),
                   column("high_1y", "1 year high", "money", 2, pack.currency),
                   column("low_1y", "1 year low", "money", 2, pack.currency),
                   column("volume", "Volume", "number", 0),
                   column("sector", "Sector"),
               )),
        Widget("price_history", "Price history", "Daily closing price of one company.",
               "chart", price_history, (20, 14),
               spec=lambda pack: chart("line", "date", [("close", "Close")], kind="money", currency=pack.currency, decimals=2),
               params=lambda pack: [_ticker_param(pack), below(_range_param(pack))]),
        Widget("relative_performance", "Against the benchmark", "One company's price and the benchmark, both set to 100 at the start of the range.",
               "chart", relative_performance, (20, 14),
               spec=lambda pack: chart("line", "date", [("stock", "Company"), ("benchmark", f"Benchmark ({pack.benchmark})")], decimals=1),
               params=lambda pack: [_ticker_param(pack), below(_range_param(pack))]),
        Widget("earnings_calendar", "Earnings calendar", "When companies report their results, and whether before the open or after the close.",
               "table", calendar_rows, (20, 18), spec=lambda pack: calendar_table(),
               params=lambda pack: [window_param()]),
        Widget("news", "Company news", "Recent filings and announcements, newest first.",
               "news", news, (20, 18),
               params=lambda pack: [below(from_endpoint("ticker", "Ticker", "One company or all", ALL, "tickers_or_all"))]),
        Widget("fx_rates", "Exchange rates", "Units of each currency for one US dollar, now and a month ago.",
               "table", fx_rates, (20, 8),
               spec=lambda pack: table(
                   column("currency", "Currency"),
                   column("name", "Name"),
                   column("per_usd", "Per 1 USD", "number", 4),
                   column("change", "1 month", "percent", 2, change=True),
                   column("per_usd_month_ago", "A month ago", "number", 4),
                   column("date", "Rate of", "date"),
                   column("date_month_ago", "Compared with", "date"),
               )),
    )


SOURCE = Source(
    path="market",
    name="Harbor Lane Market",
    widgets=_widgets(),
    apps=lambda pack: [],
    options={
        "tickers": lambda pack, query: ticker_options(pack, extra=(pack.benchmark,)),
        "tickers_or_all": lambda pack, query: ticker_options(pack, with_all=True),
    },
)
