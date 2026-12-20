"""Transfers between own accounts: never income, spending, or saving."""

from datetime import date
from typing import Any

import flet as ft

from .forms import parse_amount, parse_date
from .overview import GRID, TEXT_SECONDARY
from .overview_model import format_chf
from .shell import AppContext, dropdown, note, text_field, title_row
from .table_style import ROW_SPACING, header_row, line_row, text_cell


def transfers_page(ctx: AppContext) -> list[ft.Control]:
    accounts, transfers = ctx.read(lambda r: (r.list_accounts(), r.list_transfers()))
    names = {a.id: a.name for a in accounts}
    active = [(a.id, a.name) for a in accounts if a.active]
    controls: list[ft.Control] = [
        title_row("Transfers", []),
        note(
            "Money moved between your own accounts (to savings, to investments, a loan "
            "repayment...). Transfers cancel out: they never count as saving or spending, they "
            "only explain where a balance change came from."
        ),
    ]
    if len(active) < 2:
        controls.append(note("At least two active accounts are needed."))
        return controls

    date_field = text_field("Date", date.today().isoformat(), width=140)
    from_field = dropdown("From", active, active[0][0], 260)
    to_field = dropdown("To", active, active[1][0], 260)
    amount_field = text_field("Amount (CHF)", width=150)
    note_field = text_field("Note", width=220)

    def add(_: Any) -> None:
        try:
            day = parse_date(date_field.value or "")
            minor = parse_amount(amount_field.value or "", allow_negative=False)
        except ValueError as error:
            ctx.notify(str(error), error=True)
            return
        source, target = from_field.value or "", to_field.value or ""
        ctx.change(
            lambda r: r.add_transfer(day, source, target, minor, note_field.value or None),
            f"Transfer of {format_chf(minor)} recorded.",
        )

    controls.append(
        ft.Row(
            [
                date_field,
                from_field,
                ft.Icon(ft.Icons.ARROW_FORWARD, color=TEXT_SECONDARY),
                to_field,
                amount_field,
                note_field,
                ft.FilledButton(content="Add", icon=ft.Icons.ADD, on_click=add),
            ],
            wrap=True,
            spacing=8,
        )
    )
    controls.append(ft.Divider(color=GRID))
    if not transfers:
        controls.append(note("No transfers yet."))
        return controls
    widths = (90, 200, 16, 200, 120, 180, 40)
    width = sum(widths) + ROW_SPACING * len(widths) + 16
    controls.append(
        header_row(
            [
                text_cell("Date", 90, muted=True, size=12),
                text_cell("From", 200, muted=True, size=12),
                ft.Container(width=16),
                text_cell("To", 200, muted=True, size=12),
                text_cell("CHF", 120, muted=True, right=True, size=12),
                text_cell("Note", 180, muted=True, size=12),
            ],
            width,
        )
    )
    for transfer in reversed(transfers):
        controls.append(
            line_row(
                [
                    text_cell(f"{transfer.transfer_date:%d.%m.%Y}", 90),
                    text_cell(names.get(transfer.from_account_id, "?"), 200),
                    ft.Icon(ft.Icons.ARROW_FORWARD, size=16, color=TEXT_SECONDARY),
                    text_cell(names.get(transfer.to_account_id, "?"), 200),
                    text_cell(format_chf(transfer.amount_minor), 120, right=True),
                    text_cell(transfer.note or "", 180, muted=True, size=12),
                    ft.IconButton(
                        icon=ft.Icons.DELETE_OUTLINE,
                        icon_size=18,
                        tooltip="Delete",
                        on_click=lambda _, t=transfer: ctx.confirm(
                            "Delete this transfer?",
                            f"{t.transfer_date}: {format_chf(t.amount_minor)}. "
                            "A backup is made first.",
                            lambda: ctx.change(
                                lambda r: r.delete_transfer(t.id), "Transfer deleted."
                            ),
                            "Delete",
                        ),
                    ),
                ],
                width,
            )
        )
    return controls
