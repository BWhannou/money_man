"""Command-line tools. ``money-man-import`` previews and commits a workbook import."""

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from .config import (
    EQUITY_EXPORT,
    EQUITY_SALES,
    database_path,
    default_workbook_path,
    import_subfolder,
)
from .data.budget_import import BudgetImport, read_budget
from .data.database import Database
from .data.equity_import import INSTRUMENT_ID, INSTRUMENT_NAME, EquityImport, read_portfolio_details
from .data.equity_sale_import import SaleConfirmation, allocate_lots, read_sale_confirmation
from .data.income_import import ReceiptsImport, convert, read_scpi_distributions
from .data.investments_import import InvestmentsImport, read_investments
from .data.market_prices import (
    Fetch,
    FetchHistory,
    InstrumentRef,
    PriceFetch,
    PriceUpdate,
    stage_prices,
    yahoo_history,
    yahoo_quote,
)
from .data.payslip_import import Payslip, read_payslip
from .data.real_estate_import import RealEstateImport, read_real_estate
from .data.repository import Repository
from .data.statement_import import (
    Statement,
    UnknownStatementError,
    read_revolut,
    read_statement,
    revolut_records,
)
from .data.workbook_import import WorkbookImport, read_workbook
from .engine.loan import status as loan_status
from .engine.real_estate import Holding, Loan
from .models.money import amount_text, round_to_minor
from .models.month import month_text
from .services.flows import refresh_estimated_flows


def _chf(minor: int) -> str:
    return f"{amount_text(minor, grouped=True):>14}"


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
            diff = f"{amount_text(r.difference_minor):>8}" if r.difference_minor is not None else ""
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
    parser.add_argument(
        "statement", type=Path, nargs="+", help="one file; for Revolut, one per currency"
    )
    parser.add_argument("--account", help="name of the account the statement belongs to")
    parser.add_argument("--product", help="Revolut product to read (default: Current)")
    parser.add_argument("--commit", action="store_true", help="write it (default: preview)")
    _database_argument(parser)
    args = parser.parse_args(argv)

    for path in args.statement:
        if not path.is_file():
            print(f"File not found: {path}", file=sys.stderr)
            return 2
    path = args.database or database_path()
    references: frozenset[str] = frozenset()
    own_name = None
    if path.is_file():
        with Database(path) as database:
            database.migrate()
            references = Repository(database).wise_references()
            own_name = Repository(database).own_name()
    try:
        first = args.statement[0]
        if len(args.statement) > 1 or (not args.product and revolut_records(first) is not None):
            statement = read_revolut(args.statement, own_name)
        else:
            statement = read_statement(first, args.product, references)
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
        f"there, {result.categorized} categorized, {result.linked} linked to transfers, "
        f"{result.ignored} card credit(s) ignored (not income), "
        f"{result.top_ups} Revolut top-up(s) set aside."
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
        default=month_text(date.today()),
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


def _find_account(repository: Repository, name: str | None, account_type: str | None = None):
    accounts = repository.list_accounts()
    if name:
        return next((a for a in accounts if a.name.lower() == name.lower()), None)
    if account_type:
        matches = [a for a in accounts if a.account_type == account_type and a.active]
        return matches[0] if len(matches) == 1 else None
    return None


def _account_names(repository: Repository) -> str:
    return "\n".join(
        f"  {a.name}" for a in sorted(repository.list_accounts(), key=lambda a: a.name)
    )


def format_investments_preview(staged: InvestmentsImport) -> str:
    lines = [f"Investments sheet of {staged.source_file} (USD/CHF {staged.usd_chf})"]
    lines.append(
        f"{'Ticker':<9}{'Class':<16}{'Units':>8}{'Price CHF':>12}{'Value':>14}{'Cost':>14}"
        f"{'Target':>8}"
    )
    for p in staged.positions:
        target = f"{p.target_weight:.0%}" if p.target_weight else ""
        lines.append(
            f"{p.instrument_id:<9}{p.asset_class[:15]:<16}{p.quantity:>8}{p.price:>12.4f}"
            f"{_chf(p.value_minor)}{_chf(p.cost_basis_minor)}{target:>8}"
        )
    lines.append(f"{'Total':<45}{_chf(staged.total_minor)}")
    lines.extend(f"[info] {note}" for note in staged.notes)
    lines.extend(f"[error] {error}" for error in staged.errors)
    return "\n".join(lines)


