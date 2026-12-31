"""Every item shape of their protocol, turned into tables, texts, notes and failures.

An entry is one element of a tool message's `data`: {"items": [...]} with items that hold
`content` (text, or already parsed rows) or `url`, or {"error_type", "content"}.
"""

import base64
import binascii
import json
from collections.abc import Callable

from .figures import figure_parts, is_figure
from .files import csv_frame, extension_of, read_file, sniff_csv
from .markup import html_parts, markdown_parts
from .numbers import format_number
from .parts import Failure, Note, TextPart
from .tables import flatten, from_matrix, from_records, looks_like_header

Fetch = Callable[[str], bytes]

_FILE_TYPES = frozenset({"pdf", "xlsx", "xlsm", "xls", "docx", "png", "jpg", "jpeg", "webp", "gif"})
_LONG_TEXT = 200
_MAX_DEPTH = 6


def entry_parts(entry, fetch: Fetch | None = None) -> list:
    if isinstance(entry, dict):
        if isinstance(entry.get("items"), list):
            return [part for item in entry["items"] for part in _guarded(item_parts, item, fetch)]
        if entry.get("error_type"):
            return [Failure(str(entry["error_type"]), str(entry.get("content", "")))]
        if "content" in entry or "url" in entry:
            return _guarded(item_parts, entry, fetch)
    return _guarded(structured_parts, entry)


def _guarded(read, *args) -> list:
    """Data we cannot make sense of becomes a failure of that item, not of the run."""
    try:
        return read(*args)
    except Exception as error:
        return [Failure("unreadable_data", f"{type(error).__name__}: {error}")]


def item_parts(item, fetch: Fetch | None = None) -> list:
    if not isinstance(item, dict):
        return structured_parts(item)
    if "content" not in item and "url" not in item and "file" not in item:
        if item.get("error_type"):
            return [Failure(str(item["error_type"]), str(item.get("message", "")))]
        return structured_parts(item)
    if item.get("error_type"):
        return [Failure(str(item["error_type"]), str(item.get("content", "")))]

    fmt = item.get("data_format") if isinstance(item.get("data_format"), dict) else {}
    data_type = str(fmt.get("data_type") or "").lower()
    parse_as = str(fmt.get("parse_as") or "").lower()
    filename = fmt.get("filename")

    if isinstance(item.get("file"), dict):  # a plugin's file
        file = item["file"]
        name = file.get("name")
        return _decoded(file.get("base64"), extension_of(name) or data_type, name)

    content, url = item.get("content"), item.get("url")
    if content is None:
        if not url:
            return []
        extension = data_type if data_type not in ("", "object", "json") else ""
        extension = extension or extension_of(filename, url)
        label = filename or (f"a {extension} file" if extension else "a file")
        if fetch is None:
            return [Note(f"{label}: listed, but its contents were not read")]
        try:
            data = fetch(url)
        except Exception as error:  # the fetcher is the caller's, with its own errors
            return [Failure("fetch_failed", f"{label} could not be downloaded: {error}")]
        return read_file(data, extension)

    if not isinstance(content, str):
        return structured_parts(content)
    if data_type in _FILE_TYPES:
        return _decoded(content, data_type, filename)
    if data_type == "svg":
        return [Note("an image (svg); it cannot be read as data")]
    if data_type == "csv":
        frame = csv_frame(content)
        return [frame] if frame else []
    if data_type == "html" or parse_as == "html":
        return html_parts(content)
    if data_type in ("md", "txt"):
        return markdown_parts(content)

    start = content.lstrip()[:15].lower()
    if start.startswith(("[", "{")):
        try:
            return structured_parts(json.loads(content))
        except (ValueError, RecursionError):
            pass
    if start.startswith(("<!doctype html", "<html", "<body", "<head", "<table", "<div", "<section")):
        return html_parts(content)
    if frame := sniff_csv(content):
        return [frame]
    return markdown_parts(content)


def _decoded(content, extension: str, filename: str | None) -> list:
    try:
        data = base64.b64decode(content or "", validate=False)
    except (binascii.Error, ValueError, TypeError):
        data = b""
    if not data:
        return [Failure("unreadable_file", f"{filename or 'the file'} arrived empty or garbled")]
    return read_file(data, extension)


def _lines(record: dict) -> str:
    return "\n".join(
        f"{key}: {value if isinstance(value, str) else format_number(value)}"
        for key, value in flatten(record).items()
        if value is not None
    )


def _scalar_list(value) -> bool:
    return isinstance(value, list) and all(not isinstance(v, (dict, list)) for v in value)


def structured_parts(value, name: str | None = None, depth: int = 0) -> list:
    """Parsed JSON as tables where it has rows, and as text where it does not."""
    if value is None or value == [] or value == {}:
        return []
    if isinstance(value, str):
        if value.lstrip().startswith(("[", "{")):
            try:
                return structured_parts(json.loads(value), name, depth + 1)
            except (ValueError, RecursionError):
                pass
        return markdown_parts(value)
    if isinstance(value, (bool, int, float)):
        return [TextPart(f"{name or 'value'}: {format_number(value)}")]
    if depth > _MAX_DEPTH:
        return [TextPart(json.dumps(value, ensure_ascii=False, default=str), name)]
    if isinstance(value, list):
        return _list_parts(value, name, depth)
    return _dict_parts(value, name, depth)


