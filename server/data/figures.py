"""The numbers inside a Plotly figure, which is what a chart widget answers with."""

import array
import base64
import binascii

from .parts import TextPart
from .tables import from_matrix, from_records

_CODES = {"i1": "b", "u1": "B", "u1c": "B", "i2": "h", "u2": "H", "i4": "i", "u4": "I", "f4": "f", "f8": "d"}
_PIES = frozenset({"pie", "funnelarea", "treemap", "sunburst", "icicle"})
_GRIDS = frozenset({"heatmap", "contour", "heatmapgl", "surface"})
_PRICES = ("open", "high", "low", "close")


def is_figure(value: dict) -> bool:
    traces = value.get("data")
    return (
        isinstance(value.get("layout"), dict)
        and isinstance(traces, list)
        and bool(traces)
        and all(isinstance(trace, dict) for trace in traces)
    )


def _values(value) -> list | None:
    """A trace's array, also in Plotly's packed form {"dtype", "bdata", "shape"}."""
    if isinstance(value, list):
        return value
    if not (isinstance(value, dict) and "bdata" in value):
        return None
    code = _CODES.get(value.get("dtype"))
    try:
        numbers = array.array(code, base64.b64decode(value["bdata"]))
    except (TypeError, ValueError, binascii.Error):
        return None
    flat = numbers.tolist()
    shape = value.get("shape")
    if shape:
        width = int(str(shape).split(",")[-1])
        return [flat[i : i + width] for i in range(0, len(flat), width)] if width else []
    return flat


def _title(value) -> str:
    if isinstance(value, dict):
        value = value.get("text")
    return value.strip() if isinstance(value, str) else ""


def _axis(layout: dict, axis: str) -> str:
    return _title((layout.get(axis) or {}).get("title")) if isinstance(layout.get(axis), dict) else ""


def figure_parts(figure: dict, name: str | None = None) -> list:
    """Tables of a figure's traces; [] when none can be read."""
    layout = figure["layout"]
    title = _title(layout.get("title")) or name
    x_label = _axis(layout, "xaxis") or "x"
    y_label = _axis(layout, "yaxis") or "y"
    parts: list = []
    series: list[tuple[str, list, list]] = []  # (name, x, y) of the plain x/y traces

    for number, trace in enumerate(figure["data"], start=1):
        kind = trace.get("type", "scatter")
        label = str(trace.get("name") or f"series {number}")
        own = f"{title}: {label}" if title and len(figure["data"]) > 1 else title or label
        if kind in _PIES:
            labels, values = _values(trace.get("labels")), _values(trace.get("values"))
            if labels and values:
                parts.append(from_matrix(["label", "value"], [list(r) for r in zip(labels, values)], own))
        elif kind in ("candlestick", "ohlc"):
            columns = [_values(trace.get(key)) for key in ("x", *_PRICES)]
            if all(columns):
                parts.append(from_matrix([x_label, *_PRICES], [list(r) for r in zip(*columns)], own))
        elif kind in _GRIDS:
            grid = _values(trace.get("z"))
            if grid and all(isinstance(row, list) for row in grid):
                across = _values(trace.get("x")) or list(range(1, len(grid[0]) + 1))
                down = _values(trace.get("y")) or list(range(1, len(grid) + 1))
                header = [y_label, *[str(v) for v in across]]
                parts.append(from_matrix(header, [[key, *row] for key, row in zip(down, grid)], own))
        elif kind == "table":
            header = _values((trace.get("header") or {}).get("values")) or []
            cells = [_values(c) or [] for c in (trace.get("cells") or {}).get("values") or []]
            if cells:
                parts.append(from_matrix(header, [list(r) for r in zip(*cells)], own))
        elif kind == "indicator":
            if trace.get("value") is not None:
                heading = _title(trace.get("title")) or own
                parts.append(TextPart(f"{heading}: {trace['value']}", own))
        else:
            x, y = _values(trace.get("x")), _values(trace.get("y"))
            if x is None and y is None:
                continue
            x = x if x is not None else list(range(len(y)))
            y = y if y is not None else [None] * len(x)
            series.append((label, x, y))

    if series:
        first = series[0][1]
        if all(x == first for _, x, _ in series):
            # One x axis for all: one table, a column for each series.
            heads = [y_label] if len(series) == 1 else [label for label, _, _ in series]
            rows = [list(row) for row in zip(first, *[y for _, _, y in series])]
            heading = title or series[0][0]
            if len(series) > 1 and y_label != "y":
                heading = f"{heading} ({y_label})"
            parts.append(from_matrix([x_label, *heads], rows, heading))
        else:
            for label, x, y in series:
                rows = [{x_label: a, y_label: b} for a, b in zip(x, y)]
                parts.append(from_records(rows, f"{title}: {label}" if title else label))
    return parts
