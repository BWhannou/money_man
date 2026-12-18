"""Balance sheet screen: view a snapshot, update balances, manage accounts."""

from datetime import date
from typing import Any

import flet as ft

from ..data.repository import CARRIED, AccountRecord, EntryRow
from ..models.account import AccountSide
from ..models.money import amount_text
from ..services.cash_flow import unvested_shares
from ..services.forecast import record_forecast_run
from ..services.monthly_update import Suggestion, suggested_balances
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
from .table_style import BADGE_BG, BADGE_TEXT, GROUP_BG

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


# Table layout and colours (the mockup agreed on 2026-12-16).
NAME_W, AMOUNT_W, CHANGE_W, ACTIONS_W = 380, 150, 150, 80
TABLE_W = NAME_W + AMOUNT_W + CHANGE_W + ACTIONS_W + 3 * 8
RISE = "#1e7b34"  # a change that raises net worth
FALL = "#c62828"  # a change that lowers it
COMPUTED_BG = "#e3eefb"  # an account the app computes: blue, apart from the amber warning
COMPUTED_TEXT = "#1d5fa8"
SHARE_BAR = "#b3b3b3"
SHARE_BAR_W = 90  # a group holding the whole side


def _signed(side: AccountSide, minor: int) -> int:
    return minor if side == AccountSide.ASSET else -minor


def _change_text(minor: int | None, size: int = 13) -> ft.Control:
    """A change in net worth, green when it raises it, red when it lowers it."""
    if not minor:
        return ft.Container(width=CHANGE_W)
    return ft.Container(
        ft.Text(
            format_chf(minor, signed=True),
            size=size,
            color=RISE if minor > 0 else FALL,
            text_align=ft.TextAlign.RIGHT,
        ),
        width=CHANGE_W,
        alignment=ft.Alignment.CENTER_RIGHT,
    )


def _badge(text: str, computed: Suggestion | None = None) -> ft.Control:
    """A small tag; blue with how it is computed (on hover) for a computed account."""
    colour = COMPUTED_TEXT if computed else BADGE_TEXT
    label: list[ft.Control] = [ft.Text(text, size=11, color=colour)]
    if computed:
        label.insert(0, ft.Icon(ft.Icons.CALCULATE_OUTLINED, size=12, color=colour))
    return ft.Container(
        ft.Row(label, spacing=3, tight=True),
        bgcolor=COMPUTED_BG if computed else BADGE_BG,
        border_radius=4,
        padding=ft.Padding.symmetric(horizontal=6, vertical=1),
        tooltip=f"Computed by the app: {computed.source}" if computed else None,
    )


def _tile(
    label: str, value: str, detail: ft.Control | None = None, big: bool = False
) -> ft.Control:
    lines: list[ft.Control] = [
        ft.Text(label, size=13, color=TEXT_SECONDARY),
        ft.Text(value, size=26 if big else 18, weight=ft.FontWeight.W_600),
    ]
    if detail is not None:
        lines.append(detail)
    return ft.Container(
        ft.Column(lines, spacing=2),
        bgcolor=GROUP_BG,
        border_radius=8,
        padding=ft.Padding.symmetric(horizontal=16, vertical=12),
        expand=2 if big else 1,
    )


