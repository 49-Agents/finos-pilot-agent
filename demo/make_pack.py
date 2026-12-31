"""Writes a pack in which everything is made up: `python3 make_pack.py --seed 49 --out DIR`.

The same files in the same layout as the pack of real public data, so the backend cannot tell them
apart. The companies, tickers, prices, news and filings are all invented. `--tiny` writes a pack of
four names, which the tests use to show that swapping the pack needs no change in the code.
"""

from __future__ import annotations

import argparse
import random
from datetime import date, timedelta
from pathlib import Path

from fundbuild import Holding, Note, build

HERE = Path(__file__).resolve().parent
BENCHMARK = "MKTX"
HISTORY_DAYS = 330

# Ticker, invented company, sector, industry, weight (negative is a short position).
COMPANIES = [
    ("QORV", "Quorvant Systems", "Information Technology", "Software", 0.086),
    ("LUMQ", "Lumaquill Devices", "Information Technology", "Semiconductors", 0.074),
    ("PAXL", "Paxilon Computing", "Information Technology", "Computers", 0.062),
    ("TRVX", "Trivex Micro", "Information Technology", "Semiconductors", 0.050),
    ("HEXR", "Hexarine Logic", "Information Technology", "Semiconductors", 0.034),
    ("NODA", "Nodaline", "Information Technology", "Semiconductors", 0.024),
    ("VELQ", "Velaquin Software", "Information Technology", "Software", 0.021),
    ("GRMX", "Grimoux Foundry", "Information Technology", "Semiconductors", -0.040),
    ("SAVQ", "Savoquent", "Communication Services", "Internet services", 0.068),
    ("MERQ", "Meriqo Social", "Communication Services", "Internet services", 0.056),
    ("STLQ", "Stellaquay Media", "Communication Services", "Entertainment", 0.026),
    ("BRDX", "Bardex Studios", "Communication Services", "Entertainment", -0.044),
    ("ORLQ", "Orliqa Marketplaces", "Consumer Discretionary", "Online retail", 0.064),
    ("VOLQ", "Voltaquin Motors", "Consumer Discretionary", "Automobiles", -0.046),
    ("KESX", "Kestrix Footwear", "Consumer Discretionary", "Clothing", -0.043),
    ("BRWQ", "Brewquist", "Consumer Discretionary", "Restaurants", -0.039),
    ("HOMX", "Homexa Brands", "Consumer Staples", "Household products", 0.024),
    ("WHLQ", "Wholequay", "Consumer Staples", "Retail", 0.031),
    ("FZZQ", "Fizzaro Drinks", "Consumer Staples", "Beverages", -0.042),
    ("CURX", "Curavex", "Health Care", "Pharmaceuticals", 0.048),
    ("MEDQ", "Medaquin Health", "Health Care", "Health insurance", 0.028),
    ("BIOQ", "Biquora", "Health Care", "Pharmaceuticals", 0.022),
    ("PHRX", "Pharaxis Labs", "Health Care", "Pharmaceuticals", -0.041),
    ("BNKQ", "Banquora", "Financials", "Banks", 0.052),
    ("PYXQ", "Payxen Networks", "Financials", "Payments", 0.039),
    ("CRDX", "Cardoquin", "Financials", "Payments", 0.030),
    ("GLDQ", "Galdoway Partners", "Financials", "Investment banks", 0.025),
    ("PTRQ", "Petraquay Energy", "Energy", "Oil and gas", 0.030),
    ("DRLX", "Drillaxis", "Energy", "Oil and gas", 0.022),
    ("MCHQ", "Machaquin Works", "Industrials", "Machinery", 0.030),
    ("PRCQ", "Parcelquin", "Industrials", "Freight and parcels", -0.045),
    ("AERQ", "Aeroquist", "Industrials", "Aerospace", -0.047),
    ("GASQ", "Gasoquay", "Materials", "Industrial gases", 0.024),
    ("GRDQ", "Gridaquin Power", "Utilities", "Electric utilities", -0.046),
    ("LOGQ", "Logaquin Property", "Real Estate", "Warehouses", 0.021),
]
TINY = [("QORV", 0.092), ("SAVQ", 0.041), ("VOLQ", -0.046), ("GRDQ", -0.033)]

EVENTS = [
    ("{name} declares quarterly dividend", "The board of {name} declared a quarterly dividend, payable next month to shareholders of record."),
    ("{name} appoints new chief financial officer", "{name} named a new chief financial officer, who takes up the role at the start of next quarter."),
    ("{name} announces multi-year supply agreement", "{name} signed a multi-year supply agreement. Financial terms were not disclosed."),
    ("{name} adds a director to its board", "{name} elected a new independent director to its board."),
    ("{name} prices offering of senior notes", "{name} priced an offering of senior notes and said the proceeds are for general corporate purposes."),
    ("{name} to present at investor conference", "Management of {name} will present at an investor conference and will take questions."),
]
TOPICS = ["pricing", "demand", "margins", "capital spending", "order book", "costs"]


def _weekdays(start: date, end: date) -> list[date]:
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    return [d for d in days if d.weekday() < 5]


def _walk(rng: random.Random, days: list[date], start: float, market: list[float], beta: float, own: float):
    price, rows, base = start, [], rng.lognormvariate(15.2, 0.7)
    for day, move in zip(days, market):
        price *= max(0.5, 1 + beta * move + rng.gauss(0.0002, own))
        rows.append((day.isoformat(), round(price, 2), int(base * rng.lognormvariate(0, 0.25))))
    return rows


