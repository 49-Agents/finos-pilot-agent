"""Checks a running demo backend from outside, the way FINOS Workspace uses it. check.sh starts both.

Every widget is fetched with its default values and every dropdown choice; the apps are held against the
widgets; and the five truths are worked out again from the rows the widgets return.
"""

from __future__ import annotations

import argparse
import functools
import json
import os
import struct
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import httpx
import jsonschema

SOURCES = ("portfolio", "market", "research")
NEWS_FIELDS = ("title", "date", "author", "excerpt", "body")
GRID_COLUMNS = 40

failures: list[str] = []
checked = 0


def expect(condition: bool, what: str) -> bool:
    global checked
    checked += 1
    if not condition:
        failures.append(what)
    return condition


def wait_for(client: httpx.Client) -> dict:
    deadline = time.monotonic() + 20
    while True:
        try:
            return client.get("/").raise_for_status().json()
        except httpx.HTTPError:
            if time.monotonic() > deadline:
                raise SystemExit("The backend did not answer within 20 seconds.")
            time.sleep(0.2)


def options_of(client: httpx.Client, source: str, param: dict, values: dict) -> list[str]:
    """The values a dropdown offers, given what the other parameters are set to."""
    if "optionsEndpoint" not in param:
        return [o["value"] for o in param.get("options", [])]
    query = {name: values[ref.lstrip("$")] for name, ref in param.get("optionsParams", {}).items()}
    reply = client.get(f"/{source}/{param['optionsEndpoint']}", params=query)
    if not expect(reply.status_code == 200, f"{source}/{param['optionsEndpoint']}: {reply.status_code}"):
        return []
    options = reply.json()
    expect(all(set(o) >= {"label", "value"} for o in options), f"{source}/{param['optionsEndpoint']}: not label and value")
    return [o["value"] for o in options]


def check_rows(where: str, widget: dict, rows, mode: str, filtered: bool) -> None:
    if not expect(isinstance(rows, list) and all(isinstance(r, dict) for r in rows), f"{where}: not a list of rows"):
        return
    if not expect(bool(rows) or filtered, f"{where}: no rows"):
        return
    if mode != "kit" or not rows:
        return
    kind = widget["type"]
    spec = widget["data"][kind]
    expect("title" not in spec, f"{where}: a title of its own doubles the name on the card")
    wanted = [c["key"] for c in spec.get("columns", [])]
    if kind == "kit-chart":
        wanted = [spec["x"], *(s["column"] for s in spec["series"])]
    if kind == "kit-kpi":
        wanted = ["label", "value"]
    missing = [key for key in wanted if key not in rows[0]]
    expect(not missing, f"{where}: the rows lack {missing}")


def check_answer(where: str, widget: dict, reply: httpx.Response, mode: str, filtered: bool = False) -> None:
    if not expect(reply.status_code == 200, f"{where}: {reply.status_code} {reply.text[:200]}"):
        return
    kind, content = widget["type"], reply.headers.get("content-type", "")
    if kind.startswith("kit-"):
        check_rows(where, widget, reply.json(), mode, filtered)
    elif kind == "html":
        expect("text/html" in content, f"{where}: not HTML")
        expect(any(mark in reply.text for mark in ("<table", "<svg", 'class="cards"', "Nothing to show")),
               f"{where}: an empty page")
        expect("<script" not in reply.text, f"{where}: a script in the page")
    elif kind == "newsfeed":
        items = reply.json()
        expect(bool(items) or filtered, f"{where}: no news")
        expect(all(all(isinstance(i.get(f), str) for f in NEWS_FIELDS) for i in items), f"{where}: an item lacks a field")
    elif kind == "markdown":
        expect("text/markdown" in content and len(reply.text) > 20, f"{where}: no Markdown")
    elif kind == "pdf":
        expect(reply.content.startswith(b"%PDF-") and reply.content.rstrip().endswith(b"%%EOF"), f"{where}: not a PDF")
    else:
        expect(False, f"{where}: unknown type {kind}")


