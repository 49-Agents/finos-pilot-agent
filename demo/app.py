"""The demo data backend of a small made-up fund: three data connections from one process.

    DEMO_PACK=packs/invented uvicorn app:app --port 5050
    then connect http://<host>:5050/portfolio, /market and /research

Environment: DEMO_PACK (the folder of the data pack), WIDGET_TYPES (`kit`, the default, or `builtin`),
DEMO_ROLL (`1` moves all dates so that the pack's as-of date is today).
"""

from __future__ import annotations

import os
from datetime import date
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response

import render
from kit import BUILTIN, MODES, ROW_VIEWS, BadRequest, Source, Widget
from pack import Pack, PackError
from sources import market, portfolio, research

PICTURES = Path(__file__).resolve().parent / "pictures"
SOURCES = (portfolio.SOURCE, market.SOURCE, research.SOURCE)
PACK_DIR = Path(os.environ.get("DEMO_PACK") or Path(__file__).resolve().parent / "packs" / "invented")
MODE = os.environ.get("WIDGET_TYPES") or "kit"
ROLL = os.environ.get("DEMO_ROLL", "0") not in ("", "0")


@lru_cache(maxsize=2)
def _load(today: date | None) -> Pack:
    return Pack(PACK_DIR, today=today)


def pack() -> Pack:
    """The pack, read once; with DEMO_ROLL, once for each day."""
    return _load(date.today() if ROLL else None)


def _widget_response(widget: Widget, query: dict) -> Response:
    data = widget.data(pack(), query)
    if widget.view == "markdown":
        return PlainTextResponse(data, media_type="text/markdown")
    if widget.view == "pdf":
        return Response(data, media_type="application/pdf")
    if widget.view not in ROW_VIEWS or MODE != BUILTIN or query.get("raw") == "true":
        return JSONResponse(data)
    theme = query.get("theme", "dark")
    if widget.view == "table":
        return HTMLResponse(render.table(data, widget.spec(pack()), theme))
    if widget.view == "chart":
        return HTMLResponse(render.chart(data, widget.spec(pack()), theme))
    return HTMLResponse(render.figures(data, theme))


def _add_source(app: FastAPI, source: Source) -> None:
    prefix = f"/{source.path}"
    app.get(f"{prefix}/widgets.json")(lambda: JSONResponse(source.widgets_json(pack(), MODE)))
    app.get(f"{prefix}/apps.json")(lambda: JSONResponse(source.apps(pack())))

    def widget_route(widget: Widget):
        def answer(request: Request) -> Response:
            return _widget_response(widget, dict(request.query_params))

        return answer

    def option_route(options):
        def answer(request: Request) -> Response:
            return JSONResponse(options(pack(), dict(request.query_params)))

        return answer

    def picture_route(path: Path):
        return lambda: FileResponse(path, media_type="image/png")

    for widget in source.widgets:
        app.get(f"{prefix}/{widget.id}")(widget_route(widget))
    for name, options in source.options.items():
        app.get(f"{prefix}/{name}")(option_route(options))
    for path in sorted(PICTURES.glob(f"{source.path}-*.png")):
        app.get(f"{prefix}/pictures/{path.name}")(picture_route(path))


def create_app() -> FastAPI:
    if MODE not in MODES:
        raise SystemExit(f"WIDGET_TYPES is {MODE!r}; it must be one of {', '.join(MODES)}")
    try:
        loaded = pack()
    except PackError as error:
        raise SystemExit(f"DEMO_PACK: {error}") from None

    app = FastAPI(title=f"{loaded.fund} demo data", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/")
    def root() -> dict:
        current = pack()
        return {
            "fund": current.fund,
            "as_of": current.as_of,
            "data": current.kind,
            "widget_types": MODE,
            "sources": [{"name": s.name, "path": f"/{s.path}"} for s in SOURCES],
        }

    for source in SOURCES:
        _add_source(app, source)

    @app.exception_handler(BadRequest)
    def bad_request(request: Request, error: BadRequest) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=400)

    routes = {route.path for route in app.routes if "GET" in getattr(route, "methods", ())}

    @app.middleware("http")
    async def route_check(request: Request, call_next):
        # FINOS Workspace asks OPTIONS of each route when it tests a connection.
        if request.method == "OPTIONS":
            return Response(status_code=204 if request.url.path in routes else 404)
        return await call_next(request)

    return app


app = create_app()
