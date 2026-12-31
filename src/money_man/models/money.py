"""Conversion between francs and integer minor units (centimes).

CHF amounts are stored and passed between modules as integer centimes (``*_minor``). Go
through these functions instead of dividing or multiplying by 100 by hand, so francs are
never read as centimes (or the other way round):

- francs to centimes: ``to_minor`` (exact, typed amounts), ``round_to_minor`` (imports);
- centimes to francs: ``from_minor`` (Decimal, for calculations), ``amount_text`` (text for
  fields, messages and files), ``chart_value`` (float, for chart axes only);
- ``round_to_francs``: centimes rounded to whole francs, still in centimes.
"""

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


def amount_text(minor: int, grouped: bool = False) -> str:
    """Centimes as plain francs: -1234.5 CHF is "-1234.50"; ``grouped`` gives "-1'234.50".

    Exact (integer arithmetic, no float). For input fields, messages and exported files;
    ``format_chf`` adds the "CHF" for display.
    """
    sign = "-" if minor < 0 else ""
    whole, cents = divmod(abs(minor), MINOR_UNITS)
    francs = f"{whole:,}".replace(",", "'") if grouped else str(whole)
    return f"{sign}{francs}.{cents:02d}"


def chart_value(minor: int) -> float:
    """Centimes as float francs, for chart axes: never for sums or stored amounts."""
    return minor / MINOR_UNITS


def round_to_francs(minor: int) -> int:
    """Centimes rounded to whole francs (half to even), still in centimes."""
    return round(Decimal(minor) / MINOR_UNITS) * MINOR_UNITS