def import_investments(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="money-man-import-investments",
        description="Preview, then commit, the positions of the workbook's Investments sheet.",
    )
    parser.add_argument("workbook", nargs="?", type=Path, default=default_workbook_path())
    parser.add_argument("--account", help="account holding the positions")
    parser.add_argument(
        "--as-of",
        type=date.fromisoformat,
        default=date.today(),
        metavar="YYYY-MM-DD",
        help="date of the prices (default: today)",
    )
    parser.add_argument("--commit", action="store_true", help="write it (default: preview)")
    _database_argument(parser)
    args = parser.parse_args(argv)
    if not args.workbook.is_file():
        print(f"Workbook not found: {args.workbook}", file=sys.stderr)
        return 2
    staged = read_investments(args.workbook)
    print(format_investments_preview(staged))
    if staged.errors:
        print(f"\n{len(staged.errors)} error(s): nothing can be imported.", file=sys.stderr)
        return 1

    path = args.database or database_path()
    with Database(path) as database:
        database.migrate()
        repository = Repository(database)
        account = _find_account(repository, args.account)
        if account is None and not args.account:
            balances = {r.account_id: r.amount_minor for r in repository.entry_rows()}
            account = next(
                (a for a in repository.list_accounts() if balances.get(a.id) == staged.total_minor),
                None,
            )
        if account is not None:
            balance = repository.latest_balance_minor(account.id)
            difference = staged.total_minor - balance
            print(
                f"\n{account.name}: balance sheet {_chf(balance).strip()}, positions "
                f"{_chf(staged.total_minor).strip()}, difference {amount_text(difference)}"
            )
        if not args.commit:
            print("\nPreview only. Run again with --account NAME --commit to write it.")
            return 0
        if account is None:
            print("Give the account with --account. Accounts:", file=sys.stderr)
            print(_account_names(repository), file=sys.stderr)
            return 2
        backup, written = repository.commit_investments(account.id, staged, args.as_of)
    print(f"\n{written} position(s) written to {account.name}, prices dated {args.as_of}.")
    print(f"Backup: {backup}")
    return 0


def format_equity_preview(staged: EquityImport) -> str:
    lines = [
        f"Equity plan export {staged.source_file}, exported {staged.export_date}, "
        f"price CHF {staged.market_price}"
    ]
    lines.append(
        f"{'Year':<6}{'Bought':>8}{'Restricted':>12}{'Matched':>10}{'Div. eq.':>10}"
        f"{'Delivered':>11}{'Withheld':>10}"
    )
    years = sorted({p.plan_year for p in staged.purchases} | {a.plan_year for a in staged.awards})
    for year in years:
        bought = sum(p.quantity for p in staged.purchases if p.plan_year == year)
        held = sum(p.outstanding_quantity for p in staged.purchases if p.plan_year == year)
        totals = {}
        for kind in ("match", "dividend_equivalent", "delivery"):
            totals[kind] = sum(
                (a.quantity for a in staged.awards if a.plan_year == year and a.kind == kind),
                Decimal(0),
            )
        notional = totals["match"] + totals["dividend_equivalent"]
        withheld = (
            f"{1 - totals['delivery'] / notional:.1%}" if totals["delivery"] and notional else ""
        )
        lines.append(
            f"{year:<6}{bought:>8}{held:>12}{totals['match']:>10}"
            f"{totals['dividend_equivalent']:>10}{totals['delivery']:>11}{withheld:>10}"
        )
    lines.extend(f"[{severity}] {message}" for severity, message in staged.issues)
    return "\n".join(lines)


def fetch_share_price(repository: Repository, fetch: Fetch) -> PriceUpdate | None:
    """The employer share's latest close from Yahoo (UBSG.SW), or None if unreachable."""
    known = {i.id: i for i in repository.price_instruments()}
    instrument = known.get(INSTRUMENT_ID) or InstrumentRef(
        INSTRUMENT_ID, INSTRUMENT_NAME, "Stock", None, None, None
    )
    fetched = stage_prices([instrument], fetch)
    return fetched.updates[0] if fetched.updates else None


