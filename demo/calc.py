"""The figures the fund's systems derive from the pack. Weights and returns are percent: 8.3 means 8.3%."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from rounding import rounded

if TYPE_CHECKING:
    from pack import Pack

MONTH = 21  # trading days
QUARTER = 63
YEAR = 252
NEAR = 0.9  # a limit is "near" from this share of it


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    at = share * (len(ordered) - 1)
    low, high = math.floor(at), math.ceil(at)
    return ordered[low] + (ordered[high] - ordered[low]) * (at - low)


def change(pack: Pack, ticker: str, back: int) -> float:
    """The price change in percent over `back` trading days up to the last close."""
    closes = pack.closes[ticker]
    days = [d for d in pack.days if d in closes and d <= pack.last_close]
    return (closes[days[-1]] / closes[days[max(0, len(days) - 1 - back)]] - 1) * 100


def nav(pack: Pack) -> float:
    return pack.nav[-1][1]


def pnl_of(pack: Pack, ticker: str, days: int | None = None) -> float:
    """The profit and loss of one name over the last `days` trading days, or the whole year so far."""
    dates = sorted(pack.pnl)
    return sum(pack.pnl[d].get(ticker, 0.0) for d in (dates if days is None else dates[-days:]))


def book(pack: Pack) -> list[dict]:
    """One row for each position, the largest first."""
    fund = nav(pack)
    rows = []
    for position in pack.positions:
        security = pack.securities[position.ticker]
        price = pack.closes[position.ticker][pack.last_close]
        value = position.quantity * price
        rows.append(
            {
                "ticker": position.ticker,
                "company": security.name,
                "sector": security.sector,
                "industry": security.industry,
                "side": "long" if position.quantity > 0 else "short",
                "quantity": position.quantity,
                "price": price,
                "market_value": rounded(value),
                "weight": rounded(value / fund * 100, 2),
                "average_price": rounded(position.average_price, 2),
                "day_pnl": rounded(pnl_of(pack, position.ticker, 1)),
                "month_pnl": rounded(pnl_of(pack, position.ticker, MONTH)),
                "ytd_pnl": rounded(pnl_of(pack, position.ticker)),
                "unrealised_pnl": rounded((price - position.average_price) * position.quantity),
                "opened": position.opened,
            }
        )
    return sorted(rows, key=lambda r: (-abs(r["market_value"]), r["ticker"]))


def _weights(pack: Pack) -> dict[str, float]:
    fund = nav(pack)
    return {p.ticker: p.quantity * pack.closes[p.ticker][pack.last_close] / fund for p in pack.positions}


def sectors(pack: Pack) -> list[dict]:
    """Exposure by sector as percent of the fund, the largest net first. Short exposure is negative."""
    grouped: dict[str, list[float]] = {}
    for ticker, weight in _weights(pack).items():
        grouped.setdefault(pack.securities[ticker].sector, []).append(weight)
    rows = []
    for sector, weights in grouped.items():
        longs = sum(w for w in weights if w > 0) * 100
        shorts = sum(w for w in weights if w < 0) * 100
        rows.append(
            {
                "sector": sector,
                "long": rounded(longs, 2),
                "short": rounded(shorts, 2),
                "net": rounded(longs + shorts, 2),
                "gross": rounded(longs - shorts, 2),
                "names": len(weights),
            }
        )
    return sorted(rows, key=lambda r: (-r["net"], r["sector"]))


def value_at_risk(pack: Pack) -> float:
    """One-day 95% historical value at risk of today's book over the past year, in percent of the fund."""
    weights = _weights(pack)
    days = [d for d in pack.days if d <= pack.last_close][-(YEAR + 1) :]
    returns = [
        sum(w * (pack.closes[t][day] / pack.closes[t][before] - 1) for t, w in weights.items())
        for before, day in zip(days, days[1:])
    ]
    return max(0.0, -percentile(returns, 0.05)) * 100


def _status(current: float, maximum: float, minimum: float | None) -> str:
    if current > maximum or (minimum is not None and current < minimum):
        return "breach"
    if current > maximum * NEAR or (minimum is not None and current < minimum + (maximum - minimum) * (1 - NEAR)):
        return "near"
    return "ok"


def limits(pack: Pack) -> list[dict]:
    """Where the fund stands against each limit. A limit on single names or sectors has one row for
    each that is over it, or else one row for the closest."""
    weights = _weights(pack)
    by_sector = {row["sector"]: abs(row["net"]) for row in sectors(pack)}
    rows = []
    for limit in pack.limits:
        measure = limit["measure"]
        unit, scale = "% of NAV", 100.0
        if measure == "position_long":
            found = [(t, w * 100) for t, w in weights.items() if w > 0]
        elif measure == "position_short":
            found = [(t, -w * 100) for t, w in weights.items() if w < 0]
        elif measure == "sector_net":
            found = list(by_sector.items())
        elif measure == "gross":
            found = [("Whole fund", sum(abs(w) for w in weights.values()) * 100)]
        elif measure == "net":
            found = [("Whole fund", sum(weights.values()) * 100)]
        elif measure == "var95":
            found = [("Whole fund", value_at_risk(pack))]
        elif measure == "days_to_liquidate":
            unit, scale = "days", 1.0
            found = [(t, pack.risk[t]["days_to_liquidate"]) for t in weights if t in pack.risk]
        else:
            continue
        if not found:
            continue
        maximum = limit["max"] * scale
        minimum = limit["min"] * scale if "min" in limit else None
        found.sort(key=lambda item: (-item[1], item[0]))
        over = [item for item in found if _status(item[1], maximum, minimum) == "breach"]
        for holder, current in over or found[:1]:
            rows.append(
                {
                    "limit": limit["name"],
                    "applies_to": holder,
                    "current": rounded(current, 2),
                    "maximum": rounded(maximum, 2),
                    "minimum": None if minimum is None else rounded(minimum, 2),
                    "unit": unit,
                    "used": rounded(current / maximum * 100, 1),
                    "status": _status(current, maximum, minimum),
                }
            )
    return rows


def summary(pack: Pack) -> dict:
    """The fund's headline figures."""
    day, fund, day_pnl = pack.nav[-1]
    first = pack.nav[0]
    start = first[1] - first[2]
    weights = _weights(pack)
    ytd = sum(row[2] for row in pack.nav)
    return {
        "date": day,
        "nav": rounded(fund),
        "day_pnl": rounded(day_pnl),
        "day_return": rounded(day_pnl / (fund - day_pnl) * 100, 2),
        "month_pnl": rounded(sum(row[2] for row in pack.nav[-MONTH:])),
        "ytd_pnl": rounded(ytd),
        "ytd_return": rounded(ytd / start * 100, 2),
        "gross": rounded(sum(abs(w) for w in weights.values()) * 100, 1),
        "net": rounded(sum(weights.values()) * 100, 1),
        "longs": sum(w > 0 for w in weights.values()),
        "shorts": sum(w < 0 for w in weights.values()),
    }
