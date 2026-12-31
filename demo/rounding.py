"""Rounding the way a person does it: a half goes up, away from zero. Python's own `round` takes a half to the
even neighbour (0.125 becomes 0.12) and sees 2.675 as a little less than it reads."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal


def rounded(value: float, decimals: int = 0) -> float | int:
    """A whole number without `decimals`, as with `round`."""
    figure = Decimal(repr(value)).quantize(Decimal(1).scaleb(-decimals), ROUND_HALF_UP)
    return float(figure) if decimals else int(figure)