@dataclass(frozen=True)
class SharesBalance:
    """The export's shares valued for the balance sheet, and where the value would go."""

    day: date
    current: int | None  # balance-sheet amount on or before ``day``
    shares: Decimal
    price: Decimal
    price_source: str
    yahoo: PriceUpdate | None  # saved with the import

    @property
    def value_minor(self) -> int:
        return round_to_minor(self.shares * self.price)[0]

    @property
    def note(self) -> str:
        return f"{self.shares.normalize():f} shares at CHF {self.price} ({self.price_source})"


def shares_balance_plan(
    repository: Repository, staged: EquityImport, account_id: str, yahoo: PriceUpdate | None
) -> SharesBalance | None:
    """Value the shares held at Yahoo's price; without it, the latest stored price, then
    the export's own price. The day is that of the export month's update."""
    stored = repository.latest_price(INSTRUMENT_ID)
    if yahoo is not None:
        price, source = yahoo.chf_price, f"Yahoo close of {yahoo.quote.day}"
    elif stored is not None:
        price, source = stored[0], f"Yahoo unreachable: stored price of {stored[1]}"
    elif staged.market_price is not None:
        price, source = staged.market_price, "Yahoo unreachable: portal price"
    else:
        return None
    day = repository.month_snapshot_day(staged.export_date or date.today())
    current = None
    for row in repository.entry_rows():
        if row.account_id == account_id and row.snapshot_date <= day:
            current = row.amount_minor
    return SharesBalance(day, current, staged.held_shares, price, source, yahoo)


def format_shares_balance(plan: SharesBalance, account_name: str) -> str:
    value = plan.value_minor
    line = f"{account_name} on {plan.day}: {plan.note} = CHF {_chf(value).strip()}"
    if plan.current is None:
        return line + " (not on the balance sheet yet)"
    if plan.current == value:
        return line + " (the balance sheet already shows it)"
    gap = value - plan.current
    change = ("+" if gap > 0 else "") + amount_text(gap, grouped=True)
    return line + f" (balance sheet: CHF {_chf(plan.current).strip()}, {change})"


def commit_equity_import(
    repository: Repository,
    account_id: str,
    staged: EquityImport,
    plan: SharesBalance | None,
    set_balance: bool,
) -> str:
    """Save Yahoo's share price first (so the portal price is not stored), then the plan
    and, if asked, the balance. Returns the backup path."""
    if plan is not None and plan.yahoo is not None:
        repository.commit_prices([plan.yahoo])
    balance = (plan.day, plan.value_minor, plan.note) if plan and set_balance else None
    return repository.commit_equity_plan(account_id, staged, balance)


def import_equity(argv: Sequence[str] | None = None, fetch: Fetch = yahoo_quote) -> int:
    parser = argparse.ArgumentParser(
        prog="money-man-import-equity",
        description="Preview, then commit, the UBS equity portal export PortfolioDetails.csv.",
    )
    parser.add_argument(
        "export",
        nargs="?",
        type=Path,
        default=import_subfolder(EQUITY_EXPORT) / "PortfolioDetails.csv",
    )
    parser.add_argument(
        "--account",
        help="account of the purchased shares (default: the only employee-equity account)",
    )
    parser.add_argument(
        "--keep-balance",
        action="store_true",
        help="do not set the account's balance to the value of the shares held",
    )
    parser.add_argument("--commit", action="store_true", help="write it (default: preview)")
    _database_argument(parser)
    args = parser.parse_args(argv)
    if not args.export.is_file():
        print(f"Export not found: {args.export}", file=sys.stderr)
        return 2
    staged = read_portfolio_details(args.export)
    print(format_equity_preview(staged))
    if staged.errors:
        print(f"\n{len(staged.errors)} error(s): nothing can be imported.", file=sys.stderr)
        return 1
    path = args.database or database_path()
    with Database(path) as database:
        database.migrate()
        repository = Repository(database)
        account = _find_account(repository, args.account, "employee_equity")
        plan = None
        if account is not None:
            yahoo = fetch_share_price(repository, fetch)
            plan = shares_balance_plan(repository, staged, account.id, yahoo)
        if account is not None and plan is not None:
            keep = " (kept: --keep-balance)" if args.keep_balance else ""
            print("\n" + format_shares_balance(plan, account.name) + keep)
        if not args.commit:
            print("\nPreview only. Run again with --commit to write it.")
            return 0
        if account is None:
            print("Give the account with --account. Accounts:", file=sys.stderr)
            print(_account_names(repository), file=sys.stderr)
            return 2
        set_balance = plan is not None and not args.keep_balance
        backup = commit_equity_import(repository, account.id, staged, plan, set_balance)
    print(
        f"\nEquity plan written to {account.name}: {len(staged.purchases)} purchases, "
        f"{len(staged.awards)} awards."
    )
    if set_balance and plan is not None:
        value = _chf(plan.value_minor).strip()
        print(f"Balance of {account.name} on {plan.day} set to CHF {value}.")
    print(f"Backup: {backup}")
    return 0


