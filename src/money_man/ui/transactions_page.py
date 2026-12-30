"""Transactions screen: import statements, categorize, and mark transfers between accounts."""

from pathlib import Path
from typing import Any

import flet as ft

from ..config import STATEMENTS
from ..data.ledger import DESCRIPTION
from ..data.repository import AccountRecord
from ..data.statement_import import (
    Statement,
    UnknownStatementError,
    read_statement,
    revolut_records,
)
from ..data.trip_store import Trip
from ..engine.budget import TransactionRow
from ..engine.card_categories import CATEGORY_NAMES
from .file_picker import import_files
from .overview import GRID, TEXT_SECONDARY
from .overview_model import format_chf
from .revolut_dialog import revolut_dialog, trips_dialog
from .shell import (
    AppContext,
    dropdown,
    main_action,
    money_cell,
    note,
    other_action,
    subheading,
    title_row,
)
from .theme import FALL

ALL = "all"
NO_TRIP = "none"
MAX_ROWS = 300
# Statement layout -> words that identify its account by name (first match is preselected).
ACCOUNT_HINTS = {
    "swisscard": ("sc credit", "swisscard", "swiss card"),
    "ubs_card": ("ubs credit",),
    "revolut": ("revolut current", "revolut"),
    "ubs_account": ("ubs current",),
}


def guess_account(statement: Statement, accounts: list[AccountRecord]) -> str | None:
    for hint in ACCOUNT_HINTS.get(statement.source_format, ()):
        for account in accounts:
            if account.active and hint in account.name.lower():
                return account.id
    return None


def transactions_page(ctx: AppContext) -> list[ft.Control]:
    extra = ctx.state.extra
    accounts, months, categories, batches, trips = ctx.read(
        lambda r: (
            r.list_accounts(),
            r.transaction_months(),
            r.list_categories(),
            r.list_import_batches(cash_account=True),
            r.list_trips(),
        )
    )
    month = extra.get("tx_month", months[0] if months else ALL)
    if month != ALL and month not in months:
        month = ALL
    account_filter = extra.get("tx_account", ALL)
    only_open = bool(extra.get("tx_uncategorized", False))
    remember = bool(extra.get("tx_remember", True))
    names = {a.id: a.name for a in accounts}

    rows = ctx.read(
        lambda r: r.list_transactions(
            month=None if month == ALL else month,
            account_id=None if account_filter == ALL else account_filter,
        )
    )
    if only_open:
        rows = [t for t in rows if t.bucket in ("income", "expense") and not t.category_id]

    def set_filter(key: str):
        def handler(e: Any) -> None:
            extra[key] = e.control.value
            ctx.render()

        return handler

    month_field = dropdown("Month", [(ALL, "All months"), *[(m, m) for m in months]], month, 150)
    month_field.on_select = set_filter("tx_month")
    used = sorted({a for a in (b.account_id for b in batches) if a}, key=lambda a: names[a])
    account_field = dropdown(
        "Account", [(ALL, "All accounts"), *[(a, names[a]) for a in used]], account_filter, 260
    )
    account_field.on_select = set_filter("tx_account")

    def toggle(key: str):
        def handler(e: Any) -> None:
            extra[key] = bool(e.control.value)
            ctx.render()

        return handler

    controls: list[ft.Control] = [
        title_row(
            "Transactions",
            [
                other_action("Trips", ft.Icons.FLIGHT_TAKEOFF, lambda _: trips_dialog(ctx)),
                main_action(
                    "Import statement",
                    ft.Icons.UPLOAD_FILE,
                    lambda _: ctx.page.run_task(pick_statement, ctx),
                ),
            ],
        ),
        note(
            "Imported from bank and card statements: Swisscard, UBS card, and Revolut (the "
            "files of every currency together, converted at your own rates). Of the UBS cash "
            "account, only the Wise and Revolut rows. Re-importing a file never creates "
            "duplicates."
        ),
        ft.Row(
            [
                month_field,
                account_field,
                ft.Switch(
                    label="Only uncategorized",
                    value=only_open,
                    on_change=toggle("tx_uncategorized"),
                ),
                ft.Switch(
                    label="Remember categories as rules",
                    value=remember,
                    on_change=toggle("tx_remember"),
                    tooltip="Choosing a category also applies it to the same merchant",
                ),
            ],
            spacing=12,
            wrap=True,
        ),
        ft.Divider(color=GRID),
    ]

    if not rows:
        controls.append(note("No transactions here."))
    if rows and not categories:
        controls.append(
            ft.Row(
                [
                    ft.Icon(ft.Icons.INFO_OUTLINE, size=18, color=TEXT_SECONDARY),
                    ft.Text(
                        "No categories yet, so there is nothing to pick. Set up the default "
                        "categories (they also sort the card's transactions by merchant type) "
                        "or add your own.",
                        size=13,
                        width=560,
                    ),
                    ft.FilledButton(
                        content="Set up the default categories",
                        on_click=lambda _: setup_categories(ctx),
                    ),
                ],
                spacing=8,
            )
        )
    category_options = [
        (c.id, f"{c.name} ({'in' if c.kind == 'income' else 'out'})") for c in categories
    ]
    active = [a for a in accounts if a.active]
    for t in rows[:MAX_ROWS]:
        controls.append(_row(ctx, t, names, category_options, active, remember, trips))
    if len(rows) > MAX_ROWS:
        controls.append(note(f"{len(rows) - MAX_ROWS} more: narrow the month or account."))

    controls.append(ft.Divider(color=GRID))
    controls.append(subheading("Imported statements"))
    if not batches:
        controls.append(note("None yet."))
    for batch in batches:
        period = f"{batch.period_start} to {batch.period_end}" if batch.period_start else "no rows"
        controls.append(
            ft.Row(
                [
                    ft.Text(batch.source_file, width=240, size=13),
                    ft.Text(names.get(batch.account_id or "", "?"), width=220, size=13),
                    ft.Text(period, width=200, size=13, color=TEXT_SECONDARY),
                    ft.Text(f"{batch.row_count} rows", width=80, size=13),
                    ft.TextButton(
                        content="Undo",
                        icon=ft.Icons.UNDO,
                        on_click=lambda _, b=batch: ctx.confirm(
                            f"Undo the import of {b.source_file}?",
                            f"Its {b.row_count} transaction(s) are removed. Transfers you "
                            "recorded stay. A backup is made first.",
                            lambda: ctx.change(
                                lambda r: r.delete_import_batch(b.id), "Import undone."
                            ),
                            "Undo import",
                        ),
                    ),
                ],
                spacing=8,
            )
        )
    return controls


