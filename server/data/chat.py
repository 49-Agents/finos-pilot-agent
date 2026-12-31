"""The gate: everything read for one chat is stored here, and only cards go to the model."""

import contextlib
import datetime
import json
import re
import threading
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field

from .cards import CARD_CHARS, Card, clip, column_stats, cut, grid
from .files import extension_of, read_file
from .items import Fetch, entry_parts
from .ledger import BARE, SQL_QUOTED, Ledger, Sources
from .numbers import format_number
from .parts import Failure, Note, TextPart
from .sql import QUERY_SECONDS, Database, DataError, quote
from .tables import Column, Frame, clean_name, from_matrix, header_scale
from .texts import Passage, TextIndex, chunks, outline

MAX_TABLE_ROWS = 200_000  # their own limit for a table
INLINE_ROWS = 40  # a longer result becomes a table and a card
RESULT_CHARS = 5000  # of one query result, leaving room under the 6,000 of a tool result
PASSAGE_CHARS = 5800
SAMPLE_ROWS = 5
TABLE_ROWS = 1000  # what `table` returns unless asked for more
_LISTED_CHARS = 1500  # of the list of what is loaded, in a refusal
# The ways a query can ask SQLite for the present, in which what stood in quotes is blanked, except the word itself.
_CLOCK = re.compile(
    r"'now'"
    r"|(?<![\w.])current_(?:date|time|timestamp)\b"
    r"|\b(?:date|time|datetime|julianday|unixepoch)\s*\(\s*\)"
    r"|\bstrftime\s*\([^(),]*\)"
    # A name in quotes that no column has is read as a text.
    r"|\b(?:date|time|datetime|julianday|unixepoch|strftime)\s*\([^()]*\"now\"",
    re.IGNORECASE,
)
_NO_ROOM = "too_large: the server's memory for data is full, so this was not loaded."
MOST_CITED = 3  # sources behind one sentence or table, when the server chooses them
_MOST_CHOICES = 500
_LONG_CELL = 300
_MAX_CELL_PASSAGES = 20_000
_OWN_NAME = re.compile(r"^[tdr]\d+(_\d+)?$")
# What SQLite calls a result column that the query gives no name: the words of its expression. These keep the
# unit and scale of the one column they are taken of, as in `round(AVG(t1.nav_eur_bn), 2)`.
_KEEPS_UNIT = re.compile(
    r"\s*(?:sum|avg|total|min|max|abs|round)\s*\((.*?)(?:,\s*\d+\s*)?\)\s*", re.IGNORECASE | re.DOTALL
)
_LEVEL = re.compile(r"\d\s*%\s*$")  # "VaR 95%" says how sure it is, and holds dollars
_OF_A_TABLE = re.compile(r'\s*(?:\w+\.)?"?(\w+)"?\s*')


@dataclass
class QueryResult:
    rows: list[list]  # at most INLINE_ROWS
    columns: list[str]
    total: int
    sources: list[str]  # the ids of the sources read, and of those the numbers typed into it came from, for citation
    table: str | None = None  # set when the result was kept as a table
    sid: str | None = None  # the derived source of that table
    card: Card | None = None
    cut: bool = False  # the query gave more rows than a table may hold
    typed: list[str] = field(default_factory=list)  # numbers it states that come from nothing this chat holds
    own: frozenset[float] = frozenset()  # the values of those, also of the ones in the kept results it read

    @property
    def text(self) -> str:
        """What the model reads."""
        origin = f" from {', '.join(self.sources)}" if self.sources else ""
        note = f"\nOnly the first {self.total} rows were kept." if self.cut else ""
        if self.card:
            saved = f"{self.total} rows{origin}, kept as table {self.table} (source {self.sid})."
            return f"{saved}{note}\n{self.card.render()}"
        if not self.rows:
            return f"No rows{origin}."
        head = f"{self.total} row{'s' * (self.total != 1)}{origin}:"
        return f"{head}\n{grid(self.columns, self.rows, 200)}{note}"


@dataclass
class _Table:
    sid: str
    columns: list[Column]
    card: Card
    own: frozenset[float] = frozenset()  # numbers the model typed from nowhere, when it is a kept result


