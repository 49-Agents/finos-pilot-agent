"""Reads a data pack: a folder of plain files with a fixed layout (README.md lists it). Read-only.

With `today` given, every date is moved so that the pack's as-of date is today: by whole weekdays, so
that trading days stay trading days and their order and distances stay as they were.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

FORMAT = 1


class PackError(Exception):
    """The folder is not a pack this backend can read."""


@dataclass(frozen=True)
class Security:
    ticker: str
    name: str
    sector: str
    industry: str
    currency: str


@dataclass(frozen=True)
class Position:
    ticker: str
    quantity: int  # negative for a short position
    average_price: float
    opened: str


def weekday_on_or_before(day: date) -> date:
    return day - timedelta(days=max(0, day.weekday() - 4))


def add_weekdays(day: date, count: int) -> date:
    """`count` weekdays after `day` (before it, when negative). `day` must be a weekday."""
    weeks, rest = divmod(count, 5)
    day += timedelta(weeks=weeks)
    while rest:
        day += timedelta(days=1)
        if day.weekday() < 5:
            rest -= 1
    return day


def weekdays_between(start: date, end: date) -> int:
    """How many weekdays lie after `start` up to `end`, both weekdays; negative when `end` is earlier."""
    if end < start:
        return -weekdays_between(end, start)
    weeks = (end - start).days // 7
    count, day = weeks * 5, start + timedelta(weeks=weeks)
    while day < end:
        day += timedelta(days=1)
        count += day.weekday() < 5
    return count


class Pack:
    def __init__(self, root: Path, *, today: date | None = None) -> None:
        self.root = Path(root)
        meta = self._json("meta.json")
        if meta.get("format") != FORMAT:
            raise PackError(f"{self.root}: pack format {meta.get('format')!r}, this backend reads {FORMAT}")

        self._offset = 0
        if today is not None:
            as_of = weekday_on_or_before(date.fromisoformat(meta["as_of"]))
            self._offset = weekdays_between(as_of, weekday_on_or_before(today))
        self.rolled = bool(self._offset)
        self.original_as_of: str = meta["as_of"]

        self.fund: str = meta["fund"]
        self.kind: str = meta.get("kind", "")
        self.currency: str = meta["currency"]
        self.benchmark: str = meta["benchmark"]
        self.sources: list[dict] = meta.get("sources", [])
        self.as_of = self._date(meta["as_of"])
        self.last_close = self._date(meta["last_close"])

        self.securities = {r["ticker"]: Security(**r) for r in self._csv("securities.csv")}

        self.closes: dict[str, dict[str, float]] = {}
        self.volumes: dict[str, dict[str, int]] = {}
        for row in self._csv("prices.csv"):
            day = self._date(row["date"])
            self.closes.setdefault(row["ticker"], {})[day] = float(row["close"])
            self.volumes.setdefault(row["ticker"], {})[day] = int(row["volume"])
        if self.benchmark not in self.closes:
            raise PackError(f"{self.root}: no prices for the benchmark {self.benchmark}")
        self.days = sorted(self.closes[self.benchmark])

        self.positions = [
            Position(r["ticker"], int(r["quantity"]), float(r["average_price"]), self._date(r["opened"]))
            for r in self._csv("positions.csv")
        ]
        for position in self.positions:
            if position.ticker not in self.securities or position.ticker not in self.closes:
                raise PackError(f"{self.root}: no security or prices for the position in {position.ticker}")

        self.trades = [
            {**r, "date": self._date(r["date"]), "quantity": int(r["quantity"]), "price": float(r["price"])}
            for r in self._csv("trades.csv")
        ]

        # pnl.csv holds the year to date, one row for each day and held name.
        self.pnl: dict[str, dict[str, float]] = {}
        for row in self._csv("pnl.csv"):
            self.pnl.setdefault(self._date(row["date"]), {})[row["ticker"]] = float(row["pnl"])
        self.nav = [(self._date(r["date"]), float(r["nav"]), float(r["pnl"])) for r in self._csv("nav.csv")]
        if not self.nav:
            raise PackError(f"{self.root}: nav.csv is empty")

        self.risk = {
            r["ticker"]: {k: float(v) for k, v in r.items() if k != "ticker"} for r in self._csv("risk.csv")
        }
        self.earnings = [{**r, "date": self._date(r["date"])} for r in self._csv("earnings.csv")]
        self.news = [{**n, "date": self._date(n["date"])} for n in self._json("news.json")]
        self.filings = [{**r, "filed": self._date(r["filed"])} for r in self._csv("filings/index.csv")]
        self.fx = [
            {"date": self._date(r.pop("date")), **{c: float(v) for c, v in r.items()}} for r in self._csv("fx.csv")
        ]
        self.limits: list[dict] = self._json("limits.json")
        self.notes = [{**n, "date": self._date(n["date"])} for n in self._json("notes.json")]

    def filing_text(self, filing: dict) -> str:
        folder = (self.root / "filings").resolve()
        path = (folder / filing["file"]).resolve()
        if path.parent != folder:
            raise PackError(f"A filing names a file outside the filings folder: {filing['file']}")
        return path.read_text(encoding="utf-8")

    def _date(self, text: str) -> str:
        if not self._offset:
            return text
        day = date.fromisoformat(text)
        anchor = weekday_on_or_before(day)
        return (add_weekdays(anchor, self._offset) + (day - anchor)).isoformat()

    def _json(self, name: str):
        try:
            return json.loads((self.root / name).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise PackError(f"{self.root}: cannot read {name}: {error}") from None

    def _csv(self, name: str) -> list[dict]:
        try:
            with (self.root / name).open(newline="", encoding="utf-8") as handle:
                return list(csv.DictReader(handle))
        except OSError as error:
            raise PackError(f"{self.root}: cannot read {name}: {error}") from None
