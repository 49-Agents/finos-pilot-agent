"""Writes fixtures/demo.json: every Agent Kit widget of the demo fund with its real definition and rows,
and the height its card has on the dashboards. Run it after a change to demo/, from the repository:

    docker run --rm --network none --user "$(id -u):$(id -g)" -e PYTHONDONTWRITEBYTECODE=1 \\
        -v "$PWD/demo":/demo:ro -v "$PWD/plugin/test":/test --entrypoint python \\
        finos/workspace-backend:latest /test/demo_fixtures.py

`host.html?set=demo` shows them, and tests/page/plugin.test.mjs draws them at the widths of a dashboard.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, "/demo")

import app  # noqa: E402

HEAD = 37  # the widget's title line, in the app's own card


def height_of(rows: int) -> int:
    """What a widget of so many grid rows has for its content: rows of 25 px with gaps of 10 px."""
    return 35 * rows - 10 - HEAD


def main() -> None:
    pack = app.pack()
    lines = []
    for source in app.SOURCES:
        rows = {
            item["i"]: item["h"]
            for dashboard in source.apps(pack)
            for tab in dashboard["tabs"].values()
            for item in tab["layout"]
        }
        for widget in source.widgets:
            if widget.view not in ("table", "chart", "kpi"):
                continue
            how = widget.definition(pack, "kit", source.name, "")
            chosen = {param["paramName"]: param["value"] for param in how.get("params", [])}
            entry = {
                "id": f"{source.path}/{widget.id}",
                "name": widget.name,
                "kind": widget.view,
                "height": height_of(rows.get(widget.id, how["gridData"]["h"])),
                "definition": widget.spec(pack),
                "data": widget.data(pack, chosen),
            }
            lines.append(json.dumps(entry, ensure_ascii=False, separators=(",", ":")))
    out = Path(__file__).parent / "fixtures" / "demo.json"
    out.write_text("[\n" + ",\n".join(lines) + "\n]\n", encoding="utf-8")
    print(f"{len(lines)} widgets, {out.stat().st_size // 1024} KB")


main()
