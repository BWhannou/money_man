"""Command-line tools. ``money-man-import`` previews and commits a workbook import."""

import argparse
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from .config import database_path, default_workbook_path
from .data.database import Database
from .data.repository import Repository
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


if __name__ == "__main__":
    sys.exit(import_workbook())