def format_sale_preview(sale: SaleConfirmation) -> str:
    lines = [
        f"{sale.source_file}: sold {sale.quantity} {sale.instrument_id} on {sale.sale_date} "
        f"at CHF {sale.price}",
        f"  proceeds {_chf(sale.proceeds_minor).strip()}, fees {_chf(sale.fees_minor).strip()}, "
        f"net {_chf(sale.net_minor).strip()}",
    ]
    groups: dict[tuple[int, str], list[int]] = {}
    for lot in sale.lots:
        entry = groups.setdefault((lot.plan_year, lot.source.value), [0, 0, 0])
        entry[0] += 1
        entry[1] += lot.quantity
        entry[2] += lot.net_minor
    if groups:
        lines.append(f"  {'Plan year':<11}{'Shares from':<13}{'Lots':>5}{'Shares':>8}{'Net':>14}")
    for (year, source), (count, quantity, net) in sorted(groups.items()):
        lines.append(f"  {year:<11}{source:<13}{count:>5}{quantity:>8}{_chf(net)}")
    lines.extend(f"  [{severity}] {message}" for severity, message in sale.issues)
    return "\n".join(lines)


def import_equity_sale(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="money-man-import-equity-sale",
        description="Preview, then commit, Equatex confirmations of sale (PDF) of plan shares.",
    )
    parser.add_argument(
        "pdf",
        nargs="*",
        type=Path,
        help="confirmation PDFs (default: every PDF in the workbook folder)",
    )
    parser.add_argument(
        "--account",
        help="account the shares were sold from (default: the only employee-equity account)",
    )
    parser.add_argument("--commit", action="store_true", help="write them (default: preview)")
    _database_argument(parser)
    args = parser.parse_args(argv)
    files = args.pdf or sorted(import_subfolder(EQUITY_SALES).glob("*.pdf"))
    if not files:
        print("No PDF given or found.", file=sys.stderr)
        return 2
    path = args.database or database_path()
    failed = written = 0
    with Database(path) as database:
        database.migrate()
        repository = Repository(database)
        account = _find_account(repository, args.account, "employee_equity")
        if account is None:
            print("Give the account with --account. Accounts:", file=sys.stderr)
            print(_account_names(repository), file=sys.stderr)
            return 2
        purchases, awards = repository.equity_plan()
        known = {sale.transaction_ref for sale in repository.equity_sales()}
        sold = repository.equity_sold_quantities()
        for file in files:
            if not file.is_file():
                print(f"Not found: {file}", file=sys.stderr)
                failed += 1
                continue
            try:
                sale = read_sale_confirmation(file)
            except (OSError, ValueError) as error:
                print(f"{file.name}: unreadable ({error})", file=sys.stderr)
                failed += 1
                continue
            if sale.transaction_ref in known:
                print(f"{sale.source_file}: already imported, skipped.")
                continue
            allocate_lots(sale, purchases, awards, sold)
            print(format_sale_preview(sale))
            if sale.errors:
                failed += 1
                continue
            for lot in sale.lots:
                key = (lot.plan_year, lot.source)
                sold[key] = sold.get(key, 0) + lot.quantity
            known.add(sale.transaction_ref)
            if args.commit:
                backup = repository.commit_equity_sale(account.id, sale)
                written += 1
                print(f"  written to {account.name}. Backup: {backup}")
    if failed:
        print(f"\n{failed} file(s) with errors were not imported.", file=sys.stderr)
    if not args.commit:
        print("\nPreview only. Run again with --commit to write them.")
    else:
        print(f"\n{written} sale(s) written.")
    return 1 if failed else 0


