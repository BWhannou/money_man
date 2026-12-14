"""Read categories, monthly budgets, and bank-category rules from the workbook's Budget sheet.

Sections are found by their labels, not by fixed cells:

- "Revenue": lines up to "Total" become income categories with their monthly amount;
- the "Category | Expected Amount" table up to "Total" becomes expense categories;
- the "Registered Category | Category" table (Swiss Card) becomes bank-category rules.

Not imported, and reported: the target saving rate and the planned monthly investments (inputs
for goals and forecasts in later phases).
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from ..models.money import round_to_minor


@dataclass(frozen=True)
class BudgetLine:
    name: str
    kind: str  # income or expense
    amount_minor: int


@dataclass
class BudgetImport:
    source_file: str
    lines: list[BudgetLine] = field(default_factory=list)
    rules: list[tuple[str, str]] = field(default_factory=list)  # (bank category, category)
    notes: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _text(value: Any) -> str:
    return " ".join(str(value).split()) if value is not None else ""


def _minor(value: Any) -> int | None:
    if value is None or value == "":
        return 0
    if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
        return None
    minor, _ = round_to_minor(value)
    return minor


def _find(rows: Sequence[Sequence[Any]], predicate) -> tuple[int, int] | None:
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            if predicate(_text(value), row, c):
                return r, c
    return None


def _cell(rows: Sequence[Sequence[Any]], r: int, c: int) -> Any:
    return rows[r][c] if r < len(rows) and c < len(rows[r]) else None


def _section(staged: BudgetImport, rows: Sequence[Sequence[Any]], start: int, kind: str) -> None:
    for r in range(start, len(rows)):
        name = _text(_cell(rows, r, 0))
        if name.lower() == "total":
            return
        if not name:
            continue
        amount = _minor(_cell(rows, r, 1))
        if amount is None:
            staged.errors.append(f"Budget sheet row {r + 1}: {name!r} has no numeric amount.")
            continue
        staged.lines.append(BudgetLine(name, kind, amount))
    staged.errors.append(f"No 'Total' row closes the {kind} section.")


def parse_budget_sheet(rows: Sequence[Sequence[Any]], source_file: str = "") -> BudgetImport:
    staged = BudgetImport(source_file)

    revenue = _find(rows, lambda text, row, c: c == 0 and text == "Revenue")
    if revenue is None:
        staged.errors.append("No 'Revenue' section in the Budget sheet.")
    else:
        _section(staged, rows, revenue[0] + 1, "income")

    expenses = _find(
        rows,
        lambda text, row, c: (
            c == 0
            and text == "Category"
            and _text(row[1] if len(row) > 1 else None) == "Expected Amount"
        ),
    )
    if expenses is None:
        staged.errors.append("No 'Category | Expected Amount' table in the Budget sheet.")
    else:
        _section(staged, rows, expenses[0] + 1, "expense")

    names = {line.name.lower() for line in staged.lines}
    duplicates = sorted(
        {n for n in names if sum(line.name.lower() == n for line in staged.lines) > 1}
    )
    for name in duplicates:
        staged.errors.append(f"Category {name!r} appears twice.")

    mapping = _find(
        rows,
        lambda text, row, c: (
            text == "Registered Category"
            and _text(row[c + 1] if c + 1 < len(row) else None) == "Category"
        ),
    )
    if mapping is not None:
        r0, c0 = mapping
        seen: dict[str, set[str]] = {}
        for r in range(r0 + 1, len(rows)):
            bank, category = _text(_cell(rows, r, c0)), _text(_cell(rows, r, c0 + 1))
            if not bank:
                break
            seen.setdefault(bank, set()).add(category)
        for bank, targets in seen.items():
            known = [t for t in targets if t.lower() in names]
            if len(targets) == 1 and known:
                staged.rules.append((bank, known[0]))
            else:
                staged.notes.append(
                    f"Bank category {bank!r} not mapped: it points to "
                    f"{', '.join(sorted(targets)) or 'nothing'}."
                )

    target = _find(rows, lambda text, row, c: text == "Target Saving Rate")
    if target is not None:
        value = _cell(rows, target[0], target[1] + 1)
        staged.notes.append(
            f"Target saving rate {value!r} not imported (goals come in a later phase)."
        )
    if _find(rows, lambda text, row, c: c == 0 and text == "Investment"):
        staged.notes.append(
            "Planned monthly investments not imported (forecast inputs, later phase)."
        )
    return staged


def read_budget(path: Path) -> BudgetImport:
    import warnings

    from openpyxl import load_workbook

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)  # unsupported conditional formatting
        workbook = load_workbook(path, read_only=True, data_only=True, keep_vba=False)
        try:
            if "Budget" not in workbook.sheetnames:
                staged = BudgetImport(path.name)
                staged.errors.append("The workbook has no 'Budget' sheet.")
                return staged
            rows = [tuple(row) for row in workbook["Budget"].iter_rows(values_only=True)]
        finally:
            workbook.close()
    return parse_budget_sheet(rows, path.name)
