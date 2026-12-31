"""The chat's SQLite database: read-only queries, time and size limits, exact sums."""

import decimal
import math
import sqlite3
import sys
import time
import weakref

from .cards import cut
from .numbers import is_missing, parse_number
from .tables import Column

QUERY_SECONDS = 5.0
MAX_VALUE_BYTES = 10_000_000
# SQLite applies this to the whole process: every chat's tables and texts, and what the running
# queries need on top. A sort in memory cannot be interrupted, so this bounds its time too.
HEAP_BYTES = 512 * 1024 * 1024
# What the values of one result may take once Python holds them, where SQLite's limit no
# longer counts them: room for 200,000 rows of some twenty columns.
MAX_RESULT_BYTES = 300 * 1024 * 1024
MAX_MESSAGE_CHARS = 2000  # of any refusal; a tool result may hold 6,000
_QUOTED_CHARS = 60  # of a value quoted in a message
_CONTEXT = decimal.Context(prec=50)
_SQL_TYPES = {"integer": "INTEGER", "boolean": "INTEGER", "number": "REAL"}
_DENIED_FUNCTIONS = frozenset({"load_extension", "randomblob", "zeroblob", "fts3_tokenizer"})
_ALLOWED_PRAGMAS = frozenset({"table_info", "table_xinfo"})


class DataError(Exception):
    """A refusal or a mistake the model can act on. Its message is never long."""

    def __init__(self, code: str, message: str):
        message = cut(message, MAX_MESSAGE_CHARS)
        super().__init__(message)
        self.code = code
        self.message = message


def quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def connect(owner) -> sqlite3.Connection:
    """A private in-memory database, closed when its owner is freed."""
    connection = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    weakref.finalize(owner, connection.close)
    # Sorts and temporary tables stay in memory too, so that no query writes to the disk;
    # the heap limit is then what ends one that keeps growing.
    connection.execute("PRAGMA temp_store = MEMORY")
    connection.execute(f"PRAGMA hard_heap_limit = {HEAP_BYTES}")
    return connection


