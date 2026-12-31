"""The Finance screen's Next franc section (Phase 5d slice 7, docs/finance.md)."""

from decimal import Decimal, InvalidOperation

import flet as ft

from ..engine.next_franc import LoanConditions
from ..services.next_franc import (
    DEFAULT_MINOR,
    NextFrancView,
    next_franc_view,
    save_loan_conditions,
)
from .forms import parse_amount
from .freedom_view import WIDTH, chf, francs
from .overview import tile
from .shell import AppContext, note, other_action, subheading, text_field
from .table_style import header_row, line_row, text_cell
from .theme import FALL, GRID, TEXT_SECONDARY

AMOUNT_KEY = "next_franc_amount"
MOST_MINOR = 10_000_000_00
COLUMNS = (230, 90, 100, 90, 100, 190)


def money(currency: str, amount: Decimal) -> str:
    return f"{currency} {round(amount):,}".replace(",", "'")


def percent(rate: Decimal) -> str:
    return f"{rate * 100:.2f}".rstrip("0").rstrip(".") + " %"


def loan_tiles(view: NextFrancView) -> ft.Control | None:
    op = view.loan
    if op is None or op.loan is None or op.loan_status is None:
        return None
    currency, status, terms = op.loan.currency, op.loan_status, op.loan.terms
    boxes = [
        tile(
            "Left to repay",
            money(currency, status.balance),
            f"until {status.payoff_date:%B %Y}",
            width=203,
        ),
        tile("Rate", f"{terms.annual_rate * 100:.2f} %", "fixed to the end", width=203),
    ]
    known = view.conditions
    boxes.append(
        tile(
            "Free to repay, 12 months",
            money(currency, known.free) if known else "–",
            f"above: {percent(known.penalty)} at most" if known else "enter the conditions",
            width=203,
        )
    )
    if op.equity is not None:
        short = op.equity < 0
        boxes.append(
            tile(
                "If the holding were sold",
                money(currency, abs(op.equity)),
                "short of repaying the loan" if short else "left after the loan",
                width=203,
                border=FALL if short else GRID,
            )
        )
    return ft.Row(boxes, spacing=12, wrap=True)


def uses_table(view: NextFrancView) -> list[ft.Control]:
    year = view.end.year
    titles = (
        "",
        "Tax saved",
        "Pessimistic",
        "Baseline",
        "Optimistic",
        "      Locked until",
    )

    def two(first: str, second: str, width: int, left: int = 0) -> ft.Control:
        return ft.Container(
            ft.Column(
                [
                    ft.Text(first, size=13),
                    ft.Text(second, size=11, color=TEXT_SECONDARY),
                ],
                spacing=0,
                tight=True,
            ),
            width=width,
            padding=ft.Padding.only(left=left),
        )

    found: list[ft.Control] = [
        ft.Text(
            f"What {chf(view.amount_minor)} is worth at the end of {year}",
            size=12,
            color=TEXT_SECONDARY,
        ),
        header_row(
            [
                text_cell(t, w, muted=True, size=12, right=0 < i < 5)
                for i, (t, w) in enumerate(zip(titles, COLUMNS, strict=True))
            ],
            WIDTH,
        ),
    ]
    for use in view.uses:
        saved = "not known" if use.tax_saved_minor is None else francs(use.tax_saved_minor)
        values = [francs(v) for v in use.values_minor] if use.values_minor else ["–"] * 3
        found.append(
            line_row(
                [
                    two(use.name, use.detail, COLUMNS[0]),
                    *(
                        text_cell(t, w, right=True)
                        for t, w in zip([saved, *values], COLUMNS[1:5], strict=True)
                    ),
                    two(use.locked, use.freedom, COLUMNS[5], left=20),
                ],
                WIDTH,
            )
        )
    return found


