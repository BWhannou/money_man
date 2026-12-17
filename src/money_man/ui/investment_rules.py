"""An investment account's allocation rule (the share of new money each fund gets) and a
purchase made by it. Nothing is rebalanced: the rule only splits new money."""

from datetime import date
from decimal import Decimal

import flet as ft

from ..data.portfolio_store import BY_HAND, BY_RULE, CASH_ID
from ..engine.portfolio import AccountPortfolio, PositionRow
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


MIX_ROWS = 5


def mix_dialog(ctx: AppContext, p: PositionRow) -> None:
    """A fund's split by asset class, from its factsheet: the Overview uses it."""
    mix = ctx.read(lambda r: r.instrument_mixes().get(p.instrument_id))
    parts = list(mix.parts) if mix else []
    when = text_field(
        "Factsheet date (dd.mm.yyyy)", f"{(mix.as_of if mix else date.today()):%d.%m.%Y}"
    )
    rows = [
        (
            text_field("Asset class", parts[i][0] if i < len(parts) else "", width=300),
            text_field(
                "Share",
                f"{parts[i][1] * 100:.2f}".rstrip("0").rstrip(".") if i < len(parts) else "",
                width=120,
                suffix="%",
            ),
        )
        for i in range(MIX_ROWS)
    ]

    def save() -> bool:
        chosen: list[tuple[str, Decimal]] = []
        for cls, share in rows:
            text = (share.value or "").replace("%", "").replace(",", ".").strip()
            if (cls.value or "").strip() or text:
                if not text:
                    raise ValueError(f"Give the share of {cls.value}.")
                chosen.append(((cls.value or "").strip(), Decimal(text) / 100))
        as_of = parse_date(when.value or "")
        return (
            ctx.change(
                lambda r: r.set_instrument_mix(p.instrument_id, chosen, as_of) or True,
                f"Mix of {p.name[:40]} saved." if chosen else f"Mix of {p.name[:40]} cleared.",
            )
            is not None
        )

    ctx.form(
        f"What {p.instrument_id} holds",
        [
            note(
                f"{p.name}. From the fund's factsheet, adding up to 100 % (for example Swiss "
                "stocks, Global stocks, Cash). The Overview splits the fund this way; leave "
                f"every line empty to count it whole as {p.asset_class}."
            ),
            when,
            *(ft.Row([cls, share], spacing=8) for cls, share in rows),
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