class Database:
    def __init__(self, seconds: float = QUERY_SECONDS):
        self.seconds = seconds
        self.connection = connect(self)
        self.connection.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        self.connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_VALUE_BYTES)
        self.connection.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 20_000)
        self.connection.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 200)
        self._refusals: list[DataError] = []  # why an aggregate of the running query gave up
        self._register_sums()

    def _register_sums(self):
        refusals = self._refusals

        def refuse(code: str, message: str):
            refusals.append(DataError(code, message))
            raise ValueError(code)  # SQLite stops the query; `_explain` gives the reason

        class Running:
            """SUM, AVG and TOTAL in decimal arithmetic, so that 48.20 + 61.75 is 109.95.

            Text values keep their unit in view: euros and dollars are not added."""

            def __init__(self):
                self.sum = decimal.Decimal(0)
                self.count = 0
                self.reals = 0
                self.units: dict[str, int] = {}  # of the numbers now in the sum, "" for none

            def step(self, value):
                self._add(value, 1)

            def inverse(self, value):
                self._add(value, -1)

            def _add(self, value, sign):
                if value is None or (isinstance(value, str) and is_missing(value)):
                    return
                unit = ""
                if isinstance(value, str):
                    number = parse_number(value)
                    if number is None:
                        shown = cut(value, _QUOTED_CHARS)
                        refuse(
                            "sql_error",
                            f"SUM/AVG met a value that is not a number: {shown!r}. "
                            "Filter those rows out with WHERE.",
                        )
                    value, unit = number.value, number.unit or ""
                if isinstance(value, float):
                    if not math.isfinite(value):
                        refuse("sql_error", f"SUM/AVG met a value that is not a finite number: {value!r}.")
                    # 15 digits drop the binary noise of a product such as 48.2 * 1200.
                    term = decimal.Decimal(format(value, ".15g"))
                    self.reals += sign
                else:
                    term = decimal.Decimal(value)
                if unit or term:  # a zero without a unit goes with any unit
                    held = self.units.get(unit, 0) + sign
                    if held:
                        self.units[unit] = held
                    else:
                        del self.units[unit]
                operation = _CONTEXT.add if sign > 0 else _CONTEXT.subtract
                self.sum = operation(self.sum, term)
                self.count += sign

            # Asked when a group or a window frame is complete, so only what is in it counts.
            def value(self):
                if len(self.units) > 1:
                    named = sorted(unit for unit in self.units if unit)
                    found = named + ["plain numbers"] * ("" in self.units)
                    refuse(
                        "mixed_units",
                        f"SUM/AVG cannot add different units: {' and '.join(found)}. Add one unit at "
                        f"a time: filter with WHERE (for example WHERE instr(column, '{named[0]}') > 0) "
                        "or GROUP BY the column that names the unit.",
                    )
                return self.result()

            def finalize(self):
                return self.value()

        class Sum(Running):
            def result(self):
                if not self.count:
                    return None
                if not self.reals and -(2**63) <= self.sum < 2**63:
                    return int(self.sum)
                return float(self.sum)

        class Average(Running):
            def result(self):
                return float(_CONTEXT.divide(self.sum, self.count)) if self.count else None

        class Total(Running):  # ours too, or it would add what SUM refuses; NULL over no rows
            def result(self):
                return float(self.sum)

        for name, aggregate in (("sum", Sum), ("avg", Average), ("total", Total)):
            self.connection.create_window_function(name, 1, aggregate)

    def create(self, table: str, columns: list[Column], rows: list[list]):
        """Replace `table` with these rows."""
        spec = ", ".join(f"{quote(c.name)} {_SQL_TYPES.get(c.type, 'TEXT')}" for c in columns)
        marks = ", ".join("?" * len(columns))
        cursor = self.connection.cursor()
        cursor.execute("BEGIN")
        try:
            cursor.execute(f"DROP TABLE IF EXISTS {quote(table)}")
            cursor.execute(f"CREATE TABLE {quote(table)} ({spec})")
            cursor.executemany(f"INSERT INTO {quote(table)} VALUES ({marks})", rows)
            cursor.execute("COMMIT")
        except BaseException:
            if self.connection.in_transaction:  # a full heap has already rolled it back
                cursor.execute("ROLLBACK")
            raise

    def drop(self, table: str):
        self.connection.execute(f"DROP TABLE IF EXISTS {quote(table)}")

    def select(self, sql: str, max_rows: int) -> tuple[list[str], list[list], bool, set[str]]:
        """(column names, rows, cut off?, lowercased names of the tables read)."""
        read: set[str] = set()

        def authorize(action, first, second, database, source):
            if action == sqlite3.SQLITE_READ:
                read.add((first or "").lower())
                return sqlite3.SQLITE_OK
            if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
                return sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_FUNCTION and (second or "").lower() not in _DENIED_FUNCTIONS:
                return sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_PRAGMA and (first or "").lower() in _ALLOWED_PRAGMAS:
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY

        if sql.lstrip()[:7].lower() == "explain":
            raise DataError("not_allowed", "Only a SELECT query can run here.")
        deadline = time.monotonic() + self.seconds
        self._refusals.clear()
        cursor = None
        try:
            pages = dict(
                self.connection.execute("SELECT rootpage, name FROM sqlite_master WHERE type = 'table'")
            )
            self.connection.set_authorizer(authorize)
            self.connection.set_progress_handler(lambda: time.monotonic() > deadline, 2000)
            cursor = self.connection.execute(sql)
            if cursor.description is None:
                raise DataError("not_allowed", "Only a SELECT query can run here.")
            names = [column[0] for column in cursor.description]
            rows, size = [], 0
            for row in cursor:  # one by one: large values must be counted as they arrive
                size += sum(map(sys.getsizeof, row))
                if size > MAX_RESULT_BYTES:
                    raise DataError(
                        "too_big",
                        "The result is too large to hold. Select fewer or shorter columns, "
                        "aggregate, or add a LIMIT.",
                    )
                rows.append(list(row))
                if len(rows) > max_rows:
                    break
            cursor.close()
            # The authorizer is silent about a table joined by USING or NATURAL; the
            # program SQLite runs opens every table it reads.
            for step in self.connection.execute(f"EXPLAIN {sql}"):
                opcode, page, database = step[1], step[3], step[4]
                if opcode in ("OpenRead", "ReopenIdx") and database == 0 and page in pages:
                    read.add(pages[page].lower())
            return names, rows[:max_rows], len(rows) > max_rows, read
        except (sqlite3.Error, sqlite3.Warning, OverflowError, MemoryError, ValueError) as error:
            raise self._explain(error, time.monotonic() > deadline) from None
        finally:
            if cursor is not None:
                cursor.close()
            self.connection.set_authorizer(None)
            self.connection.set_progress_handler(None, 0)

    def _explain(self, error: BaseException, late: bool) -> DataError:
        if self._refusals:
            return self._refusals[0]
        if isinstance(error, MemoryError):
            return DataError(
                "too_big",
                "The query needed more memory than this server allows and was stopped. "
                "Filter first, join tables on a key, and aggregate before sorting.",
            )
        message = str(error) or type(error).__name__
        if late and "interrupt" in message:
            return DataError(
                "timeout",
                f"The query ran longer than {self.seconds:g} seconds and was stopped. "
                "Filter first, and join tables on a key.",
            )
        if "not authorized" in message or "authorization" in message or "prohibited" in message:
            return DataError("not_allowed", "Only reading is allowed: one SELECT (or WITH ... SELECT).")
        if "one statement at a time" in message:
            return DataError("not_allowed", "Send one statement at a time.")
        if "too big" in message:
            return DataError("too_big", "A value in this query grew past 10 MB.")
        return DataError("sql_error", cut(message, 500))  # it may quote a name or a value