@dataclass
class _Doc:
    sid: str
    card: Card


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _identity(source: dict) -> str:
    """The same widget or tool with the same arguments is the same source."""
    fields = [source.get(k) for k in ("kind", "origin", "widget_id", "input_args", "url")]
    if not source.get("widget_id"):
        fields.append(source.get("name"))
    return json.dumps(fields, sort_keys=True, default=str)


def _numbered(sid: str) -> str:
    """The table name that goes with a source: t11 for S11."""
    return f"t{sid[1:]}"


def _taken_of(name: str) -> str:
    """The column that an expression without a name of its own only sums up or rounds, else "" or a word."""
    while match := _KEEPS_UNIT.fullmatch(name):
        name = match[1]
    column = _OF_A_TABLE.fullmatch(name)
    return column[1].lower() if column else ""


@contextlib.contextmanager
def _reading():
    """The heap is shared by all chats, so even a small read can find it full for a moment."""
    try:
        yield
    except MemoryError:
        raise DataError(
            "too_big", "The server's memory for data is full at the moment. Try again shortly."
        ) from None


def _smaller(source: dict) -> str:
    """What helps when a source is too large. An attached file has no parameters."""
    if source["kind"] == "file":
        return "Attach a smaller file, or only the sheet or the rows you need."
    return "Narrow the widget's parameters or aggregate at the source."


def _params(input_args) -> str:
    if not isinstance(input_args, dict):
        return ""
    return ", ".join(
        f"{key}={value if isinstance(value, str) else json.dumps(value, default=str)}"
        for key, value in input_args.items()
        if value not in (None, "", [], {})
    )


def asks_the_clock(sql: str) -> bool:
    """Does a query ask the engine for the present? It would answer with the machine's clock, in UTC, and not with
    the user's day."""

    def blank(match: re.Match[str]) -> str:
        quoted = match[0]
        if quoted[0] in "-/":
            return " "  # a comment
        return f"{quoted[0]}now{quoted[0]}" if quoted[0] in "'\"" and quoted[1:-1].strip().lower() == "now" else " x "

    return bool(_CLOCK.search(SQL_QUOTED.sub(blank, sql)))