def _amount(value: Decimal) -> str:
    return f"{value:,.2f}".replace(",", "'")


def format_real_estate_preview(staged: RealEstateImport, on: date) -> str:
    cur = staged.currency
    lines = [f"Real estate in {staged.source_file}"]
    if staged.value is not None:
        lines.append(
            f"  {staged.asset_name}: {staged.units} units x {cur} {staged.unit_value} "
            f"less {staged.haircut:.1%} haircut = {cur} {_amount(staged.value)}"
        )
    if staged.terms is not None:
        t = staged.terms
        state = loan_status(t, on)
        lines.append(
            f"  {staged.loan_name}: {cur} {_amount(t.principal)} at {t.annual_rate:.2%} from "
            f"{t.start_date}; {t.term_months} months, {t.deferral_months} deferred; "
            f"insurance {cur} {_amount(t.monthly_insurance)} a month"
        )
        lines.append(
            f"  balance in {on:%b %Y}: {cur} {_amount(state.balance)}; payment "
            f"{cur} {_amount(state.monthly_payment)} a month; paid off {state.payoff_date}"
        )
    if staged.rate is not None:
        lines.append(f"  {cur}/CHF {staged.rate}")
        if staged.value is not None:
            lines.append(f"  asset CHF {_amount(staged.value * staged.rate)}")
    lines.extend(f"  [error] {e}" for e in staged.errors)
    lines.extend(f"  [warning] {w}" for w in staged.warnings)
    return "\n".join(lines)


def import_real_estate(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="money-man-import-real-estate",
        description="Preview, then commit, the SCPI holding and its loan from the workbook.",
    )
    parser.add_argument("workbook", nargs="?", type=Path, default=default_workbook_path())
    parser.add_argument("--commit", action="store_true", help="write it (default: preview)")
    _database_argument(parser)
    args = parser.parse_args(argv)
    if not args.workbook.is_file():
        print(f"Workbook not found: {args.workbook}", file=sys.stderr)
        return 2
    today = date.today()
    staged = read_real_estate(args.workbook, today)
    print(format_real_estate_preview(staged, today))
    if staged.errors or staged.terms is None or staged.value is None:
        print("\nNothing can be imported.", file=sys.stderr)
        return 1
    if not args.commit:
        print("\nPreview only. Run again with --commit to write it.")
        return 0
    with Database(args.database or database_path()) as database:
        database.migrate()
        repository = Repository(database)
        asset = _find_account(repository, staged.asset_name)
        loan_account = _find_account(repository, staged.loan_name)
        if asset is None or loan_account is None:
            print(
                f"Accounts {staged.asset_name!r} and {staged.loan_name!r} are needed. Accounts:",
                file=sys.stderr,
            )
            print(_account_names(repository), file=sys.stderr)
            return 2
        backup = repository.commit_real_estate(
            Holding(
                account_id=asset.id,
                name=staged.asset_name,
                units=staged.units,  # type: ignore[arg-type]
                unit_value=staged.unit_value,  # type: ignore[arg-type]
                currency=staged.currency,
                haircut=staged.haircut,  # type: ignore[arg-type]
                value_date=today,
                loan_account_id=loan_account.id,
            ),
            Loan(loan_account.id, staged.currency, staged.terms),
            (today, staged.rate) if staged.rate is not None else None,
        )
    print(f"\nWritten: {asset.name} and {loan_account.name}. Backup: {backup}")
    return 0


if __name__ == "__main__":
    sys.exit(import_workbook())


