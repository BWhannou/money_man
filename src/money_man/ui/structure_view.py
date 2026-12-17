"""Overview charts on the structure of the balance sheet (what is owned and owed, how it
changed, how liquid it is, what it is invested in, key ratios)."""

from decimal import Decimal

import flet as ft

from ..engine.structure import ASSET_CATEGORIES, LABELS, LIABILITY_CATEGORIES
from ..services import StructureSummary
from .charts import (
    CATEGORY_COLORS,
    GRID,
    MAGNITUDE,
    NEUTRAL,
    ORDINAL,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    hbars,
    legend,
    section,
    segmented_bar,
    stack,
    stacked_bar_chart,
)
from .overview import tile
from .overview_model import format_chf

_ORDER = [key for key, _ in ASSET_CATEGORIES] + [key for key, _ in LIABILITY_CATEGORIES]
_LIABILITIES = {key for key, _ in LIABILITY_CATEGORIES}


def _pct(value: Decimal | None) -> str:
    return "-" if value is None else f"{value * 100:.1f} %"


def ratio_tiles(summary: StructureSummary) -> ft.Control:
    r = summary.ratios
    latest = summary.latest
    months = f"{r.liquid_months} months" if r.liquid_months is not None else "-"
    return (
        ft.Row(
            [
                tile("Debt to assets", _pct(r.debt_to_assets), "liabilities / assets"),
                tile(
                    "Loan to value",
                    _pct(r.loan_to_value),
                    "loans / real estate" if r.loan_to_value is not None else "no loan",
                ),
                tile(
                    "Cash reserve",
                    months,
                    f"of outflows ({format_chf(r.monthly_outflows_minor)} a month)"
                    if r.monthly_outflows_minor
                    else "no cash projection yet",
                ),
                tile("Employer shares", _pct(r.employer_share), "of net worth"),
                tile(
                    "Liquid assets",
                    _pct(r.liquid_share),
                    f"of assets: {format_chf(_liquid(summary))}",
                ),
            ],
            wrap=True,
            spacing=12,
        )
        if latest
        else ft.Row()
    )


def _liquid(summary: StructureSummary) -> int:
    return sum(b.amount_minor for b in summary.buckets if b.key in ("now", "days"))