def _row(
    ctx: AppContext,
    t: TransactionRow,
    names: dict[str, str],
    category_options: list[tuple[str, str]],
    accounts: list[AccountRecord],
    remember: bool,
    trips: list[Trip],
) -> ft.Control:
    if t.transfer_id:
        category: ft.Control = ft.Text(
            "Transfer between your accounts", size=12, width=260, color=TEXT_SECONDARY, italic=True
        )
    elif t.excluded:
        category = ft.Text(
            "Not income or spending", size=12, width=260, color=TEXT_SECONDARY, italic=True
        )
    else:
        picker = dropdown("Category", category_options, t.category_id, 260)

        def choose(e: Any) -> None:
            chosen = e.control.value or None
            ctx.change(
                lambda r: r.set_category(t.id, chosen, DESCRIPTION if remember else None),
                lambda similar: (
                    "Category saved"
                    + (f"; {similar} similar transaction(s) too." if similar else ".")
                ),
            )

        picker.on_select = choose
        category = picker

    cells: list[ft.Control] = [category]
    if trips:
        cells.append(_trip_field(ctx, t, trips))

    menu: list[ft.PopupMenuItem] = []
    if t.transfer_id:
        menu.append(
            ft.PopupMenuItem(
                content="Not a transfer",
                on_click=lambda _: ctx.change(lambda r: r.unlink_transfer(t.id), "Unlinked."),
            )
        )
    else:
        menu.append(
            ft.PopupMenuItem(
                content="Mark as transfer...",
                on_click=lambda _: transfer_dialog(ctx, t, accounts),
            )
        )
        menu.append(
            ft.PopupMenuItem(
                content="Count as income or spending" if t.excluded else "Not income or spending",
                on_click=lambda _: ctx.change(
                    lambda r: r.set_excluded(t.id, not t.excluded), "Saved."
                ),
            )
        )
    return ft.Row(
        [
            ft.Text(t.transaction_date.isoformat(), width=90, size=13),
            ft.Text(
                names.get(t.account_id, "?"), width=170, size=12, color=TEXT_SECONDARY, no_wrap=True
            ),
            ft.Column(
                [
                    ft.Text(t.description, size=13, no_wrap=True, tooltip=t.description),
                    *([note(t.original)] if t.original else []),
                ],
                width=240 if trips else 320,
                spacing=0,
            ),
            money_cell(format_chf(t.signed_minor, signed=True), 120),
            *cells,
            ft.PopupMenuButton(items=menu, icon=ft.Icons.MORE_VERT),
        ],
        spacing=8,
    )


def _trip_field(ctx: AppContext, t: TransactionRow, trips: list[Trip]) -> ft.Control:
    """The trip this line belongs to, whatever its date and account."""
    if t.transfer_id or t.excluded:
        return ft.Container(width=170)
    field = dropdown(
        "Trip", [(NO_TRIP, "No trip"), *[(x.id, x.name) for x in trips]], t.trip_id or NO_TRIP, 170
    )

    def choose(e: Any) -> None:
        chosen = None if e.control.value == NO_TRIP else e.control.value
        ctx.change(
            lambda r: r.set_trip(t.id, chosen),
            "Linked to the trip: counted as Travel." if chosen else "Not part of a trip.",
        )

    field.on_select = choose
    return field


