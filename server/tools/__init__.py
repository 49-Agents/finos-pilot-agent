"""The tools that need the user's browser or reach outside: the catalog, reading, the user's MCP tools and the
web, changes to the workspace, and the skills library. `uploads.receive` is the upload route's handler.
"""

from server.tools import build, catalog, library, outside, reads

TOOLS = [*catalog.TOOLS, *reads.TOOLS, *build.TOOLS, *library.TOOLS, *outside.TOOLS]
