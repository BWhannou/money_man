"""Conversion between Decimal amounts and integer minor units (centimes)."""

from decimal import ROUND_HALF_EVEN, Decimal

MINOR_UNITS = 100
_CENT = Decimal("0.01")
_FLOAT_NOISE = Decimal("1e-9")


def to_minor(amount: str | Decimal | int) -> int:
    """Convert CHF to centimes; rejects more than two decimals instead of rounding."""
    value = Decimal(amount) * MINOR_UNITS
    if value != value.to_integral_value():
        raise ValueError(f"amount has more than two decimals: {amount}")
    return int(value)


def round_to_minor(amount: int | float | Decimal) -> tuple[int, bool]:
    """Round an imported amount to centimes (banker's rounding).

    Floats are converted through their shortest decimal representation. Returns the centimes and
    whether a real fraction of a centime was dropped; binary floating-point noise such as
    13.860000000000001 is not reported as rounding.
    """
    value = Decimal(repr(amount)) if isinstance(amount, float) else Decimal(amount)
    rounded = value.quantize(_CENT, rounding=ROUND_HALF_EVEN)
    was_rounded = abs(value - rounded) > _FLOAT_NOISE
    return int(rounded * MINOR_UNITS), was_rounded


def from_minor(minor: int) -> Decimal:
    return Decimal(minor) / MINOR_UNITS
