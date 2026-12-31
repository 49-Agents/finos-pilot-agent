"""Draws rows as HTML for the `builtin` mode: a table, headline figures, or a chart as inline SVG.

It takes the same description the plugin takes (columns, series, kinds), so both modes show the same
thing. No script runs in these pages.
"""

from __future__ import annotations

import html
import math
from datetime import date

from rounding import rounded

PALETTES = {
    "dark": {"bg": "#0b2432", "card": "#12313f", "text": "#e7f2f8", "muted": "#9db4c0", "line": "#355867",
             "up": "#4cc38a", "down": "#f0716f", "series": ["#4fb3e8", "#f2b155", "#4cc38a", "#c59bf2", "#f0716f", "#9db4c0"]},
    "light": {"bg": "#ffffff", "card": "#f2f6f8", "text": "#1a3248", "muted": "#5a7282", "line": "#d3dfe6",
              "up": "#1c7c51", "down": "#c23a38", "series": ["#1769aa", "#a85f00", "#1c7c51", "#7b48b5", "#c23a38", "#5a7282"]},
}
SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥"}
WIDTH, HEIGHT, LEFT, RIGHT, TOP, BOTTOM = 800, 300, 76, 12, 12, 28
SLANTED_BOTTOM = 92


def day(iso: str) -> str:
    """The one way the demo writes a day, which is also Workspace's own: Oct 23, 2026."""
    when = date.fromisoformat(iso)
    return f"{when:%b} {when.day}, {when.year}"


def near_day(iso: str, today: str) -> str:
    """A day where room is short: without the year when it is today's."""
    return day(iso).removesuffix(f", {today[:4]}")


def number(value, kind: str = "number", decimals: int | None = None, currency: str | None = None) -> str:
    if value is None or value == "":
        return "–"
    if kind == "date":
        return day(value)
    if kind == "text" or isinstance(value, str):
        return str(value)
    if decimals is None:
        decimals = 0 if kind == "money" or float(value).is_integer() else 2
    value = rounded(value, decimals)
    sign = "-" if value < 0 else ""
    text = f"{abs(value):,.{decimals}f}"
    if kind == "percent":
        return f"{sign}{text}%"
    if kind == "money":
        symbol = SYMBOLS.get(currency or "USD", f"{currency} ")
        return f"{sign}{symbol}{text}"
    return sign + text


