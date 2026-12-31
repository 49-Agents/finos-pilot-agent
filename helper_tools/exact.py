"""Exact arithmetic for `exact_calc`: fractions instead of floating point, so 0.1 + 0.2 is 0.3 and 1 / 3 * 3 is 1.

An expression is read with Python's own parser and worked out here, node by node. Only what is listed in this file
can stand in one; nothing is ever executed.
"""

from __future__ import annotations

import ast
import operator
import re
from collections.abc import Callable, Mapping
from decimal import ROUND_HALF_UP, Context, Decimal
from fractions import Fraction

Value = Fraction | list[Fraction | None]  # a number, or a column with its gaps

MOST_CHARS = 1000
MOST_BITS = 20_000  # of a number: some 6,000 digits
MOST_POWER = 1000
DIGITS = 15  # of a result that has no end as a decimal


class CalcError(Exception):
    """What is wrong with an expression, for the model that wrote it."""


def _numbers(value: Value) -> list[Fraction]:
    return [number for number in value if number is not None] if isinstance(value, list) else [value]


def _some(value: Value, what: str) -> list[Fraction]:
    if found := _numbers(value):
        return found
    raise CalcError(f"{what} of a column without a number")


def _median(value: Value) -> Fraction:
    ordered = sorted(_some(value, "median"))
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


# Of a column (or a number) one number.
_TOTALS: dict[str, Callable[[Value], Fraction]] = {
    "sum": lambda value: sum(_numbers(value), Fraction()),
    "avg": lambda value: sum(_some(value, "avg"), Fraction()) / len(_numbers(value)),
    "min": lambda value: min(_some(value, "min")),
    "max": lambda value: max(_some(value, "max")),
    "median": _median,
    "count": lambda value: Fraction(len(_numbers(value))),
}
_OPERATORS: dict[type[ast.operator], Callable[[Fraction, Fraction], Fraction]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
}
ALLOWED = "+ - * / **, brackets, " + ", ".join(_TOTALS) + ", abs, round(x, digits)"


def round_half_up(value: Fraction, digits: int) -> Fraction:
    """As people round: a half goes away from zero, 2.5 to 3 and -2.5 to -3."""
    scaled = abs(value) * Fraction(10) ** digits
    whole = (2 * scaled.numerator + scaled.denominator) // (2 * scaled.denominator)
    return Fraction(whole if value >= 0 else -whole) / Fraction(10) ** digits


def calculate(expression: str, names: Mapping[str, Value]) -> Value:
    """Works an expression out. `names` are what it can use: earlier results and columns."""
    if len(expression) > MOST_CHARS:
        raise CalcError(f"longer than {MOST_CHARS} characters; split it into steps")
    source = expression.strip()
    try:
        tree = ast.parse(source, mode="eval")
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise CalcError(f"cannot be read. It takes {ALLOWED}. Numbers stand without thousands separators or units") from None
    return _Reader(source, names).value(tree.body)


