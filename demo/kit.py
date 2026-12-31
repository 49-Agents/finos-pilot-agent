"""How a widget is declared, once, and how it goes into widgets.json in either of the two modes.

`kit` (the default): tables, charts and headline figures use the agent-kit plugin's three widget
types. `builtin`: the same rows are drawn by the backend as HTML, so the demo works without the plugin.
News, Markdown and PDF widgets are built-in types in both modes. This is the only file that knows the
plugin's data shapes.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pack import Pack

KIT = "kit"
BUILTIN = "builtin"
MODES = (KIT, BUILTIN)
ROW_VIEWS = ("table", "chart", "kpi")
TYPES = {"news": "newsfeed", "markdown": "markdown", "pdf": "pdf"}


class BadRequest(Exception):
    """A parameter value the widget cannot use. The message is shown to the user in the widget."""


def column(key: str, label: str, kind: str = "text", decimals: int | None = None, currency: str | None = None,
           change: bool = False, keep: bool = False, tones: dict[str, str] | None = None) -> dict:
    """`change` marks gains and losses: they get a + or a minus and the theme's green or red. `keep` is
    for a column that stays when a narrow card leaves some out; the others go from the last one on.
    `tones` gives words that carry a verdict a tone: {"breach": "bad"}."""
    spec: dict[str, Any] = {"key": key, "label": label, "kind": kind}
    if keep:
        spec["keep"] = True
    if tones:
        spec["tones"] = tones
    if change:
        spec["signed"] = spec["tone"] = True
    if decimals is not None:
        spec["decimals"] = decimals
    if currency:
        spec["currency"] = currency
    return spec


def table(*columns: dict, sort: str | None = None, direction: str = "desc", mark: str | None = None) -> dict:
    """`mark` names a true/false value in the rows: a row where it is true stands out."""
    spec: dict[str, Any] = {"columns": list(columns)}
    if mark:
        spec["mark"] = mark
    if sort:
        spec["sort"] = {"key": sort, "direction": direction}
    return spec


def chart(kind_of_chart: str, x: str, series: list[tuple[str, str]], **how) -> dict:
    """`series` is (column, name) pairs that share one unit; `how` adds kind, currency, decimals, y_label."""
    return {"type": kind_of_chart, "x": x, "series": [{"column": c, "name": n} for c, n in series], **how}


def choose(query: dict, name: str, allowed: list[str], default: str) -> str:
    value = query.get(name) or default
    if value not in allowed:
        raise BadRequest(f"{name} must be one of: {', '.join(allowed)}")
    return value


def dropdown(name: str, label: str, description: str, default: str, options: list[tuple[str, str]]) -> dict:
    return {
        "paramName": name,
        "type": "text",
        "label": label,
        "description": description,
        "value": default,
        "options": [{"label": text, "value": value} for value, text in options],
    }


def from_endpoint(name: str, label: str, description: str, default: str, endpoint: str, **depends) -> dict:
    """A dropdown whose choices the backend serves. `depends` maps a query name to "$paramName"."""
    param = {
        "paramName": name,
        "type": "endpoint",
        "label": label,
        "description": description,
        "value": default,
        "optionsEndpoint": endpoint,
    }
    if depends:
        param["optionsParams"] = depends
    return param


def below(param: dict) -> dict:
    """The same parameter on a line of its own under the title, where the title's line has no room left."""
    return {**param, "row": 1}


@dataclass(frozen=True)
class Widget:
    id: str
    name: str
    description: str
    view: str  # table, chart, kpi, news, markdown or pdf
    data: Callable[[Pack, dict], Any]  # rows, news items, Markdown text or PDF bytes
    size: tuple[int, int]
    spec: Callable[[Pack], dict] = lambda pack: {}  # how to draw rows: see table() and chart()
    params: Callable[[Pack], list[dict]] = lambda pack: []

    def definition(self, pack: Pack, mode: str, category: str, source: str) -> dict:
        entry: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "category": category,
            "type": TYPES.get(self.view, ""),
            "endpoint": self.id,
            "gridData": {"w": self.size[0], "h": self.size[1]},
            "source": source,
        }
        params = self.params(pack)
        if params:
            entry["params"] = params
        if self.view in ROW_VIEWS:
            if mode == KIT:
                kind = f"kit-{self.view}"
                entry["type"] = kind
                entry["data"] = {kind: self.spec(pack)}
            else:
                entry["type"] = "html"
                entry["raw"] = True
        return entry


@dataclass(frozen=True)
class Source:
    """One data connection: its widgets, the choices its dropdowns ask for, and its apps."""

    path: str
    name: str
    widgets: tuple[Widget, ...]
    apps: Callable[[Pack], list[dict]]
    options: dict[str, Callable[[Pack, dict], list[dict]]]

    def widgets_json(self, pack: Pack, mode: str) -> dict:
        price_source = pack.sources[0]["name"] if pack.sources else "Data pack"
        source = f"{pack.fund} (made-up fund). Market data: {price_source}."
        return {w.id: w.definition(pack, mode, self.name, source) for w in self.widgets}


def pictures(name: str, pack: Pack) -> dict:
    """The picture on an app's card, addressed from the connection's own address."""
    if pack.kind.startswith("made up"):
        return {}
    dark, light = (f"pictures/{name}-{theme}.png" for theme in ("dark", "light"))
    return {"img": dark, "img_dark": dark, "img_light": light}


def place(widget: str, x: int, y: int, w: int, h: int, **params) -> dict:
    item: dict[str, Any] = {"i": widget, "x": x, "y": y, "w": w, "h": h}
    if params:
        item["state"] = {"params": params}
    return item


def tabs(*entries: tuple[str, str, list[dict]]) -> dict:
    return {key: {"id": key, "name": name, "layout": layout} for key, name, layout in entries}
