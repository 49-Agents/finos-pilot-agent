"""Reading numbers and dates the way finance data writes them.

"48.20", "31%", "1,200", "(1,500)", "$1.2M" and "2 Jan 2026" are values; "007",
"3M" (a tenor) and "03/04/2026" (day or month first?) are left as text.
"""

import datetime
import math
import re
from dataclasses import dataclass
from decimal import Decimal

MISSING = frozenset(
    {"", "-", "--", "—", "–", "n/a", "na", "n.a.", "#n/a", "n/m", "n.m.", "null", "none", "nan"}
)

_CODES = (
    "USD|EUR|GBP|JPY|CHF|CAD|AUD|NZD|SEK|NOK|DKK|HKD|SGD|CNY|CNH|INR|BRL|MXN|ZAR|KRW|PLN|"
    "TRY|AED|SAR"
)
_SYMBOLS = r"(?:US|A|C|HK|NZ|S|R)?\$|[€£¥₹₩₽₺₪]"

MULTIPLIERS = {
    "k": 10**3, "thousand": 10**3,
    "m": 10**6, "mn": 10**6, "mm": 10**6, "million": 10**6,
    "b": 10**9, "bn": 10**9, "billion": 10**9,
    "t": 10**12, "tn": 10**12, "trillion": 10**12,
}

_CELL = re.compile(
    rf"""^
    (?P<open>\()?\s*
    (?P<sign1>[+\-−])?\s*
    (?P<cur1>{_SYMBOLS}|(?:{_CODES})(?![A-Za-z]))?\s*
    (?P<sign2>[+\-−])?
    (?P<num>\d{{1,3}}(?:[,'\u00a0\u202f]\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)
    (?P<exp>[eE][+\-]?\d{{1,3}})?
    \s*(?P<suffix>%|bps|bp|x|thousand|million|billion|trillion|mn|mm|bn|tn|k|m|b|t)?
    (?:\s*(?P<cur2>[€£¥₹]|(?:{_CODES})))?
    \s*(?P<close>\))?
    $""",
    re.VERBOSE | re.IGNORECASE,
)

_INT64 = 2**63
# The common shapes, "48.20", "31%" and "1,200", read without the full grammar.
_SIMPLE = re.compile(r"(-?)([1-9]\d{0,2}(?:,\d{3})+|[1-9]\d{0,14}|0)(\.\d{1,12})?(%?)")


@dataclass(frozen=True)
class Number:
    value: float | int
    unit: str | None = None  # "%", "bps", "x", a currency symbol or code
    integer: bool = False  # written as a whole number with no unit


def is_missing(value) -> bool:
    """True for the ways a data source says "no value"."""
    if value is None:
        return True
    if isinstance(value, float):
        return math.isnan(value) or math.isinf(value)
    return isinstance(value, str) and value.strip().lower() in MISSING


def parse_number(text: str) -> Number | None:
    """The number a cell holds, or None when it is not clearly one."""
    if simple := _SIMPLE.fullmatch(text):
        sign, whole, fraction, percent = simple.groups()
        whole = whole.replace(",", "")
        if len(whole) <= 15:
            if not fraction and not percent:
                return Number(int(sign + whole), None, True)
            return Number(float(sign + whole + (fraction or "")), "%" if percent else None, False)
    match = _CELL.match(text.strip())
    if not match:
        return None
    g = match.groupdict()
    if bool(g["open"]) != bool(g["close"]) or (g["sign1"] and g["sign2"]):
        return None
    digits = re.sub(r"[,'\u00a0\u202f]", "", g["num"])
    whole = digits.split(".")[0]
    if len(whole) > 1 and whole.startswith("0"):
        return None  # an identifier, such as "00123"
    if len(digits.replace(".", "")) > 17:
        return None

    suffix = (g["suffix"] or "").lower()
    currency = g["cur1"] or g["cur2"]
    currency = currency.upper() if currency and currency.isalpha() else currency
    multiplier = MULTIPLIERS.get(suffix, 1)
    # A bare "3M" may be three months or a company; money, "1.2M" and "1,200M" are sure.
    if len(suffix) == 1 and suffix in MULTIPLIERS and not (currency or "." in digits or digits != g["num"]):
        return None
    if suffix == "%" and currency:
        return None

    number = Decimal(digits + (g["exp"] or "")) * multiplier
    if g["open"] or "-" in (g["sign1"], g["sign2"]) or "−" in (g["sign1"], g["sign2"]):
        number = -number

    unit = currency
    if suffix in ("%", "x"):
        unit = suffix
    elif suffix in ("bp", "bps"):
        unit = "bps"

    integer = unit is None and "." not in digits and not g["exp"] and multiplier == 1
    if integer and abs(number) < _INT64:
        return Number(int(number), None, True)
    value = float(number)
    return None if math.isinf(value) else Number(value, unit, False)


