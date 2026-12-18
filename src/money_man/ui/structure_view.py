"""Overview charts on the structure of the balance sheet (what is owned and owed, how it
changed, how liquid it is, what it is invested in, key ratios)."""

from decimal import Decimal

import flet as ft

from ..engine.structure import (
    ASSET_CATEGORIES,
    BONDS,
    CASH,
    LABELS,
    LIABILITY_CATEGORIES,
    OTHER,
    PENSION,
    REAL_ESTATE,
    STOCKS,
    AllocationLine,
)
from ..services.structure import FundCosts, StructureSummary
from .charts import (
    CATEGORY_COLORS,
    GRID,
    NEUTRAL,
    ORDINAL,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    section,
    segmented_bar,
    stack,
    stacked_bar_chart,
)
from .overview import tile
from .overview_model import format_chf
from .table_style import dot, group_row, header_row, line_row, text_cell

_ORDER = [key for key, _ in ASSET_CATEGORIES] + [key for key, _ in LIABILITY_CATEGORIES]
_LIABILITIES = {key for key, _ in LIABILITY_CATEGORIES}

# Tables of the Overview: a label column, then amounts.
LABEL_W, AMOUNT_W, SHARE_W, BAR_W = 330, 130, 80, 240
TABLE_W = LABEL_W + 2 * AMOUNT_W + SHARE_W + 3 * 8 + 16
INDENT = 22
FAMILY_COLORS = {
    STOCKS: CATEGORY_COLORS["investment"],
    REAL_ESTATE: CATEGORY_COLORS["real_estate"],
    PENSION: CATEGORY_COLORS["retirement"],
    CASH: CATEGORY_COLORS["cash"],
    BONDS: CATEGORY_COLORS["savings"],
    OTHER: NEUTRAL,
}
LINE_OPACITY = 0.5  # a family's lines: its colour, lighter


def _pct(value: Decimal | None, places: int = 1) -> str:
    return "-" if value is None else f"{value * 100:.{places}f} %"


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
                _bar_row("Assets", segmented_bar(assets, scale, width=TABLE_W - 150)),
                _bar_row("Debts + net worth", segmented_bar(claims, scale, width=TABLE_W - 150)),
            ],
            spacing=8,
        )
    )
    controls.append(_owned_table(summary))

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
        "Assets in the order you could reach them; debts are not deducted, except the card "
        "bills under Available now.",
    )
    controls += _liquidity(summary)

    # 5. Allocation ------------------------------------------------------------------------
    controls.append(ft.Divider(color=GRID))
    mixes = (
        " Mixed funds are split by their factsheet ("
        + ", ".join(f"{d:%d.%m.%Y}" for d in summary.mixes_as_of)
        + ")."
        if summary.mixes_as_of
        else ""
    )
    controls += section(
        "What your assets are invested in",
        "Investment and pension accounts with units are split by the asset class of their "
        "positions; the pension accounts whose holdings are not known are shown whole." + mixes,
    )
    controls.append(_allocation_tiles(summary))
    controls.append(_allocation(summary.allocation))
    if summary.costs.accounts:
        controls += section(
            "What the funds cost",
            "Each fund's ongoing costs (TER, from its factsheet) on today's value, over a "
            "year. They are taken from the fund's value, not charged to an account.",
        )
        controls.append(_costs_table(summary.costs))
    return controls


def _allocation_tiles(summary: StructureSummary) -> ft.Control:
    costs = summary.costs
    assets = sum(line.amount_minor for line in summary.allocation)
    unknown = sum(line.amount_minor for line in summary.allocation if line.family == PENSION)
    largest = costs.accounts[0] if costs.accounts else None
    return ft.Row(
        [
            tile(
                "Fund costs",
                f"≈ {_francs(costs.yearly_minor)} a year" if costs.accounts else "-",
                f"{_pct(costs.ratio, 2)} of {_francs(costs.value_minor)} in funds"
                if costs.accounts
                else "no positions",
            ),
            tile(
                "Largest cost",
                largest.name if largest else "-",
                f"≈ {_francs(largest.yearly_minor)} a year, {_pct(largest.ratio, 2)}"
                if largest
                else "",
            ),
            tile(
                "Itemised",
                f"{_pct(Decimal(assets - unknown) / assets) if assets else '-'} of assets",
                f"{_francs(unknown)} in pension, mix not known",
            ),
        ],
        wrap=True,
        spacing=12,
    )


