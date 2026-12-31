"""Builds a data pack for the fund from market facts.

The market facts (prices, earnings dates, news, filings, exchange rates) come from the caller. The
fund's own side is made up here, from a seed: a trade history that ends in the wanted positions, the
daily profit and loss that follows from it, risk figures, limits and analyst notes. The generator `make_pack.py` supplies invented data.
"""

from __future__ import annotations

import csv
import json
import math
import random
import shutil
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from calc import percentile

FUND = "Harbor Lane Capital"
CURRENCY = "USD"
NAV_AT_CLOSE = 250_000_000
ROUND_LOT = 100
TRADING_YEAR = 252

# What each limit measures; the backend works out where the fund stands. Weights are fractions of NAV.
LIMITS = [
    {"id": "single-long", "name": "Largest long position", "measure": "position_long", "max": 0.08},
    {"id": "single-short", "name": "Largest short position", "measure": "position_short", "max": 0.05},
    {"id": "sector-net", "name": "Net exposure to one sector", "measure": "sector_net", "max": 0.30},
    {"id": "gross", "name": "Gross exposure", "measure": "gross", "max": 2.00},
    {"id": "net", "name": "Net exposure", "measure": "net", "max": 0.60, "min": -0.10},
    {"id": "var", "name": "One-day 95% value at risk", "measure": "var95", "max": 0.02},
    {"id": "liquidity", "name": "Days to sell the slowest position", "measure": "days_to_liquidate", "max": 2.0},
]


@dataclass(frozen=True)
class Holding:
    ticker: str
    name: str
    sector: str
    industry: str
    weight: float  # signed share of NAV the position should have at the last close


@dataclass(frozen=True)
class Note:
    ticker: str
    conviction: str
    thesis: str
    watch: str


def iso(day: date) -> str:
    return day.isoformat()


