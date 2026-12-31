"""The MCP server of the helper tools: streamable HTTP at /mcp, without sessions, because no call needs another one.

The API of FINOS Workspace calls it for the user's browser, so it needs no rules for other origins. It has no sign-in:
it holds no data, and in the install it is reached inside the network of the compose project only.
"""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse

from helper_tools.tools import MOST_TEXT, TOOLS

NAME, TITLE, VERSION, PORT = "helper-tools", "Helper tools", "0.1.0", 6080
INSTRUCTIONS = (
    "Tools for exact work with numbers: read a table out of a text, calculate exactly, draw a chart, and check the "
    "figures of an answer against its sources before it is sent."
)


def make_server() -> MCPServer:
    server = MCPServer(NAME, title=TITLE, instructions=INSTRUCTIONS, version=VERSION)
    for tool in TOOLS:
        description = " ".join((tool.__doc__ or "").split())
        # Typed items are text items. With structured output beside them the browser would hand over only that.
        server.add_tool(
            tool, description=description, structured_output=False,
            annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
        )

    @server.custom_route("/health", methods=["GET"])
    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"ok": True, "version": VERSION})

    return server


def make_app() -> Starlette:
    # `host` is what the server listens on: at 127.0.0.1 the library would refuse calls to any other host name.
    return make_server().streamable_http_app(
        stateless_http=True, json_response=True, host="0.0.0.0", max_request_body_size=4 * MOST_TEXT
    )