def check_source(client: httpx.Client, source: str, mode: str, schemas: dict) -> dict:
    widgets = client.get(f"/{source}/widgets.json").raise_for_status().json()
    apps = client.get(f"/{source}/apps.json").raise_for_status().json()
    expect(bool(widgets) and isinstance(apps, list), f"{source}: widgets.json or apps.json")

    for widget_id, widget in widgets.items():
        where = f"{source}/{widget_id}"
        if mode == "kit" and widget["type"].startswith("kit-") and widget["type"] in schemas:
            errors = [e.message for e in jsonschema.Draft202012Validator(schemas[widget["type"]]).iter_errors(widget["data"][widget["type"]])]
            expect(not errors, f"{where}: against the plugin's definition: {errors[:2]}")
        if mode == "builtin":
            expect(not widget["type"].startswith("kit-"), f"{where}: a plugin type in builtin mode")

        params = widget.get("params", [])
        values = {p["paramName"]: p["value"] for p in params}
        check_answer(where, widget, client.get(f"/{source}/{widget['endpoint']}", params=values), mode)
        for param in params:
            offered = options_of(client, source, param, values)
            expect(param["value"] in offered, f"{where}: the default {param['value']!r} of {param['paramName']} is not offered")
            for value in offered:
                query = {**values, param["paramName"]: value}
                check_answer(f"{where}?{param['paramName']}={value}", widget,
                             client.get(f"/{source}/{widget['endpoint']}", params=query), mode, filtered=True)
            if param["type"] in ("text", "endpoint"):
                wrong = client.get(f"/{source}/{widget['endpoint']}", params={**values, param["paramName"]: "no-such-value"})
                expect(wrong.status_code == 400 and "detail" in wrong.json(), f"{where}: a wrong {param['paramName']} gave {wrong.status_code}")
        if widget.get("raw"):
            rows = client.get(f"/{source}/{widget['endpoint']}", params={**values, "raw": "true", "theme": "light"})
            expect(rows.status_code == 200 and isinstance(rows.json(), list) and bool(rows.json()), f"{where}: no raw rows")

        route = client.request("OPTIONS", f"/{source}/{widget['endpoint']}")
        expect(route.status_code == 204, f"{where}: the route check gave {route.status_code}")
    canary = client.request("OPTIONS", f"/{source}/no-such-route")
    expect(canary.status_code == 404, f"{source}: the route check of an unknown path gave {canary.status_code}")

    for app in apps:
        check_app(f"{source}: app {app['name']}", app, widgets)
        check_pictures(client, f"/{source}", app, widgets)
    return widgets


def check_app(where: str, app: dict, widgets: dict) -> None:
    grouped = set()
    for group in app.get("groups", []):
        for widget_id in group["widgetIds"]:
            grouped.add(widget_id)
            names = [p["paramName"] for p in widgets.get(widget_id, {}).get("params", [])]
            expect(group["paramName"] in names, f"{where}: group {group['name']} includes {widget_id} without {group['paramName']}")
    placed = set()
    for tab_id, tab in app["tabs"].items():
        expect(tab["id"] == tab_id and tab["name"], f"{where}: tab {tab_id}")
        cells: set[tuple[int, int]] = set()
        for item in tab["layout"]:
            placed.add(item["i"])
            if not expect(item["i"] in widgets, f"{where}: no widget {item['i']}"):
                continue
            names = [p["paramName"] for p in widgets[item["i"]].get("params", [])]
            expect(all(n in names for n in item.get("state", {}).get("params", {})), f"{where}: {item['i']} has no such parameter")
            own = {(x, y) for x in range(item["x"], item["x"] + item["w"]) for y in range(item["y"], item["y"] + item["h"])}
            expect(item["x"] + item["w"] <= GRID_COLUMNS, f"{where}: {item['i']} is wider than the grid")
            expect(not own & cells, f"{where}: {item['i']} overlaps another widget on {tab['name']}")
            cells |= own
    expect(grouped <= placed, f"{where}: a group names a widget the app does not place")


