"""Balance sheet screen: view a snapshot, update balances, manage accounts."""

from datetime import date
from typing import Any

import flet as ft

from ..data.repository import CARRIED, AccountRecord, EntryRow
from ..models.account import AccountSide
from ..services import record_forecast_run, unvested_shares
from .forms import parse_amount, parse_date
from .monthly_update import monthly_update_dialog
from .overview import GRID, TEXT_SECONDARY
from .overview_model import format_chf
from .shell import (
    AppContext,
    dropdown,
    heading,
    money_cell,
    note,
    subheading,
    text_field,
)

ACCOUNT_TYPES = [
    ("cash", "Cash / current account"),
    ("savings", "Savings"),
    ("investment", "Investment"),
    ("retirement", "Retirement (pillar 2 / 3a)"),
    ("real_estate", "Real estate"),
    ("employee_equity", "Employee equity"),
    ("credit_card", "Credit card"),
    ("mortgage", "Mortgage"),
    ("loan", "Loan"),
    ("other", "Other"),
]


def _signed(side: AccountSide, minor: int) -> int:
    return minor if side == AccountSide.ASSET else -minor


def balance_page(ctx: AppContext) -> list[ft.Control]:
    accounts, rows = ctx.read(lambda r: (r.list_accounts(), r.entry_rows()))
    dates = sorted({row.snapshot_date for row in rows}, reverse=True)
    controls: list[ft.Control] = [heading("Balance sheet")]

    toolbar: list[ft.Control] = [
        ft.FilledButton(
            content="Monthly update",
            icon=ft.Icons.EDIT_CALENDAR,
            on_click=lambda _: monthly_update_dialog(ctx),
        ),
        ft.OutlinedButton(
            content="Update a balance",
            icon=ft.Icons.EDIT,
            on_click=lambda _: update_balance_dialog(ctx, accounts, None),
        ),
        ft.OutlinedButton(
            content="Add account", icon=ft.Icons.ADD, on_click=lambda _: account_dialog(ctx, None)
        ),
    ]
    if not dates:
        controls.append(ft.Row(toolbar, spacing=12))
        controls.append(note("No snapshot yet: update a balance to create the first one."))
        return controls

    wanted = ctx.state.snapshot
    selected: date = wanted if wanted is not None and wanted in dates else dates[0]
    previous = next((d for d in dates if d < selected), None)
    current = {row.account_id: row for row in rows if row.snapshot_date == selected}
    before = {row.account_id: row.amount_minor for row in rows if row.snapshot_date == previous}

    def select(e: Any) -> None:
        ctx.state.snapshot = date.fromisoformat(e.control.value)
        ctx.render()

    def toggle_archived(e: Any) -> None:
        ctx.state.show_archived = bool(e.control.value)
        ctx.render()

    picker = dropdown(
        "Snapshot", [(d.isoformat(), d.isoformat()) for d in dates], selected.isoformat(), 170
    )
    picker.on_select = select
    toolbar[:0] = [picker]
    toolbar.append(
        ft.TextButton(
            content="Delete this snapshot",
            icon=ft.Icons.DELETE,
            on_click=lambda _: ctx.confirm(
                f"Delete the snapshot of {selected}?",
                "All balances recorded on this date are removed. A backup is made first.",
                lambda: ctx.change(
                    lambda r: r.delete_snapshot(selected),
                    lambda backup: f"Snapshot deleted. Backup: {backup.name}",
                ),
                "Delete",
            ),
        )
    )
    toolbar.append(
        ft.Switch(
            label="Archived accounts", value=ctx.state.show_archived, on_change=toggle_archived
        )
    )
    controls.append(ft.Row(toolbar, spacing=12, wrap=True))

    totals = {
        side: sum(r.amount_minor for r in current.values() if r.side == side)
        for side in AccountSide
    }
    controls.append(
        ft.Text(
            f"Net worth on {selected}: "
            f"{format_chf(totals[AccountSide.ASSET] - totals[AccountSide.LIABILITY])}"
            + (f"   (previous snapshot: {previous})" if previous else ""),
            size=15,
        )
    )
    controls.append(
        note(
            "Change = difference with the previous snapshot. 'not updated' = value carried "
            "over from the previous snapshot."
        )
    )
    unvested = ctx.read(lambda r: unvested_shares(r, selected))
    if unvested is not None:
        controls.append(
            note(
                "Contingent, not in net worth: unvested matching shares worth about "
                f"{format_chf(unvested.net_minor)} after tax at the latest price; the first "
                f"vest on {unvested.first_vest}. They count once vested."
            )
        )

    shown = [a for a in accounts if a.active or a.id in current]
    for side, title in ((AccountSide.ASSET, "Assets"), (AccountSide.LIABILITY, "Liabilities")):
        controls.append(ft.Divider(color=GRID))
        controls.append(
            ft.Row(
                [subheading(title), money_cell(format_chf(totals[side]), 160, bold=True)],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                width=760,
            )
        )
        groups: dict[str, list[AccountRecord]] = {}
        for account in sorted(
            (a for a in shown if a.side == side), key=lambda a: (a.sort_order, a.name)
        ):
            groups.setdefault(account.group_name or "Other", []).append(account)
        for group, members in groups.items():
            group_total = sum(current[a.id].amount_minor for a in members if a.id in current)
            controls.append(
                ft.Row(
                    [
                        ft.Text(group, weight=ft.FontWeight.W_600),
                        money_cell(format_chf(group_total), 160, bold=True),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    width=760,
                )
            )
            for account in members:
                controls.append(
                    _account_line(ctx, accounts, account, current.get(account.id), before)
                )

    if ctx.state.show_archived:
        archived = [a for a in accounts if not a.active and a.id not in current]
        controls.append(ft.Divider(color=GRID))
        controls.append(subheading("Archived accounts"))
        if not archived:
            controls.append(note("None."))
        for account in archived:
            controls.append(
                ft.Row(
                    [
                        ft.Text(account.name, width=380, color=TEXT_SECONDARY),
                        ft.TextButton(
                            content="Restore",
                            icon=ft.Icons.UNARCHIVE,
                            on_click=lambda _, a=account: ctx.change(
                                lambda r: r.unarchive_account(a.id), f"{a.name} restored."
                            ),
                        ),
                    ]
                )
            )
    return controls


def _account_line(
    ctx: AppContext,
    accounts: list[AccountRecord],
    account: AccountRecord,
    entry: EntryRow | None,
    before: dict[str, int],
) -> ft.Control:
    amount = format_chf(entry.amount_minor) if entry else "-"
    if entry and account.id in before:
        change_minor = _signed(account.side, entry.amount_minor - before[account.id])
        change = format_chf(change_minor, signed=True) if change_minor else ""
    elif entry:
        change = "new"
    else:
        change = ""
    status = "not updated" if entry and entry.source == CARRIED else ""
    if not account.active:
        status = "archived"
    return ft.Row(
        [
            ft.Text(f"   {account.name}", width=300, size=13),
            money_cell(amount, 140),
            money_cell(change, 140, muted=True),
            ft.Text(status, size=11, italic=True, color=TEXT_SECONDARY, width=80),
            ft.IconButton(
                icon=ft.Icons.EDIT,
                tooltip="Update balance",
                on_click=lambda _: update_balance_dialog(ctx, accounts, account.id),
            ),
            ft.IconButton(
                icon=ft.Icons.TUNE,
                tooltip="Account settings",
                on_click=lambda _: account_dialog(ctx, account),
            ),
        ],
        spacing=4,
    )


def update_balance_dialog(
    ctx: AppContext, accounts: list[AccountRecord], account_id: str | None
) -> None:
    active = [a for a in accounts if a.active]
    if not active:
        ctx.notify("Add an account first.", error=True)
        return
    current = ""
    if account_id:
        balance = ctx.read(lambda r: r.latest_balance_minor(account_id))
        current = f"{balance / 100:.2f}"
    account_field = dropdown(
        "Account", [(a.id, a.name) for a in active], account_id or active[0].id
    )
    date_field = text_field("Date", date.today().isoformat(), helper="YYYY-MM-DD")
    amount_field = text_field(
        "Balance (CHF)", current, helper="Liabilities as a positive amount owed", autofocus=True
    )
    note_field = text_field("Note (optional)")

    def save() -> bool:
        day = parse_date(date_field.value or "")
        minor = parse_amount(amount_field.value or "")
        chosen = account_field.value or ""
        shown_before = ctx.state.snapshot
        ctx.state.snapshot = day  # show the updated snapshot after saving

        def write(r) -> bool:
            r.set_balance(day, chosen, minor, note_field.value or None)
            record_forecast_run(r, only_existing=True)  # keep the month's run in step
            return True

        saved = ctx.change(write, "Balance saved.")
        if saved is None:
            ctx.state.snapshot = shown_before
            return False
        return True

    ctx.form(
        "Update a balance",
        [
            account_field,
            date_field,
            amount_field,
            note_field,
            note(
                "A new date starts a snapshot from the previous one: the other accounts keep "
                "their values until you update them."
            ),
        ],
        save,
    )


def account_dialog(ctx: AppContext, account: AccountRecord | None) -> None:
    groups = sorted({a.group_name for a in ctx.read(lambda r: r.list_accounts()) if a.group_name})
    name_field = text_field("Name", account.name if account else "", autofocus=True)
    side_field = dropdown(
        "Side",
        [("asset", "Asset"), ("liability", "Liability")],
        account.side.value if account else "asset",
    )
    side_field.disabled = account is not None
    type_field = dropdown("Type", ACCOUNT_TYPES, account.account_type if account else "cash")
    group_field = text_field(
        "Balance-sheet group",
        account.group_name if account else "",
        helper="Existing: " + ", ".join(groups) if groups else None,
    )
    institution_field = text_field(
        "Institution (optional)", (account.institution or "") if account else ""
    )

    def save() -> bool:
        name = name_field.value or ""
        kind = type_field.value or "other"
        group = group_field.value or ""
        institution = institution_field.value or None
        if account is None:
            side = AccountSide(side_field.value or "asset")
            done = ctx.change(
                lambda r: r.create_account(name, side, kind, group, institution),
                f"{name} added.",
            )
        else:
            account_id = account.id
            done = ctx.change(
                lambda r: r.update_account(account_id, name, kind, group, institution) or True,
                f"{name} saved.",
            )
        return done is not None

    extra: list[ft.Control] = []
    opened: list[ft.AlertDialog] = []  # the form, once shown

    if account is not None:

        def archive(_: Any) -> None:
            ctx.close(opened[0])
            ctx.change(lambda r: r.archive_account(account.id), f"{account.name} archived.")

        def delete(_: Any) -> None:
            ctx.close(opened[0])
            ctx.confirm(
                f"Delete {account.name}?",
                "Only possible for an account without any history.",
                lambda: ctx.change(lambda r: r.delete_account(account.id), "Account deleted."),
                "Delete",
            )

        extra = [
            ft.TextButton(content="Archive", icon=ft.Icons.ARCHIVE, on_click=archive),
            ft.TextButton(content="Delete", icon=ft.Icons.DELETE, on_click=delete),
        ]

    form = ctx.form(
        "New account" if account is None else "Account settings",
        [
            name_field,
            side_field,
            type_field,
            group_field,
            institution_field,
            note("The side cannot change once created: it would rewrite the history."),
        ],
        save,
        extra,
    )
    opened.append(form)
