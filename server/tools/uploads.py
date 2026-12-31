"""The upload route's handler: what the user attaches to a question.

Their browser cannot read an attached file back, and the next request names it without its bytes. So a file is read when it arrives: its tables and texts go into the chat's data at once,
and `read_data` answers with their cards, without a round trip. The bytes are not kept.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from typing import Any

from server.data.cards import Card
from server.data.files import MAX_FILE_BYTES, decode_text, extension_of
from server.tools.catalog import SHELF_LOCK, shelf_of

log = logging.getLogger("agent.uploads")

ORIGIN = "Attached file"
# Kinds that are no text and that the data gate still answers for.
_BINARY = frozenset({"png", "jpg", "jpeg", "webp", "gif", "bmp", "tif", "tiff", "pdf", "xlsx", "xlsm", "docx"})


@dataclass
class KeptFile:
    uuid: str
    name: str
    cards: list[Card]


def _failed(name: str, content: bytes, cards: list[Card]) -> bool:
    """Whether nothing of the file can be used, which their chat then shows."""
    if all(card.kind == "error" for card in cards):
        return True
    only_notes = all(card.kind in ("note", "error") for card in cards)
    return only_notes and extension_of(name) not in _BINARY and decode_text(content) is None


async def _take(chat: Any, upload: Any) -> dict[str, Any]:
    original = upload.filename or "file"
    name = original.replace("\\", "/").rsplit("/", 1)[-1].strip() or "file"
    file_uuid = str(uuid.uuid4())
    answer = {
        "original_file_name": original,  # their app finds its file again by this
        "stored_file_uuid": file_uuid,
        "url": "",
        "extension": extension_of(name),
        "failed": True,
    }
    try:
        content = await upload.read(MAX_FILE_BYTES + 1)
        if len(content) > MAX_FILE_BYTES:
            cards = [Card("error", name, body="too_large: the file is larger than 64 MB and was not read")]
            content = b""
        else:
            source = {"origin": ORIGIN, "widget_id": f"file-{file_uuid}"}
            cards = await asyncio.to_thread(chat.data.ingest_file, content, name, source)
    except Exception:  # one file must not cost the others
        log.exception("an attached file could not be taken in")
        return answer
    files = shelf_of(chat).files
    with SHELF_LOCK:  # two uploads of one chat may run at once
        files[file_uuid] = KeptFile(file_uuid, name, cards)
    return answer | {"failed": _failed(name, content, cards)}


async def receive(chat: Any, files: list[Any]) -> list[dict[str, Any]]:
    """Reads the files of one upload for the chat and returns their list: one entry per file, in order."""
    return [await _take(chat, upload) for upload in files]