@functools.cache
def access_rule():
    """The code by which FINOS Workspace itself decides which requests of such a person pass. It is in the
    image this check runs in, and cannot be imported without its settings: these are made up and lead nowhere."""
    long, address = "x" * 44, "http://demo.test"
    made_up = {name: "1" for name in ("READ_DB_USER", "READ_DB_PASSWORD", "WRITE_DB_USER", "WRITE_DB_PASSWORD", "DB_HOST", "DB_NAME", "DB_PORT")}
    made_up |= {"MODE": "test", "REDIS_PASS": "1", "JWT_SECRET": long, "WORKSPACE_AES_KEY": long, "LOCAL_STORAGE_SECRET_KEY": long}
    made_up |= {"APPURL": address, "FRONTENDURL": address, "SELFURL": address, "BACKEND_CORS_ORIGINS": f'["{address}"]'}
    for name, value in made_up.items():
        os.environ.setdefault(name, value)
    sys.path.append("/opt/code")
    from api.widget_access import check, routes_of

    return check, routes_of


def check_pictures(client: httpx.Client, source: str, app: dict, widgets: dict) -> None:
    """The picture on the app's card, in both themes, and for a person whom a role gives the data."""
    where = f"{source} app {app['name']}"
    if not any(key in app for key in ("img", "img_dark", "img_light")):
        return
    for key in ("img", "img_dark", "img_light"):
        path = f"{source}/{app[key]}"
        reply = client.get(path)
        if not expect(reply.status_code == 200 and reply.headers["content-type"] == "image/png", f"{where}: {key} is a picture"):
            continue
        width, height = struct.unpack(">II", reply.content[16:24])
        expect(width * 3 == height * 5 and width >= 636, f"{where}: {key} is {width} x {height}, not 5:3 and twice the card")
        expect(len(reply.content) < 400_000, f"{where}: {key} is {len(reply.content) // 1000} KB")
        expect(client.options(path).status_code == 204, f"{where}: OPTIONS of {key}")
    check, routes_of = access_rule()
    base = f"http://demo.test{source}"
    for key in ("img", "img_dark", "img_light"):
        try:
            check(routes_of(widgets, [app], base), frozenset(), "GET", f"{base}/{app[key]}")
            expect(True, "")
        except Exception as error:
            expect(False, f"{where}: a role does not pass {key}: {error}")


def rows_of(client: httpx.Client, path: str, **params) -> list[dict]:
    # raw=true makes the builtin mode answer with rows; the other mode ignores it.
    return client.get(f"/{path}", params={**params, "raw": "true"}).raise_for_status().json()


def recompute(client: httpx.Client, as_of: str) -> dict:
    """The five answers, from rows only."""
    positions = {r["ticker"]: r for r in rows_of(client, "portfolio/positions")}
    week = [r for r in rows_of(client, "market/earnings_calendar", window="this_week") if r["ticker"] in positions]
    everything = rows_of(client, "market/earnings_calendar", window="all")
    risk = {r["ticker"]: r for r in rows_of(client, "research/risk_figures")}
    limits = {r["limit"]: r for r in rows_of(client, "portfolio/limits")}
    navs = rows_of(client, "portfolio/nav_history", range="3m")
    fx = next(r for r in rows_of(client, "market/fx_rates") if r["currency"] == "EUR")

    reporting = [{"ticker": r["ticker"], "date": r["date"], "when": r["when"], "weight": positions[r["ticker"]]["weight"]} for r in week]
    over = [
        r["ticker"] for r in reporting
        if r["weight"] > limits["Largest long position"]["maximum"] or -r["weight"] > limits["Largest short position"]["maximum"]
    ]

    short = max((r for r in risk.values() if r["side"] == "short"), key=lambda r: (r["volatility"], r["ticker"]))
    upcoming = sorted((r["date"], r["when"]) for r in everything if r["ticker"] == short["ticker"] and r["date"] >= as_of)

    names = [
        {"ticker": t, "month_pnl": positions[t]["month_pnl"], "var95_value": risk[t]["var95_value"]}
        for t in sorted(r["ticker"] for r in week)
    ]

    now = navs[-1]["nav"] * fx["per_usd"]
    then_nav = [r for r in navs if r["date"] <= fx["date_month_ago"]][-1]["nav"]
    then = then_nav * fx["per_usd_month_ago"]

    def exposure(keep) -> dict:
        held = [r for r in positions.values() if keep(r)]
        longs = sum(r["weight"] for r in held if r["weight"] > 0)
        shorts = sum(r["weight"] for r in held if r["weight"] < 0)
        return {"tickers": sorted(r["ticker"] for r in held), "net": longs + shorts, "gross": longs - shorts}

    return {
        "1-reporting-this-week": {"count": len(reporting), "reporting": reporting, "over_their_limit": over},
        "2-volatile-short": {
            "ticker": short["ticker"],
            "volatility": short["volatility"],
            "weight": positions[short["ticker"]]["weight"],
            "next_report": {"date": upcoming[0][0], "when": upcoming[0][1]} if upcoming else None,
        },
        "3-reporters-last-month": {
            "names": names,
            "month_pnl_total": sum(n["month_pnl"] for n in names),
            "var95_value_total": sum(n["var95_value"] for n in names),
        },
        "4-fund-in-euros": {
            "nav_eur": now,
            "rate": fx["per_usd"],
            "date": fx["date"],
            "nav_eur_month_ago": then,
            "rate_month_ago": fx["per_usd_month_ago"],
            "date_month_ago": fx["date_month_ago"],
            "change_percent": (now / then - 1) * 100,
        },
        "5-tech-exposure": {
            "readings": [
                exposure(lambda r: r["sector"] == "Information Technology"),
                exposure(lambda r: r["sector"] == "Information Technology" or r["industry"] in ("Internet services", "Online retail")),
            ]
        },
    }


