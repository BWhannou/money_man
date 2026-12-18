"""Overview charts on the structure of the balance sheet (what is owned and owed, how it
changed, how liquid it is, what it is invested in, key ratios)."""

from decimal import Decimal

import flet as ft
import flet_charts as fc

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
    GroupAmount,
)
from ..models.account import AccountSide
from ..models.money import round_to_francs
from ..services.structure import FundCosts, StructureSummary
from .charts import (
    CATEGORY_COLORS,
    GRID,
    NEUTRAL,
    ORDINAL,
    SURFACE,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    legend,
    section,
    segmented_bar,
)
from .overview import tile
from .overview_model import format_chf, percent_ticks
from .table_style import dot, group_row, header_row, line_row, text_cell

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
    total = sum(g.amount_minor for g in summary.groups if g.side == AccountSide.ASSET)
    controls += section(
        f"What you own and what you owe on {latest.snapshot_date}",
        f"Each account group (as on the Balance sheet) as a share of total assets "
        f"({format_chf(total)}), then the debts down to net worth. Hover a bar for its amount.",
    )
    if total > 0:
        controls.append(legend([("Assets", UP, ""), ("Debts", DOWN, ""), ("Totals", NEUTRAL, "")]))
        controls.append(
            ft.Container(waterfall(summary.groups), padding=ft.Padding.only(right=16, top=8))
        )
    controls.append(_owned_table(summary))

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
    return format_chf(round_to_francs(minor))[:-3]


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


UP, DOWN = "#257de0", "#ec4647"  # a rise, a fall (the sign is also in the labels)


def waterfall(groups: list[GroupAmount]) -> ft.Control:
    """Assets climbing group by group to 100 % of total assets, then the debts coming down
    to net worth; heights and labels in % of total assets, amounts in the tooltips."""
    total = sum(g.amount_minor for g in groups if g.side == AccountSide.ASSET)
    steps: list[tuple[str, int, float, float, str]] = []  # label, amount, from, to, colour
    run = 0
    for side in (AccountSide.ASSET, AccountSide.LIABILITY):
        for g in (g for g in groups if g.side == side):
            change = g.amount_minor if side == AccountSide.ASSET else -g.amount_minor
            steps.append(
                (g.name, change, run / total, (run + change) / total, UP if change >= 0 else DOWN)
            )
            run += change
        name = "Assets" if side == AccountSide.ASSET else "Net worth"
        steps.append((name, run, 0.0, run / total, NEUTRAL))
    ticks = percent_ticks(min(min(a, b) for _, _, a, b, _ in steps), 1.0)
    low_tick, high_tick = ticks[0].value, ticks[-1].value
    step = (ticks[1].value - low_tick) if len(ticks) > 1 else None
    bars, labels = [], []
    label_w = (TABLE_W - 48) // len(steps) - 4  # each label within its bar's slot
    for index, (name, amount, start, end, color) in enumerate(steps):
        share = f"{amount / total * 100:.1f} %".replace("-", "−")
        bars.append(
            fc.BarChartGroup(
                x=index,
                rods=[
                    fc.BarChartRod(
                        from_y=min(start, end),
                        to_y=max(start, end),
                        width=32,
                        color=color,
                        border_radius=2,
                        tooltip=fc.BarChartRodTooltip(
                            text=f"{name}\n{format_chf(amount, signed=color != NEUTRAL)}  {share}",
                            text_style=ft.TextStyle(color=TEXT_PRIMARY, size=12),
                        ),
                    )
                ],
            )
        )
        labels.append(
            fc.ChartAxisLabel(
                value=index,
                label=ft.Column(
                    [
                        ft.Text(share, size=12, weight=ft.FontWeight.W_600, color=TEXT_PRIMARY),
                        ft.Text(
                            name,
                            size=10,
                            color=TEXT_SECONDARY,
                            text_align=ft.TextAlign.CENTER,
                            width=label_w,
                        ),
                    ],
                    spacing=0,
                    width=label_w,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )
        )
    return fc.BarChart(
        groups=bars,
        min_y=low_tick,
        max_y=high_tick,
        group_spacing=8,
        horizontal_grid_lines=fc.ChartGridLines(interval=step, color=GRID, width=1),
        left_axis=fc.ChartAxis(
            labels=[
                fc.ChartAxisLabel(
                    value=t.value, label=ft.Text(t.label, size=11, color=TEXT_SECONDARY)
                )
                for t in ticks
            ],
            label_size=48,
            label_spacing=step,
        ),
        bottom_axis=fc.ChartAxis(labels=labels, label_size=64),
        tooltip=fc.BarChartTooltip(
            bgcolor=SURFACE, border_radius=6, border_side=ft.BorderSide(1, GRID)
        ),
        interactive=True,
        height=320,
        width=TABLE_W,
    )
