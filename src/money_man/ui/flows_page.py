"""Estimated flows: what entered or left your accounts, inferred from balance changes."""

from datetime import date
from typing import Any

import flet as ft

from ..engine.cash_flow import summarize_periods
from ..services.flows import compute_flows
from .overview import GRID, TEXT_SECONDARY
from .overview_model import format_chf
from .shell import AppContext, dropdown, heading, money_cell, note, subheading


def flows_page(ctx: AppContext) -> list[ft.Control]:
    flows = ctx.read(compute_flows)
    periods = summarize_periods(flows)
    controls: list[ft.Control] = [
        heading("Estimated flows"),
        note(
            "Estimates from balance changes, net of transfers; not confirmed transactions. "
            "Market-dependent accounts (investments, pension, property, employer shares) also "
            "move with the market until valuation models exist, so their part is shown "
            "separately as low confidence. Where imported statements cover the whole "
            "period, the part explained by transactions is shown next to the estimate."
        ),
    ]
    if not periods:
        controls.append(note("At least two snapshots are needed."))
        return controls

    ends = [p.to_date for p in reversed(periods)]
    wanted = ctx.state.period_end
    chosen: date = wanted if wanted is not None and wanted in ends else ends[0]
    period = next(p for p in periods if p.to_date == chosen)

    def select(e: Any) -> None:
        ctx.state.period_end = date.fromisoformat(e.control.value)
        ctx.render()

    picker = dropdown(
        "Period",
        [(p.to_date.isoformat(), f"{p.from_date} to {p.to_date}") for p in reversed(periods)],
        chosen.isoformat(),
        300,
    )
    picker.on_select = select
    controls.append(picker)

    shown = [f for f in flows if f.to_date == chosen]
    has_exact = any(f.exact_flow_minor is not None for f in shown)
    header = ft.Row(
        [
            ft.Text("Account", width=300, weight=ft.FontWeight.W_600),
            money_cell("Balance change", 140, bold=True),
            money_cell("Transfers", 130, bold=True),
            money_cell("Estimated flow", 140, bold=True),
            ft.Text("Confidence", width=90, weight=ft.FontWeight.W_600),
            *(
                [
                    money_cell("From transactions", 150, bold=True),
                    money_cell("Unexplained", 120, bold=True),
                ]
                if has_exact
                else []
            ),
        ]
    )
    controls.append(header)
    for flow in sorted(shown, key=lambda f: -abs(f.external_flow_minor)):
        controls.append(
            ft.Row(
                [
                    ft.Text(flow.account_name, width=300, size=13),
                    money_cell(format_chf(flow.balance_change_minor, signed=True), 140),
                    money_cell(
                        format_chf(flow.transfer_net_minor, signed=True)
                        if flow.transfer_net_minor
                        else "",
                        130,
                        muted=True,
                    ),
                    money_cell(format_chf(flow.external_flow_minor, signed=True), 140),
                    ft.Text(flow.confidence, width=90, size=12, color=TEXT_SECONDARY),
                    *(
                        [
                            money_cell(
                                format_chf(flow.exact_flow_minor, signed=True)
                                if flow.exact_flow_minor is not None
                                else "",
                                150,
                            ),
                            money_cell(
                                format_chf(flow.unexplained_minor, signed=True)
                                if flow.unexplained_minor is not None
                                else "",
                                120,
                                muted=True,
                            ),
                        ]
                        if has_exact
                        else []
                    ),
                ]
            )
        )
    controls.append(
        ft.Row(
            [
                ft.Text("Estimated saving", width=300, weight=ft.FontWeight.W_600),
                money_cell(format_chf(period.net_worth_change_minor, signed=True), 140, bold=True),
                money_cell("", 130),
                money_cell(format_chf(period.external_flow_minor, signed=True), 140, bold=True),
            ]
        )
    )
    controls.append(
        note(
            f"of which {format_chf(period.medium_confidence_minor, signed=True)} on cash, "
            f"savings and debts, and {format_chf(period.low_confidence_minor, signed=True)} on "
            "market-dependent accounts."
        )
    )

    controls.append(ft.Divider(color=GRID))
    controls.append(subheading("All periods"))
    controls.append(
        ft.Row(
            [
                ft.Text("Period", width=240, weight=ft.FontWeight.W_600),
                money_cell("Net worth change", 150, bold=True),
                money_cell("Cash, savings, debts", 160, bold=True),
                money_cell("Market-dependent", 150, bold=True),
            ]
        )
    )
    for p in reversed(periods):
        controls.append(
            ft.Row(
                [
                    ft.Text(f"{p.from_date} to {p.to_date}", width=240, size=13),
                    money_cell(format_chf(p.net_worth_change_minor, signed=True), 150),
                    money_cell(format_chf(p.medium_confidence_minor, signed=True), 160),
                    money_cell(format_chf(p.low_confidence_minor, signed=True), 150, muted=True),
                ]
            )
        )
    return controls