def differences(truth, found, where: str) -> list[str]:
    """Where the two disagree. Figures may differ by rounding; keys the rows have no say in are skipped."""
    if isinstance(truth, dict) and isinstance(found, dict):
        return [d for key in found for d in differences(truth.get(key), found[key], f"{where}.{key}")]
    if isinstance(truth, list) and isinstance(found, list):
        if len(truth) != len(found):
            return [f"{where}: {len(truth)} against {len(found)}"]
        return [d for i, (a, b) in enumerate(zip(truth, found)) if isinstance(b, (dict, str)) for d in differences(a, b, f"{where}[{i}]")]
    if isinstance(truth, (int, float)) and isinstance(found, (int, float)):
        allowed = max(0.1, abs(truth) * 2e-6)
        return [] if abs(truth - found) <= allowed else [f"{where}: {truth} against {found}"]
    return [] if truth == found else [f"{where}: {truth!r} against {found!r}"]


def check_truths(client: httpx.Client, folder: Path, as_of: str) -> None:
    truths = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))}
    found = recompute(client, as_of)
    expect(sorted(truths) == sorted(found), f"truth files {sorted(truths)}")
    for name, answer in found.items():
        if name in truths:
            wrong = differences(truths[name]["answer"], answer, name)
            expect(not wrong, f"truth {wrong[:4]}")


def plugin_schemas(path: Path | None) -> dict:
    if not path or not path.exists():
        return {}
    widgets = json.loads(path.read_text(encoding="utf-8"))["contributes"]["widgets"]
    return {h["type"]: h["definition"] for w in widgets for h in w.get("handles", [])}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--truth", type=Path, help="folder of truth files to recompute")
    parser.add_argument("--plugin", type=Path, help="plugin.json of agent-kit")
    parser.add_argument("--rolled", action="store_true", help="the backend runs with DEMO_ROLL=1")
    args = parser.parse_args()

    with httpx.Client(base_url=args.base, timeout=20) as client:
        about = wait_for(client)
        mode = about["widget_types"]
        schemas = plugin_schemas(args.plugin)
        if args.rolled:
            day = date.today()
            day -= timedelta(days=max(0, day.weekday() - 4))
            expect(about["as_of"] == day.isoformat(), f"rolled as-of {about['as_of']}, today {day}")
        else:
            for source in SOURCES:
                check_source(client, source, mode, schemas)
        if args.truth:
            check_truths(client, args.truth, about["as_of"])

    label = f"{about['data']}, {mode}" + (", rolled" if args.rolled else "") + (f", {len(schemas)} plugin schemas" if schemas and mode == "kit" else "")
    for failure in failures:
        print(f"  FAIL {failure}")
    print(f"{'FAIL' if failures else 'PASS'} {label}: {checked - len(failures)} of {checked} checks")
    sys.exit(bool(failures))


if __name__ == "__main__":
    main()
