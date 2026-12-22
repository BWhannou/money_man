"""The Finance screen's Tax section (Phase 5d slice 6, docs/finance.md)."""

from itertools import groupby

import flet as ft

from ..engine.tax import TaxReturn, max_3a_minor
from ..models.money import to_minor
from ..services.tax import (
    DeclaredAccount,
    TaxView,
    save_tax_accounts,
    save_tax_return,
    tax_documents,
    tax_view,
)
from .freedom_view import WIDTH, chf, francs
from .overview import tile
from .shell import AppContext, note, other_action, subheading, text_field
from .table_style import group_row, header_row, line_row, text_cell
from .theme import FALL, OK, TEXT_SECONDARY

SAVING_COLUMNS = (290, 110, 130, 130, 120)
ACCOUNT_COLUMNS = (300, 110, 16, 130, 210)


def tiles(view: TaxView) -> ft.Control:
    last = view.last
    boxes: list[ft.Control] = []
    if last is not None and view.marginal is not None:
        share = last.tax_minor / last.income_minor * 100 if last.income_minor else 0
        boxes += [
            tile(
                "Tax on the next CHF 100",
                f"CHF {view.marginal * 100:.0f}",
                "canton, commune and federal",
                width=203,
            ),
            tile(
                f"Tax for {last.year}",
                chf(last.tax_minor),
                f"{share:.0f} % of taxable income",
                width=203,
            ),
        ]
    boxes.append(
        tile(
            f"Pillar 3a room, {view.year}",
            chf(view.room_3a_minor),
            f"{francs(view.paid_3a_minor)} planned of {francs(max_3a_minor(view.year))}",
            width=203,
        )
    )
    if view.wealth_tax_minor is not None:
        boxes.append(
            tile(
                "Wealth tax, a year",
                chf(view.wealth_tax_minor),
                "estimate, all accounts below",
                width=203,
            )
        )
    return ft.Row(boxes, spacing=12, wrap=True)


def savings_table(view: TaxView) -> list[ft.Control]:
    titles = (
        "What a deduction saves",
        "Paid in",
        f"Saved in {view.year}",
        f"Saved in {view.year + 1}",
        "Room left",
    )
    found: list[ft.Control] = [
        header_row(
            [
                text_cell(t, w, muted=True, size=12, right=i > 0)
                for i, (t, w) in enumerate(zip(titles, SAVING_COLUMNS, strict=True))
            ],
            WIDTH,
        )
    ]
    for x in view.savings:
        cells = (
            x.name,
            francs(x.paid_minor),
            francs(x.saved_minor),
            francs(x.next_year_minor),
            "–" if x.room_minor is None else francs(x.room_minor),
        )
        found.append(
            line_row(
                [
                    text_cell(t, w, right=i > 0)
                    for i, (t, w) in enumerate(zip(cells, SAVING_COLUMNS, strict=True))
                ],
                WIDTH,
            )
        )
    return found


def _status(account: DeclaredAccount, view: TaxView) -> tuple[str, str]:
    if account.new and view.last is not None:
        return f"New since {view.last.year}", TEXT_SECONDARY
    if account.declared is None:
        return "–", TEXT_SECONDARY
    return ("Yes", OK) if account.declared else ("No", FALL)


def _account_line(
    name: str, minor: int, status: str, colour: str | None, document: str, bold: bool = False
) -> ft.Control:
    widths = ACCOUNT_COLUMNS
    return line_row(
        [
            text_cell(name, widths[0], bold=bold),
            text_cell(francs(minor), widths[1], right=True, bold=bold),
            text_cell("", widths[2]),
            text_cell(status, widths[3], color=colour),
            text_cell(document, widths[4]),
        ],
        WIDTH,
    )


def accounts_table(view: TaxView) -> list[ft.Control]:
    widths = ACCOUNT_COLUMNS
    in_return = f"In the {view.last.year} return" if view.last else "In the last return"
    titles = (f"Accounts to declare for {view.year}", "CHF", "", in_return, "Document to use")
    found: list[ft.Control] = [
        header_row(
            [
                text_cell(t, w, muted=True, size=12, right=i == 1)
                for i, (t, w) in enumerate(zip(titles, widths, strict=True))
            ],
            WIDTH,
        )
    ]
    for group, members in groupby(view.accounts, key=lambda a: a.group):
        accounts = list(members)
        found.append(
            group_row(
                [
                    text_cell(group, widths[0], bold=True),
                    text_cell(
                        francs(sum(a.amount_minor for a in accounts)),
                        widths[1],
                        right=True,
                        bold=True,
                    ),
                ],
                WIDTH,
            )
        )
        for a in accounts:
            status, colour = _status(a, view)
            found.append(_account_line(a.name, a.amount_minor, status, colour, a.document))
    found.append(_account_line("Net to declare", view.net_minor, "", None, "", bold=True))
    found.append(
        _account_line("Not declared: pillar 2 and 3a", view.retirement_minor, "", None, "")
    )
    return found


def _amount(field: ft.TextField, name: str, required: bool = True) -> int | None:
    text = (field.value or "").strip().replace("'", "").replace("’", "").replace(" ", "")
    if not text:
        if required:
            raise ValueError(f"{name}: enter an amount.")
        return None
    minor = to_minor(text)
    if minor < 0:
        raise ValueError(f"{name}: enter an amount of 0 or more.")
    return minor