def transfer_dialog(ctx: AppContext, t: TransactionRow, accounts: list[AccountRecord]) -> None:
    others = [(a.id, a.name) for a in accounts if a.id != t.account_id]
    direction = "to" if t.direction == "outflow" else "from"
    other = dropdown(f"Money went {direction}", others, others[0][0] if others else None)

    def save() -> bool:
        chosen = other.value or ""
        return (
            ctx.change(
                lambda r: r.mark_as_transfer(t.id, chosen),
                "Recorded as a transfer: no longer income or spending.",
            )
            is not None
        )

    ctx.form(
        "Transfer between your accounts",
        [
            ft.Text(f"{t.transaction_date}  {t.description}  {format_chf(t.signed_minor, True)}"),
            other,
            note(
                "A transfer already recorded with the same amount a few days apart is reused; "
                "otherwise one is added to the Transfers screen. If the other account's "
                "statement is imported, its matching line is linked too."
            ),
        ],
        save,
    )


# --- Import ----------------------------------------------------------------------------------


async def pick_statement(ctx: AppContext) -> None:
    await import_files(
        ctx,
        "Statement to import",
        ["csv", "xlsx", "pdf"],
        lambda paths: open_statements(ctx, paths),
        multiple=True,
        start_in=STATEMENTS,
    )


def open_statements(ctx: AppContext, paths: list[Path]) -> None:
    """One statement; or the files of every currency of Revolut, together."""
    try:
        revolut = len(paths) > 1 or revolut_records(paths[0]) is not None
        if not revolut:
            statement_dialog(ctx, paths[0])
            return
        accounts = [a for a in ctx.read(lambda r: r.list_accounts()) if a.active]
        if not accounts:
            ctx.notify("Add an account first.", error=True)
            return
        revolut_dialog(ctx, paths, accounts, guess_account)
    except (UnknownStatementError, OSError, ValueError) as error:
        ctx.notify(str(error), error=True)


def statement_dialog(ctx: AppContext, path: Path) -> None:
    """Preview a statement and import it into the chosen account."""
    try:
        statement = read_statement(path, None, ctx.read(lambda r: r.wise_references()))
    except (UnknownStatementError, OSError, ValueError) as error:
        ctx.notify(str(error), error=True)
        return
    accounts = [a for a in ctx.read(lambda r: r.list_accounts()) if a.active]
    if not accounts:
        ctx.notify("Add an account first.", error=True)
        return
    account = dropdown(
        "Into account",
        [(a.id, a.name) for a in accounts],
        guess_account(statement, accounts) or accounts[0].id,
    )
    inflow = sum(r.amount_minor for r in statement.rows if r.direction == "inflow")
    outflow = sum(r.amount_minor for r in statement.rows if r.direction == "outflow")
    period = statement.period
    lines: list[ft.Control] = [
        ft.Text(f"{statement.source_file}: {statement.label}", weight=ft.FontWeight.W_600),
        ft.Text(
            f"{len(statement.rows)} row(s)"
            + (f" from {period[0]} to {period[1]}" if period else "")
            + f". Money in {format_chf(inflow)}, money out {format_chf(outflow)}."
        ),
    ]
    lines.append(account)
    for issue in statement.issues:
        lines.append(
            ft.Text(
                f"{issue.severity}: {issue.message}",
                size=12,
                color=FALL if issue.severity == "error" else TEXT_SECONDARY,
            )
        )

    guessed = [row for row in statement.rows if row.assumed]
    ticks = [
        (
            row,
            ft.Checkbox(
                label=f"{row.transaction_date}  {format_chf(row.amount_minor)}", value=True
            ),
        )
        for row in ctx.read(
            lambda r: [row for row in guessed if not r.account_day_covered(row.transaction_date)]
        )
    ]
    if ticks:
        lines.append(note("Untick the credits that did not come from Revolut:"))
        lines.extend(tick for _, tick in ticks)

    def save() -> bool:
        if statement.errors:
            raise ValueError("The statement has errors; nothing can be imported.")
        chosen = account.value or ""
        for row, tick in ticks:
            if not tick.value and row in statement.rows:
                statement.rows.remove(row)

        result = ctx.change(
            lambda r: r.commit_statement(chosen, statement),
            lambda res: (
                f"{res.inserted} new, {res.duplicates} already there, "
                f"{res.categorized} categorized, {res.linked} linked to transfers, "
                f"{res.ignored} card credit(s) ignored (not income)"
                + (f", {res.top_ups} Revolut top-up(s) set aside." if res.top_ups else ".")
            ),
        )
        return result is not None

    ctx.form("Import a statement", lines, save)


def setup_categories(ctx: AppContext) -> None:
    """Create the default card categories and sort the card's transactions into them."""
    ctx.confirm(
        "Set up the default categories?",
        "Creates " + ", ".join(CATEGORY_NAMES) + ", then sorts the card's purchases into them "
        "by merchant type (restaurants, department stores, petrol stations...). Change any "
        "transaction's category afterwards. A backup is made first.",
        lambda: ctx.change(
            lambda r: r.setup_default_categories(),
            lambda result: (
                f"{result[0]} categories created, {result[1]} merchant types learned, "
                f"{result[2]} transactions categorized."
            ),
        ),
        "Set up",
    )
