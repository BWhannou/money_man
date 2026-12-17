"""An investment account's allocation rule (the share of new money each fund gets) and a
purchase made by it. Nothing is rebalanced: the rule only splits new money."""

from datetime import date
from decimal import Decimal

import flet as ft

from ..data.portfolio_store import BY_HAND, BY_RULE, CASH_ID
from ..engine.portfolio import AccountPortfolio
from .forms import parse_amount, parse_date
from .overview_model import format_chf
from .shell import AppContext, dropdown, note, text_field

NO_TRANSFER = "none"


def rule_total(portfolio: AccountPortfolio) -> Decimal | None:
    weights = [p.target_weight for p in portfolio.positions if p.target_weight]
    return sum(weights, Decimal(0)) if weights else None


def rule_adds_up(portfolio: AccountPortfolio) -> bool:
    total = rule_total(portfolio)
    return total is not None and abs(total - 1) <= Decimal("0.0001")


def money_in_mode(portfolio: AccountPortfolio, modes: dict[str, str]) -> str:
    """How money put into the account is invested: split by its rule, unless the account is
    set to be invested fund by fund (House)."""
    return BY_HAND if modes.get(portfolio.account_id) == BY_HAND else BY_RULE


def rule_label(portfolio: AccountPortfolio) -> str:
    parts = [
        f"{p.target_weight * 100:.0f}"
        for p in sorted(portfolio.positions, key=lambda p: -(p.target_weight or 0))
        if p.target_weight
    ]
    if not parts:
        return "-"
    total = rule_total(portfolio) or Decimal(0)
    off = "" if abs(total - 1) <= Decimal("0.0001") else f"  (adds up to {total * 100:.0f} %)"
    return " / ".join(parts) + off


def rule_dialog(ctx: AppContext, portfolio: AccountPortfolio, name: str) -> None:
    funds = [p for p in portfolio.positions if p.instrument_id != CASH_ID]
    fields = {
        p.instrument_id: text_field(
            p.name[:60],
            "" if not p.target_weight else f"{p.target_weight * 100:.2f}".rstrip("0").rstrip("."),
            width=420,
            suffix="%",
        )
        for p in funds
    }

    def save() -> bool:
        weights: dict[str, Decimal | None] = {}
        for instrument_id, field in fields.items():
            text = (field.value or "").replace("%", "").replace(",", ".").strip()
            weights[instrument_id] = Decimal(text) / 100 if text else None
        return (
            ctx.change(
                lambda r: r.set_rule(portfolio.account_id, weights) or True,
                f"Allocation rule of {name} saved.",
            )
            is not None
        )

    ctx.form(
        f"Allocation rule of {name}",
        [
            note(
                "The share of new money each fund gets, adding up to 100 %. Funds left empty "
                "get none; what they hold stays (nothing is rebalanced)."
            ),
            *fields.values(),
        ],
        save,
    )


def invest_dialog(ctx: AppContext, portfolio: AccountPortfolio, name: str) -> None:
    accounts = [
        a
        for a in ctx.read(lambda r: r.list_accounts())
        if a.active and a.id != portfolio.account_id
    ]
    cash = next((a.id for a in accounts if a.account_type == "cash"), NO_TRANSFER)
    amount = text_field("Amount (CHF)", autofocus=True)
    day = text_field("Date", date.today().isoformat(), helper="YYYY-MM-DD")
    source = dropdown(
        "Paid from",
        [(NO_TRANSFER, "Not from an account of mine")] + [(a.id, a.name) for a in accounts],
        cash,
    )
    rule = [p for p in portfolio.positions if p.target_weight]
    lines = [
        f"{(p.target_weight or 0) * 100:5.1f} %  {p.name[:48]}  "
        + (f"at CHF {p.price:.2f} ({p.price_date or '-'})" if p.price else "no price yet")
        for p in sorted(rule, key=lambda p: -(p.target_weight or 0))
    ]

    def save() -> bool:
        amount_minor = parse_amount(amount.value or "", allow_negative=False)
        when = parse_date(day.value or "")
        paid = None if source.value in (None, NO_TRANSFER) else source.value

        def message(result: tuple[list[tuple[str, Decimal, int]], int]) -> str:
            bought, kept = result
            text = f"{format_chf(amount_minor)} invested in {name}: " + ", ".join(
                f"{units.normalize():f} {instrument}" for instrument, units, _ in bought
            )
            return text + (f"; {format_chf(kept)} kept as cash." if kept else ".")

        return (
            ctx.change(
                lambda r: r.invest_by_rule(portfolio.account_id, amount_minor, when, paid),
                message,
            )
            is not None
        )

    ctx.form(
        f"Invest in {name} by its rule",
        [
            ft.Text("\n".join(lines), font_family="Consolas", size=11, selectable=True),
            amount,
            day,
            source,
            note(
                "Units at the latest prices: estimates until the yearly UBS export sets them. "
                "A fund bought in whole units (an ETF) leaves the rest as cash in the account."
            ),
        ],
        save,
    )