def return_form(ctx: AppContext, view: TaxView) -> None:
    last = view.last

    def shown(minor: int | None) -> str:
        return "" if minor is None else f"{minor / 100:.2f}".removesuffix(".00")

    def field(label: str, minor: int | None) -> ft.TextField:
        return text_field(label, shown(minor), 400)

    year = text_field("Tax year", str(last.year if last else view.year - 1), 400)
    income = field("Taxable income, canton (code 800)", last.income_minor if last else None)
    federal = field(
        "Taxable income, federal (code 800)", last.federal_income_minor if last else None
    )
    wealth = field("Taxable wealth (code 800)", last.wealth_minor if last else None)
    tax = field("Total tax, all three", last.tax_minor if last else None)
    withheld = field("Tax withheld from the salary", last.withheld_minor if last else None)
    commune = text_field("Commune's coefficient, %", f"{last.commune * 100:g}" if last else "", 400)
    buy_in = field(
        "Pension certificate: largest buy-in (optional)", last.buy_in_minor if last else None
    )
    final = ft.Checkbox(
        label="These are the final assessment's figures", value=bool(last and last.final)
    )

    def save() -> bool:
        try:
            typed_year = int((year.value or "").strip())
            coefficient = float((commune.value or "").replace("%", "").replace(",", ".").strip())
        except ValueError:
            raise ValueError("Enter the tax year and the commune's coefficient.") from None
        if not 2000 <= typed_year <= view.year:
            raise ValueError(f"Tax year: enter a year up to {view.year}.")
        if not 0 < coefficient <= 150:
            raise ValueError("Commune's coefficient: enter a percentage, e.g. 70.")
        new = TaxReturn(
            typed_year,
            _amount(income, "Taxable income, canton") or 0,
            _amount(federal, "Taxable income, federal") or 0,
            _amount(wealth, "Taxable wealth") or 0,
            _amount(tax, "Total tax") or 0,
            coefficient / 100,
            _amount(withheld, "Tax withheld", required=False) or 0,
            _amount(buy_in, "Largest buy-in", required=False),
            bool(final.value),
        )
        ctx.change(lambda r: save_tax_return(r, new), "Tax return saved.")
        return True

    ctx.form(
        "Tax return",
        [
            note("From the last return, or its final assessment once you have it."),
            *(year, income, federal, wealth, tax, withheld, commune, buy_in, final),
        ],
        save,
    )


def accounts_form(ctx: AppContext, view: TaxView) -> None:
    boxes = {
        a.account_id: (
            ft.Checkbox(value=bool(a.declared), disabled=a.new),
            text_field("Document", a.document, 250),
        )
        for a in view.accounts
    }

    def save() -> bool:
        declared = {i for i, (box, _) in boxes.items() if box.value}
        documents = {
            a.account_id: text
            for a in view.accounts
            if (text := (boxes[a.account_id][1].value or "").strip()) and text != a.document
        }
        kept = {**ctx.read(tax_documents), **documents}
        ctx.change(lambda r: save_tax_accounts(r, declared, kept), "Accounts saved.")
        return True

    year = view.last.year if view.last else "last"
    names = {a.account_id: a.name for a in view.accounts}
    dialog = ctx.form(
        "Accounts to declare",
        [
            note(f"Tick the accounts that were in the {year} return."),
            *(
                ft.Row([box, text_cell(names[i], 270), document])
                for i, (box, document) in boxes.items()
            ),
        ],
        save,
    )
    if isinstance(dialog.content, ft.Column):  # one row per account: wider, and it scrolls
        dialog.content.width = 600
        dialog.content.scroll = ft.ScrollMode.AUTO
        ctx.page.update()


def tax_section(ctx: AppContext) -> list[ft.Control]:
    view = ctx.read(lambda r: tax_view(r))
    if view is None:
        return [subheading("Tax"), note("It needs a balance sheet.")]
    last = view.last
    if last is None:
        source = "Enter the last return to see the rates"
    elif last.final:
        source = f"From the final {last.year} assessment"
    else:
        source = f"From the {last.year} return, not yet the final assessment"
    controls: list[ft.Control] = [
        ft.Row(
            [
                subheading("Tax"),
                ft.Text(source, size=12, color=TEXT_SECONDARY, expand=True),
                other_action("Accounts", ft.Icons.CHECKLIST, lambda _: accounts_form(ctx, view)),
                other_action("Tax return", ft.Icons.EDIT, lambda _: return_form(ctx, view)),
            ],
            width=WIDTH,
        ),
        tiles(view),
    ]
    if last is not None:
        controls += savings_table(view)
        text = (
            f"At the {last.year} return's income, single, in the canton of Vaud. Money paid in "
            "is locked, and taxed separately when withdrawn; it must arrive by 31 December to "
            "count for the year. The buy-ins are examples, not advice."
        )
        if last.withheld_minor:
            gap = last.tax_minor - last.withheld_minor
            text += (
                f" {last.year}: {francs(last.withheld_minor)} was already withheld from the "
                f"salary, so {francs(abs(gap))} {'was left to pay' if gap >= 0 else 'too much'}."
            )
        controls.append(note(text))
    controls += accounts_table(view)
    controls.append(
        note(
            f"Balances of {view.day:%d.%m.%Y}; the return needs those of 31 December. The wealth "
            "tax counts every account in full; shares still blocked are taxed on a bit less, and "
            "real estate abroad may be treated differently: ask the tax office."
        )
    )
    return controls