def _write_csv(path: Path, header: list[str], rows: list[list]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def _write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def _lots(quantity: float) -> int:
    return int(round(quantity / ROUND_LOT)) * ROUND_LOT


def _trade_plan(
    rng: random.Random, holding: Holding, target: int, days: list[str], as_of: str
) -> list[tuple[str, int]]:
    """Dated changes of the position, ending at `target` shares. The first one opens it."""
    year_start = f"{as_of[:4]}-01-01"
    usable = days[:-3] or days
    before = [d for d in usable if d < year_start]
    inside = [d for d in usable if d >= year_start]
    # Most of the book was there when the year began; the rest was opened during it.
    if before and (rng.random() < 0.8 or not inside):
        opened = rng.choice(before[-60:])
    else:
        opened = rng.choice(inside[: max(1, len(inside) * 3 // 4)])
    later = [d for d in usable if d > opened]
    steps = sorted(rng.sample(later, min(len(later), rng.randint(1, 3))))
    sizes = [_lots(target * rng.uniform(0.55, 1.2)) or target for _ in steps] + [target]
    plan, held = [], 0
    for day, size in zip([opened, *steps], sizes):
        if size != held:
            plan.append((day, size - held))
            held = size
    return plan


def _returns(closes: list[float]) -> list[float]:
    return [b / a - 1 for a, b in zip(closes, closes[1:])]


def _std(values: list[float]) -> float:
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))


def _max_drawdown(closes: list[float]) -> float:
    peak, worst = closes[0], 0.0
    for close in closes:
        peak = max(peak, close)
        worst = min(worst, close / peak - 1)
    return worst


def _change(closes: list[float], back: int) -> float:
    return closes[-1] / closes[max(0, len(closes) - 1 - back)] - 1


def _risk_row(
    ticker: str,
    quantity: int,
    series: dict[str, tuple[float, int]],
    bench: dict[str, tuple[float, int]],
    days: list[str],
) -> list:
    window = [d for d in days if d in series and d in bench][-(TRADING_YEAR + 1) :]
    closes = [series[d][0] for d in window]
    own = _returns(closes)
    market = _returns([bench[d][0] for d in window])
    mean_own = sum(own) / len(own)
    mean_market = sum(market) / len(market)
    covariance = sum((a - mean_own) * (b - mean_market) for a, b in zip(own, market)) / (len(own) - 1)
    beta = covariance / _std(market) ** 2
    # The loss tail of the position: a short loses when the price rises.
    side = 1 if quantity >= 0 else -1
    var_share = -percentile([side * r for r in own], 0.05)
    volumes = [series[d][1] for d in window[-20:]]
    adv = sum(volumes) / len(volumes)
    value = abs(quantity) * closes[-1]
    year_start = [d for d in days if d < f"{days[-1][:4]}-01-01" and d in series]
    ytd_base = series[year_start[-1]][0] if year_start else closes[0]
    return [
        ticker,
        round(_std(own) * math.sqrt(TRADING_YEAR), 4),
        round(beta, 2),
        round(var_share, 4),
        round(var_share * value),
        round(_max_drawdown(closes), 4),
        round(_change(closes, 21), 4),
        round(_change(closes, 63), 4),
        round(closes[-1] / ytd_base - 1, 4),
        round(adv),
        round(abs(quantity) / (0.2 * adv), 3),
    ]


def build(
    out: Path,
    *,
    seed: int,
    kind: str,
    as_of: str,
    last_close: str,
    sources: list[dict],
    holdings: list[Holding],
    benchmark: str,
    prices: dict[str, list[tuple[str, float, int]]],
    earnings: list[dict],
    news: list[dict],
    filings: list[dict],
    fx: list[dict],
    notes: list[Note],
    currencies: tuple[str, ...] = ("EUR", "GBP", "JPY", "CHF"),
) -> None:
    """Writes the whole pack to `out`, replacing what a pack had there before.

    `prices[ticker]` is a list of (date, close, volume) in date order, the benchmark's included.
    `filings` carry their text under "text"; it is written to its own file.
    """
    rng = random.Random(seed)
    out = Path(out)
    series = {t: {d: (close, volume) for d, close, volume in rows} for t, rows in prices.items()}
    days = [d for d, _, _ in prices[benchmark] if d <= last_close]
    if days[-1] != last_close:
        raise ValueError(f"The benchmark has no price on the last close {last_close}")
    for holding in holdings:
        missing = [d for d in days if d not in series[holding.ticker]]
        if missing:
            raise ValueError(f"{holding.ticker} has no price on {len(missing)} days, first {missing[0]}")

    trades: list[list] = []
    held: dict[str, dict[str, int]] = {}
    positions: list[list] = []
    for holding in sorted(holdings, key=lambda h: h.ticker):
        ticker = holding.ticker
        target = _lots(holding.weight * NAV_AT_CLOSE / series[ticker][last_close][0])
        if not target:
            raise ValueError(f"{ticker}: a weight of {holding.weight} is less than one round lot")
        plan = _trade_plan(rng, holding, target, days, as_of)
        quantity, average = 0, 0.0
        for day, change in plan:
            price = series[ticker][day][0]
            opening = quantity == 0 or (change > 0) == (quantity > 0)
            if opening:
                average = (abs(quantity) * average + abs(change) * price) / (abs(quantity) + abs(change))
            if change > 0:
                action = "buy" if holding.weight > 0 else "cover"
            else:
                action = "sell" if holding.weight > 0 else "short"
            trades.append([day, ticker, action, abs(change), round(price, 2)])
            quantity += change
        by_day, changes, running = {}, dict(plan), 0
        for day in days:
            running += changes.get(day, 0)
            by_day[day] = running
        held[ticker] = by_day
        positions.append([ticker, quantity, round(average, 4), plan[0][0]])
    trades.sort(key=lambda t: (t[0], t[1]))
    trades = [[f"T{number:04d}", *trade] for number, trade in enumerate(trades, 1)]

    year_start = f"{as_of[:4]}-01-01"
    pnl: list[list] = []
    daily: dict[str, float] = {}
    for previous, day in zip(days, days[1:]):
        if day < year_start:
            continue
        daily[day] = 0.0
        for ticker in sorted(held):
            quantity = held[ticker][previous]
            if quantity:
                amount = round(quantity * (series[ticker][day][0] - series[ticker][previous][0]), 2)
                pnl.append([day, ticker, amount])
                daily[day] += amount
    nav_rows, nav = [], float(NAV_AT_CLOSE)
    for day in sorted(daily, reverse=True):
        nav_rows.append([day, round(nav, 2), round(daily[day], 2)])
        nav -= daily[day]
    nav_rows.reverse()

    bench = series[benchmark]
    quantities = {row[0]: row[1] for row in positions}
    risk = [_risk_row(t, quantities[t], series[t], bench, days) for t in sorted(quantities)]

    if out.exists() and (out / "meta.json").exists():
        shutil.rmtree(out)
    (out / "filings").mkdir(parents=True, exist_ok=True)

    _write_json(
        out / "meta.json",
        {
            "format": 1,
            "fund": FUND,
            "kind": kind,
            "as_of": as_of,
            "last_close": last_close,
            "currency": CURRENCY,
            "benchmark": benchmark,
            "sources": sources,
            "positions_note": f"{FUND} is a made-up fund. Its positions, trades, limits and analyst notes are invented.",
        },
    )
    _write_csv(
        out / "securities.csv",
        ["ticker", "name", "sector", "industry", "currency"],
        [[h.ticker, h.name, h.sector, h.industry, CURRENCY] for h in sorted(holdings, key=lambda h: h.ticker)],
    )
    _write_csv(
        out / "prices.csv",
        ["date", "ticker", "close", "volume"],
        [
            [d, ticker, round(series[ticker][d][0], 2), int(series[ticker][d][1])]
            for d in days
            for ticker in sorted([*quantities, benchmark])
        ],
    )
    _write_csv(out / "trades.csv", ["id", "date", "ticker", "action", "quantity", "price"], trades)
    _write_csv(out / "positions.csv", ["ticker", "quantity", "average_price", "opened"], positions)
    _write_csv(out / "pnl.csv", ["date", "ticker", "pnl"], pnl)
    _write_csv(out / "nav.csv", ["date", "nav", "pnl"], nav_rows)
    _write_csv(
        out / "risk.csv",
        [
            "ticker", "volatility_1y", "beta_1y", "var95_1d", "var95_1d_value", "max_drawdown_1y",
            "return_1m", "return_3m", "return_ytd", "average_volume_20d", "days_to_liquidate",
        ],
        risk,
    )
    _write_csv(
        out / "earnings.csv",
        ["date", "ticker", "when", "status", "source_url"],
        [[e["date"], e["ticker"], e["when"], e["status"], e.get("source_url", "")] for e in
         sorted(earnings, key=lambda e: (e["date"], e["ticker"]))],
    )
    _write_json(out / "news.json", sorted(news, key=lambda n: (n["date"], n["time"], n["ticker"]), reverse=True))

    index = []
    for filing in sorted(filings, key=lambda f: (f["filed"], f["ticker"]), reverse=True):
        name = f"{filing['id']}.md"
        (out / "filings" / name).write_text(filing["text"].rstrip() + "\n", encoding="utf-8")
        index.append([filing["id"], filing["ticker"], filing["form"], filing["filed"], filing["title"], name, filing.get("url", "")])
    _write_csv(out / "filings" / "index.csv", ["id", "ticker", "form", "filed", "title", "file", "url"], index)

    _write_csv(
        out / "fx.csv",
        ["date", *currencies],
        [[row["date"], *[row[c] for c in currencies]] for row in fx],
    )
    _write_json(out / "limits.json", LIMITS)

    note_day = date.fromisoformat(last_close)
    note_rows = []
    for note in sorted(notes, key=lambda n: n.ticker):
        if note.ticker not in quantities:
            continue
        written = note_day - timedelta(days=rng.randint(0, 12))
        while written.weekday() >= 5:
            written -= timedelta(days=1)
        note_rows.append(
            {
                "ticker": note.ticker,
                "date": iso(written),
                "conviction": note.conviction,
                "position": "long" if quantities[note.ticker] > 0 else "short",
                "thesis": note.thesis,
                "watch": note.watch,
            }
        )
    _write_json(out / "notes.json", note_rows)