def balance_page(ctx: AppContext) -> list[ft.Control]:
    accounts, rows = ctx.read(lambda r: (r.list_accounts(), r.entry_rows()))
    dates = sorted({row.snapshot_date for row in rows}, reverse=True)

    def toggle_archived() -> None:
        ctx.state.show_archived = not ctx.state.show_archived
        ctx.render()

    more: list[ft.PopupMenuItem] = [
        ft.PopupMenuItem(
            content="Update a balance",
            icon=ft.Icons.EDIT,
            on_click=lambda _: update_balance_dialog(ctx, accounts, None),
        ),
        ft.PopupMenuItem(
            content="Add account", icon=ft.Icons.ADD, on_click=lambda _: account_dialog(ctx, None)
        ),
    ]
    actions: list[ft.Control] = [
        ft.FilledButton(
            content="Monthly update",
            icon=ft.Icons.EDIT_CALENDAR,
            on_click=lambda _: monthly_update_dialog(ctx),
        ),
        ft.PopupMenuButton(items=more, icon=ft.Icons.MORE_VERT, tooltip="More actions"),
    ]
    header = ft.Row(
        [heading("Balance sheet"), ft.Row(actions, spacing=8)],
        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        width=TABLE_W,
    )
    if not dates:
        return [header, note("No snapshot yet: update a balance to create the first one.")]

    wanted = ctx.state.snapshot
    selected: date = wanted if wanted is not None and wanted in dates else dates[0]
    previous = next((d for d in dates if d < selected), None)
    current = {row.account_id: row for row in rows if row.snapshot_date == selected}
    before = {row.account_id: row.amount_minor for row in rows if row.snapshot_date == previous}
    sides = {a.id: a.side for a in accounts}

    def select(e: Any) -> None:
        ctx.state.snapshot = date.fromisoformat(e.control.value)
        ctx.render()

    picker = dropdown(
        "Snapshot", [(d.isoformat(), d.isoformat()) for d in dates], selected.isoformat(), 160
    )
    picker.on_select = select
    actions.insert(0, picker)
    more += [
        ft.PopupMenuItem(
            content="Hide archived accounts"
            if ctx.state.show_archived
            else "Show archived accounts",
            icon=ft.Icons.ARCHIVE_OUTLINED,
            on_click=lambda _: toggle_archived(),
        ),
        ft.PopupMenuItem(),  # a divider before the destructive action
        ft.PopupMenuItem(
            content="Delete this snapshot",
            icon=ft.Icons.DELETE_OUTLINE,
            on_click=lambda _: ctx.confirm(
                f"Delete the snapshot of {selected}?",
                "All balances recorded on this date are removed. A backup is made first.",
                lambda: ctx.change(
                    lambda r: r.delete_snapshot(selected),
                    lambda backup: f"Snapshot deleted. Backup: {backup.name}",
                ),
                "Delete",
            ),
        ),
    ]
    controls: list[ft.Control] = [header]

    totals = {
        side: sum(r.amount_minor for r in current.values() if r.side == side)
        for side in AccountSide
    }
    net = totals[AccountSide.ASSET] - totals[AccountSide.LIABILITY]
    detail = None
    if previous is not None:
        net_before = sum(_signed(sides[k], v) for k, v in before.items() if k in sides)
        change = net - net_before
        detail = ft.Text(
            f"{format_chf(change, signed=True)} since {previous}",
            size=12,
            color=RISE if change > 0 else FALL if change < 0 else TEXT_SECONDARY,
        )
    controls.append(
        ft.Row(
            [
                _tile(f"Net worth on {selected}", format_chf(net), detail, big=True),
                _tile("Assets", format_chf(totals[AccountSide.ASSET])),
                _tile("Liabilities", format_chf(totals[AccountSide.LIABILITY])),
            ],
            spacing=12,
            width=TABLE_W,
            vertical_alignment=ft.CrossAxisAlignment.START,
        )
    )
    # Accounts the app computes (positions, the plan's shares, real estate and its loan):
    # their value is pre-filled in the Monthly update, so they are not counted as to type.
    computed = ctx.read(suggested_balances)
    latest = selected == dates[0]
    by_hand = [r for k, r in current.items() if k not in computed]
    if previous is not None and by_hand:
        updated = sum(1 for r in by_hand if r.source != CARRIED)
        n_computed = len(current) - len(by_hand)
        controls.append(
            ft.Row(
                [
                    note(
                        f"{updated} of {len(by_hand)} accounts entered by hand updated since "
                        f"{previous}"
                        + (f" · {n_computed} computed by the app" if n_computed else "")
                    ),
                    ft.ProgressBar(
                        value=updated / len(by_hand),
                        color=BADGE_TEXT,
                        bgcolor=GROUP_BG,
                        bar_height=4,
                        expand=True,
                    ),
                ],
                spacing=12,
                width=TABLE_W,
            )
        )
    unvested = ctx.read(lambda r: unvested_shares(r, selected))
    if unvested is not None:
        controls.append(
            ft.Row(
                [
                    ft.Icon(ft.Icons.INFO_OUTLINE, size=14, color=TEXT_SECONDARY),
                    note(
                        "Contingent, not in net worth: unvested matching shares worth about "
                        f"{format_chf(unvested.net_minor)} after tax at the latest price; the "
                        f"first vest on {unvested.first_vest}. They count once vested."
                    ),
                ],
                spacing=6,
            )
        )

    def change_of(account: AccountRecord) -> int | None:
        entry = current.get(account.id)
        if entry is None or account.id not in before:
            return None
        return _signed(account.side, entry.amount_minor - before[account.id])

    shown = [a for a in accounts if a.active or a.id in current]
    for side, title in ((AccountSide.ASSET, "Assets"), (AccountSide.LIABILITY, "Liabilities")):
        controls.append(
            ft.Container(
                ft.Row(
                    [
                        ft.Text(title, width=NAME_W, size=16, weight=ft.FontWeight.W_600),
                        money_cell(format_chf(totals[side]), AMOUNT_W, bold=True),
                        ft.Container(
                            ft.Text("Change", size=12, color=TEXT_SECONDARY),
                            width=CHANGE_W,
                            alignment=ft.Alignment.CENTER_RIGHT,
                        ),
                    ],
                    spacing=8,
                ),
                padding=ft.Padding.only(left=8, top=16, bottom=4),
                border=ft.Border.only(bottom=ft.BorderSide(1, GRID)),
                width=TABLE_W,
            )
        )
        groups: dict[str, list[AccountRecord]] = {}
        for account in sorted(
            (a for a in shown if a.side == side), key=lambda a: (a.sort_order, a.name)
        ):
            groups.setdefault(account.group_name or "Other", []).append(account)
        for group, members in groups.items():
            group_total = sum(current[a.id].amount_minor for a in members if a.id in current)
            share = group_total / totals[side] if totals[side] else 0.0
            changes = [c for c in (change_of(a) for a in members) if c is not None]
            controls.append(
                ft.Container(
                    ft.Row(
                        [
                            ft.Row(
                                [
                                    ft.Text(group, weight=ft.FontWeight.W_600),
                                    ft.Container(
                                        width=max(SHARE_BAR_W * share, 2),
                                        height=4,
                                        bgcolor=SHARE_BAR,
                                        border_radius=2,
                                    ),
                                    ft.Text(f"{share:.0%}", size=11, color=TEXT_SECONDARY),
                                ],
                                spacing=8,
                                width=NAME_W,
                            ),
                            money_cell(format_chf(group_total), AMOUNT_W, bold=True),
                            _change_text(sum(changes) if changes else None),
                        ],
                        spacing=8,
                    ),
                    bgcolor=GROUP_BG,
                    border_radius=4,
                    padding=ft.Padding.symmetric(horizontal=8, vertical=6),
                    margin=ft.Margin.only(top=6),
                    width=TABLE_W,
                )
            )
            for account in members:
                controls.append(
                    _account_line(
                        ctx,
                        accounts,
                        account,
                        current.get(account.id),
                        change_of(account),
                        account.id in before,
                        computed.get(account.id),
                        latest,
                    )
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
                        ft.Text(account.name, width=NAME_W, color=TEXT_SECONDARY),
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
    change_minor: int | None,
    known_before: bool,
    computed: Suggestion | None = None,
    latest: bool = False,
) -> ft.Control:
    zero = entry is None or entry.amount_minor == 0
    name: list[ft.Control] = [
        ft.Text(account.name, size=13, color=TEXT_SECONDARY if zero else None, no_wrap=True)
    ]
    stale: ft.Control | None = None
    if not account.active:
        name.append(_badge("archived"))
    elif computed is not None:
        name.append(_badge("computed", computed))
        if latest and entry is not None and entry.amount_minor != computed.amount_minor:
            stale = ft.Text(
                f"now {format_chf(computed.amount_minor)}: saved at the next Monthly update",
                size=11,
                color=TEXT_SECONDARY,
            )
    elif entry is not None and entry.source == CARRIED and not zero:
        name.append(_badge("not updated"))
    elif entry is not None and not known_before:
        name.append(_badge("new"))
    return ft.Container(
        ft.Row(
            [
                ft.Column(
                    [ft.Row(name, spacing=6), *([stale] if stale else [])],
                    spacing=0,
                    width=NAME_W - 16,
                ),
                money_cell("–" if zero else format_chf(entry.amount_minor), AMOUNT_W, muted=zero),  # type: ignore[union-attr]
                _change_text(change_minor),
                ft.Row(
                    [
                        ft.IconButton(
                            icon=ft.Icons.EDIT_OUTLINED,
                            icon_size=16,
                            visual_density=ft.VisualDensity.COMPACT,
                            icon_color=TEXT_SECONDARY,
                            tooltip="Update balance",
                            on_click=lambda _: update_balance_dialog(ctx, accounts, account.id),
                        ),
                        ft.IconButton(
                            icon=ft.Icons.TUNE,
                            icon_size=16,
                            visual_density=ft.VisualDensity.COMPACT,
                            icon_color=TEXT_SECONDARY,
                            tooltip="Account settings",
                            on_click=lambda _: account_dialog(ctx, account),
                        ),
                    ],
                    spacing=0,
                    width=ACTIONS_W,
                    alignment=ft.MainAxisAlignment.END,
                ),
            ],
            spacing=8,
        ),
        padding=ft.Padding.only(left=24, right=8),
        border=ft.Border.only(bottom=ft.BorderSide(1, GRID)),
        width=TABLE_W,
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
        current = amount_text(balance)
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