# ---------------------------------------------------------------- dates

_MONTHS = {
    name: index + 1
    for index, name in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    )
}
_MONTH = (
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)

_ISO = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})"
    r"(?:[T ](\d{2}):(\d{2})(?::(\d{2})(\.\d+)?)?\s*(Z|[+\-]\d{2}(?::?\d{2})?)?)?$"
)
_YMD = re.compile(r"^(\d{4})/(\d{1,2})/(\d{1,2})$")
_NUMERIC = re.compile(r"^(\d{1,2})([/.])(\d{1,2})\2(\d{4})$")
_DMY_NAMED = re.compile(rf"^(\d{{1,2}})[ \-]{_MONTH}[ \-,]+(\d{{4}})$", re.IGNORECASE)
_MDY_NAMED = re.compile(rf"^{_MONTH} (\d{{1,2}}),? (\d{{4}})$", re.IGNORECASE)


def _date(year: int, month: int, day: int) -> str | None:
    try:
        return datetime.date(year, month, day).isoformat()
    except ValueError:
        return None


def day_first(values) -> bool | None:
    """How a column of "a/b/yyyy" dates reads: True for day first, False for month
    first, None when the values do not say."""
    first_over = second_over = dotted = False
    for value in values:
        match = _NUMERIC.match(value.strip())
        if match:
            first_over |= int(match[1]) > 12
            second_over |= int(match[3]) > 12
            dotted |= match[2] == "."
    if first_over != second_over:
        return first_over
    if first_over:
        return None  # contradictory
    return True if dotted else None


def parse_date(text: str, dayfirst: bool | None = None) -> tuple[str, bool] | None:
    """(ISO text, has a time of day), or None."""
    text = text.strip()
    match = _ISO.match(text)
    if match:
        date = _date(int(match[1]), int(match[2]), int(match[3]))
        if not date:
            return None
        if match[4] is None:
            return date, False
        if int(match[4]) > 23 or int(match[5]) > 59:
            return None
        return text.replace(" ", "T", 1), True

    iso = None
    if match := _YMD.match(text):
        iso = _date(int(match[1]), int(match[2]), int(match[3]))
    elif match := _NUMERIC.match(text):
        if dayfirst is None:
            return None
        day, month = (match[1], match[3]) if dayfirst else (match[3], match[1])
        iso = _date(int(match[4]), int(month), int(day))
    elif match := _DMY_NAMED.match(text):
        iso = _date(int(match[3]), _MONTHS[match[2][:3].lower()], int(match[1]))
    elif match := _MDY_NAMED.match(text):
        iso = _date(int(match[3]), _MONTHS[match[1][:3].lower()], int(match[2]))
    return (iso, False) if iso else None


def format_number(value) -> str:
    """A value as the model reads it: no float noise, no thousands separators."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return "null"
        value = float(format(value, ".15g"))
        if value.is_integer() and abs(value) < 1e15:
            return str(int(value))
        text = repr(value)
        return format(Decimal(text), "f") if "e" in text else text
    return str(value)