def format_price_fetch(fetched: PriceFetch) -> str:
    lines = [
        f"{'Instrument':<11}{'Yahoo symbol':<13}{'Close':>12} {'Cur':<4}{'Date':<11}"
        f"{'CHF price':>12}{'Previous':>12}{'Change':>8}  Yahoo name"
    ]
    for u in fetched.updates:
        previous = u.instrument.previous
        change = "" if u.change is None else f"{u.change:+.1%}"
        lines.append(
            f"{u.instrument.id:<11}{u.quote.symbol:<13}{u.quote.price:>12.4f} "
            f"{u.quote.currency:<4}{u.quote.day.isoformat():<11}{u.chf_price:>12.4f}"
            f"{'' if previous is None else f'{previous:.4f}':>12}{change:>8}  {u.quote.name[:40]}"
        )
    for instrument, tried in fetched.missing:
        lines.append(f"{instrument.id:<11}not found (tried {', '.join(tried)})")
    lines.extend(f"[warning] {w}" for w in fetched.warnings())
    return "\n".join(lines)


def fetch_prices(argv: Sequence[str] | None = None, fetch: Fetch = yahoo_quote) -> int:
    parser = argparse.ArgumentParser(
        prog="money-man-fetch-prices",
        description="Fetch the latest prices from Yahoo Finance (only ticker symbols are "
        "sent), preview them in CHF, then save them with --commit.",
    )
    parser.add_argument(
        "--symbol",
        action="append",
        default=[],
        metavar="ID=SYMBOL",
        help="use this Yahoo symbol for an instrument (saved), e.g. NUCL=NUCL.SW",
    )
    parser.add_argument("--commit", action="store_true", help="save them (default: preview)")
    _database_argument(parser)
    args = parser.parse_args(argv)
    path = args.database or database_path()
    with Database(path) as database:
        database.migrate()
        repository = Repository(database)
        for pair in args.symbol:
            instrument_id, _, symbol = pair.partition("=")
            if not symbol:
                print(f"--symbol {pair!r}: expected ID=SYMBOL", file=sys.stderr)
                return 2
            repository.set_quote_symbol(instrument_id.strip().upper(), symbol)
        instruments = repository.price_instruments()
        if not instruments:
            print("No instrument to price: add positions first.")
            return 0
        fetched = stage_prices(instruments, fetch)
        print(format_price_fetch(fetched))
        if not fetched.updates:
            print("\nNothing found (no network?): nothing to save.", file=sys.stderr)
            return 1
        if not args.commit:
            print("\nPreview only. Run again with --commit to save these prices.")
            return 0
        saved = repository.commit_prices(fetched.updates)
        refresh_estimated_flows(repository)
    print(f"\n{saved} price(s) saved.")
    return 0


def payslip_replacements(slips: list[Payslip], stored: set[date]) -> list[str]:
    """What a payslip import supersedes: months already stored, and repeated months in the
    files chosen (the last file wins)."""
    notes = []
    months = [s.month for s in slips if not s.errors]
    replaced = sorted({m for m in months if m in stored})
    if replaced:
        notes.append("Replaces the stored payslip of " + ", ".join(month_text(m) for m in replaced))
    repeated = sorted({m for m in months if months.count(m) > 1})
    if repeated:
        notes.append(
            "Several files for "
            + ", ".join(month_text(m) for m in repeated)
            + ": the last one is kept"
        )
    return notes


def format_payslip_preview(slips: list[Payslip]) -> str:
    lines = [
        f"{'Month':<9}{'Gross':>12}{'Social':>11}{'Pension':>10}{'Tax':>11}{'Equity':>10}"
        f"{'Other':>9}{'Net pay':>12}  Paid"
    ]
    for s in sorted(slips, key=lambda s: s.month):
        if s.errors:
            lines.append(f"{s.source_ref or '?':<9} " + "; ".join(s.errors))
            continue
        lines.append(
            f"{month_text(s.month):<9}{amount_text(s.gross_minor, grouped=True):>12}"
            f"{amount_text(s.social_excl_pension_minor, grouped=True):>11}"
            f"{amount_text(s.pension_minor, grouped=True):>10}"
            f"{amount_text(s.tax_minor, grouped=True):>11}"
            f"{amount_text(s.equity_minor, grouped=True):>10}"
            f"{amount_text(s.other_minor, grouped=True):>9}"
            f"{amount_text(s.net_pay_minor, grouped=True):>12}  {s.pay_date or ''}"
        )
        lines.extend(f"  [{sev}] {msg}" for sev, msg in s.issues if sev != "error")
    return "\n".join(lines)