class ChatData:
    """The tables, texts, sources and numbers of one chat, in memory.

    Methods are synchronous and safe to call from a worker thread
    (`await asyncio.to_thread(data.query, sql)`).
    """

    def __init__(self, chat: str, *, query_seconds: float = QUERY_SECONDS, max_rows: int = MAX_TABLE_ROWS):
        self.chat = chat
        self.max_rows = max_rows
        self.sources: dict[str, dict] = {}
        self._lock = threading.RLock()
        self.ledger = Ledger(self._lock)  # the loop calls it while tools record from their threads
        self._database = Database(query_seconds)
        self._index = TextIndex()
        self._tables: dict[str, _Table] = {}
        self._docs: dict[str, _Doc] = {}
        self._identities: dict[str, str] = {}
        self._count = 0

    # ------------------------------------------------------------ reading in

    def ingest(self, entry, source: dict, fetch: Fetch | None = None) -> list[Card]:
        """Store one entry of a tool message's `data` and return its cards.

        `source` describes where it came from (kind, name, origin, widget_id,
        widget_uuid, dashboard_id, tab_id, input_args, url); this adds sid, fetched,
        rows and table. An entry that holds only errors gives error cards and no new
        source, and drops what an earlier read of it stored.
        """
        return self._store(entry_parts(entry, fetch), source)

    def ingest_file(self, content: bytes, filename: str, source: dict | None = None) -> list[Card]:
        """Store a file held as bytes, such as one the user attached."""
        source = {"kind": "file", "name": filename, "input_args": {}, **(source or {})}
        return self._store(read_file(content, extension_of(filename)), source)

    def _store(self, parts: list, source: dict) -> list[Card]:
        name = source.get("name") or source.get("widget_id") or "data"
        identity = _identity(source)
        with self._lock:
            if parts and all(isinstance(part, Failure) for part in parts):
                # Rows from before a failed read must not pass for current ones.
                if known := self._identities.get(identity):
                    self._forget(known)
                    self.sources[known].update(rows=None, table=None)
                return [Card("error", name, body=f"{p.error_type}: {clip(p.message, 500)}") for p in parts]


            sid = self._identities.get(identity) or self._new_sid()
            self._identities[identity] = sid
            self._forget(sid)
            record = {
                "sid": sid, "kind": "widget", "name": name, "origin": None, "widget_id": None,
                "widget_uuid": None, "dashboard_id": None, "tab_id": None, "input_args": {},
                **source,
                "fetched": _now(), "rows": None, "url": source.get("url"), "table": None,
            }
            record["name"] = name
            self.sources[sid] = record
            params = _params(record["input_args"])
            self.ledger.add_text(params, {sid})

            number = sid[1:]
            cards, tables, texts = [], 0, 0
            for part in parts:
                if isinstance(part, Frame) and part.columns:
                    title = f"{name}: {part.name}" if part.name and part.name != name else name
                    if len(part.rows) > self.max_rows:
                        cards.append(Card(
                            "error", title, sid,
                            body=f"too_large: more than {self.max_rows} rows, so none were loaded. {_smaller(record)}",
                        ))
                        continue
                    tables += 1
                    table = f"t{number}" if tables == 1 else f"t{number}_{tables}"
                    try:
                        cards.append(self._store_table(table, sid, title, part, {sid}, params))
                    except MemoryError:
                        self._drop(table)
                        cards.append(Card("error", title, sid, body=f"{_NO_ROOM} {_smaller(record)}"))
                        continue
                    record["table"] = record["table"] or table
                    record["rows"] = (record["rows"] or 0) + len(part.rows)
                elif isinstance(part, TextPart) and part.text.strip():
                    texts += 1
                    doc = f"d{number}" if texts == 1 else f"d{number}_{texts}"
                    try:
                        cards.append(self._store_text(doc, sid, part.name or name, part, params))
                    except MemoryError:
                        self._drop(doc)
                        cards.append(Card("error", part.name or name, sid, body=f"{_NO_ROOM} {_smaller(record)}"))
                elif isinstance(part, Note):
                    cards.append(Card("note", name, sid, body=part.message))
                elif isinstance(part, Failure):
                    cards.append(Card("error", name, sid, body=f"{part.error_type}: {clip(part.message, 500)}"))
            if not cards:
                record["rows"] = 0
                self.ledger.add(0, sources={sid})
                asked = f" (read with: {params})" if params else ""
                cards.append(Card("note", name, sid, body=f"returned no data{asked}."))
            return cards

    def _new_sid(self) -> str:
        self._count += 1
        return f"S{self._count}"

    def _forget(self, sid: str):
        """Drop what an earlier read of this source stored."""
        for name, info in [*self._tables.items(), *self._docs.items()]:
            if info.sid == sid:
                self._drop(name)

    def _drop(self, name: str):
        """Drop the table or text of this id, or what was stored of it."""
        self._database.drop(name)
        self._index.remove(name)
        self._docs.pop(name, None)
        if (info := self._tables.pop(name, None)) and self._is_kept(info.sid):
            self._database.connection.execute(f"DROP VIEW IF EXISTS {quote(_numbered(info.sid))}")

    def _store_table(
        self, table: str, sid: str, title: str, frame: Frame, sources: Collection[str], params: str = "",
        own: frozenset[float] = frozenset(),
    ) -> Card:
        """`sources` are those its numbers came from: itself, or what a kept result was worked out from. `own` are
        numbers in it that came from the model."""
        self._database.create(table, frame.columns, frame.rows)
        values = list(zip(*frame.rows)) if frame.rows else [() for _ in frame.columns]
        stats = [column_stats(column, list(v)) for column, v in zip(frame.columns, values)]
        card = Card(
            "table", title, sid, table, rows=len(frame.rows), columns=frame.columns,
            stats=stats, sample=frame.rows[:SAMPLE_ROWS], params=params, dropped=frame.dropped,
        )
        self._tables[table] = _Table(sid, frame.columns, card, own)
        self._index_long_cells(table, sid, title, frame)

        self.ledger.add(len(frame.rows), sources=sources)
        self.ledger.add(len(frame.columns), sources=sources)
        for stat in stats:
            column = stat.column
            for value in (stat.low, stat.high):
                self._record(value, column, sources, own)
            self.ledger.add(stat.distinct, sources=sources)
            self.ledger.add(stat.empty, sources=sources)
            for value in stat.values:
                self._record(value, column, sources, own)
        for row in card.sample:
            for value, column in zip(row, frame.columns):
                self._record(value, column, sources, own)
        return card

    def _record(self, value, column: Column, sources: Collection[str], own: frozenset[float]):
        if isinstance(value, str):
            if column.type == "text":
                self.ledger.add_text(value, sources, own)
        elif not _is_own(value, own):
            self.ledger.add(value, column.unit, column.scale, sources)

    def _index_long_cells(self, table: str, sid: str, title: str, frame: Frame):
        """News bodies and other long cells are searchable as passages."""
        long = [
            i for i, column in enumerate(frame.columns)
            if column.type == "text" and any(isinstance(r[i], str) and len(r[i]) > _LONG_CELL for r in frame.rows)
        ]
        if not long:
            return
        short = next(
            (i for i, column in enumerate(frame.columns) if column.type == "text" and i not in long), None
        )
        pieces = []
        for number, row in enumerate(frame.rows, start=1):
            label = clip(row[short], 100) if short is not None else f"row {number}"
            for i in long:
                if isinstance(row[i], str) and row[i].strip():
                    for heading, body in chunks(row[i]):
                        path = f"{label} > {heading}" if heading and heading != label else label
                        pieces.append((path, body, None, number))
            if len(pieces) >= _MAX_CELL_PASSAGES:
                break
        self._index.add(table, sid, title, pieces[:_MAX_CELL_PASSAGES])

    def _store_text(self, doc: str, sid: str, title: str, part: TextPart, params: str) -> Card:
        if part.pages:
            pieces = [(h, body, page, None) for page, text in part.pages for h, body in chunks(text)]
        else:
            pieces = [(h, body, None, None) for h, body in chunks(part.text)]
        self._index.add(doc, sid, title, pieces)
        text = part.text.strip()
        card = Card(
            "text", title, sid, doc, params=params, body=text[:CARD_CHARS], size=len(text),
            pages=len(part.pages), sections=outline(text)[:30],
        )
        self._docs[doc] = _Doc(sid, card)
        self.ledger.add_text(card.render(), {sid})
        return card

    # ------------------------------------------------------------ working with it

    def _is_kept(self, sid: str) -> bool:
        """Is this the source of a query's result, kept as a table?"""
        return self.sources.get(sid, {}).get("kind") == "derived"

    def _id_of(self, name: str) -> str:
        """The id of what the model calls `name`: its id, or for a kept result also `t` with the number of its
        source, as every table that was read is called, and the name it was saved under as it was given."""
        wanted = name.strip().lower()
        for known in (*self._tables, *self._docs):
            if known.lower() == wanted:
                return known
        for table, info in self._tables.items():
            if self._is_kept(info.sid) and wanted in (_numbered(info.sid), self.sources[info.sid]["name"].lower()):
                return table
        return name

    def query(self, sql: str, save_as: str | None = None) -> QueryResult:
        """One read-only SELECT over the chat's tables. Raises DataError.

        Its sources are the tables it read, and those of the known numbers that it states: a query made of nothing
        but figures of an earlier result has the sources they came from. A number it states out of nowhere stays the
        model's own, also when it comes back as a column, and is not recorded."""
        save_as = (save_as or "").strip() or None
        saved_table = self._saved_name(save_as) if save_as else None
        with self._lock:
            known, typed = self.ledger.typed(sql)
            try:
                names, rows, cut_off, read = self._database.select(sql, self.max_rows)
            except DataError as error:
                raise self._helpful(error) from None
            used_tables = {table: info for table, info in self._tables.items() if table.lower() in read}
            used = list(used_tables.values())
            read_from = self.base_sources(info.sid for info in used)
            brought = [ways for value, ways in known if ways and not (value < BARE and value.is_integer())]
            sources = self.base_sources([*read_from, *self.explain(brought, read_from)])
            rows = [
                [float(format(v, ".15g")) if isinstance(v, float) else
                 f"<{len(v)} bytes>" if isinstance(v, bytes) else v for v in row]
                for row in rows
            ]
            total, own = len(rows), self._own_numbers(typed, used_tables, rows)
            columns = self._result_columns(names, used, sql)
            result = QueryResult(rows[:INLINE_ROWS], names, total, sources, cut=cut_off, typed=typed, own=own)
            if save_as is not None or total > INLINE_ROWS or len(result.text) > RESULT_CHARS:
                self._keep(result, rows, columns, save_as, saved_table)
            self._record_result(result, columns, used)
            for value, _ in known:  # a limit or a threshold that the query names may stand in the answer
                self.ledger.add(value)
            return result

    def _own_numbers(self, typed: list[str], used: dict[str, _Table], rows: list[list]) -> frozenset[float]:
        """The numbers of a query that vouch for nothing when they come back in its result: those it states out of
        nowhere, and those of the kept results it read. One that a table it read holds was found there."""
        own = frozenset(map(float, typed)).union(*(info.own for info in used.values()))
        came_back = {abs(value) for row in rows for value in row if _is_own(value, own)} if own else set()
        return own - {
            number for number in came_back
            if any(self._holds(table, info, number) for table, info in used.items() if number not in info.own)
        }

    def own_numbers(self, sids: Iterable[str]) -> frozenset[float]:
        """The numbers in these kept results that the model typed from nowhere."""
        wanted = set(sids)
        return frozenset().union(*(info.own for info in self._tables.values() if info.sid in wanted))

    def _holds(self, table: str, info: _Table, number: float) -> bool:
        with _reading():
            return any(
                self._database.connection.execute(
                    f"SELECT 1 FROM {quote(table)} WHERE {quote(column.name)} IN (?1, -?1) LIMIT 1", (number,)
                ).fetchone()
                for column in info.columns if column.numeric
            )

    def _result_columns(self, names: list[str], used: list[_Table], sql: str) -> list[Column]:
        """A result column keeps the unit and scale of the column it is named after. Without one, it has what the
        name states that the query gave it: `amount / 1e6 AS revenue_usd_m` is in millions. A name that the query
        gave is the column's label, as it was written."""
        known = {c.name: c for info in used for c in info.columns}
        taken: set[str] = set()
        columns = []
        for name in names:
            clean = clean_name(name, taken)
            named = name.isidentifier() or any(f"{a}{name}{b}" in sql for a, b in ('""', "[]", "``", "''"))
            origin = known.get(clean) or known.get(name) or known.get(_taken_of(name))
            if origin:
                unit, scale = origin.unit, origin.scale
            elif named:
                unit, scale = header_scale(name)
                if unit == "%" and _LEVEL.search(name):
                    unit = None
            else:  # an expression without a name: the `(b)` of `SUM(b)` is a column, no billions
                unit, scale = None, 1
            columns.append(Column(clean, name if named else clean, unit=unit, scale=scale))
        return columns

    def _saved_name(self, save_as: str) -> str:
        """The table name for `save_as`; refused before anything runs or is numbered."""
        table = clean_name(save_as, set())
        if _OWN_NAME.match(table) or table.startswith("sqlite_"):  # ours, and SQLite's own
            raise DataError(
                "bad_name", f"'{clip(save_as, 60)}' is a reserved name. Save under a descriptive name."
            )
        return table

    def _keep(
        self, result: QueryResult, rows: list[list], units: list[Column],
        save_as: str | None, table: str | None,
    ):
        if table is None:
            sid = self._new_sid()
            table = f"r{sid[1:]}"
        else:
            # Saving under the same name again replaces that result and keeps its id.
            identity = f"derived:{table}"
            sid = self._identities.get(identity) or self._new_sid()
            self._identities[identity] = sid
            self._forget(sid)

        frame = from_matrix([c.name for c in units], rows)
        for column, unit in zip(frame.columns, units):
            column.label = unit.label
            if column.numeric:
                column.unit, column.scale = unit.unit or column.unit, unit.scale
        name = save_as or "Query result"
        try:
            result.card = self._store_table(table, sid, name, frame, result.sources, own=result.own)
            # Whoever saw "source S11" beside t1 to t10 also writes FROM t11.
            self._database.connection.execute(
                f"CREATE VIEW {quote(_numbered(sid))} AS SELECT * FROM {quote(table)}"
            )
        except MemoryError:
            self._drop(table)
            self.sources.pop(sid, None)
            raise DataError(
                "too_big",
                "There is no memory left to keep this result. Aggregate, or select fewer rows and columns.",
            ) from None
        self.sources[sid] = {
            "sid": sid, "kind": "derived", "name": name, "from": list(result.sources),
            "origin": None, "widget_id": None, "widget_uuid": None, "dashboard_id": None,
            "tab_id": None, "input_args": {}, "fetched": _now(), "rows": len(rows), "url": None,
            "table": table,
        }
        result.table, result.sid = table, sid
        result.columns = [column.name for column in frame.columns]

    def _record_result(self, result: QueryResult, columns: list[Column], used: list[_Table]):
        sources = result.sources
        self.ledger.add(result.total, sources=sources)
        scales = {c.scale for info in used for c in info.columns if c.scale != 1}
        for row in result.rows:
            for value, column in zip(row, columns):
                if isinstance(value, str):
                    self.ledger.add_text(value, sources, result.own)
                    continue
                if _is_own(value, result.own):
                    continue
                self.ledger.add(value, column.unit, column.scale, sources)
                # SUM(revenue_m) AS total is still in millions.
                for scale in scales if column.scale == 1 else ():
                    self.ledger.add(value, column.unit, scale, sources)

    def _helpful(self, error: DataError) -> DataError:
        """Tell the model what it could have asked for."""
        if "no such column" in error.message:
            listing = "; ".join(
                f"{table}({', '.join(c.name for c in info.columns[:40])})" for table, info in self._tables.items()
            )
            return DataError(error.code, f"{error.message}. The tables are: {cut(listing, _LISTED_CHARS)}")
        if "no such table" in error.message:
            listing = cut(", ".join(self._tables) or "none yet", _LISTED_CHARS)
            return DataError(error.code, f"{error.message}. The tables are: {listing}.")
        return error

    def search(self, text: str, within=None, limit: int = 6) -> list[Passage]:
        """Passages that match, best first. `within`: table ids, text ids or source ids."""
        with self._lock, _reading():
            docs = None
            if within:
                wanted = [within] if isinstance(within, str) else list(within)
                wanted += [self._id_of(name) for name in wanted]
                known = {**{t: i.sid for t, i in self._tables.items()}, **{d: i.sid for d, i in self._docs.items()}}
                docs = [doc for doc, sid in known.items() if doc in wanted or sid in wanted]
                if not docs:
                    asked = cut(", ".join(wanted), 200)
                    listed = cut(", ".join(self._docs) or "none", _LISTED_CHARS)
                    raise DataError("no_text", f"Nothing loaded is called {asked}. Texts: {listed}.")
            found, used = [], 0
            for passage in self._index.search(text, docs, max(1, min(limit, 20))):
                used += len(format_passages([passage])) + 2
                if used > PASSAGE_CHARS and found:
                    break
                sources = self.base_sources([passage.sid])
                self.ledger.add_text(passage.text, sources)
                self.ledger.add_text(passage.heading, sources)
                found.append(passage)
            return found

    def card(self, name: str) -> Card:
        """The card of a table or a text, by its id."""
        with self._lock:
            known = self._id_of(name)
            info = self._tables.get(known) or self._docs.get(known)
            if not info:
                have = cut(", ".join([*self._tables, *self._docs]) or "nothing yet", _LISTED_CHARS)
                raise DataError("no_table", f"Nothing loaded is called '{clip(name, 60)}'. Loaded: {have}.")
            return info.card

    def table(self, name: str, limit: int | None = TABLE_ROWS) -> tuple[list[Column], list[list]]:
        """The columns and first `limit` rows of a table, to draw or to pin; None gives every row.
        The table's card says how many rows there are."""
        with self._lock, _reading():
            known = self._id_of(name)
            info = self._tables.get(known)
            if not info:
                have = cut(", ".join(self._tables) or "none yet", _LISTED_CHARS)
                raise DataError("no_table", f"No table is called '{clip(name, 60)}'. Tables: {have}.")
            bound = -1 if limit is None else max(0, limit)
            cursor = self._database.connection.execute(f"SELECT * FROM {quote(known)} LIMIT ?", (bound,))
            return info.columns, [list(row) for row in cursor]

    def listing(self) -> list[dict]:
        """What is loaded, for the search over data."""
        with self._lock:
            return [
                {"id": name, "kind": info.card.kind, "name": info.card.name, "sid": info.sid,
                 "rows": info.card.rows, "columns": [c.name for c in info.card.columns]}
                for name, info in [*self._tables.items(), *self._docs.items()]
            ]

    def base_sources(self, sids) -> list[str]:
        """The sources behind these: a derived one stands for what it was computed from."""
        base: dict[str, None] = {}
        for sid in sids:
            source = self.sources.get(sid, {})
            for one in source.get("from") or ([sid] if source.get("kind") != "derived" else []):
                base.setdefault(one)
        return sorted(base, key=_number)


    def explain(self, figures: Iterable[set[Sources]], cited: Collection[str] = ()) -> list[str]:
        """The sources to cite for figures that `Ledger.origins` found: the fewest that explain all of them, those
        `cited` already before others. Of the same widget read twice the later read counts. Empty when figures
        call for more than three sources, or when two choices are equally good: then nobody can tell."""
        choices = _choices([_smallest(ways) for ways in figures])
        if not choices:
            return []
        costs = {choice: (len(choice.difference(cited)), len(choice)) for choice in choices}
        best = [choice for choice in choices if costs[choice] == min(costs.values())]
        with self._lock:
            if len({frozenset(map(self._widget, choice)) for choice in best}) > 1:
                return []
            latest = max(best, key=lambda choice: sorted(map(self._read_at, choice)))
        return sorted(latest, key=_number)

    def _widget(self, sid: str) -> str:
        """What a source is, whatever it was read with."""
        return _identity({**self.sources.get(sid, {}), "input_args": None})

    def _read_at(self, sid: str) -> tuple[str, int]:
        return str(self.sources.get(sid, {}).get("fetched")), _number(sid)