def structure_view(summary: StructureSummary) -> list[ft.Control]:
    latest = summary.latest
    controls: list[ft.Control] = [ft.Divider(color=GRID)]
    controls += section("Key ratios")
    controls.append(ratio_tiles(summary))

    # 1. What is owned and what is owed --------------------------------------------------
    controls.append(ft.Divider(color=GRID))
    controls += section(
        f"What you own and what you owe on {latest.snapshot_date}",
        "Top: assets by category. Bottom: the same total, split into debts and net worth.",
    )
    assets = [(LABELS[k], latest.assets.get(k, 0), CATEGORY_COLORS[k]) for k, _ in ASSET_CATEGORIES]
    claims = [
        (LABELS[k], latest.liabilities.get(k, 0), CATEGORY_COLORS[k])
        for k, _ in LIABILITY_CATEGORIES
    ] + [("Net worth", max(latest.net_worth_minor, 0), NEUTRAL)]
    scale = max(latest.assets_minor, latest.liabilities_minor, 1)
    controls.append(
        ft.Column(
            [
                _bar_row("Assets", latest.assets_minor, segmented_bar(assets, scale)),
                _bar_row(
                    "Debts + net worth",
                    latest.liabilities_minor + max(latest.net_worth_minor, 0),
                    segmented_bar(claims, scale),
                ),
            ],
            spacing=8,
        )
    )
    total = latest.assets_minor or 1
    controls.append(
        legend(
            [
                (label, color, f"{format_chf(amount)} ({amount / total:.0%})")
                for label, amount, color in assets + claims
                if amount > 0
            ]
        )
    )

    # 3. Change per year by category -------------------------------------------------------
    if summary.years:
        controls.append(ft.Divider(color=GRID))
        controls += section(
            "Where the change in net worth came from, per year",
            "Each category's effect on net worth: a debt that shrinks adds to it. This mixes "
            "saving and market movements; separating them needs the valuation models of "
            "Phase 5.",
        )
        year_columns = []
        year_labels: dict[int, str] = {}
        year_keys = [k for k in _ORDER if any(y.changes.get(k) for y in summary.years)]
        for index, y in enumerate(summary.years):
            label = f"{y.year}*" if y.partial else str(y.year)
            year_labels[index] = label
            values = [(k, y.changes.get(k, 0) / 100, CATEGORY_COLORS[k]) for k in year_keys]
            tooltip = "\n".join(
                [f"{label}: {format_chf(y.net_minor, signed=True)}"]
                + [
                    f"{LABELS[k]} {format_chf(y.changes[k], signed=True)}"
                    for k in year_keys
                    if y.changes.get(k)
                ]
            )
            year_columns.append((label, stack(values), tooltip))
        low = min(sum(min(v, 0) for v in y.changes.values()) for y in summary.years) / 100
        high = max(sum(max(v, 0) for v in y.changes.values()) for y in summary.years) / 100
        controls.append(
            ft.Container(
                stacked_bar_chart(year_columns, low, high, year_labels, bar_width=36, height=260),
                padding=ft.Padding.only(right=16, top=8),
            )
        )
        controls.append(_year_table(summary, year_keys))
        if any(y.partial for y in summary.years):
            first = summary.years[0]
            controls.append(
                ft.Text(
                    f"* {first.year} starts at the first snapshot ({first.start}).",
                    size=12,
                    color=TEXT_SECONDARY,
                )
            )

    # 4. Liquidity -------------------------------------------------------------------------
    controls.append(ft.Divider(color=GRID))
    controls += section(
        "How soon could you use it?",
        "Assets by liquidity, from available today to illiquid. Debts are not deducted.",
    )
    controls.append(
        hbars(
            [
                (
                    b.label,
                    b.amount_minor,
                    ORDINAL[i],
                    b.detail
                    + (
                        ": " + ", ".join(f"{format_chf(v)} {when}" for when, v in b.parts)
                        if b.parts
                        else ""
                    ),
                )
                for i, b in enumerate(summary.buckets)
            ]
        )
    )
    short = latest.liabilities.get("credit_card", 0)
    if short:
        controls.append(
            ft.Text(
                f"Credit cards due: {format_chf(short)}, against "
                f"{format_chf(summary.buckets[0].amount_minor)} available now.",
                size=12,
                color=TEXT_SECONDARY,
            )
        )

    # 5. Allocation ------------------------------------------------------------------------
    controls.append(ft.Divider(color=GRID))
    controls += section(
        "What your assets are invested in",
        "Investment accounts are split by the asset class of their positions; pension funds "
        "are shown whole (their mix is not known).",
    )
    controls.append(
        hbars([(a.label, a.amount_minor, MAGNITUDE, a.detail) for a in summary.allocation])
    )
    return controls


def _bar_row(label: str, amount: int, bar: ft.Control) -> ft.Control:
    return ft.Row(
        [
            ft.Text(label, size=13, color=TEXT_PRIMARY, width=140),
            bar,
            ft.Text(format_chf(amount), size=13, color=TEXT_SECONDARY),
        ],
        spacing=10,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )


def _year_table(summary: StructureSummary, keys: list[str]) -> ft.Control:
    def cell(text: str, width: int, bold: bool = False) -> ft.Control:
        return ft.Container(
            ft.Text(
                text,
                size=12,
                color=TEXT_PRIMARY,
                weight=ft.FontWeight.W_600 if bold else None,
                text_align=ft.TextAlign.RIGHT,
            ),
            width=width,
            alignment=ft.Alignment.CENTER_RIGHT,
        )

    header = ft.Row(
        [ft.Text("Year", size=12, weight=ft.FontWeight.W_600, width=60)]
        + [cell("Net worth", 120, True)]
        + [cell(LABELS[k], 112, True) for k in keys],
        spacing=4,
    )
    rows: list[ft.Control] = [header]
    for y in summary.years:
        rows.append(
            ft.Row(
                [ft.Text(f"{y.year}*" if y.partial else str(y.year), size=12, width=60)]
                + [cell(format_chf(y.net_minor, signed=True), 120, True)]
                + [
                    cell(format_chf(y.changes[k], signed=True) if y.changes.get(k) else "-", 112)
                    for k in keys
                ],
                spacing=4,
            )
        )
    return ft.Column(rows, spacing=4)
