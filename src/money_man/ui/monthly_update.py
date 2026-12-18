"""Monthly update: every active account's balance in one form, on one date.

Each row shows the account's value in the previous snapshot. The field is pre-filled with the
balance already entered on that date, else with the value the app can compute (investment
positions, real estate, the employer shares in the plan). An empty field leaves the account
"not updated": it keeps its previous value.
"""

from dataclasses import dataclass
from datetime import date

import flet as ft

from ..data.repository import CARRIED, AccountRecord, EntryRow
from ..models.account import AccountSide
from ..models.money import amount_text
from ..services.forecast import record_forecast_run
from ..services.monthly_update import Suggestion, suggested_balances
from .forms import parse_amount, parse_date
from .overview import GRID, TEXT_SECONDARY
from .overview_model import format_chf
from .shell import AppContext, money_cell, note, subheading, text_field


@dataclass(frozen=True)
class UpdateLine:
    account: AccountRecord
    previous_minor: int | None  # value in the latest snapshot before the date
    entered_minor: int | None  # already entered on the date (not carried over)
    suggestion: Suggestion | None

    @property
    def prefill_minor(self) -> int | None:
        if self.entered_minor is not None:
            return self.entered_minor
        return self.suggestion.amount_minor if self.suggestion else None


def update_lines(
    accounts: list[AccountRecord],
    rows: list[EntryRow],
    suggestions: dict[str, Suggestion],
    day: date,
) -> list[UpdateLine]:
    """Active accounts, assets then liabilities, in balance-sheet order."""
    before = max((r.snapshot_date for r in rows if r.snapshot_date < day), default=None)
    previous = {r.account_id: r.amount_minor for r in rows if r.snapshot_date == before}
    entered = {
        r.account_id: r.amount_minor for r in rows if r.snapshot_date == day and r.source != CARRIED
    }
    active = [a for a in accounts if a.active]
    active.sort(key=lambda a: (a.side != AccountSide.ASSET, a.group_name, a.sort_order, a.name))
    return [
        UpdateLine(a, previous.get(a.id), entered.get(a.id), suggestions.get(a.id)) for a in active
    ]


def _amount_text(minor: int | None) -> str:
    return "" if minor is None else amount_text(minor)


def monthly_update_dialog(ctx: AppContext) -> None:
    def load(r) -> tuple[date, list[UpdateLine]]:
        day = r.month_snapshot_day(date.today())
        lines = update_lines(r.list_accounts(), r.entry_rows(), suggested_balances(r), day)
        return day, lines

    day, lines = ctx.read(load)
    if not lines:
        ctx.notify("Add an account first.", error=True)
        return
    date_field = text_field("Date", day.isoformat(), width=170, helper="YYYY-MM-DD")
    fields: dict[str, ft.TextField] = {}
    rows: list[ft.Control] = [
        ft.Row(
            [
                ft.Text("Account", width=250, size=12, color=TEXT_SECONDARY),
                money_cell("Previous", 120, muted=True),
                ft.Container(width=40),
                ft.Text("Balance (CHF)", width=150, size=12, color=TEXT_SECONDARY),
            ],
            spacing=8,
        )
    ]
    side = None
    for line in lines:
        account = line.account
        if account.side != side:
            side = account.side
            rows.append(ft.Divider(color=GRID))
            rows.append(subheading("Assets" if side == AccountSide.ASSET else "Liabilities"))
        field = text_field("", _amount_text(line.prefill_minor), width=150)
        field.data = account.id
        fields[account.id] = field
        copy = ft.IconButton(
            icon=ft.Icons.ARROW_FORWARD,
            tooltip="Same as before",
            disabled=line.previous_minor is None,
            on_click=lambda _, f=field, v=line.previous_minor: _fill(f, v),
        )
        if line.entered_minor is not None:
            hint = "already entered on this date"
        elif line.suggestion is not None:
            hint = "computed: " + line.suggestion.source
        else:
            hint = ""
        rows.append(
            ft.Row(
                [
                    ft.Text(account.name, width=250, size=13),
                    money_cell(
                        "-" if line.previous_minor is None else format_chf(line.previous_minor),
                        120,
                        muted=True,
                    ),
                    copy,
                    field,
                    ft.Text(hint, size=11, italic=True, color=TEXT_SECONDARY, expand=True),
                ],
                spacing=8,
            )
        )

    def save() -> bool:
        chosen = parse_date(date_field.value or "")
        updates: list[tuple[str, int]] = []
        for line in lines:
            text = (fields[line.account.id].value or "").strip()
            if not text:
                continue
            try:
                minor = parse_amount(text, allow_negative=False)
            except ValueError as error:
                raise ValueError(f"{line.account.name}: {error}") from None
            if chosen == day and minor == line.entered_minor:
                continue  # already on the balance sheet
            updates.append((line.account.id, minor))
        if not updates:
            raise ValueError("Nothing to save: enter at least one balance.")
        skipped = sum(1 for f in fields.values() if not (f.value or "").strip())

        def write(r) -> int:
            for account_id, minor in updates:
                r.set_balance(chosen, account_id, minor)
            record_forecast_run(r)  # the forecast from this balance sheet, kept for checking
            return len(updates)

        shown_before = ctx.state.snapshot
        ctx.state.snapshot = chosen
        message = f"{len(updates)} balance(s) saved on {chosen}." + (
            f" {skipped} account(s) left as before." if skipped else ""
        )
        if ctx.change(write, message) is None:
            ctx.state.snapshot = shown_before
            return False
        return True

    form = ctx.form(
        "Monthly update",
        [
            date_field,
            note(
                "Enter what each bank shows; liabilities as the positive amount owed. "
                "Pre-filled amounts are computed by the app (check them). An empty field "
                f"keeps the previous value, marked 'not updated'. The date {day} is this "
                "month's snapshot, or today if the month has none yet."
            ),
            ft.Column(rows, spacing=2, scroll=ft.ScrollMode.AUTO, height=520),
        ],
        save,
    )
    if isinstance(form.content, ft.Column):
        form.content.width = 860


def _fill(field: ft.TextField, minor: int | None) -> None:
    field.value = _amount_text(minor)
    field.update()
