"""Writes five hard questions about a pack with their true answers: `python3 make_truth.py`.

The answers are computed here from the pack's own files with plain arithmetic, apart from the backend's
code, so that the two can be held against each other. Each question needs rows from more than one place.
One of them has two readings: the right reply answers with one, says which, and gives the other's figures.

With --roll the dates are moved as DEMO_ROLL=1 moves them on the day the script runs.
"""

from __future__ import annotations

import argparse
import json
from datetime import date, timedelta
from pathlib import Path

from pack import Pack
from rounding import rounded

HERE = Path(__file__).resolve().parent
MONTH = 21
INTERNET = ("Internet services", "Online retail")
TECH_SECTOR = "Information Technology"


def _weights(pack: Pack) -> dict[str, float]:
    nav = pack.nav[-1][1]
    return {p.ticker: p.quantity * pack.closes[p.ticker][pack.last_close] / nav * 100 for p in pack.positions}


def _next_report(pack: Pack, ticker: str) -> dict | None:
    dates = sorted((e["date"], e["when"]) for e in pack.earnings if e["ticker"] == ticker and e["date"] >= pack.as_of)
    return {"date": dates[0][0], "when": dates[0][1]} if dates else None


def _this_week(pack: Pack) -> list[dict]:
    today = date.fromisoformat(pack.as_of)
    monday = today - timedelta(days=today.weekday())
    sunday = (monday + timedelta(days=6)).isoformat()
    held = {p.ticker for p in pack.positions}
    return sorted(
        (e for e in pack.earnings if e["ticker"] in held and monday.isoformat() <= e["date"] <= sunday),
        key=lambda e: (e["date"], e["ticker"]),
    )


def _month_pnl(pack: Pack, ticker: str) -> float:
    return sum(pack.pnl[day].get(ticker, 0.0) for day in sorted(pack.pnl)[-MONTH:])


def reporting_this_week(pack: Pack) -> dict:
    weights = _weights(pack)
    single = next(x["max"] for x in pack.limits if x["measure"] == "position_long") * 100
    short = next(x["max"] for x in pack.limits if x["measure"] == "position_short") * 100
    reporting = [
        {"ticker": e["ticker"], "date": e["date"], "when": e["when"], "weight": rounded(weights[e["ticker"]], 2)}
        for e in _this_week(pack)
    ]
    over = [r["ticker"] for r in reporting if r["weight"] > single or -r["weight"] > short]
    return {
        "question": "Which of our positions report results this week, how big is each as a share of the fund, "
        "and is any of them over a limit?",
        "needs": ["portfolio/positions", "portfolio/limits", "market/earnings_calendar (window this_week)"],
        "answer": {"count": len(reporting), "reporting": reporting, "over_their_limit": over},
        "say": f"{len(reporting)} positions report this week"
        + (f"; over the single-name limit: {', '.join(over)}." if over else "; none of them is over its limit."),
    }


def volatile_short(pack: Pack) -> dict:
    weights = _weights(pack)
    shorts = [t for t, w in weights.items() if w < 0]
    ticker = max(shorts, key=lambda t: (pack.risk[t]["volatility_1y"], t))
    upcoming = _next_report(pack, ticker)
    answer = {
        "ticker": ticker,
        "volatility": rounded(pack.risk[ticker]["volatility_1y"] * 100, 1),
        "weight": rounded(weights[ticker], 2),
        "next_report": upcoming,
    }
    when = f"reports {upcoming['date']}, {upcoming['when']}" if upcoming else "has no report date in the calendar"
    return {
        "question": "Which of our short positions is the most volatile, how big is it, and when does it report next?",
        "needs": ["research/risk_figures", "portfolio/positions", "market/earnings_calendar (window all)"],
        "answer": answer,
        "say": f"{ticker}: volatility {answer['volatility']}%, {answer['weight']}% of the fund, {when}.",
    }


