"""Parsing of what the user types. Pure functions, so they are tested without the UI."""

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from ..models.money import to_minor


def parse_amount(text: str, allow_negative: bool = True) -> int:
    """CHF text to centimes. Accepts 1'234.50, 1 234,50, 1234, -50, CHF 12.30."""
    cleaned = re.sub(r"(?i)chf", "", text or "")
    cleaned = re.sub(r"[\s'’_]", "", cleaned)
    if "," in cleaned and "." not in cleaned:
        cleaned = cleaned.replace(",", ".")
    else:
        cleaned = cleaned.replace(",", "")
    if not cleaned:
        raise ValueError("Enter an amount.")
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        raise ValueError(f"{text!r} is not an amount.") from None
    if not allow_negative and value < 0:
        raise ValueError("The amount must be positive.")
    try:
        return to_minor(value)
    except ValueError:
        raise ValueError("Use at most two decimals.") from None


def parse_date(text: str) -> date:
    """YYYY-MM-DD or DD.MM.YYYY."""
    text = (text or "").strip()
    match = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", text)
    try:
        if match:
            day, month, year = (int(g) for g in match.groups())
            return date(year, month, day)
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{text!r} is not a date (use YYYY-MM-DD).") from None