def stage_scpi_income(
    repository: Repository, workbook: Path, fetch: FetchHistory | None
) -> ReceiptsImport:
    """The workbook's SCPI distributions valued in CHF (nothing is written)."""
    holdings = repository.real_estate_holdings()
    currency = holdings[0].currency if holdings else "EUR"
    staged = read_scpi_distributions(workbook)
    return convert(
        staged, currency, fetch, repository.fx_rate(currency), f"workbook {workbook.name}"
    )


def format_receipts_preview(staged: ReceiptsImport) -> str:
    lines = [f"{'Date':<12}{'Amount':>12} {'Cur':<4}{'Rate':>9}{'CHF':>12}"]
    for r in staged.receipts:
        rate = "" if r.fx_rate is None else f"{r.fx_rate:.4f}"
        lines.append(
            f"{r.receipt_date.isoformat():<12}{_amount(r.amount):>12} {r.currency:<4}{rate:>9}"
            f"{amount_text(r.chf_minor, grouped=True):>12}"
        )
    total = sum(r.chf_minor for r in staged.receipts)
    lines.append(f"{len(staged.receipts)} distribution(s), CHF {amount_text(total, grouped=True)}")
    lines.extend(f"[{severity}] {message}" for severity, message in staged.issues)
    return "\n".join(lines)


def import_payslips(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="money-man-import-payslip",
        description="Preview, then commit, UBS payslip PDFs. Only the pay lines are read.",
    )
    parser.add_argument("payslips", nargs="+", type=Path)
    parser.add_argument("--commit", action="store_true", help="write them (default: preview)")
    _database_argument(parser)
    args = parser.parse_args(argv)
    slips = [read_payslip(path) for path in args.payslips]
    print(format_payslip_preview(slips))
    good = [s for s in slips if not s.errors]
    if not good:
        print("\nNo payslip can be imported.", file=sys.stderr)
        return 1
    if not args.commit:
        print("\nPreview only. Run again with --commit to write them.")
        return 0
    with Database(args.database or database_path()) as database:
        database.migrate()
        repository = Repository(database)
        stored = {s.month for s in repository.payslips()}
        notes = payslip_replacements(good, stored)
        count, backup = repository.commit_payslips(good)
        refresh_estimated_flows(repository)
    print("".join(f"\n{n}." for n in notes))
    print(f"\n{count} payslip(s) written.\nBackup: {backup}")
    return 0


def import_scpi_income(
    argv: Sequence[str] | None = None, fetch: FetchHistory | None = yahoo_history
) -> int:
    parser = argparse.ArgumentParser(
        prog="money-man-import-scpi-income",
        description="Preview, then commit, the SCPI distributions of the workbook's snapshots "
        "sheet, valued in CHF at each month's EUR/CHF close (Yahoo).",
    )
    parser.add_argument("workbook", nargs="?", type=Path, default=default_workbook_path())
    parser.add_argument("--commit", action="store_true", help="write them (default: preview)")
    _database_argument(parser)
    args = parser.parse_args(argv)
    if not args.workbook.is_file():
        print(f"Workbook not found: {args.workbook}", file=sys.stderr)
        return 2
    with Database(args.database or database_path()) as database:
        database.migrate()
        repository = Repository(database)
        staged = stage_scpi_income(repository, args.workbook, fetch)
        print(format_receipts_preview(staged))
        if not staged.receipts:
            return 1
        if not args.commit:
            print("\nPreview only. Run again with --commit to write them.")
            return 0
        added = repository.commit_income_receipts(staged.receipts)
    print(f"\n{added} distribution(s) added; {len(staged.receipts) - added} already stored.")
    return 0
