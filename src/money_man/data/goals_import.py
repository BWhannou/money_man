"""Goals from the workbook's 'YYYY Objectives' sheet (docs/forecast.md).

Rows at the top: column B the goal, C the target, D an optional stretch target, in CHF. A
goal is read as:
- net worth ('net worth' in the label): the increase over the year;
- an account named in the label ('house' -> 'House', 'driving' -> 'Investment for
  Driving'): its growth over the year when the label says save, increase or grow, else its
  balance at the end of the year;
- anything else is skipped (listed in the preview).
The deadline is 31 December of the sheet's year. Importing again updates the same goals.
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from ..engine.goals import Goal

_SHEET = re.compile(r"^(\d{4}) Objectives$")
_GENERIC = {"investment", "account", "current", "saving", "savings", "credit", "card", "for"}
_NAMESPACE = uuid.UUID("6f1d0c4e-1f6b-4c55-9d64-7a3f0c2b9e10")


@dataclass(frozen=True)
class GoalsImport:
    year: int
    goals: list[Goal]
    skipped: list[str] = field(default_factory=list)


def _words(name: str) -> set[str]:
    return {w for w in re.findall(r"[a-zà-ÿ]+", name.lower()) if len(w) > 3 and w not in _GENERIC}


def _label(text: str) -> str:
    return re.sub(r"\s*\(.*\)\s*$", "", text).strip()


def read_goals(
    rows: Sequence[tuple], year: int, accounts: Sequence[tuple[str, str]]
) -> GoalsImport:
    """``rows``: (label, target, stretch); ``accounts``: (id, name) of the active accounts."""
    goals: list[Goal] = []
    skipped: list[str] = []
    start, end = date(year, 1, 1), date(year, 12, 31)
    for label, target, stretch in rows:
        if not isinstance(label, str) or not isinstance(target, int | float):
            continue
        text = label.lower()
        name = _label(label)
        target_minor = round(target * 100)
        stretch_minor = round(stretch * 100) if isinstance(stretch, int | float) else None
        goal_id = str(uuid.uuid5(_NAMESPACE, f"{year}:{name.lower()}"))
        if "net worth" in text:
            goals.append(
                Goal(
                    goal_id,
                    name,
                    "net_worth_increase",
                    None,
                    target_minor,
                    stretch_minor,
                    start,
                    end,
                )
            )
            continue
        matched = [a for a in accounts if _words(a[1]) & _words(_label(label))]
        if len(matched) != 1:
            skipped.append(label)
            continue
        growth = re.search(r"\b(save|increase|grow)", text) is not None
        goals.append(
            Goal(
                goal_id,
                name,
                "account_growth" if growth else "account_balance",
                matched[0][0],
                target_minor,
                stretch_minor,
                start if growth else None,
                end,
            )
        )
    return GoalsImport(year, goals, skipped)


def read_workbook_goals(path: Path, accounts: Sequence[tuple[str, str]]) -> GoalsImport | None:
    """The latest 'YYYY Objectives' sheet of the workbook; None when it has none."""
    import openpyxl

    book = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        sheets = [(int(m.group(1)), s) for s in book.sheetnames if (m := _SHEET.match(s))]
        if not sheets:
            return None
        year, sheet = max(sheets)
        rows = [
            (r[1], r[2], r[3])
            for r in book[sheet].iter_rows(max_row=30, max_col=4, values_only=True)
        ]
    finally:
        book.close()
    return read_goals(rows, year, accounts)