def _list_parts(value: list, name: str | None, depth: int) -> list:
    if all(isinstance(v, str) for v in value):
        if any(v.lstrip().startswith(("[", "{", "|", "#", "<")) or "\n" in v for v in value):
            return [part for v in value for part in structured_parts(v, name, depth + 1)]
        if max(map(len, value)) > _LONG_TEXT:
            return [TextPart("\n\n".join(value), name)]
    if all(isinstance(v, dict) for v in value):
        if any("$agent_kind" in v for v in value):
            return [part for v in value for part in _dict_parts(v, name, depth + 1)]
        if all("data_format" in v and ("content" in v or "url" in v) for v in value):
            return [part for v in value for part in item_parts(v)]
        return [from_records(value, name)]
    if all(isinstance(v, list) for v in value):
        header, body = value[0], value[1:]
        if all(isinstance(h, str) for h in header) and looks_like_header(header, body):
            return [from_matrix(header, body, name)]
        return [from_matrix([], value, name)]
    return [from_records([v if isinstance(v, dict) else {"value": v} for v in value], name)]


def _typed_item(item: dict) -> list:
    """The kinds an MCP tool may return (their tool-results protocol)."""
    kind = item.get("$agent_kind")
    if kind == "sqlite_table":
        rows = [row for row in item.get("rows") or [] if isinstance(row, dict)]
        return [from_records(rows, item.get("name"))] if rows else []
    if kind == "model_context":
        return [TextPart(str(item.get("summary", "")))]
    if kind == "error":
        error = item.get("error") or {}
        return [Failure(str(error.get("code", "error")), str(error.get("message", "")))]
    if kind == "artifact":
        artifact = item.get("artifact") or {}
        if artifact.get("type") == "html" and artifact.get("content"):
            return html_parts(artifact["content"])
    return []


def _dict_parts(value: dict, name: str | None, depth: int) -> list:
    if "$agent_kind" in value:
        return _typed_item(value)
    if "error_type" in value and value.keys() <= {"error_type", "content", "message"}:
        return [Failure(str(value["error_type"]), str(value.get("content") or value.get("message", "")))]
    if "ok" in value and "command" in value:  # a result of their workspace tools, still wrapped
        if not value["ok"]:
            error = value.get("error") or {}
            return [Failure(str(error.get("code", "error")), str(error.get("message") or value.get("message", "")))]
        return _unwrapped(value.get("data"), name, depth)
    if isinstance(value.get("items"), list) and value["items"] and all(
        isinstance(v, dict) and ("content" in v or "url" in v) for v in value["items"]
    ):
        return entry_parts(value)
    if "data_format" in value and ("content" in value or "url" in value):
        return item_parts(value)
    if is_figure(value) and (parts := figure_parts(value, name)):
        return parts

    columns, data = value.get("columns"), value.get("data")
    if _scalar_list(columns) and isinstance(data, list) and data and all(isinstance(r, list) for r in data):
        return [from_matrix(columns, data, name)]

    values = list(value.values())
    if (
        len(value) > 1
        and all(_scalar_list(v) and v for v in values)
        and len({len(v) for v in values}) == 1
    ):
        return [from_matrix(list(value), [list(row) for row in zip(*values)], name)]

    tables = {
        key: v
        for key, v in value.items()
        if isinstance(v, list) and v and all(isinstance(row, (dict, list)) for row in v)
    }
    if tables:
        parts = []
        for key, rows in tables.items():
            parts.extend(structured_parts(rows, key, depth + 1))
        rest = {key: v for key, v in value.items() if key not in tables and v not in (None, [], {})}
        if rest:
            parts.append(TextPart(_lines(rest), name))
        return parts

    # {"alder": {...}, "birch": {...}}: one row for each key
    if len(value) > 1 and all(isinstance(v, dict) and v for v in values):
        first = values[0].keys()
        if all(len(first & v.keys()) * 2 >= len(first) for v in values) and all(
            not isinstance(x, dict) for v in values for x in v.values()
        ):
            return [from_records([{"key": key, **v} for key, v in value.items()], name)]

    long = {k: v for k, v in value.items() if isinstance(v, str) and (len(v) > _LONG_TEXT or "\n" in v)}
    if long:
        parts = [part for key, text in long.items() for part in structured_parts(text, key, depth + 1)]
        rest = {k: v for k, v in value.items() if k not in long}
        if rest:
            parts.append(TextPart(_lines(rest), name))
        return parts
    return [from_records([value], name)]


def _unwrapped(data, name: str | None, depth: int) -> list:
    """The `data` of a workspace tool result: for get_widget_data, a list of entries."""
    if isinstance(data, list) and data and all(
        isinstance(v, dict) and ("items" in v or "error_type" in v) for v in data
    ):
        return [part for entry in data for part in entry_parts(entry)]
    return structured_parts(data, name, depth + 1)
