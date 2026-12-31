"""Long text cut into passages, searched with SQLite's FTS5."""

import re
from dataclasses import dataclass

from .sql import connect

CHUNK_CHARS = 700
_STOPWORDS = frozenset(
    "a an and are as at be been but by did do does for from had has have how i in is it its "
    "me my of on or our show tell that the their them there these they this those to us was "
    "we were what when where which who why will with would you your about any can give".split()
)
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


@dataclass
class Passage:
    doc: str  # the id given at `add`: a text ("d2") or a table with long cells ("t1")
    sid: str | None
    name: str
    text: str
    heading: str = ""
    page: int | None = None
    row: int | None = None  # for a passage from a table cell, its rowid
    score: float = 0.0


def _split_long(paragraph: str) -> list[str]:
    """Cut at sentence ends, then at spaces, and only then in the middle."""
    pieces = []
    while len(paragraph) > CHUNK_CHARS:
        window = paragraph[:CHUNK_CHARS]
        cut = max((m.end() for m in re.finditer(r"[.!?][\"')\]]?\s", window)), default=0)
        if cut < CHUNK_CHARS // 3:
            cut = max(window.rfind("\n"), window.rfind(" ")) + 1
        if cut < CHUNK_CHARS // 3:
            cut = CHUNK_CHARS
        pieces.append(paragraph[:cut].strip())
        paragraph = paragraph[cut:].strip()
    pieces.append(paragraph)
    return pieces


def chunks(text: str) -> list[tuple[str, str]]:
    """(heading path, passage) pairs; a passage holds whole paragraphs where it can."""
    result: list[tuple[str, str]] = []
    path: list[tuple[int, str]] = []
    buffer: list[str] = []

    def flush():
        if buffer:
            result.append((" > ".join(title for _, title in path), "\n\n".join(buffer)))
            buffer.clear()

    for block in re.split(r"\n\s*\n", text):
        lines = block.strip().split("\n")
        while lines and (match := _HEADING.match(lines[0])):
            flush()
            level = len(match[1])
            path = [entry for entry in path if entry[0] < level] + [(level, match[2].strip())]
            lines = lines[1:]
        paragraph = "\n".join(lines).strip()
        if not paragraph:
            continue
        for piece in _split_long(paragraph):
            if sum(map(len, buffer)) + len(piece) > CHUNK_CHARS:
                flush()
            buffer.append(piece)
    flush()
    return result


def outline(text: str) -> list[str]:
    return [match[2].strip() for line in text.split("\n") if (match := _HEADING.match(line.strip()))]


class TextIndex:
    def __init__(self):
        self.connection = connect(self)
        self.connection.execute(
            "CREATE VIRTUAL TABLE passages USING fts5("
            "doc UNINDEXED, sid UNINDEXED, name, heading, body, page UNINDEXED, row UNINDEXED, "
            "tokenize = 'porter unicode61 remove_diacritics 2')"
        )

    def add(self, doc: str, sid: str | None, name: str, pieces):
        """`pieces`: (heading, passage, page, row) tuples."""
        self.connection.execute("BEGIN")
        try:
            self.connection.executemany(
                "INSERT INTO passages (doc, sid, name, heading, body, page, row) VALUES (?,?,?,?,?,?,?)",
                ((doc, sid, name, heading, body, page, row) for heading, body, page, row in pieces),
            )
            self.connection.execute("COMMIT")
        except BaseException:
            if self.connection.in_transaction:  # a full heap has already rolled it back
                self.connection.execute("ROLLBACK")
            raise

    def remove(self, doc: str):
        self.connection.execute("DELETE FROM passages WHERE doc = ?", (doc,))

    def search(self, query: str, docs: list[str] | None, limit: int) -> list[Passage]:
        words = list(dict.fromkeys(re.findall(r"\w+", query.lower())))
        words = [w for w in words if w not in _STOPWORDS] or words
        if not words or docs == []:
            return []
        terms = [f'"{w}"*' if len(w) >= 4 else f'"{w}"' for w in words[:32]]

        where, values = "passages MATCH ?", []
        if docs is not None:
            where += f" AND doc IN ({','.join('?' * len(docs))})"
            values = list(docs)
        statement = (
            "SELECT doc, sid, name, heading, body, page, row, "
            "bm25(passages, 0, 0, 0.3, 0.5, 1.0) AS rank "
            f"FROM passages WHERE {where} ORDER BY rank LIMIT ?"
        )

        found: dict[tuple, Passage] = {}
        # Passages that hold every word come first, then passages that hold some.
        for joined in (" AND ".join(terms), " OR ".join(terms)):
            for doc, sid, name, heading, body, page, row, rank in self.connection.execute(
                statement, (joined, *values, limit)
            ):
                found.setdefault(
                    (doc, body), Passage(doc, sid, name, body, heading or "", page, row, -rank)
                )
            if len(found) >= limit:
                break
        return list(found.values())[:limit]