def _page(theme: str, body: str) -> str:
    c = PALETTES.get(theme, PALETTES["dark"])
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><style>
body {{ margin:0; padding:8px 12px; background:{c['bg']}; color:{c['text']}; font:13px/1.4 system-ui,sans-serif; }}
table {{ border-collapse:collapse; width:100%; }}
th,td {{ border-bottom:1px solid {c['line']}; padding:5px 8px; text-align:left; white-space:nowrap; }}
th {{ position:sticky; top:0; background:{c['bg']}; color:{c['muted']}; font-weight:600; }}
.num {{ text-align:right; font-variant-numeric:tabular-nums; }}
.cards {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:10px; }}
.card {{ background:{c['card']}; border-radius:8px; padding:10px 12px; }}
.muted {{ color:{c['muted']}; font-size:12px; }}
.value {{ font-size:21px; font-weight:600; font-variant-numeric:tabular-nums; }}
.marked td {{ background:{c['card']}; font-weight:600; }}
.up {{ color:{c['up']}; }} .down {{ color:{c['down']}; }}
.legend span {{ margin-right:14px; }} .legend i {{ display:inline-block; width:10px; height:10px; border-radius:2px; margin-right:5px; }}
svg {{ width:100%; height:auto; }} svg text {{ fill:{c['muted']}; font-size:12px; }}
</style></head><body>{body}</body></html>"""


def table(rows: list[dict], spec: dict, theme: str) -> str:
    if not rows:
        return _page(theme, '<p class="muted">Nothing to show.</p>')
    columns = spec.get("columns") or [{"key": k, "label": k} for k in rows[0]]
    numeric = {c["key"] for c in columns if c.get("kind") in ("number", "percent", "money")}
    head = "".join(
        f'<th{" class=num" if c["key"] in numeric else ""}>{html.escape(c.get("label", c["key"]))}</th>' for c in columns
    )
    body = []
    for row in rows:
        cells = []
        for c in columns:
            value = row.get(c["key"])
            text = number(value, c.get("kind", "text"), c.get("decimals"), c.get("currency"))
            classes = ["num"] if c["key"] in numeric else []
            # As the plugin does with "signed" and "tone"; a figure that rounds to nothing gets neither.
            if isinstance(value, (int, float)) and any(digit in "123456789" for digit in text):
                if c.get("signed") and value > 0:
                    text = "+" + text
                if c.get("tone"):
                    classes.append("up" if value > 0 else "down")
            if isinstance(value, str) and c.get("tones", {}).get(value) == "bad":
                classes.append("down")
            attribute = f' class="{" ".join(classes)}"' if classes else ""
            cells.append(f"<td{attribute}>{html.escape(text)}</td>")
        marked = ' class="marked"' if row.get(spec.get("mark")) is True else ""
        body.append(f"<tr{marked}>{''.join(cells)}</tr>")
    return _page(theme, f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>")


def figures(rows: list[dict], theme: str) -> str:
    cards = []
    for row in rows:
        value = number(row.get("value"), row.get("kind", "number"), row.get("decimals"), row.get("currency"))
        raw = row.get("value")
        tone = ""
        if isinstance(raw, (int, float)) and any(digit in "123456789" for digit in value):
            if row.get("signed") and raw > 0:
                value = "+" + value
            if row.get("tone"):
                tone = " up" if raw > 0 else " down"
        extra = ""
        if row.get("change") is not None:
            direction = "up" if row["change"] >= 0 else "down"
            if row.get("good") == "down":
                direction = "down" if row["change"] >= 0 else "up"
            text = number(row["change"], row.get("change_kind", "percent"), 2, row.get("currency"))
            extra = f'<span class="{direction}">{"+" if row["change"] > 0 else ""}{html.escape(text)}</span> '
        note = html.escape(str(row.get("note") or ""))
        cards.append(
            f'<div class="card"><div class="muted">{html.escape(str(row["label"]))}</div>'
            f'<div class="value{tone}">{html.escape(value)}</div><div class="muted">{extra}{note}</div></div>'
        )
    return _page(theme, f'<div class="cards">{"".join(cards)}</div>')


def _ticks(low: float, high: float, count: int = 4) -> list[float]:
    if high <= low:
        high = low + (abs(low) or 1)
    raw = (high - low) / count
    magnitude = 10 ** math.floor(math.log10(raw))
    step = next(m * magnitude for m in (1, 2, 2.5, 5, 10) if m * magnitude >= raw)
    start = math.floor(low / step) * step
    ticks = [start]
    while ticks[-1] < high - step * 1e-9:
        ticks.append(ticks[-1] + step)
    return ticks


def _axis_text(value: float, kind: str, step: float, currency: str | None) -> str:
    if abs(value) >= 1_000_000:
        short, suffix = value / 1_000_000, "M"
        step /= 1_000_000
    elif abs(value) >= 10_000:
        short, suffix = value / 1_000, "k"
        step /= 1_000
    else:
        short, suffix = value, ""
    decimals = 0
    while decimals < 4 and abs(step * 10**decimals - round(step * 10**decimals)) > 1e-6:
        decimals += 1
    text = number(short, "money" if kind == "money" else "number", decimals, currency)
    return text + suffix + ("%" if kind == "percent" else "")


def chart(rows: list[dict], spec: dict, theme: str) -> str:
    c = PALETTES.get(theme, PALETTES["dark"])
    series = spec["series"]
    values = [[row.get(s["column"]) for row in rows] for s in series]
    present = [v for column_ in values for v in column_ if v is not None]
    if not present:
        return _page(theme, '<p class="muted">Nothing to show.</p>')
    kind, form = spec.get("kind", "number"), spec.get("type", "line")
    low, high = min(present), max(present)
    if form in ("bar", "area"):  # their height is read from zero
        low, high = min(low, 0), max(high, 0)
    ticks = _ticks(low, high)
    low, high, step = ticks[0], ticks[-1], ticks[1] - ticks[0]
    labels = [str(row.get(spec["x"], "")) for row in rows]
    plot_w = WIDTH - LEFT - RIGHT
    # Names that would run into each other under their bars are written at a slant.
    slanted = form == "bar" and len(rows) <= 14 and max(map(len, labels), default=0) * 6.5 > plot_w / len(rows)
    bottom_room = SLANTED_BOTTOM if slanted else BOTTOM
    plot_h = HEIGHT - TOP - bottom_room

    def y(value: float) -> float:
        return TOP + (high - value) / (high - low) * plot_h

    def x(at: int) -> float:
        if form == "bar":
            return LEFT + (at + 0.5) * plot_w / len(rows)
        return LEFT + (at * plot_w / (len(rows) - 1) if len(rows) > 1 else plot_w / 2)

    parts = []
    for tick in ticks:
        parts.append(f'<line x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{y(tick):.1f}" y2="{y(tick):.1f}" stroke="{c["line"]}"/>')
        label = html.escape(_axis_text(tick, kind, step, spec.get("currency")))
        parts.append(f'<text x="{LEFT - 8}" y="{y(tick) + 4:.1f}" text-anchor="end">{label}</text>')

    if form == "bar" and len(rows) <= 14:
        shown = range(len(rows))
    else:
        shown = sorted({0, len(rows) // 2, len(rows) - 1})
    for at in shown:
        anchor = "middle" if form == "bar" or 0 < at < len(rows) - 1 else ("start" if at == 0 else "end")
        longest = 22 if slanted else 14
        text = labels[at] if len(labels[at]) <= longest else labels[at][: longest - 1] + "…"
        at_x, at_y, turn = x(at), HEIGHT - 8, ""
        if slanted:
            at_y, anchor = HEIGHT - bottom_room + 16, "end"
            turn = f' transform="rotate(-32 {at_x:.1f} {at_y})"'
        parts.append(f'<text x="{at_x:.1f}" y="{at_y}" text-anchor="{anchor}"{turn}>{html.escape(text)}</text>')

    for index, (entry, data) in enumerate(zip(series, values)):
        color = c["series"][index % len(c["series"])]
        if form == "bar":
            width = plot_w / len(rows) * 0.7 / len(series)
            for at, value in enumerate(data):
                if value is None:
                    continue
                left = x(at) - width * len(series) / 2 + index * width
                top, bottom = sorted((y(value), y(0)))
                tip = f"{labels[at]} · {entry['name']}: {number(value, kind, spec.get('decimals'), spec.get('currency'))}"
                parts.append(
                    f'<rect x="{left:.1f}" y="{top:.1f}" width="{max(width - 1, 1):.1f}" height="{bottom - top:.1f}" '
                    f'fill="{color}"><title>{html.escape(tip)}</title></rect>'
                )
            continue
        points = [(x(at), y(value)) for at, value in enumerate(data) if value is not None]
        if not points:
            continue
        path = " ".join(f"{'M' if i == 0 else 'L'}{px:.1f},{py:.1f}" for i, (px, py) in enumerate(points))
        if form == "area":
            base = y(0)
            fill = f"{path} L{points[-1][0]:.1f},{base:.1f} L{points[0][0]:.1f},{base:.1f} Z"
            parts.append(f'<path d="{fill}" fill="{color}" fill-opacity="0.18"/>')
        parts.append(f'<path d="{path}" fill="none" stroke="{color}" stroke-width="2"/>')

    legend = ""
    if len(series) > 1:
        legend = '<div class="legend muted">' + "".join(
            f'<span><i style="background:{c["series"][i % len(c["series"])]}"></i>{html.escape(s["name"])}</span>'
            for i, s in enumerate(series)
        ) + "</div>"
    name = html.escape(", ".join(s["name"] for s in series))
    svg = f'<svg viewBox="0 0 {WIDTH} {HEIGHT}" role="img" aria-label="Chart of {name}">{"".join(parts)}</svg>'
    return _page(theme, legend + svg)