def _francs(minor: int) -> str:
    """CHF 1'234 (rounded to the franc)."""
    return format_chf(round(minor / 100) * 100)[:-3]


def _costs_table(costs: FundCosts) -> ft.Control:
    name_w, value_w, pct_w, year_w = 260, AMOUNT_W, SHARE_W + 20, AMOUNT_W
    width = name_w + value_w + pct_w + year_w + 3 * 8 + 16
    rows: list[ft.Control] = [
        header_row(
            [
                text_cell("Account", name_w, muted=True, size=12),
                text_cell("Value", value_w, muted=True, right=True, size=12),
                text_cell("Ongoing costs", pct_w, muted=True, right=True, size=12),
                text_cell("Cost a year (CHF)", year_w, muted=True, right=True, size=12),
            ],
            width,
        )
    ]
    for a in costs.accounts:
        rows.append(
            line_row(
                [
                    text_cell(a.name, name_w),
                    text_cell(_francs(a.value_minor), value_w, right=True),
                    text_cell(_pct(a.ratio, 2), pct_w, right=True, muted=True),
                    text_cell(_francs(a.yearly_minor), year_w, right=True),
                ],
                width,
            )
        )
    rows.append(
        group_row(
            [
                text_cell("Total", name_w, bold=True),
                text_cell(_francs(costs.value_minor), value_w, right=True, bold=True),
                text_cell(_pct(costs.ratio, 2), pct_w, right=True),
                text_cell(_francs(costs.yearly_minor), year_w, right=True, bold=True),
            ],
            width,
        )
    )
    if costs.unknown:
        rows.append(
            ft.Text(
                "Without a cost (counted as 0): " + ", ".join(costs.unknown),
                size=12,
                color=ft.Colors.ON_SURFACE_VARIANT,
            )
        )
    return ft.Column(rows, spacing=0)


