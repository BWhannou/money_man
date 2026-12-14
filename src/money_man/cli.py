"""Command-line tools. ``money-man-import`` previews and commits a workbook import."""

import argparse
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from .config import database_path, default_workbook_path
from .data.budget_import import BudgetImport, read_budget
from .data.database import Database
from .data.repository import Repository
from .data.statement_import import Statement, UnknownStatementError, read_statement
from .data.workbook_import import WorkbookImport, read_workbook
from .services import refresh_estimated_flows


def _chf(minor: int) -> str:
    return f"{minor / 100:>14,.2f}".replace(",", "'")


def format_preview(staged: WorkbookImport) -> str:
    lines = [f"Workbook: {staged.source_file}"]
    active = sum(account.active for account in staged.accounts)
    lines.append(
        f"Accounts: {len(staged.accounts)} ({active} on the balance sheet, "
        f"{len(staged.accounts) - active} closed)"
    )
    if staged.snapshots:
        lines.append(
            f"Snapshots: {len(staged.snapshots)} from {staged.snapshots[0].snapshot_date} "
            f"to {staged.snapshots[-1].snapshot_date}, "
            f"{sum(len(s.entries) for s in staged.snapshots)} balances"
        )
    checked = [r for r in staged.reconciliation if r.workbook_minor is not None]
    matched = [r for r in checked if r.matches]
    lines.append(f"Reconciled with the workbook: {len(matched)}/{len(staged.reconciliation)}")
    if staged.reconciliation:
        lines.append("")
        lines.append(f"{'Date':<12}{'Net worth':>14}{'Workbook':>14}{'Diff':>8}")
        for r in staged.reconciliation[-6:]:
            workbook = _chf(r.workbook_minor) if r.workbook_minor is not None else " " * 14
            diff = f"{r.difference_minor / 100:>8.2f}" if r.difference_minor is not None else ""
            lines.append(
                f"{r.snapshot_date.isoformat():<12}{_chf(r.computed_minor)}{workbook}{diff}"
            )
    if staged.issues:
        lines.append("")
        lines.extend(f"[{issue.severity}] {issue.message}" for issue in staged.issues)
    return "\n".join(lines)


def import_workbook(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="money-man-import",
        description="Preview, then commit, an import of Personal_Finance.xlsm.",
    )
    parser.add_argument("workbook", nargs="?", type=Path, default=default_workbook_path())
    parser.add_argument(
        "--commit", action="store_true", help="write the import (default: preview only)"
    )
    parser.add_argument(
        "--current-as-of",
        type=date.fromisoformat,
        metavar="YYYY-MM-DD",
        help="also import the Balance sheet's current values as a snapshot on this date",
    )
    parser.add_argument("--database", type=Path, help="database file (default: configured path)")
    args = parser.parse_args(argv)

    if not args.workbook.is_file():
        print(f"Workbook not found: {args.workbook}", file=sys.stderr)
        return 2

    staged = read_workbook(args.workbook, current_as_of=args.current_as_of)
    print(format_preview(staged))

    if staged.errors:
        print(f"\n{len(staged.errors)} error(s): nothing can be imported.", file=sys.stderr)
        return 1
    if not args.commit:
        print("\nPreview only. Run again with --commit to write it.")
        return 0

    path = args.database or database_path()
    with Database(path) as database:
        database.migrate()
        repository = Repository(database)
        result = repository.commit_workbook_import(staged)
        refresh_estimated_flows(repository)
    print(f"\nImported into {path}")
    if result.backup_path:
        print(f"Backup: {result.backup_path}")
    print(
        f"Accounts: {result.accounts_created} created, {result.accounts_updated} updated. "
        f"Snapshots: {result.snapshots_created} created, {result.snapshots_replaced} replaced. "
        f"Balances: {result.entries_written}."
    )
    if result.snapshots_skipped:
        skipped = ", ".join(day.isoformat() for day in result.snapshots_skipped)
        print(f"Kept snapshots entered in the app on: {skipped}")
    return 0


def _database_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--database", type=Path, help="database file (default: configured path)")


def backup(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="money-man-backup", description="Back up the database.")
    _database_argument(parser)
    args = parser.parse_args(argv)
    with Database(args.database or database_path()) as database:
        print(database.backup("manual"))
    return 0


def restore(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="money-man-restore",
        description="Replace the database with a backup (the current state is backed up first).",
    )
    parser.add_argument("backup", nargs="?", type=Path, help="backup file (omit to list them)")
    _database_argument(parser)
    args = parser.parse_args(argv)
    with Database(args.database or database_path()) as database:
        if args.backup is None:
            for path in database.list_backups():
                print(path)
            return 0
        undo = database.restore(args.backup)
        database.migrate()
        refresh_estimated_flows(Repository(database))
    print(f"Restored {args.backup}")
    print(f"The previous state is saved in {undo}")
    return 0


def export(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="money-man-export", description="Export CSV files.")
    parser.add_argument("folder", nargs="?", type=Path, help="default: <database folder>/exports")
    _database_argument(parser)
    args = parser.parse_args(argv)
    path = args.database or database_path()
    with Database(path) as database:
        database.migrate()
        for written in Repository(database).export_csv(args.folder or path.parent / "exports"):
            print(written)
    return 0