def _reporting_day(rng: random.Random, as_of: date, at: int) -> date:
    """The first sixteen companies report in the as-of week; the others over the two months after."""
    offset = rng.randint(1, 4) if at < 16 else rng.randint(7, 55)
    day = as_of + timedelta(days=offset)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def make(out: Path, *, seed: int = 49, as_of: str = "2026-10-26", tiny: bool = False) -> None:
    rng = random.Random(seed)
    today = date.fromisoformat(as_of)
    if today.weekday() >= 5:
        raise ValueError("The as-of date must be a weekday")
    last_close = today - timedelta(days=3 if today.weekday() == 0 else 1)
    days = _weekdays(last_close - timedelta(days=int(HISTORY_DAYS * 1.45)), last_close)[-HISTORY_DAYS:]

    companies = COMPANIES
    if tiny:
        wanted = dict(TINY)
        companies = [(t, n, s, i, wanted[t]) for t, n, s, i, _ in COMPANIES if t in wanted]
    holdings = [Holding(*company) for company in companies]

    market = [rng.gauss(0.0004, 0.008) for _ in days]
    prices = {BENCHMARK: _walk(rng, days, 500.0, market, 1.0, 0.0005)}
    for holding in holdings:
        prices[holding.ticker] = _walk(
            rng, days, rng.uniform(30, 600), market, rng.uniform(0.4, 1.8), rng.uniform(0.008, 0.028)
        )

    order = list(range(len(holdings)))
    rng.shuffle(order)
    earnings, news, filings = [], [], []
    for holding, at in zip(holdings, order):
        upcoming = _reporting_day(rng, today, at % 4 if tiny and at < 2 else at + (16 if tiny else 0))
        previous = upcoming - timedelta(days=91)
        while previous.weekday() >= 5 or previous >= today:
            previous -= timedelta(days=1)
        clock = rng.choice(["before open", "after close"])
        for day, status in ((previous, "reported"), (upcoming, "scheduled")):
            earnings.append({"date": day.isoformat(), "ticker": holding.ticker, "when": clock, "status": status})

        revenue, growth = rng.uniform(1.5, 60), rng.uniform(-6, 24)
        direction = "up" if growth >= 0 else "down"
        title = f"{holding.name} reports quarterly revenue of ${revenue:.1f} billion"
        summary = (
            f"{holding.name} reported revenue of ${revenue:.1f} billion for the quarter, {direction} "
            f"{abs(growth):.0f}% from a year earlier. Management pointed to {rng.choice(TOPICS)} as the main "
            f"driver and {rng.choice(TOPICS)} as the main risk for the coming quarter."
        )
        filings.append(
            {
                "id": f"{holding.ticker}-{previous.isoformat()}",
                "ticker": holding.ticker,
                "form": "Results release (made up)",
                "filed": previous.isoformat(),
                "title": title,
                "text": f"This document is invented.\n\n{summary}\n\n"
                f"## Outlook\n\nThe company expects {rng.choice(TOPICS)} to stay the focus next quarter.\n",
            }
        )
        for _ in range(rng.randint(1, 2)):
            day = today - timedelta(days=rng.randint(1, 60))
            while day.weekday() >= 5:
                day -= timedelta(days=1)
            title_form, body_form = rng.choice(EVENTS)
            body = body_form.format(name=holding.name)
            news.append(
                {
                    "date": day.isoformat(),
                    "time": f"{rng.randint(6, 17):02d}:{rng.choice([0, 15, 30, 45]):02d}",
                    "ticker": holding.ticker,
                    "title": title_form.format(name=holding.name),
                    "excerpt": body,
                    "body": body,
                    "url": "",
                    "source": "Invented newswire",
                }
            )

    rates = {"EUR": 0.86, "GBP": 0.75, "JPY": 152.0, "CHF": 0.80}
    fx = []
    for day in days:
        rates = {c: v * (1 + rng.gauss(0, 0.003)) for c, v in rates.items()}
        fx.append({"date": day.isoformat(), **{c: round(v, 4) for c, v in rates.items()}})

    notes = [
        Note(
            h.ticker,
            rng.choice(["High", "Medium", "Low"]),
            f"{'We own' if h.weight > 0 else 'We are short'} {h.name} on our view of its {rng.choice(TOPICS)}.",
            f"{rng.choice(TOPICS).capitalize()} and {rng.choice(TOPICS)} in the next report.",
        )
        for h in holdings
    ]
    build(
        out,
        seed=seed,
        kind="made up" + (", tiny test pack" if tiny else ""),
        as_of=today.isoformat(),
        last_close=last_close.isoformat(),
        sources=[{"what": "Everything in this pack", "name": "Invented by make_pack.py", "url": "", "fetched": ""}],
        holdings=holdings,
        benchmark=BENCHMARK,
        prices=prices,
        earnings=earnings,
        news=news,
        filings=filings,
        fx=fx,
        notes=notes,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seed", type=int, default=49)
    parser.add_argument("--as-of", default="2026-10-26", help="the pack's today, a weekday")
    parser.add_argument("--out", default=HERE / "packs" / "invented", type=Path)
    parser.add_argument("--tiny", action="store_true", help="four names only")
    args = parser.parse_args()
    make(args.out, seed=args.seed, as_of=args.as_of, tiny=args.tiny)
    print(f"pack written to {args.out}")


if __name__ == "__main__":
    main()