def _label(
    text: str,
    detail: str = "",
    color: str | None = None,
    indent: int = 0,
    width: int = LABEL_W,
) -> ft.Control:
    """A label cell: a colour dot, the label and, under it, its detail in small grey."""
    words: list[ft.Control] = [ft.Text(text, size=13, no_wrap=True)]
    if detail:
        words.append(ft.Text(detail, size=11, color=TEXT_SECONDARY, no_wrap=True))
    parts: list[ft.Control] = [dot(color)] if color else [ft.Container(width=9)]
    parts.append(ft.Column(words, spacing=0, tight=True))
    return ft.Container(
        ft.Row(parts, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        width=width - indent,
    )


def _bar(amount: int, largest: int, color: str) -> ft.Control:
    """A bar as long as ``amount`` against ``largest``, left-aligned in its column."""
    length = round(BAR_W * amount / largest) if largest > 0 and amount > 0 else 0
    return ft.Container(
        ft.Container(
            width=max(length, 2 if amount > 0 else 0),
            height=12,
            bgcolor=color,
            border_radius=ft.BorderRadius.only(top_right=3, bottom_right=3),
        ),
        width=BAR_W,
        alignment=ft.Alignment.CENTER_LEFT,  # else the bar fills the column
    )


def _share(amount: int, total: int) -> str:
    return f"{amount / total * 100:.1f} %" if total else "-"


def _liquidity(summary: StructureSummary) -> list[ft.Control]:
    latest = summary.latest
    total = latest.assets_minor
    width = TABLE_W
    shown = [b for b in summary.buckets if b.amount_minor > 0 or b.key == "now"]
    colors = {b.key: ORDINAL[i] for i, b in enumerate(summary.buckets)}
    strip = segmented_bar(
        [(b.label, b.amount_minor, colors[b.key]) for b in shown], total, width=width, height=16
    )
    rows: list[ft.Control] = [
        ft.Container(strip, margin=ft.Margin.only(bottom=6)),
        header_row(
            [
                text_cell("", LABEL_W),
                text_cell("Amount", AMOUNT_W, muted=True, right=True, size=12),
                text_cell("Usable by then", AMOUNT_W, muted=True, right=True, size=12),
                text_cell("of assets", SHARE_W, muted=True, right=True, size=12),
            ],
            width,
        ),
    ]
    reached = 0

    def row(label: ft.Control, amount: int, indent: int = 0) -> ft.Control:
        nonlocal reached
        reached += amount
        return line_row(
            [
                label,
                text_cell(format_chf(amount), AMOUNT_W, right=True),
                text_cell(format_chf(reached), AMOUNT_W, right=True, bold=True),
                text_cell(_share(reached, total), SHARE_W, right=True, muted=True),
            ],
            width,
            indent=indent,
        )

    for b in shown:
        color = colors[b.key]
        if b.parts:  # restricted shares: one line per release date
            for i, (when, value) in enumerate(b.parts):
                released = when.replace("until ", "released ")
                if i == 0:
                    label = _label(f"Employer shares, {released}", b.detail, color)
                    rows.append(row(label, value))
                else:
                    rows.append(row(_label(released, indent=INDENT), value, INDENT))
            continue
        rows.append(row(_label(b.label, b.detail, color), b.amount_minor))
        cards = latest.liabilities.get("credit_card", 0)
        if b.key == "now" and cards:
            rows.append(
                line_row(
                    [
                        _label(f"after card bills ({format_chf(cards)})", indent=INDENT),
                        text_cell(
                            format_chf(b.amount_minor - cards), AMOUNT_W, right=True, muted=True
                        ),
                    ],
                    width,
                    indent=INDENT,
                )
            )
    return [ft.Column(rows, spacing=0)]


def _allocation(lines: list[AllocationLine]) -> ft.Control:
    total = sum(line.amount_minor for line in lines)
    width = LABEL_W + BAR_W + AMOUNT_W + SHARE_W + 3 * 8 + 16
    families: dict[str, list[AllocationLine]] = {}
    for line in lines:  # largest first already
        families.setdefault(line.family, []).append(line)
    order = sorted(families, key=lambda f: -sum(x.amount_minor for x in families[f]))
    largest = max((sum(x.amount_minor for x in families[f]) for f in order), default=0)
    rows: list[ft.Control] = [
        header_row(
            [
                text_cell("", LABEL_W + BAR_W + 8),
                text_cell("CHF", AMOUNT_W, muted=True, right=True, size=12),
                text_cell("of assets", SHARE_W, muted=True, right=True, size=12),
            ],
            width,
        )
    ]
    for family in order:
        members = families[family]
        amount = sum(x.amount_minor for x in members)
        color = FAMILY_COLORS.get(family, NEUTRAL)
        alone = len(members) == 1 and members[0].label == family
        rows.append(
            group_row(
                [
                    _label(family, members[0].detail if alone else "", color),
                    _bar(amount, largest, color),
                    text_cell(format_chf(amount), AMOUNT_W, right=True, bold=True),
                    text_cell(_share(amount, total), SHARE_W, right=True),
                ],
                width,
            )
        )
        if alone:
            continue
        for line in members:
            # Employer shares keep their own colour: the concentration stays visible.
            own = CATEGORY_COLORS["employee_equity"] if line.label == "Employer shares" else None
            rows.append(
                line_row(
                    [
                        _label(line.label, _detail(line), indent=INDENT),
                        _bar(
                            line.amount_minor,
                            largest,
                            own or ft.Colors.with_opacity(LINE_OPACITY, color),
                        ),
                        text_cell(format_chf(line.amount_minor), AMOUNT_W, right=True),
                        text_cell(
                            _share(line.amount_minor, total), SHARE_W, right=True, muted=True
                        ),
                    ],
                    width,
                    indent=INDENT,
                )
            )
    return ft.Column(rows, spacing=0)


def _detail(line: AllocationLine) -> str:
    """A line's detail; the part held in pension accounts is told, so it stays visible."""
    if not line.pension_minor:
        return line.detail
    if line.pension_minor >= line.amount_minor:
        return "in pension accounts"
    return f"{_francs(line.pension_minor)} in pension accounts"


def _owned_table(summary: StructureSummary) -> ft.Control:
    """What is owned and owed, by category, with each one's share of the assets."""
    latest = summary.latest
    total = latest.assets_minor
    width = TABLE_W
    label_w = TABLE_W - AMOUNT_W - SHARE_W - 2 * 8 - 16
    rows: list[ft.Control] = [
        header_row(
            [
                text_cell("", label_w),
                text_cell("CHF", AMOUNT_W, muted=True, right=True, size=12),
                text_cell("of assets", SHARE_W, muted=True, right=True, size=12),
            ],
            width,
        )
    ]

    def group(label: str, amount: int, color: str | None = None) -> None:
        rows.append(
            group_row(
                [
                    _label(label, color=color, width=label_w),
                    text_cell(format_chf(amount), AMOUNT_W, right=True, bold=True),
                    text_cell(_share(amount, total), SHARE_W, right=True),
                ],
                width,
            )
        )

    def lines(categories, amounts: dict[str, int]) -> None:
        for key, _ in categories:
            amount = amounts.get(key, 0)
            if amount > 0:
                rows.append(
                    line_row(
                        [
                            _label(
                                LABELS[key],
                                color=CATEGORY_COLORS[key],
                                indent=INDENT,
                                width=label_w,
                            ),
                            text_cell(format_chf(amount), AMOUNT_W, right=True),
                            text_cell(_share(amount, total), SHARE_W, right=True, muted=True),
                        ],
                        width,
                        indent=INDENT,
                    )
                )

    group("Assets", total)
    lines(ASSET_CATEGORIES, latest.assets)
    group("Debts", latest.liabilities_minor)
    lines(LIABILITY_CATEGORIES, latest.liabilities)
    group("Net worth", latest.net_worth_minor, NEUTRAL)
    return ft.Column(rows, spacing=0)


def _bar_row(label: str, bar: ft.Control) -> ft.Control:
    return ft.Row(
        [ft.Text(label, size=13, color=TEXT_PRIMARY, width=140), bar],
        spacing=10,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )


def _year_table(summary: StructureSummary, keys: list[str]) -> ft.Control:
    year_w, net_w, cell_w = 52, 108, 94
    width = year_w + net_w + cell_w * len(keys) + 8 * (len(keys) + 1) + 16
    rows: list[ft.Control] = [
        header_row(
            [text_cell("Year", year_w, muted=True, size=12)]
            + [text_cell("Net worth", net_w, muted=True, right=True, size=12)]
            + [text_cell(LABELS[k], cell_w, muted=True, right=True, size=12) for k in keys],
            width,
        )
    ]
    for y in summary.years:
        rows.append(
            line_row(
                [text_cell(f"{y.year}*" if y.partial else str(y.year), year_w, size=12)]
                + [
                    text_cell(
                        format_chf(y.net_minor, signed=True), net_w, bold=True, right=True, size=12
                    )
                ]
                + [
                    text_cell(
                        format_chf(y.changes[k], signed=True) if y.changes.get(k) else "-",
                        cell_w,
                        right=True,
                        size=12,
                        muted=not y.changes.get(k),
                    )
                    for k in keys
                ],
                width,
            )
        )
    return ft.Column(rows, spacing=0)