def format_statement_preview(statement: Statement) -> str:
    inflow = sum(r.amount_minor for r in statement.rows if r.direction == "inflow")
    outflow = sum(r.amount_minor for r in statement.rows if r.direction == "outflow")
    lines = [f"Statement: {statement.source_file} ({statement.label})"]
    if statement.product:
        lines.append(f"Product: {statement.product} (found: {', '.join(statement.products)})")
    period = statement.period
    lines.append(
        f"Rows: {len(statement.rows)}"
        + (f" from {period[0]} to {period[1]}" if period else "")
        + f". Money in: {_chf(inflow).strip()}, money out: {_chf(outflow).strip()}"
    )
    lines.extend(f"[{issue.severity}] {issue.message}" for issue in statement.issues)
    return "\n".join(lines)


def import_statement(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="money-man-import-statement",
        description="Preview, then commit, a bank or card statement (Swisscard, UBS card, "
        "Revolut).",
    )
    parser.add_argument("statement", type=Path)
    parser.add_argument("--account", help="name of the account the statement belongs to")
    parser.add_argument("--product", help="Revolut product to read (default: Current)")
    parser.add_argument("--commit", action="store_true", help="write it (default: preview)")
    _database_argument(parser)
    args = parser.parse_args(argv)

    if not args.statement.is_file():
        print(f"File not found: {args.statement}", file=sys.stderr)
        return 2
    try:
        statement = read_statement(args.statement, args.product)
    except UnknownStatementError as error:
        print(error, file=sys.stderr)
        return 2
    print(format_statement_preview(statement))
    if statement.errors:
        print(f"\n{len(statement.errors)} error(s): nothing can be imported.", file=sys.stderr)
        return 1
    if not args.commit:
        print("\nPreview only. Run again with --account NAME --commit to write it.")
        return 0

    path = args.database or database_path()
    with Database(path) as database:
        database.migrate()
        repository = Repository(database)
        accounts = {a.name.lower(): a for a in repository.list_accounts()}
        account = accounts.get((args.account or "").lower())
        if account is None:
            print("Give the account with --account. Accounts:", file=sys.stderr)
            for name in sorted(a.name for a in accounts.values()):
                print(f"  {name}", file=sys.stderr)
            return 2
        result = repository.commit_statement(account.id, statement)
        refresh_estimated_flows(repository)
    print(
        f"\nImported into {account.name}: {result.inserted} new, {result.duplicates} already "
        f"there, {result.categorized} categorized, {result.linked} linked to transfers."
    )
    if result.backup_path:
        print(f"Backup: {result.backup_path}")
    return 0


def format_budget_preview(staged: BudgetImport) -> str:
    lines = [f"Budget sheet of {staged.source_file}"]
    for kind, title in (("income", "Income"), ("expense", "Expenses")):
        items = [line for line in staged.lines if line.kind == kind]
        total = sum(line.amount_minor for line in items)
        lines.append(f"{title}: {len(items)} categories, {_chf(total).strip()} per month")
        lines.extend(f"  {line.name:<28}{_chf(line.amount_minor)}" for line in items)
    if staged.rules:
        lines.append("Bank-category rules:")
        lines.extend(f"  {bank} -> {category}" for bank, category in staged.rules)
    lines.extend(f"[info] {note}" for note in staged.notes)
    lines.extend(f"[error] {error}" for error in staged.errors)
    return "\n".join(lines)


def import_budget(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="money-man-import-budget",
        description="Preview, then commit, the categories and budgets of the Budget sheet.",
    )
    parser.add_argument("workbook", nargs="?", type=Path, default=default_workbook_path())
    parser.add_argument(
        "--from-month",
        default=date.today().isoformat()[:7],
        metavar="YYYY-MM",
        help="first month the budgets apply to (default: this month)",
    )
    parser.add_argument("--commit", action="store_true", help="write it (default: preview)")
    _database_argument(parser)
    args = parser.parse_args(argv)

    if not args.workbook.is_file():
        print(f"Workbook not found: {args.workbook}", file=sys.stderr)
        return 2
    staged = read_budget(args.workbook)
    print(format_budget_preview(staged))
    if staged.errors:
        print(f"\n{len(staged.errors)} error(s): nothing can be imported.", file=sys.stderr)
        return 1
    if not args.commit:
        print(f"\nPreview only. Run again with --commit to write it (from {args.from_month}).")
        return 0
    path = args.database or database_path()
    with Database(path) as database:
        database.migrate()
        result = Repository(database).commit_budget_import(staged, args.from_month)
    print(
        f"\nCategories created: {result.categories_created}. Budgets set from "
        f"{args.from_month}: {result.budgets_set}. Rules: {result.rules_added}. "
        f"Transactions categorized: {result.categorized}."
    )
    print(f"Backup: {result.backup_path}")
    return 0


if __name__ == "__main__":
    sys.exit(import_workbook())
