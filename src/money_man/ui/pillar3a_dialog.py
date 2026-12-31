"""The yearly check of the pillar 3a: the UBS 3a accounts' transaction lists (PDF) against
the units the app estimated month by month (docs/pillar3a.md)."""

from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import flet as ft

from ..config import PILLAR_3A
from ..data.pillar3a_import import Pillar3aList, read_pillar3a_list
from ..models.money import amount_text
from ..services.sub_accounts import AccountCheck, ListCheck, check_lists
from .file_picker import import_files
from .shell import AppContext, dropdown, note, text_field

ACCOUNT_TYPES = ("retirement", "investment", "other")


async def pick_pillar3a_lists(ctx: AppContext) -> None:
    await import_files(
        ctx,
        "UBS 3a transaction lists (PDF)",
        ["pdf"],
        lambda paths: pillar3a_dialog(ctx, paths),
        True,
        start_in=PILLAR_3A,
    )


def parse_decimal(text: str, what: str) -> Decimal:
    try:
        return Decimal((text or "").replace("'", "").replace(" ", "").replace(",", "."))
    except InvalidOperation:
        raise ValueError(f"{text!r} is not a valid {what}.") from None


def _short(name: str) -> str:
    """The fund's name without "UBS (CH) ": its class letter, at the end, stays visible."""
    return name.removeprefix("UBS (CH) ")[-44:]


def _u(units: Decimal) -> str:
    return f"{units:,.3f}".replace(",", "'")


def format_list(check: ListCheck) -> str:
    listed = check.listed
    since = f"since {check.since:%d.%m.%Y}" if check.since else "whole list (first check)"
    lines = [
        f"UBS 3a ending {listed.sub_account}, list of {listed.created:%d.%m.%Y}, "
        f"cash CHF {amount_text(listed.cash_minor, grouped=True)}",
        f"  {since}: paid in CHF {amount_text(check.paid_in_minor, grouped=True)}, "
        f"fees CHF {amount_text(check.fees_minor, grouped=True)}, "
        f"distributions CHF {amount_text(check.distributions_minor, grouped=True)}",
    ]
    if check.purchases:
        lines.append("  Purchase month   estimated   bought      gap")
        for p in check.purchases:
            est = _u(p.estimated) if p.estimated is not None else "-"
            got = _u(p.bought) if p.bought is not None else "-"
            gap = f"{p.gap:+.3f}" if p.gap is not None else ""
            lines.append(f"  {p.month!s:<16} {est:>9}   {got:>9}   {gap:>7}")
    for f in check.funds:
        if f.instrument_id is None:
            continue
        lines.append(
            f"  {_short(f.name):<44} checked {_u(f.checked):>9}  + list {f.traded:+.3f}"
            f"  = {_u(f.implied):>9}  app {_u(f.app):>9}  gap {f.gap:+.3f}"
        )
    for f in check.unknown:
        lines.append(
            f"  Not in the app: {f.name} ({f.traded:+.3f} units in the list"
            + (")" if check.since else ", ignored at the first check)")
        )
    return "\n".join(lines)


def pillar3a_dialog(ctx: AppContext, paths: list[Path]) -> None:
    lists: list[Pillar3aList] = []
    problems: list[str] = []
    for path in paths:
        try:
            lists.append(read_pillar3a_list(path))
        except (OSError, ValueError) as error:
            problems.append(f"{path.name}: {error}")
    if not lists:
        ctx.notify("No 3a transaction list found: " + "; ".join(problems), error=True)
        return
    accounts = [
        a
        for a in ctx.read(lambda r: r.list_accounts())
        if a.active and a.account_type in ACCOUNT_TYPES
    ]
    kept = ctx.read(lambda r: r.sub_account_ids())
    default = next((a.id for a in accounts if a.id in kept), None) or next(
        (a.id for a in accounts if "3a" in a.name.lower()), accounts[0].id if accounts else None
    )
    if default is None:
        ctx.notify("No retirement or investment account to check.", error=True)
        return
    picker = dropdown("Account", [(a.id, a.name) for a in accounts], default)
    body = ft.Column(spacing=8)
    state: dict[str, Any] = {}

    def build(account_id: str) -> None:
        check: AccountCheck = ctx.read(lambda r: check_lists(r, account_id, lists))
        fields: list[tuple[str, str, ft.TextField]] = []
        cash: list[tuple[str, ft.TextField]] = []
        controls: list[ft.Control] = []
        for item in check.lists:
            controls.append(
                ft.Text(format_list(item), font_family="Consolas", size=11, selectable=True)
            )
            sub = item.listed.sub_account
            row: list[ft.Control] = []
            for f in item.funds:
                if f.instrument_id is None:
                    continue
                field = text_field(f"{sub}: {_short(f.name)}", f"{f.implied:.3f}", width=330)
                fields.append((sub, f.instrument_id, field))
                row.append(field)
            cash_field = text_field(
                f"{sub}: cash (CHF)", f"{Decimal(item.listed.cash_minor) / 100:.2f}", width=160
            )
            cash.append((sub, cash_field))
            controls.append(ft.Row([*row, cash_field], wrap=True, spacing=8))
        start, end = check.period
        paid = ", ".join(
            f"{year} CHF {amount_text(amount, grouped=True)}"
            for year, amount in sorted(check.money_in_by_year().items())
        )
        controls.append(
            note(
                f"For the Overview's year-on-year split, {start:%d.%m.%Y} to {end:%d.%m.%Y}: "
                f"money put in {paid or 'none'} (payments and transfers in, replacing the "
                "standing order's amounts); distributions and interest count as market."
            )
        )
        state.update(account_id=account_id, check=check, fields=fields, cash=cash)
        body.controls = controls

    build(default)

    def changed(_: Any) -> None:
        if picker.value:
            build(picker.value)
            ctx.page.update()

    picker.on_select = changed

    def save() -> bool:
        check: AccountCheck = state["check"]
        units = {
            (sub, instrument_id): parse_decimal(field.value or "", "number of units")
            for sub, instrument_id, field in state["fields"]
        }
        cash = {sub: parse_decimal(field.value or "", "amount") for sub, field in state["cash"]}
        checked_on = max(item.listed.created for item in check.lists)
        return (
            ctx.change(
                lambda r: r.save_sub_account_check(
                    state["account_id"],
                    units,
                    cash,
                    checked_on,
                    check.receiving,
                    check.flows,
                    check.period,
                    ", ".join(sorted(p.name for p in paths)),
                ),
                lambda backup: (
                    f"Pillar 3a checked on {checked_on:%d.%m.%Y}: its units are set, and grow "
                    "again each month from the standing order. Backup: "
                    f"{backup.split(chr(92))[-1]}"
                ),
            )
            is not None
        )

    form = ctx.form(
        "Check the pillar 3a",
        [
            note(
                "Once a year, in December: each UBS 3a account's transaction list (PDF). The "
                "units confirmed last time + what each list bought, sold and reinvested since "
                "= the units the list implies; the app's are its monthly estimates. Check "
                "them against UBS e-banking (a change of share class is not in the lists), "
                "correct them if needed, then save: they become the new starting point. A "
                "backup is made first."
            ),
            *([note("; ".join(problems))] if problems else []),
            picker,
            body,
        ],
        save,
    )
    if isinstance(form.content, ft.Column):
        form.content.width = 820
        form.content.scroll = ft.ScrollMode.AUTO
