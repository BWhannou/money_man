"""Read accounts and balance snapshots from ``Personal_Finance.xlsm``.

Only stored cell values are read (``data_only=True``); formulas and macros are never evaluated.
The layout is mapped explicitly below, and anything that does not match is reported as an
issue instead of being guessed.

Sources:

- ``Balance sheet``: the account catalogue (names, side, group) and, optionally, the current
  values as a snapshot.
- ``snapshots`` columns A-D: the dated balance history (Date, BS side, Item, Amount).
- ``Graphs`` columns A-D: the workbook's own net worth per date (pivot table), used only to
  reconcile the import.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from ..models.account import AccountSide
from ..models.money import amount_text, round_to_minor

# --- Explicit workbook layout -------------------------------------------------------------

BALANCE_SHEET = "Balance sheet"
HISTORY_SHEET = "snapshots"
GRAPHS_SHEET = "Graphs"

# (label column, value column) per side, 1-based.
BALANCE_SHEET_COLUMNS = {AccountSide.ASSET: (1, 2), AccountSide.LIABILITY: (4, 5)}

ASSET_GROUPS = {
    "Checking Accounts": "cash",
    "Saving Accounts": "savings",
    "Investment Accounts": "investment",
    "Retirement Accounts": "retirement",
    "Family Accounts": "savings",
    "Real Estate": "real_estate",
}
LIABILITY_GROUPS = {
    "Credit Cards": "credit_card",
    "Mortgage Loan": "mortgage",
}
GROUPS = {AccountSide.ASSET: ASSET_GROUPS, AccountSide.LIABILITY: LIABILITY_GROUPS}
SECTION_HEADERS = {
    "Current Assets",
    "Long Term Assets",
    "Current Liabilities",
    "Long Term Liabilities",
}
# Account types that differ from their balance-sheet group.
ACCOUNT_TYPE_OVERRIDES = {"UBS shares": "employee_equity"}

TOTAL_LABELS = {AccountSide.ASSET: "Total Assets", AccountSide.LIABILITY: "Total Liabilities"}
NET_WORTH_LABEL = "Net Worth"
NET_WORTH_COLUMNS = (8, 9)  # H: label, I: value

HISTORY_HEADER = ("Date", "BS side", "Item", "Amount")
HISTORY_SIDES = {"Asset": AccountSide.ASSET, "Liability": AccountSide.LIABILITY}
GRAPHS_HEADER = ("Row Labels", "Asset", "Liability", "Diff")

CLOSED_GROUP = "Closed accounts"

# --- Result types ------------------------------------------------------------------------


@dataclass(frozen=True)
class ImportIssue:
    severity: str  # "error" blocks the commit, "warning" is shown in the preview
    code: str
    message: str


@dataclass(frozen=True)
class ImportedAccount:
    source_name: str
    side: AccountSide
    account_type: str
    group_name: str
    sort_order: int
    active: bool


@dataclass(frozen=True)
class ImportedEntry:
    source_name: str
    amount_minor: int


@dataclass(frozen=True)
class ImportedSnapshot:
    snapshot_date: date
    source: str  # "workbook-history" or "workbook-current"
    entries: tuple[ImportedEntry, ...]
    rounded_entries: int = 0


@dataclass(frozen=True)
class Reconciliation:
    snapshot_date: date
    computed_minor: int
    workbook_minor: int | None
    tolerance_minor: int

    @property
    def difference_minor(self) -> int | None:
        if self.workbook_minor is None:
            return None
        return self.computed_minor - self.workbook_minor

    @property
    def matches(self) -> bool:
        difference = self.difference_minor
        return difference is not None and abs(difference) <= self.tolerance_minor


@dataclass
class WorkbookImport:
    source_file: str
    accounts: list[ImportedAccount] = field(default_factory=list)
    snapshots: list[ImportedSnapshot] = field(default_factory=list)
    reconciliation: list[Reconciliation] = field(default_factory=list)
    issues: list[ImportIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[ImportIssue]:
        return [issue for issue in self.issues if issue.severity == "error"]

    @property
    def warnings(self) -> list[ImportIssue]:
        return [issue for issue in self.issues if issue.severity == "warning"]

    def error(self, code: str, message: str) -> None:
        self.issues.append(ImportIssue("error", code, message))

    def warning(self, code: str, message: str) -> None:
        self.issues.append(ImportIssue("warning", code, message))


Rows = Sequence[Sequence[Any]]

# --- Public entry point ------------------------------------------------------------------


def read_workbook(path: str | Path, current_as_of: date | None = None) -> WorkbookImport:
    """Read the workbook into a staged import. Nothing is written anywhere."""
    import openpyxl

    path = Path(path)
    workbook = openpyxl.load_workbook(path, data_only=True, read_only=True, keep_vba=False)
    try:
        sheets = {
            name: [tuple(row) for row in workbook[name].iter_rows(values_only=True)]
            for name in (BALANCE_SHEET, HISTORY_SHEET, GRAPHS_SHEET)
            if name in workbook.sheetnames
        }
    finally:
        workbook.close()
    return parse_sheets(sheets, source_file=path.name, current_as_of=current_as_of)


def parse_sheets(
    sheets: Mapping[str, Rows], source_file: str, current_as_of: date | None = None
) -> WorkbookImport:
    result = WorkbookImport(source_file=source_file)
    for required in (BALANCE_SHEET, HISTORY_SHEET):
        if required not in sheets:
            result.error("missing_sheet", f"Sheet {required!r} not found.")
    if result.errors:
        return result

    current_values = _parse_balance_sheet(sheets[BALANCE_SHEET], result)
    _parse_history(sheets[HISTORY_SHEET], result)
    if current_as_of is not None:
        _add_current_snapshot(current_values, current_as_of, result)
    result.snapshots.sort(key=lambda snapshot: snapshot.snapshot_date)

    workbook_net_worth = _parse_graphs(sheets.get(GRAPHS_SHEET), result)
    if current_as_of is not None and current_values.net_worth_minor is not None:
        workbook_net_worth[current_as_of] = current_values.net_worth_minor
    _reconcile(workbook_net_worth, result)
    return result


# --- Balance sheet -----------------------------------------------------------------------


@dataclass
class _CurrentValues:
    amounts: dict[str, int] = field(default_factory=dict)
    rounded: int = 0
    net_worth_minor: int | None = None


def _cell(row: Sequence[Any], column: int) -> Any:
    return row[column - 1] if len(row) >= column else None


def _label(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def _parse_balance_sheet(rows: Rows, result: WorkbookImport) -> _CurrentValues:
    current = _CurrentValues()
    sort_order = 0
    totals: dict[AccountSide, int] = {}
    stated_totals: dict[AccountSide, int] = {}

    for side, (label_column, value_column) in BALANCE_SHEET_COLUMNS.items():
        group: str | None = None
        totals[side] = 0
        for row_number, row in enumerate(rows, start=1):
            label = _label(_cell(row, label_column))
            if label is None:
                continue
            value = _cell(row, value_column)
            if label == TOTAL_LABELS[side]:
                if _is_number(value):
                    stated_totals[side] = round_to_minor(value)[0]
                group = None
                continue
            if label in GROUPS[side]:
                group = label
                continue
            if label in SECTION_HEADERS or label.startswith("Total"):
                group = None
                continue
            if group is None:
                continue
            if value is not None and not _is_number(value):
                result.error(
                    "invalid_amount",
                    f"{BALANCE_SHEET}!row {row_number}: {label!r} has non-numeric value {value!r}.",
                )
                continue
            if label in current.amounts:
                result.error("duplicate_account", f"{BALANCE_SHEET}: {label!r} appears twice.")
                continue
            sort_order += 1
            result.accounts.append(
                ImportedAccount(
                    source_name=label,
                    side=side,
                    account_type=ACCOUNT_TYPE_OVERRIDES.get(label, GROUPS[side][group]),
                    group_name=group,
                    sort_order=sort_order,
                    active=True,
                )
            )
            minor, rounded = round_to_minor(value) if value is not None else (0, False)
            current.amounts[label] = minor
            current.rounded += rounded
            totals[side] += minor

    for side, label in TOTAL_LABELS.items():
        stated = stated_totals.get(side)
        if stated is None:
            result.warning("missing_total", f"{BALANCE_SHEET}: {label!r} not found.")
        elif abs(stated - totals[side]) > max(1, current.rounded):
            result.error(
                "balance_sheet_total",
                f"{BALANCE_SHEET}: accounts on the {side.value} side add up to "
                f"{amount_text(totals[side])}, but {label!r} shows {amount_text(stated)}. "
                "An account is probably outside the mapped groups.",
            )

    label_column, value_column = NET_WORTH_COLUMNS
    for row in rows:
        if _label(_cell(row, label_column)) == NET_WORTH_LABEL:
            value = _cell(row, value_column)
            if _is_number(value):
                current.net_worth_minor = round_to_minor(value)[0]
            break
    if not result.accounts:
        result.error("no_accounts", f"{BALANCE_SHEET}: no accounts found in the mapped groups.")
    return current


# --- Snapshot history --------------------------------------------------------------------


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return None


def _parse_history(rows: Rows, result: WorkbookImport) -> None:
    if not rows or tuple(_cell(rows[0], c) for c in range(1, 5)) != HISTORY_HEADER:
        result.error(
            "history_header",
            f"{HISTORY_SHEET}: expected header {HISTORY_HEADER} in A1:D1.",
        )
        return

    accounts = {account.source_name: account for account in result.accounts}
    by_date: dict[date, dict[str, int]] = {}
    rounded_by_date: dict[date, int] = {}
    blank = 0
    closed_order = 1000

    for row_number, row in enumerate(rows[1:], start=2):
        raw_date, raw_side, raw_item, amount = (_cell(row, c) for c in range(1, 5))
        if raw_date is None and raw_item is None:
            continue
        where = f"{HISTORY_SHEET}!row {row_number}"
        snapshot_date = _as_date(raw_date)
        side = HISTORY_SIDES.get(raw_side) if isinstance(raw_side, str) else None
        item = _label(raw_item)
        if snapshot_date is None or side is None or item is None:
            result.error(
                "history_row", f"{where}: unreadable row {(raw_date, raw_side, raw_item)!r}."
            )
            continue
        if amount is not None and not _is_number(amount):
            result.error("invalid_amount", f"{where}: {item!r} has non-numeric amount {amount!r}.")
            continue

        account = accounts.get(item)
        if account is None:
            closed_order += 1
            account = ImportedAccount(
                source_name=item,
                side=side,
                account_type="other",
                group_name=CLOSED_GROUP,
                sort_order=closed_order,
                active=False,
            )
            accounts[item] = account
            result.accounts.append(account)

        if amount is None:
            blank += 1
            minor, rounded = 0, False
        else:
            minor, rounded = round_to_minor(amount)
        if side != account.side:
            # Recorded on the other side, e.g. an overdrawn current account listed as a
            # liability: keep the account's side and flip the sign. Net worth is unchanged.
            result.warning(
                "side_flipped",
                f"{where}: {item!r} is recorded as {side.value} on {snapshot_date}; imported "
                f"as {amount_text(-minor)} on the {account.side.value} side.",
            )
            minor = -minor

        entries = by_date.setdefault(snapshot_date, {})
        if item in entries:
            result.error("duplicate_entry", f"{where}: {item!r} appears twice on {snapshot_date}.")
            continue
        entries[item] = minor
        rounded_by_date[snapshot_date] = rounded_by_date.get(snapshot_date, 0) + rounded

    for snapshot_date, entries in by_date.items():
        result.snapshots.append(
            ImportedSnapshot(
                snapshot_date=snapshot_date,
                source="workbook-history",
                entries=tuple(ImportedEntry(name, minor) for name, minor in entries.items()),
                rounded_entries=rounded_by_date.get(snapshot_date, 0),
            )
        )

    if blank:
        result.warning("blank_amount", f"{HISTORY_SHEET}: {blank} blank amounts imported as 0.")
    total_rounded = sum(rounded_by_date.values())
    if total_rounded:
        result.warning(
            "rounded",
            f"{HISTORY_SHEET}: {total_rounded} amounts had more than two decimals and were "
            "rounded to the centime.",
        )


def _add_current_snapshot(current: _CurrentValues, as_of: date, result: WorkbookImport) -> None:
    if any(snapshot.snapshot_date == as_of for snapshot in result.snapshots):
        result.error(
            "current_date_taken",
            f"A history snapshot already exists on {as_of}; choose another date for the "
            "current balance sheet.",
        )
        return
    result.snapshots.append(
        ImportedSnapshot(
            snapshot_date=as_of,
            source="workbook-current",
            entries=tuple(ImportedEntry(name, minor) for name, minor in current.amounts.items()),
            rounded_entries=current.rounded,
        )
    )


# --- Reconciliation ----------------------------------------------------------------------


def _parse_graphs(rows: Rows | None, result: WorkbookImport) -> dict[date, int]:
    if rows is None:
        result.warning("no_reconciliation", f"Sheet {GRAPHS_SHEET!r} not found.")
        return {}
    values: dict[date, int] = {}
    in_table = False
    for row in rows:
        if tuple(_cell(row, c) for c in range(1, 5)) == GRAPHS_HEADER:
            in_table = True
            continue
        if not in_table:
            continue
        row_date = _as_date(_cell(row, 1))
        net = _cell(row, 4)
        if row_date is None or not _is_number(net):
            break
        values[row_date] = round_to_minor(net)[0]
    if not values:
        result.warning(
            "no_reconciliation", f"{GRAPHS_SHEET}: net-worth table {GRAPHS_HEADER} not found."
        )
    return values


def snapshot_net_worth_minor(snapshot: ImportedSnapshot, sides: dict[str, AccountSide]) -> int:
    return sum(
        entry.amount_minor if sides[entry.source_name] == AccountSide.ASSET else -entry.amount_minor
        for entry in snapshot.entries
    )


def _reconcile(workbook_net_worth: dict[date, int], result: WorkbookImport) -> None:
    sides = {account.source_name: account.side for account in result.accounts}
    for snapshot in result.snapshots:
        reconciliation = Reconciliation(
            snapshot_date=snapshot.snapshot_date,
            computed_minor=snapshot_net_worth_minor(snapshot, sides),
            workbook_minor=workbook_net_worth.get(snapshot.snapshot_date),
            # Each amount rounded to the centime can move the total by at most half a
            # centime, and so can the rounding of the workbook's own total.
            tolerance_minor=(snapshot.rounded_entries + 1) // 2,
        )
        result.reconciliation.append(reconciliation)
        if reconciliation.workbook_minor is None:
            if workbook_net_worth:
                result.warning(
                    "not_reconciled",
                    f"{snapshot.snapshot_date}: no workbook net worth to compare with "
                    "(refresh the Graphs pivot table).",
                )
        elif not reconciliation.matches:
            result.error(
                "reconciliation",
                f"{snapshot.snapshot_date}: imported net worth "
                f"{amount_text(reconciliation.computed_minor)} differs from the workbook's "
                f"{amount_text(reconciliation.workbook_minor)}.",
            )
    imported = {snapshot.snapshot_date for snapshot in result.snapshots}
    for missing in sorted(set(workbook_net_worth) - imported):
        result.warning(
            "missing_snapshot",
            f"{missing}: in the workbook's net-worth table but not in {HISTORY_SHEET!r}.",
        )


def iter_issue_lines(result: WorkbookImport) -> Iterable[str]:
    for issue in result.issues:
        yield f"[{issue.severity}] {issue.message}"