def _number(sid: str) -> int:
    return int(sid[1:])


def _is_own(value, own: frozenset[float]) -> bool:
    """Is a cell a number that the model typed itself? SQL writes a minus as an operator, so the sign says nothing."""
    return isinstance(value, (int, float)) and abs(value) in own


def _smallest(ways: set[Sources]) -> list[Sources]:
    """Without those that hold another one: what one source gives needs no second."""
    return [way for way in ways if not any(other < way for other in ways)]


def _choices(figures: list[list[Sources]]) -> set[Sources]:
    """The sets of at most MOST_CITED sources that hold one way of each figure, or none when there are too many
    to look through."""
    found: set[Sources] = set()
    seen: set[Sources] = set()
    to_try: list[Sources] = [frozenset()]
    while to_try:
        chosen = to_try.pop()
        if chosen in seen:
            continue
        seen.add(chosen)
        if len(seen) > _MOST_CHOICES:
            return set()
        open_ones = [ways for ways in figures if not any(way <= chosen for way in ways)]
        if not open_ones:
            found.add(chosen)
            continue
        # Each choice has to hold one of these, so nothing is missed by going on with one figure only.
        to_try += [both for way in min(open_ones, key=len) if len(both := chosen | way) <= MOST_CITED]
    return found


def format_passages(passages: list[Passage]) -> str:
    """What the model reads of a search."""
    if not passages:
        return "No passage matches."
    blocks = []
    for passage in passages:
        where = [f"[{passage.sid}]" if passage.sid else "", passage.doc, clip(passage.name, 60)]
        if passage.page:
            where.append(f"page {format_number(passage.page)}")
        if passage.heading:
            where.append(clip(passage.heading, 100))
        blocks.append(" · ".join(w for w in where if w) + "\n" + passage.text)
    return "\n\n".join(blocks)
