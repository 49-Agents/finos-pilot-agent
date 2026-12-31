"""The typed items that the built-in agent of FINOS Workspace takes from a tool.

Each is a text item of an MCP result whose text is a JSON object with `$agent_kind` (their
agent/mcp-server/src/lib/typed.ts). `model_context` replaces every other text the model would read of the result,
the description of a table included, so a summary has to say all that the model needs.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from mcp.types import TextContent

Items = list[TextContent]


def _item(kind: str, **content: Any) -> TextContent:
    return TextContent(type="text", text=json.dumps({"$agent_kind": kind, **content}, ensure_ascii=False))


def artifact(name: str, description: str, content: str) -> TextContent:
    """An HTML document that the chat shows as a card."""
    shown = {"type": "html", "uuid": str(uuid.uuid4()), "name": name, "description": description, "content": content}
    return _item("artifact", artifact=shown)


def sqlite_table(name: str, rows: list[dict[str, Any]]) -> TextContent:
    """Rows that the agent can query with its `execute_sql`."""
    return _item("sqlite_table", name=name, rows=rows)


def model_context(summary: str) -> TextContent:
    return _item("model_context", summary=summary)


def error(code: str, message: str) -> TextContent:
    return _item("error", error={"code": code, "message": message, "retryable": False})
