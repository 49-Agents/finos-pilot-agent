"""What more than one source shows: the reporting calendar, the news feed and the ticker dropdowns."""

from __future__ import annotations

from datetime import date, timedelta

from kit import BadRequest, choose, column, dropdown, table
from pack import Pack
from render import day

ALL = "all"
HISTORY = {"1m": 21, "3m": 63, "6m": 126, "1y": 252}
WINDOWS = [
    ("this_week", "This week"),
    ("next_week", "Next week"),
    ("next_30_days", "Next 30 days"),
    ("last_30_days", "Last 30 days"),
    ("all", "All dates"),
]


def as_of_note(pack: Pack) -> str:
    return f"As of {day(pack.as_of)}; prices at the close of {day(pack.last_close)}."


def ticker_options(pack: Pack, *, with_all: bool = False, extra: tuple[str, ...] = ()) -> list[dict]:
    held = sorted([*(p.ticker for p in pack.positions), *extra])
    options = [
        {"label": f"{t} · {pack.securities[t].name}" if t in pack.securities else f"{t} · benchmark", "value": t}
        for t in held
    ]
    return ([{"label": "All companies", "value": ALL}] if with_all else []) + options


def chosen_ticker(pack: Pack, query: dict, default: str, *, allow_all: bool = False, extra: tuple[str, ...] = ()) -> str:
    value = (query.get("ticker") or default).strip()
    if allow_all and value.lower() == ALL:
        return ALL
    value = value.upper()
    if value in extra or any(p.ticker == value for p in pack.positions):
        return value
    raise BadRequest(f"No company with the ticker {value} here. Pick one from the Ticker list.")


def window_param(default: str = "next_30_days") -> dict:
    return dropdown("window", "Dates", "Which reporting dates to list", default, WINDOWS)


def calendar_table() -> dict:
    return table(
        column("date", "Date", "date"),
        column("ticker", "Ticker"),
        column("when", "Time of day", keep=True),
        column("company", "Company", keep=True),
        column("day", "Day"),
        sort="date",
        direction="asc",
    )


def calendar_rows(pack: Pack, query: dict) -> list[dict]:
    window = choose(query, "window", [value for value, _ in WINDOWS], "next_30_days")
    today = date.fromisoformat(pack.as_of)
    monday = today - timedelta(days=today.weekday())
    first, last = {
        "this_week": (monday, monday + timedelta(days=6)),
        "next_week": (monday + timedelta(days=7), monday + timedelta(days=13)),
        "next_30_days": (today, today + timedelta(days=30)),
        "last_30_days": (today - timedelta(days=30), today - timedelta(days=1)),
        "all": (date.min, date.max),
    }[window]
    return [
        {
            "date": e["date"],
            "day": date.fromisoformat(e["date"]).strftime("%a"),
            "ticker": e["ticker"],
            "company": pack.securities[e["ticker"]].name,
            "when": e["when"],
            "status": e["status"],
        }
        for e in sorted(pack.earnings, key=lambda e: (e["date"], e["ticker"]))
        if first <= date.fromisoformat(e["date"]) <= last
    ]


def news_items(pack: Pack, ticker: str) -> list[dict]:
    items = []
    for item in pack.news:
        if ticker not in (ALL, item["ticker"]):
            continue
        body = item["body"]
        if item.get("url"):
            body += f"\n\n[Read the source document]({item['url']})"
        items.append(
            {
                "title": f"{item['ticker']} · {item['title']}",
                "date": f"{item['date']}T{item['time']}:00",
                "author": item["source"],
                "excerpt": item["excerpt"],
                "body": body,
            }
        )
    return items


def recent_days(pack: Pack, count: int) -> list[str]:
    """The last `count` trading days up to the last close, and the one before them as the starting point."""
    return [d for d in pack.days if d <= pack.last_close][-(count + 1) :]
