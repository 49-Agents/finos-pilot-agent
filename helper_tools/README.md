# Helper tools

Four tools for the built-in agent of FINOS Workspace, served over MCP. They bring it the parts our own agent works
with: the reader of tables, the exact sums, the charts and the check of figures.

| Tool | Takes | Gives |
|---|---|---|
| `table_from_text` | A text with a table: CSV, TSV, markdown, HTML, JSON | A table for `execute_sql`, with real numbers and dates, and what each column counts in |
| `check_numbers` | A draft answer and its sources | The figures that no source holds |
| `make_chart` | A title and rows | A line, bar or area chart in the chat |
| `exact_calc` | Named expressions, and rows for them | Exact results, rounded as people do |

The answers are typed items of their agent (`sqlite_table`, `artifact`, `model_context`, `error`), so a table lands in
the chat's SQL and a chart is drawn as a card. The tools answer from their arguments alone: nothing is stored, logged
or sent on.

## Start it

It is off unless `HELPER_TOOLS=1` is set:

    HELPER_TOOLS=1 python -m helper_tools

It needs the image of the Workspace API (`mcp` 2, `starlette`, `uvicorn`, `jsonschema`) and the folders `server/` and
`helper_tools/`. It listens on port 6080: MCP over streamable HTTP at `/mcp`, and `/health`.

It has no sign-in, so do not publish its port: whoever reaches it can use the tools, though there is nothing in them to
read. The API calls it for the user, and refuses a server on a private address unless `ALLOWED_MCP_HOSTNAMES` of the
API names its host. Then add it in the app as an MCP server with the address `http://our-tools:6080/mcp`.
