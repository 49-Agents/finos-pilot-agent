"""The numbers the model was given, and the check of the numbers it writes.

A figure in an answer passes when some recorded value, rounded as the figure is written,
gives that figure: "$1.23M" for 1,234,567, "12.9 %" or "0.129" for 12.9.

Fund data mostly states its scale once, in a title, a header or the question: "Revenue in USD
million: Q1 12.1, Q2 13.4". So the scales that were stated are recorded too, and "13.4 million"
passes for the 13.4, while "13.4 billion" does not.

A number inside a name is no figure either. The data calls a column `var95`, the answer says
"VaR 95" or "95% value at risk", and neither states a value.

Each number is kept with the sources it came from, so that a figure can be cited: one source for what
was read, all of them together for what a query worked out, none for the user's own words.
"""

import bisect
import math
import re
import threading
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from decimal import Decimal

_CODES = "USD|EUR|GBP|JPY|CHF|CAD|AUD|NZD|SEK|NOK|DKK|HKD|SGD|CNY|INR|BRL|MXN|ZAR|KRW"
_MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|"
    r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
_DAY = r"(?:Mon|Tues?|Wed(?:nes)?|Thu(?:rs)?|Fri|Sat(?:ur)?|Sun)(?:day)?"
_TH = r"(?:st|nd|rd|th)?"
# A bare whole number below this is a count, a term or a name far more often than a value of the data. It stands in
# every source by chance, so it says nothing about where it is from.
BARE = 1000
# What makes a number a value of its own: a percent sign, a scale, a unit.
_SUFFIX = (
    r"(?:\s?%|\s?(?:percentage\ points?|percent|pct|pp|basis\ points?|bps|bp)\b"
    r"|\s?(?:thousand|million|billion|trillion|bn|mn|mm|tn|mln|bln)\b"
    r"|x(?![A-Za-z])|[KkMmBbT](?![A-Za-z]))"
)
_NO_VALUE = rf"(?![.,]\d|{_SUFFIX})"  # the digits before it are not the beginning of a value
# A fenced code block, to its closing fence or the end. Backticks after an opening
# backtick fence make it inline code, and what inline code states is checked.
_FENCED = (
    r"^[ \t>]*(?:(?:[-*+]|\d{1,3}[.)])[ \t]+)?(?P<fence>`{3,}|~{3,})[^`\n]*$"
    r"(?s:.*?)(?:^[ \t>]*(?P=fence)[`~]*[ \t\r]*$|\Z)"
)
# Digits that are not figures: names, dates, references and fenced code.
_NOT_FIGURES = [
    re.compile(pattern, flags)
    for pattern, flags in (
        (_FENCED, re.MULTILINE),
        (r"\bhttps?://\S+", 0),
        (r"\[\s*(?:S?\d+)(?:\s*[,;]\s*S?\d+)*\s*\]", 0),  # [S2], [S1, S3]
        (r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", re.IGNORECASE),  # the id of a widget
        (r"\b\d{4}-\d{2}(?:-\d{2})?(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+\-]\d{2}:?\d{2})?)?\b", 0),
        (r"\b\d{1,2}[/.]\d{1,2}[/.]\d{2,4}\b|\b\d{4}/\d{1,2}/\d{1,2}\b", 0),
        # the first day of a range: "12–26 October", "between 12 and 26 October", "Monday 26 to Friday 30 October"
        (rf"(?<![\w.,$€£¥])(?:\d{{1,2}}{_TH}\s?(?:[-–—]|to|until|through)|(?<=between )\d{{1,2}}{_TH} and)\s?"
         rf"(?:the )?(?:{_DAY} )?(?=\d{{1,2}}{_TH}[ \-]{_MONTH}\b)", 0),
        (rf"\b{_MONTH}\.? \d{{1,2}}{_TH}(?:\s?[-–—]\s?| to | until | through )\d{{1,2}}{_TH}\b{_NO_VALUE}(?:,? \d{{4}})?", 0),
        (rf"\bbetween {_MONTH}\.? \d{{1,2}}{_TH} and \d{{1,2}}{_TH}\b{_NO_VALUE}(?:,? \d{{4}})?", 0),
        (rf"\b\d{{1,2}}(?:st|nd|rd|th)?[ \-]{_MONTH}\b\.?(?:[ \-,]+\d{{4}})?", 0),
        (rf"\b{_MONTH}\.? \d{{1,2}}(?:st|nd|rd|th)?\b{_NO_VALUE}(?:,? \d{{4}})?", 0),
        (r"\b\d{1,2}:\d{2}(?::\d{2})?(?:\s?[ap]\.?m\.?\b)?", re.IGNORECASE),
        (r"\bv?\d+\.\d+\.\d+(?:\.\d+)*\b", 0),
        (r"\b\d+(?:st|nd|rd|th)\b", re.IGNORECASE),
        (r"\b\d+-(?=[A-Za-z])", 0),  # 12-month, 10-K, 52-week
        (r"(?<=[A-Za-z])-\d+\b", 0),  # COVID-19
        (r"\b(?:S&P|FTSE|Russell|Nasdaq|NASDAQ|Nikkei|Stoxx|STOXX|DAX|CAC|ASX|SMI|IBEX|TSX|Dow)[ -]?\d{2,4}\b(?![.,]\d|\s?%)", 0),
        (r"\b401\(k\)", 0),
        # list and heading numbers: "1.", "2)", "**3.**"
        (r"^[ \t]*(?:#{1,6}[ \t]+|[-*][ \t]+)?(?:\*\*|__)?\d{1,3}[.)](?=[ \t*_])", re.MULTILINE),
        (r"\b(?:step|page|section|option|figure|chapter|phase|version|item|tier|row|tab)\s+#?\d+\b", re.IGNORECASE),
    )
]
# "Q3 2026" and "FY26" are names, "Q2 13.4" is a quarter and its value. "Q2 13" may be either: in an
# answer it is not checked, in what the model was given its 13 is recorded.
_PERIOD = re.compile(rf"\b(?:Q[1-4]|H[12]|FY)\s?(?:['’]?\d{{2}}|(?:19|20)\d{{2}})\b{_NO_VALUE}", re.IGNORECASE)
_FIGURE = re.compile(
    rf"""
    (?<![A-Za-z_\d])(?<!\d[.,])
    (?P<sign>(?<![\w%)])[+\-−])?
    (?P<currency>(?:US|A|C|HK|NZ|S|R)?\$|[€£¥₹₩₽₺₪]|(?:{_CODES})\s?)?
    (?P<sign2>[+\-−])?
    (?P<number>
        \d{{1,3}}(?:\.\d{{3}})+,\d+            # 1.234,56
        |\d+,\d{{1,2}}(?=\s?%)                 # 12,5 %
        |\d{{1,3}}(?:[,'\u00a0\u202f]\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+
    )
    (?P<suffix>{_SUFFIX})?
    (?![A-Za-z_\d])(?![.,]\d)
    """,
    re.VERBOSE,
)
# In what was read, digits that are joined to a word belong to a name: var95, sma_200, var95_value.
_NAME = re.compile(r"(?<![A-Za-z\d])([A-Za-z][A-Za-z_]{1,59})(\d{1,4})(?![A-Za-z\d]|[.,]\d)")
# The words of an answer right before a number, and right behind it.
_WORDS = r"[A-Za-z]+(?:[ \-][A-Za-z]+){0,3}"
_WORDS_BEFORE = re.compile(rf"({_WORDS})[ (]*$")
_WORDS_BEHIND = re.compile(rf"[ )]*(?:[A-Za-z\d]+-day )?({_WORDS})")
_MAGNITUDE = {
    "thousand": 10**3, "k": 10**3,
    "million": 10**6, "m": 10**6, "mn": 10**6, "mm": 10**6, "mln": 10**6,
    "billion": 10**9, "b": 10**9, "bn": 10**9, "bln": 10**9,
    "trillion": 10**12, "t": 10**12, "tn": 10**12,
}
# Where a text names a scale. A single letter does so only beside a currency or alone in brackets, and
# after a code with a space only when it is small or in brackets: "USD B" is a share class.
_CODE = rf"(?<![A-Za-z])(?i:{_CODES})"
_STATED = [
    re.compile(pattern)
    for pattern in (
        r"(?<![A-Za-z])((?i:thousand|million|billion|trillion))(?i:s?)(?![A-Za-z])",  # in USD million
        r"(?<![A-Za-z])(bn|mn|tn|bln|mln)(?![A-Za-z])",
        r"[$€£¥₹₩₽₺₪]\s?((?i:mm|mn|bn|tn|[kmbt])|['’]?000)s?(?![A-Za-z\d\-])",  # $M, € bn, $000s
        rf"{_CODE}[\s_\-]?((?i:mm|mn|bn|tn)|[kmbt]|['’]?000)s?(?![A-Za-z\d\-])",  # USD m, EURm, usd_bn
        rf"{_CODE}\s?([KMBT])(?=\s*[)\]])",  # (USD M)
        r"[(\[]\s*in\s+((?i:mm|[kmbt]))\s*[)\]]",  # (in k)
        r"[(\[]\s*((?i:mm?)|['’]?000)s?\s*[)\]]",  # (m), (000s)
    )
]
_AFTER_A_NUMBER = re.compile(r"\d[\s_\-]?$")
_APPROXIMATE = re.compile(
    r"(?:\babout|\baround|\broughly|\bapproximately|\bapprox\.?|\bcirca|\bnearly|\balmost|\bsome|~|≈)\s*$",
    re.IGNORECASE,
)
_ROSE = re.compile(
    r"\b(?:up|rose|rises?|gain(?:ed|s)?|increas\w*|grew|grows?|climbed)\s+(?:by\s+|of\s+)?$",
    re.IGNORECASE,
)
_FELL = re.compile(
    r"\b(?:down|fell|falls?|declin\w*|decreas\w*|drop(?:ped|s)?|shrank|reduc\w*)\s+(?:by\s+|of\s+)?$",
    re.IGNORECASE,
)
# The numbers of a query. What stands in quotes is a name, a date or a text, unless it is nothing but a number.
SQL_QUOTED = re.compile(r"'((?:[^']|'')*)'|\"(?:[^\"]|\"\")*\"|`[^`]*`|\[[^\]]*\]|--[^\n]*|/\*.*?\*/", re.DOTALL)
_SQL_NUMBER = re.compile(r"(?<![\w.])(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+\-]?\d+)?(?![\w.])")
_LIMIT = re.compile(r"\b(?:limit|offset)\s+(\d+)", re.IGNORECASE)
_SUBSTR = re.compile(r"\bsubstr(?:ing)?\s*\(", re.IGNORECASE)
# Whole numbers that everyone in finance writes from memory: days of a year, in three ways of counting.
_DAYS_OF_A_YEAR = frozenset({252, 360, 365})
_NOT_FROM_THE_DATA = "Not from the data: "
_NAMED_AS_TYPED = re.compile(rf"^{_NOT_FROM_THE_DATA}.*$", re.MULTILINE)


Sources = frozenset[str]


@dataclass(frozen=True)
class Claim:
    """A figure of the answer."""

    text: str  # as written
    start: int
    end: int
    value: float


@dataclass(frozen=True)
class _Figure:
    start: int
    end: int
    digits: str  # the number without separators
    sign: int  # -1 or 1 as written, 0 when none is written
    currency: bool
    suffix: str  # "", "%", "bps", "x" or a magnitude

    @property
    def magnitude(self) -> int:
        return _MAGNITUDE.get(self.suffix, 1)

    @property
    def number(self) -> float:
        return float(Decimal(self.digits))


_RANK_HEADERS = frozenset({"#", "rank", "no", "no.", "nr", "nr."})


def _mask_ranks(text: str) -> str:
    """Blank the first cells of a markdown table that only numbers its rows."""
    lines = text.split("\n")
    ranking = False
    for index, line in enumerate(lines):
        match = re.match(r"(\s*\|)([^|]*)(\|.*)", line)
        if not match:
            ranking = False
            continue
        cell = match[2].strip().strip("*_").lower()
        if cell in _RANK_HEADERS:
            ranking = True
        elif ranking and cell.rstrip(".").isdigit():
            lines[index] = match[1] + " " * len(match[2]) + match[3]
    return "\n".join(lines)


def _digits(number: str) -> str:
    """A written number without separators, with a dot for its decimals."""
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+,\d+|\d+,\d{1,2}", number):
        number = number.replace(".", "").replace(",", ".")
    return re.sub(r"[,'\u00a0\u202f]", "", number)


def _stated_scales(text: str) -> tuple[set[int], set[int]]:
    """The scales a text names anywhere, and of them those it names for all its numbers, in a heading or a
    title: not behind a number, as in "$52.1M" or "13.4 million"."""
    everywhere, for_all = set(), set()
    for pattern in _STATED:
        for match in pattern.finditer(text):
            word = match[1].lstrip("'’").lower()
            scale = 1000 if word == "000" else _MAGNITUDE[word]
            everywhere.add(scale)
            if not _AFTER_A_NUMBER.search(text, max(0, match.start() - 2), match.start()):
                for_all.add(scale)
    return everywhere, for_all


def _figures(text: str, *masks: re.Pattern) -> list[_Figure]:
    """The figures of a text. `masks` match what is no figure either, besides the usual."""
    masked = _mask_ranks(text)
    for pattern in (*_NOT_FIGURES, *masks):
        masked = pattern.sub(lambda m: " " * len(m[0]), masked)
    found = []
    for match in _FIGURE.finditer(masked):
        suffix = (match["suffix"] or "").strip().lower()
        if suffix in ("%", "percent", "pct", "pp") or suffix.startswith("percentage"):
            suffix = "%"
        elif suffix in ("bp", "bps") or suffix.startswith("basis"):
            suffix = "bps"
        signs = (match["sign"] or "") + (match["sign2"] or "")
        found.append(
            _Figure(
                match.start(),
                match.end(),
                _digits(match["number"]),
                0 if not signs else 1 if signs == "+" else -1,
                bool(match["currency"]),
                suffix,
            )
        )
    return found


def named_as_typed(numbers: list[str]) -> str:
    """What the model reads below a result about the numbers it wrote into the query from its own head. This line
    is the one part of a result whose numbers are not recorded."""
    return f"{_NOT_FROM_THE_DATA}{', '.join(numbers)}. If it is your own assumption, say so in the answer."


def _numbers_in(sql: str) -> list[str]:
    """The numbers a query states, as written. Where it cuts a text (`substr(body, 1, 5000)`) and how many rows it
    asks for says nothing about the data."""
    bare = SQL_QUOTED.sub(lambda m: f" {m[1]} " if m[1] and _SQL_NUMBER.fullmatch(m[1].strip()) else " ", sql)
    bare = _LIMIT.sub(lambda m: m[0] if _is_constant(m[1]) else " ", bare)
    for call in reversed(list(_SUBSTR.finditer(bare))):  # from the last, so that what is cut out moves none before
        depth, start = 1, None
        for at in range(call.end(), len(bare)):
            depth += {"(": 1, ")": -1}.get(bare[at], 0)
            if depth == 1 and bare[at] == "," and start is None:
                start = at
            if depth == 0:
                bare = bare[: start or at] + bare[at:]
                break
    return list(dict.fromkeys(match[0] for match in _SQL_NUMBER.finditer(bare)))


def _is_constant(digits: str) -> bool:
    """A number that needs no source: at most two significant digits, a power of ten, the days of a year."""
    significant = digits.replace(".", "").lstrip("0")
    power_of_ten = significant.rstrip("0") == "1"
    return len(significant) <= 2 or power_of_ten or float(digits) in _DAYS_OF_A_YEAR


def _is_figure(figure: _Figure, raw: str) -> bool:
    """False for years and tenors, which are written with digits but claim nothing."""
    plain = not (figure.sign or figure.currency or figure.suffix)
    if plain and re.fullmatch(r"(?:19|20)\d\d|2100", raw):
        return False
    if raw[-1] in "Mm" and figure.suffix == "m" and not figure.currency:
        if "." not in figure.digits and int(figure.digits) <= 30:
            return False  # "3M", "18M": months
    return True


def _before(figure: _Figure, text: str) -> str:
    """The words in front of a figure: "rose **5.4%**" and "about `1,200`" say what they would say without the
    marks."""
    return re.sub(r"[*_`]", "", text[max(0, figure.start - 32) : figure.start])


def _names_beside(figure: _Figure, answer: str) -> set[str]:
    """What the words next to a number may call, in small letters, if the number is part of a name: the word in
    front, "VaR 95". A level of confidence may stand on either side and with the words written out:
    "95% VaR", "value at risk (95%)"."""
    if figure.sign or figure.currency or not figure.digits.isdecimal():
        return set()
    level = figure.suffix == "%" and 90 <= int(figure.digits) < 100
    if figure.suffix and not level:
        return set()
    before = _WORDS_BEFORE.search(re.sub(r"[*_`]", "", answer[max(0, figure.start - 48) : figure.start]))
    words = re.findall("[a-z]+", before[1].lower()) if before else []
    names = set(words[-1:])
    if level:
        names |= {"".join(word[0] for word in words[-count:]) for count in (2, 3, 4) if count <= len(words)}
        behind = _WORDS_BEHIND.match(re.sub(r"[*_`]", "", answer[figure.end : figure.end + 64]))
        words = re.findall("[a-z]+", behind[1].lower()) if behind else []
        names |= set(words[:1])
        names |= {"".join(word[0] for word in words[:count]) for count in (2, 3, 4) if count <= len(words)}
    return names


class _Pool:
    def __init__(self):
        # Where each value was found: every entry gives it by itself, an entry of two sources both together.
        self._values: dict[float, set[Sources]] = {}
        self._sorted: list[float] | None = None

    def add(self, value: float, sources: Sources):
        if value not in self._values:
            self._values[value] = set()
            self._sorted = None
        if sources:
            self._values[value].add(sources)

    def near(self, target: float, tolerance: float) -> list[set[Sources]]:
        """Where the values this close to `target` were found, one entry for each value."""
        if self._sorted is None:
            self._sorted = sorted(self._values)
        slack = tolerance + 1e-9 * max(1.0, abs(target))
        first = bisect.bisect_left(self._sorted, target - slack)
        last = bisect.bisect_right(self._sorted, target + slack)
        return [self._values[value] for value in self._sorted[first:last]]


class Ledger:
    """Safe to share between threads. `lock`, when given, must be reentrant."""

    def __init__(self, lock=None):
        self._lock = lock or threading.RLock()
        self._plain = _Pool()
        self._fractional = _Pool()  # the plain values that are not whole numbers
        self._percent = _Pool()
        self._scaled = _Pool()  # values under a heading like "($M)", written out
        self._scales: set[int] = set()  # every scale that was stated, wherever it was
        self._names: dict[str, set[str]] = {}  # the words of names by the number behind them: 95 is var's

    def add(self, value, unit: str | None = None, scale: int = 1, sources: Iterable[str] = ()):
        """Record one number and the sources it came from; anything that is not a finite number is ignored."""
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return
        try:
            number = float(value)
        except OverflowError:
            return
        if not math.isfinite(number):
            return
        sources = frozenset(sources)
        with self._lock:
            if unit == "%":
                self._percent.add(number, sources)
            else:
                self._plain.add(number, sources)
                if not number.is_integer():
                    self._fractional.add(number, sources)
            if unit == "bps":
                self._percent.add(number / 100, sources)
            if scale != 1:
                self._scaled.add(number * scale, sources)
                self._scales.add(scale)

    def add_text(self, text: str, sources: Iterable[str] = (), own: Collection[float] = ()):
        """Record every number, every scale and every name with a number in a text the model was given from
        `sources`, or that the user wrote. Not the numbers of `own`: the model's, which the text only gives back."""
        text, sources = _NAMED_AS_TYPED.sub("", str(text)), frozenset(sources)
        figures = _figures(text)
        scales, for_all = _stated_scales(text)
        with self._lock:
            self._scales |= scales
            for name in _NAME.finditer(text):
                # "VaR 95" may have become va_r_95, and one_day_var_95 is still the VaR.
                words = [word for word in name[1].lower().split("_") if word]
                joined = {"".join(words[at:]) for at in range(len(words))}
                self._names.setdefault(name[2], set()).update(joined)
            for figure in figures:
                value = figure.number * figure.magnitude * (figure.sign or 1)
                if abs(value) in own:
                    continue
                self.add(value, figure.suffix if figure.suffix in ("%", "bps") else None, sources=sources)
                if figure.magnitude != 1 and _is_figure(figure, text[figure.start : figure.end]):
                    self._scales.add(figure.magnitude)
                for scale in for_all if not figure.suffix else ():
                    self.add(value, scale=scale, sources=sources)
                if not figure.sign and _FELL.search(_before(figure, text)):  # "down 8%" states a change of -8
                    self.add(-value, figure.suffix if figure.suffix in ("%", "bps") else None, sources=sources)

    def typed(self, sql: str) -> tuple[list[tuple[float, set[Sources]]], list[str]]:
        """The numbers a query states. First those that were known before it, each with the sets of sources that give
        it, any one of them by itself; a plain constant comes from none. Then, as written, those that come from
        nothing this chat holds. To be asked before the query runs."""
        known, new = [], []
        with self._lock:
            for written in _numbers_in(sql):
                digits = f"{Decimal(written):f}"
                digits = digits.rstrip("0").rstrip(".") if "." in digits else digits
                if _is_constant(digits):
                    known.append((float(digits), set()))
                elif found := self._behind(digits):
                    known.append((float(digits), set().union(*found)))
                else:
                    new.append(written)
        return known, new

    def _behind(self, digits: str) -> list[set[Sources]]:
        """Where a number that stands in a query was found, one entry for each value that gives it."""
        number, tolerance = float(digits), 0.5 * 10 ** -len(digits.partition(".")[2])
        found = self._accounts_for(_Figure(0, 0, digits, 0, False, ""), "")
        if not any(found):
            found = [*found, *(ways for sign in (1, -1) for ways in self._scaled.near(sign * number, tolerance))]
        return found

    def check(self, answer: str) -> list[Claim]:
        """The figures of `answer` that nothing recorded accounts for, in order."""
        with self._lock:
            return [
                claim for claim, found, is_name in self._read(answer) if not found and not is_name
            ]

    def origins(self, answer: str) -> list[tuple[Claim, set[Sources]]]:
        """Where the figures of `answer` were found, in order: for each the sets of sources that give it, any one
        of them by itself. An empty one is for a figure that nobody but the user stated."""
        with self._lock:
            return [
                (claim, set().union(*found)) for claim, found, is_name in self._read(answer) if found and not is_name
            ]

    def _read(self, answer: str) -> Iterator[tuple[Claim, list[set[Sources]], bool]]:
        """Each figure of `answer`, where the values that account for it were found, and whether it is a part of a
        name."""
        for figure in _figures(answer, _PERIOD):
            written = answer[figure.start : figure.end]
            if _is_figure(figure, written):
                value = figure.number * figure.magnitude * (figure.sign or 1)
                is_name = bool(self._names.get(figure.digits, set()) & _names_beside(figure, answer))
                claim = Claim(written, figure.start, figure.end, value)
                yield claim, self._accounts_for(figure, answer), is_name

    def _accounts_for(self, figure: _Figure, answer: str) -> list[set[Sources]]:
        """Where the recorded values that give the figure were found, one entry for each; none when none does."""
        before = _before(figure, answer)
        number = figure.number
        decimals = len(figure.digits.partition(".")[2])
        tolerance = 0.5 * 10**-decimals
        if not decimals and _APPROXIMATE.search(before):
            zeros = len(figure.digits) - len(figure.digits.rstrip("0"))
            tolerance = max(tolerance, min(0.5 * 10**zeros, 0.05 * number))

        # (pool, factor): a recorded value r accounts for the figure when r * factor is it.
        if figure.suffix == "%":
            ways = [(self._plain, 1), (self._percent, 1), (self._plain, 100)]
        elif figure.suffix == "bps":
            ways = [(self._plain, 1), (self._percent, 100), (self._plain, 100), (self._plain, 10_000)]
        elif figure.magnitude != 1:
            number *= figure.magnitude
            tolerance *= figure.magnitude
            ways = [(self._plain, 1), (self._scaled, 1)]
            if figure.magnitude in self._scales:  # "13.4 million" for a 13.4 under "in USD million"
                ways.append((self._plain, figure.magnitude))
        else:
            ways = [(self._plain, 1), (self._percent, 1)]
            if decimals >= 2 and number < 1:  # a fraction: 0.129 for 12.9%
                ways += [(self._percent, 0.01), (self._fractional, 0.01)]

        def found(sign):
            # A value in the figure's own unit says more about where it is from than 0.054 for 5.4%, unless it has
            # no source and the other one has.
            hits: list[set[Sources]] = []
            for direct in (True, False):
                hits += [
                    hit
                    for pool, factor in ways
                    if (factor == 1) == direct
                    for hit in pool.near(sign * number / factor, tolerance / factor)
                ]
                if any(hits):
                    break
            return hits

        if figure.sign:
            return found(figure.sign)
        positive, negative = found(1), found(-1)
        if positive and negative:
            return positive + negative
        # "fell 5.4%" may state a value of -5.4, but "rose 5.4%" may not.
        if negative:
            return negative if not _ROSE.search(before) else []
        return positive if not _FELL.search(before) else []