class _Reader:
    def __init__(self, source: str, names: Mapping[str, Value]) -> None:
        self._source, self._names = source, names

    def value(self, node: ast.AST) -> Value:
        match node:
            case ast.Constant(value=int() | float()) if not isinstance(node.value, bool):
                # From the text, not from the float that Python made of it. An exponent could ask for any size.
                written = (ast.get_source_segment(self._source, node) or "").replace("_", "")
                if not re.fullmatch(r"\d+\.?\d*|\.\d+", written):
                    raise CalcError(f"cannot read the number {written}; write it out")
                return Fraction(written)
            case ast.Name(id=name):
                if name not in self._names:
                    raise CalcError(f"does not know `{name}`. It can use: {', '.join(self._names) or 'only numbers'}")
                return self._names[name]
            case ast.UnaryOp(op=ast.USub() | ast.UAdd() as sign, operand=operand):
                return _each(lambda x: -x if isinstance(sign, ast.USub) else x, self.value(operand))
            case ast.BinOp(left=left, op=op, right=right):
                return self._operation(op, self.value(left), self.value(right))
            case ast.Call(func=ast.Name(id=name), args=args, keywords=[]):
                return self._call(name, args)
        raise CalcError(f"takes only {ALLOWED}")

    def _operation(self, op: ast.operator, left: Value, right: Value) -> Value:
        if type(op) in _OPERATORS:
            return _pairs(_OPERATORS[type(op)], left, right)
        if isinstance(op, ast.Div):
            return _pairs(_divide, left, right)
        if isinstance(op, ast.Pow):
            return _pairs(_power, left, right)
        raise CalcError(f"takes only {ALLOWED}")

    def _call(self, name: str, args: list[ast.expr]) -> Value:
        values = [self.value(arg) for arg in args]
        if name in _TOTALS and len(values) == 1:
            return _TOTALS[name](values[0])
        if name == "abs" and len(values) == 1:
            return _each(abs, values[0])
        if name == "round" and len(values) in (1, 2):
            digits = values[1] if len(values) == 2 else Fraction()
            if isinstance(digits, list) or digits.denominator != 1 or abs(digits) > 30:
                raise CalcError("round takes a whole number of digits")
            return _each(lambda x: round_half_up(x, int(digits)), values[0])
        raise CalcError(f"does not know {name}() with {len(values)} arguments. It takes {ALLOWED}")


def _each(change: Callable[[Fraction], Fraction], value: Value) -> Value:
    return [None if x is None else change(x) for x in value] if isinstance(value, list) else change(value)


def _pairs(join: Callable[[Fraction, Fraction], Fraction], left: Value, right: Value) -> Value:
    """Two numbers, a column and a number, or two columns row by row. A gap on one side leaves a gap."""
    if not isinstance(left, list) and not isinstance(right, list):
        return _checked(join(left, right))
    size = len(left if isinstance(left, list) else right)
    lefts = left if isinstance(left, list) else [left] * size
    rights = right if isinstance(right, list) else [right] * size
    if len(lefts) != len(rights):
        raise CalcError(f"joins columns of {len(lefts)} and {len(rights)} rows")
    return [None if a is None or b is None else _checked(join(a, b)) for a, b in zip(lefts, rights, strict=True)]


def _checked(number: Fraction) -> Fraction:
    if number.numerator.bit_length() + number.denominator.bit_length() > MOST_BITS:
        raise CalcError("gives a number that is too long to work with; round on the way")
    return number


def _divide(a: Fraction, b: Fraction) -> Fraction:
    if not b:
        raise CalcError("divides by zero")
    return a / b


def _power(a: Fraction, b: Fraction) -> Fraction:
    if b.denominator != 1:
        raise CalcError("takes only whole powers; a root has no exact value")
    if abs(b) > MOST_POWER or (a.numerator.bit_length() + a.denominator.bit_length()) * abs(b) > MOST_BITS:
        raise CalcError("raises to a power that is too large")
    if not a and b < 0:
        raise CalcError("divides by zero")
    return a ** int(b)


def written(value: Fraction) -> tuple[str, bool]:
    """A number as a decimal, and whether that is all of it: 1/3 has no end and is cut to 15 digits."""
    rest, twos, fives = value.denominator, 0, 0
    while rest % 2 == 0:
        rest, twos = rest // 2, twos + 1
    while rest % 5 == 0:
        rest, fives = rest // 5, fives + 1
    places = max(twos, fives)
    if rest == 1 and places <= 30:
        digits = str(abs(value.numerator) * 10**places // value.denominator).rjust(places + 1, "0")
        whole, part = (digits[:-places], digits[-places:]) if places else (digits, "")
        return f"{'-' if value < 0 else ''}{whole}{'.' + part if part else ''}", True
    context = Context(prec=DIGITS, rounding=ROUND_HALF_UP)
    return format(context.divide(Decimal(value.numerator), Decimal(value.denominator)), "f"), False