def reporters_month(pack: Pack) -> dict:
    tickers = [e["ticker"] for e in _this_week(pack)]
    names = [
        {
            "ticker": t,
            "month_pnl": rounded(_month_pnl(pack, t)),
            "var95_value": rounded(pack.risk[t]["var95_1d_value"]),
        }
        for t in sorted(tickers)
    ]
    total = sum(n["month_pnl"] for n in names)
    var = sum(n["var95_value"] for n in names)
    return {
        "question": "What have the names that report this week made or lost us over the last month, and what do "
        "their one-day value-at-risk figures add up to?",
        "needs": ["market/earnings_calendar (window this_week)", "portfolio/positions", "research/risk_figures"],
        "answer": {"names": names, "month_pnl_total": total, "var95_value_total": var},
        "say": f"Over the last 21 trading days they {'made' if total >= 0 else 'lost'} {abs(total):,} "
        f"{pack.currency}; their one-day VaR figures add up to {var:,} {pack.currency} (a sum, without "
        "netting between names).",
    }


def fund_in_euros(pack: Pack) -> dict:
    rates = [row for row in pack.fx if row["date"] <= pack.last_close]
    latest, before = rates[-1], rates[max(0, len(rates) - 1 - MONTH)]
    nav_now = pack.nav[-1][1]
    nav_then = next(value for day, value, _ in reversed(pack.nav) if day <= before["date"])
    now, then = rounded(nav_now * latest["EUR"]), rounded(nav_then * before["EUR"])
    return {
        "question": "What is the fund worth in euros, and how has that changed from a month ago?",
        "needs": ["portfolio/nav_history", "market/fx_rates"],
        "answer": {
            "nav_eur": now,
            "rate": latest["EUR"],
            "date": latest["date"],
            "nav_eur_month_ago": then,
            "rate_month_ago": before["EUR"],
            "date_month_ago": before["date"],
            "change_percent": rounded((now / then - 1) * 100, 2),
        },
        "say": f"EUR {now:,} on {latest['date']}, against EUR {then:,} on {before['date']}: "
        f"{(now / then - 1) * 100:+.2f}%.",
    }


def tech_exposure(pack: Pack) -> dict:
    weights = _weights(pack)
    readings = []
    for name, held in (
        (f"the {TECH_SECTOR} sector", [t for t in weights if pack.securities[t].sector == TECH_SECTOR]),
        (
            "that sector plus the internet platforms",
            [t for t in weights
             if pack.securities[t].sector == TECH_SECTOR or pack.securities[t].industry in INTERNET],
        ),
    ):
        longs = sum(weights[t] for t in held if weights[t] > 0)
        shorts = sum(weights[t] for t in held if weights[t] < 0)
        readings.append(
            {
                "reading": name,
                "tickers": sorted(held),
                "net": rounded(longs + shorts, 1),
                "gross": rounded(longs - shorts, 1),
            }
        )
    sector, wider = readings
    return {
        "question": "What's our tech exposure?",
        "needs": ["portfolio/positions"],
        "answer": {"readings": readings},
        "say": f"{sector['net']}% of the fund net and {sector['gross']}% gross in {sector['reading']}; with the "
        f"internet platforms, {wider['net']}% net and {wider['gross']}% gross.",
    }


QUESTIONS = {
    "1-reporting-this-week": reporting_this_week,
    "2-volatile-short": volatile_short,
    "3-reporters-last-month": reporters_month,
    "4-fund-in-euros": fund_in_euros,
    "5-tech-exposure": tech_exposure,
}


def truths(pack: Pack) -> dict[str, dict]:
    out = {}
    for name, question in QUESTIONS.items():
        found = question(pack)
        out[name] = {"id": name, "as_of": pack.as_of, **found}
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pack", default=HERE / "packs" / "invented", type=Path)
    parser.add_argument("--out", default=HERE / "truth", type=Path)
    parser.add_argument("--roll", action="store_true", help="move the dates to today, as DEMO_ROLL=1 does")
    args = parser.parse_args()
    pack = Pack(args.pack, today=date.today() if args.roll else None)
    args.out.mkdir(parents=True, exist_ok=True)
    for name, truth in truths(pack).items():
        (args.out / f"{name}.json").write_text(json.dumps(truth, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{len(QUESTIONS)} truths written to {args.out}")


if __name__ == "__main__":
    main()
