"""A data backend with two widgets of plugin types, for recording how such widgets are read.

`zz_rows` has the type `rowtable`, which the installed test plugin `row-table` draws. `zz_long` is a
`kit-table` of our own plugin with more rows than it draws at once (200). Both endpoints answer plain
JSON rows. Connect it in the app under Connections and remove it afterwards; the access log shows which
reads reached the endpoint. Not part of the product.
"""
from fastapi import FastAPI

WIDGETS = {
    "zz_rows": {
        "name": "zz rows", "description": "Invented rows, drawn by the row-table plugin", "category": "zz fixtures",
        "type": "rowtable", "endpoint": "zz_rows", "gridData": {"w": 20, "h": 10}, "source": "Invented sample data",
    },
    "zz_long": {
        "name": "zz long", "description": "450 invented rows, drawn by the agent-kit plugin", "category": "zz fixtures",
        "type": "kit-table", "endpoint": "zz_long", "gridData": {"w": 20, "h": 10}, "source": "Invented sample data",
    },
}
ROWS = [{"label": "Alder Capital", "value": 1200}, {"label": "Birchfield Holdings", "value": 800}]

app = FastAPI()


@app.get("/widgets.json")
def widgets() -> dict:
    return WIDGETS


@app.get("/apps.json")
def apps() -> list:
    return []


@app.get("/zz_rows")
def rows() -> list:
    return ROWS


@app.get("/zz_long")
def long_rows() -> list:
    return [{"label": f"Row {number:03d}", "value": number} for number in range(1, 451)]