def conditions_form(ctx: AppContext, view: NextFrancView) -> None:
    op = view.loan
    if op is None or op.loan is None:
        return
    account_id, currency, known = op.loan.account_id, op.loan.currency, view.conditions
    free = text_field(
        f"Repaid without a penalty in 12 months, {currency}", str(known.free) if known else "", 400
    )
    penalty = text_field(
        "Above it, penalty at most, % of the amount",
        percent(known.penalty).removesuffix(" %") if known else "",
        400,
    )

    def number(field: ft.TextField, name: str) -> Decimal:
        text = (field.value or "").replace("'", "").replace("’", "").replace(" ", "")
        try:
            value = Decimal(text.replace("%", "").replace(",", "."))
        except InvalidOperation:
            value = Decimal(-1)
        if not value.is_finite() or value < 0:
            raise ValueError(f"{name}: enter a number of 0 or more.")
        return value

    def save() -> bool:
        most = number(penalty, "Penalty")
        if most > 100:
            raise ValueError("Penalty: enter a percentage, e.g. 1.")
        new = LoanConditions(number(free, "Without a penalty"), most / 100)
        ctx.change(lambda r: save_loan_conditions(r, account_id, new), "Loan conditions saved.")
        return True

    ctx.form(
        "Loan conditions",
        [
            note(
                "Early repayment, from the loan contract. The amount, the rate and the dates are "
                "on the Real estate screen."
            ),
            free,
            penalty,
        ],
        save,
    )


def notes(view: NextFrancView) -> list[ft.Control]:
    found = []
    op = view.loan
    if view.repaid is not None and op is not None and op.loan is not None and view.months_sooner:
        currency = op.loan.currency
        found.append(
            f"Repaying {money(currency, view.repaid)} with the same monthly payment ends the loan "
            f"{view.months_sooner} month{'s' if view.months_sooner > 1 else ''} earlier and saves "
            f"{money(currency, view.interest_saved)} of interest in all. The value above supposes "
            "the same exchange rate, and leaves out any tax on the interest: if it is deductible, "
            "repaying is worth less."
        )
    found.append(
        "The rates are the Forecast scenarios'. The tax saved is this year's and is kept as cash, "
        "without interest; the tax on withdrawing a pension is not deducted. The loan's money "
        "cannot be taken back."
    )
    if view.freedom_moves:
        found.append(f"Brings the Freedom date closer: {', '.join(view.freedom_moves)}.")
    elif view.freedom_moves is not None:
        found.append("None of them changes the estimated Freedom date.")
    found.append("The app compares, you decide: the order is not a ranking.")
    return [note(text) for text in found]


def next_franc_section(ctx: AppContext) -> list[ft.Control]:
    amount = ctx.state.extra.get(AMOUNT_KEY, DEFAULT_MINOR)
    view = ctx.read(lambda r: next_franc_view(r, amount))
    if view is None:
        return [subheading("Next franc"), note("It needs a balance sheet.")]
    controls: list[ft.Control] = []
    boxes = loan_tiles(view)
    if boxes is not None:
        controls += [
            ft.Row(
                [
                    subheading("The loan"),
                    ft.Text(
                        "From the Real estate screen", size=12, color=TEXT_SECONDARY, expand=True
                    ),
                    other_action(
                        "Loan conditions", ft.Icons.EDIT, lambda _: conditions_form(ctx, view)
                    ),
                ],
                width=WIDTH,
            ),
            boxes,
            ft.Container(height=6),
        ]

    field = text_field("Amount, CHF", francs(amount), 130)

    def compare(_: object) -> None:
        try:
            minor = parse_amount(field.value or "")
        except ValueError:
            minor = 0
        if not 0 < minor <= MOST_MINOR:
            ctx.notify("Amount: enter a number above 0.")
            return
        ctx.state.extra[AMOUNT_KEY] = minor
        ctx.render()

    field.on_submit = compare
    controls.append(
        ft.Row(
            [
                subheading("Uses of the same amount"),
                ft.Container(expand=True),
                field,
                other_action("Compare", ft.Icons.COMPARE_ARROWS, compare),
            ],
            width=WIDTH,
        )
    )
    return [*controls, *uses_table(view), *notes(view)]
