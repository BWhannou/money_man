"""Equity plan: the portal-export and sale-confirmation parsers, and the per-cycle analysis
against the hand-calculated fixture (Phase 4 exit criterion). All data is invented."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from money_man.data.database import Database
from money_man.data.equity_import import parse_portfolio_details, read_portfolio_details
from money_man.data.equity_sale_import import allocate_lots, parse_sale_confirmation
from money_man.data.portfolio_store import WITHHOLDING_KEY
from money_man.data.repository import RefusedChangeError, Repository
from money_man.engine.equity import annualize
from money_man.models.account import AccountSide
from money_man.models.equity_plan import AwardKind, AwardStatus, LotSource
from money_man.services.investments import equity_summary

AS_OF = date(2026, 12, 14)
HEADER = (
    "Participation / Performance year,Grant / Allocation date,Parent plan,Plan,"
    "Instrument type,Instrument,Contribution type,Strike price / Cost basis,Market price,"
    "Available from,Vesting date,Restriction date,Expiry date,Allocated quantity,"
    "Outstanding quantity,Available quantity,Estimated current outstanding value,"
    "Estimated current available value"
)


def export_text() -> str:
    rsu = "restricted stock units,UBS GRP Notional Div Share CHF,Award,"
    shares = "shares,UBS Group Reg. Share (CHF),"
    rows = [
        # 2023: two purchases, their matches, a dividend equivalent, and the delivery.
        f'2023,13 Jan 2023,Equity Plus,Equity Plus,{rsu},"CHF 30.00",1 Mar 2026,1 Mar 2026,'
        "1 Mar 2026,31 Dec 2099,10.000,0.000,0,CHF 0.00,CHF 0.00",
        f'2023,13 Jan 2023,Equity Plus,Equity Plus,{shares}Purchase,CHF 20.000,"CHF 30.00",'
        "1 Mar 2026,13 Jan 2023,1 Mar 2026,31 Dec 2099,30.000,0.000,0,CHF 0.00,CHF 0.00",
        f'2023,15 Dec 2023,Equity Plus,Equity Plus,{rsu},"CHF 30.00",1 Mar 2026,1 Mar 2026,'
        "1 Mar 2026,31 Dec 2099,9.000,0.000,0,CHF 0.00,CHF 0.00",
        f'2023,15 Dec 2023,Equity Plus,Equity Plus,{shares}Purchase,CHF 24.125,"CHF 30.00",'
        "1 Mar 2026,15 Dec 2023,1 Mar 2026,31 Dec 2099,27.000,0.000,0,CHF 0.00,CHF 0.00",
        f'2023,3 May 2024,Equity Plus,Equity Plus,{rsu},"CHF 30.00",1 Mar 2026,1 Mar 2026,'
        "1 Mar 2026,31 Dec 2999,0.480,0.000,0,CHF 0.00,CHF 0.00",
        f'2023,1 Mar 2026,Equity Plus,Equity Plus,{shares}Award,,"CHF 30.00",1 Mar 2026,'
        "1 Mar 2026,1 Mar 2026,31 Dec 2999,12.000,0.000,0,CHF 0.00,CHF 0.00",
        # 2025: one purchase still restricted, its match and a dividend equivalent unvested.
        f'2025,14 Mar 2025,Equity Plus,Equity Plus,{rsu},"CHF 30.00",1 Mar 2028,1 Mar 2028,'
        "1 Mar 2028,31 Dec 2099,6.667,6.667,0,CHF 200.01,CHF 0.00",
        f'2025,14 Mar 2025,Equity Plus,Equity Plus,{shares}Purchase,CHF 26.500,"CHF 30.00",'
        "1 Mar 2028,14 Mar 2025,1 Mar 2028,31 Dec 2099,20.000,20.000,0,CHF 600.00,CHF 0.00",
        f'2025,23 Apr 2026,Equity Plus,Equity Plus,{rsu},"CHF 30.00",1 Mar 2028,1 Mar 2028,'
        "1 Mar 2028,31 Dec 2999,0.180,0.180,0,CHF 5.40,CHF 0.00",
    ]
    preamble = [
        "Participant: Jane Sample,,,",
        "User ID: X0000000,,,",
        'As of date,"14 Dec 2026, 09:00:00 CET",,',
        ",,,",
        "Note,Values are estimates.,,",
        ",,,",
    ]
    return "﻿" + "\n".join([*preamble, HEADER, *rows]) + "\n"


def test_export_parser_classifies_rows_and_skips_the_preamble() -> None:
    staged = parse_portfolio_details(export_text(), "PortfolioDetails.csv")

    assert staged.errors == [] and staged.issues == []
    assert staged.export_date == AS_OF
    assert staged.market_price == Decimal("30.00")
    assert [
        (p.plan_year, p.quantity, p.price, p.outstanding_quantity) for p in staged.purchases
    ] == [
        (2023, 30, Decimal("20.000"), 0),
        (2023, 27, Decimal("24.125"), 0),
        (2025, 20, Decimal("26.500"), 20),
    ]
    kinds = [(a.plan_year, a.kind, a.quantity, a.status) for a in staged.awards]
    assert kinds == [
        (2023, AwardKind.MATCH, Decimal("10.000"), AwardStatus.VESTED),
        (2023, AwardKind.MATCH, Decimal("9.000"), AwardStatus.VESTED),
        (2023, AwardKind.DIVIDEND_EQUIVALENT, Decimal("0.480"), AwardStatus.VESTED),
        (2023, AwardKind.DELIVERY, Decimal("12.000"), AwardStatus.VESTED),
        (2025, AwardKind.MATCH, Decimal("6.667"), AwardStatus.UNVESTED),
        (2025, AwardKind.DIVIDEND_EQUIVALENT, Decimal("0.180"), AwardStatus.UNVESTED),
    ]
    assert staged.awards[0].purchase_id == staged.purchases[0].id
    assert "Jane" not in repr(staged) and "X0000000" not in repr(staged)


def test_export_values_the_shares_held() -> None:
    staged = parse_portfolio_details(export_text())
    # Only the 2025 purchase is outstanding; unvested restricted stock units are not shares.
    assert staged.held_shares == 20

    # Delivered shares still available in the plan count too.
    text = export_text().replace(
        "1 Mar 2026,1 Mar 2026,31 Dec 2999,12.000,0.000,0,",
        "1 Mar 2026,1 Mar 2026,31 Dec 2999,12.000,0.000,12,",
    )
    assert parse_portfolio_details(text).held_shares == 32


def test_commit_sets_the_shares_balance_on_the_months_snapshot(tmp_path: Path) -> None:
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repo = Repository(database)
        shares = repo.create_account("Employer shares", AccountSide.ASSET, "employee_equity", "X")
        assert repo.month_snapshot_day(AS_OF) == AS_OF
        repo.set_balance(date(2026, 12, 1), shares, 55000)
        assert repo.month_snapshot_day(AS_OF) == date(2026, 12, 1)

        staged = parse_portfolio_details(export_text())
        repo.commit_equity_plan(shares, staged, (repo.month_snapshot_day(AS_OF), 60000, "n"))
        rows = [(r.snapshot_date, r.amount_minor) for r in repo.entry_rows()]
        assert rows == [(date(2026, 12, 1), 60000)]
        # No other price: the portal's is kept as the fallback.
        assert repo.latest_price("UBSG") == (Decimal("30.00"), AS_OF)

        repo.commit_equity_plan(shares, staged)  # no balance: it is left alone
        assert [r.amount_minor for r in repo.entry_rows()] == [60000]

        # A price on or after the export date (from Yahoo) is not replaced by the portal's.
        repo.set_price("UBSG", AS_OF, Decimal("31"), "yahoo")
        repo.commit_equity_plan(shares, staged)
        assert repo.latest_price("UBSG") == (Decimal("31"), AS_OF)
        repo.set_price("UBSG", AS_OF, Decimal("30.00"), "portal")

        # The monthly update suggests the plan's shares at the latest price.
        from money_man.services.monthly_update import suggested_balances

        suggestion = suggested_balances(repo)[shares]
        assert suggestion.amount_minor == 60000
        assert suggestion.source == "20 shares in the plan at CHF 30.00 of 2026-12-14"


def test_export_with_the_renamed_price_column() -> None:
    renamed = export_text().replace("Strike price / Cost basis", "Strike or acquisition price")
    staged = parse_portfolio_details(renamed)
    assert staged.errors == [] and [p.price for p in staged.purchases][0] == Decimal("20.000")

    missing = parse_portfolio_details(export_text().replace("Strike price / Cost basis", "Cost"))
    assert missing.errors == [
        "No purchase price column: expected one of Strike or acquisition price, "
        "Strike price / Cost basis."
    ]


def test_export_without_header_is_an_error() -> None:
    assert parse_portfolio_details("a,b\n1,2\n").errors


def test_read_from_file_with_stable_ids(tmp_path: Path) -> None:
    path = tmp_path / "PortfolioDetails.csv"
    path.write_text(export_text(), encoding="utf-8")
    first, second = read_portfolio_details(path), read_portfolio_details(path)
    assert [a.id for a in first.awards] == [a.id for a in second.awards]


@pytest.fixture
def plan(tmp_path: Path):
    with Database(tmp_path / "money.sqlite3") as database:
        database.migrate()
        repo = Repository(database)
        shares = repo.create_account("Employer shares", AccountSide.ASSET, "employee_equity", "X")
        cash = repo.create_account("Cash", AccountSide.ASSET, "cash", "X")
        pension = repo.create_account("Pension", AccountSide.ASSET, "retirement", "X")
        repo.set_balance(AS_OF, shares, 600_00)
        repo.set_balance(AS_OF, cash, 2400_00)
        repo.set_balance(AS_OF, pension, 2000_00)
        repo.commit_equity_plan(shares, parse_portfolio_details(export_text(), "p.csv"))
        yield repo


def test_cycles_match_the_hand_calculated_fixture(plan: Repository, fixture_data) -> None:
    expected = fixture_data["expected"]["equity_cycles_at_30"]
    summary = equity_summary(plan, AS_OF)

    assert summary.price == Decimal("30.00") and summary.price_date == AS_OF
    assert summary.withholding_measured == Decimal(expected["2023"]["withholding"])
    by_year = {c.plan_year: c for c in summary.cycles}
    for year in ("2023", "2025"):
        cycle, want = by_year[int(year)], expected[year]
        assert cycle.cost_minor == int(Decimal(want["cost"]) * 100)
        assert cycle.withholding == Decimal(want["withholding"])
        assert cycle.value_minor == int(Decimal(want["value"]) * 100)
        assert cycle.gross_value_minor == int(Decimal(want["gross_value"]) * 100)
        assert cycle.baseline_minor == int(Decimal(want["baseline"]) * 100)
        assert cycle.plan_extra_minor == int(Decimal(want["plan_extra"]) * 100)
        assert cycle.total_return == Decimal(want["total_return"])
        assert cycle.vested is want["vested"]
    assert by_year[2023].years == Decimal(expected["2023"]["years"])
    assert by_year[2023].annual_return == Decimal(expected["2023"]["annual_return"])
    assert by_year[2025].vest_date == date.fromisoformat(expected["2025"]["vest_date"])

    exposure = summary.exposure
    assert exposure is not None
    assert exposure.unvested_gross_minor == int(Decimal(expected["unvested_gross"]) * 100)
    assert exposure.unvested_net_minor == int(Decimal(expected["unvested_net"]) * 100)
    assert exposure.share_of_net_worth == Decimal("0.1200")  # 600 / 5000
    assert exposure.share_of_liquid == Decimal("0.2000")  # 600 / 3000, pension excluded
    [event] = summary.calendar
    assert (event.vest_date, event.notional, event.restricted_shares) == (
        date(2028, 3, 1),
        Decimal("6.847"),
        20,
    )
    assert summary.plan_value_minor == 600_00


def test_withholding_assumption_can_be_overridden(plan: Repository) -> None:
    plan.set_setting(WITHHOLDING_KEY, "0.25")
    summary = equity_summary(plan, AS_OF)
    cycle_2025 = next(c for c in summary.cycles if c.plan_year == 2025)
    assert summary.withholding_overridden
    assert cycle_2025.value_minor == 754_06  # (20 + 6.847 x 0.75) x 30 = 754.0575
    vested = next(c for c in summary.cycles if c.plan_year == 2023)
    assert vested.withholding == Decimal("0.3840")  # measured cycles keep their own rate


def test_reimport_replaces_the_plan(plan: Repository) -> None:
    account = plan.equity_account_id()
    assert account is not None
    plan.commit_equity_plan(account, parse_portfolio_details(export_text(), "p.csv"))
    purchases, awards = plan.equity_plan()
    assert (len(purchases), len(awards)) == (3, 6)
    staged = parse_portfolio_details("nothing", "bad.csv")
    with pytest.raises(RefusedChangeError):
        plan.commit_equity_plan(account, staged)


def test_annualize() -> None:
    assert annualize(Decimal("0.21"), Decimal("2")) == Decimal("0.1000")
    assert annualize(None, Decimal(1)) is None
    assert annualize(Decimal("-1"), Decimal(1)) is None


# --- Sales (Equatex confirmations of sale) -------------------------------------------------


def sale_text(lines: list[str] | None = None, quantity: int = 42) -> str:
    """A confirmation as pypdf's layout extraction renders it (irregular spacing, thin-space
    thousands separators). The letter head is invented."""
    lots = lines or [
        "Equity Plus        1 Mar  2026       12     40.00  CHF      480.00  CHF     "
        "31.50  CHF      378.00  CHF     102.00 CHF",
        "Equity Plus        13 Jan2023        30     40.00  CHF    1\u2009200.00  CHF     "
        "20.00  CHF      600.00  CHF     600.00 CHF",
    ]
    return "\n".join(
        [
            "Page 1 / 2",
            "Jane Sample",
            "1 Sample Street, 0000 Nowhere",
            "User ID: X0000000",
            "Net proceeds                         1\u2009670.00  CHF",
            "Total debits                           -10.00 CHF",
            "Sale stamp  tax          -1.00 CHF",
            "Commissions",
            "                          -9.00 CHF",
            "Sale proceeds                        1\u2009680.00  CHF",
            "                    40.00  CHF",
            "Sale price",
            f"Quantity - Shares        {quantity} units",
            "Settlement  date: 12  Aug  2026          Exchange: SWISS EXCHANGE",
            "Execution  date: 10 Aug  2026  09:02:00  CET     Instrument: UBSG",
            "Transaction  ID: TEST0001                        CUSIP: H00000000",
            "Confirmation           of   sale",
            "Amount is paid to SAMPLE BANK, CH0000000000000000000 / CHF",
            "Page 2 / 2",
            "Sale price                     40.00    CHF",
            "Transaction      details  - Capital   gain",
            *lots,
        ]
    )


def test_sale_parser_reads_the_figures_and_no_personal_data() -> None:
    sale = parse_sale_confirmation(sale_text(), "x")
    assert sale.issues == []
    assert (sale.transaction_ref, sale.instrument_id) == ("TEST0001", "UBSG")
    assert (sale.sale_date, sale.settlement_date) == (date(2026, 8, 10), date(2026, 8, 12))
    assert (sale.quantity, sale.price) == (42, Decimal("40.00"))
    assert (sale.proceeds_minor, sale.fees_minor, sale.net_minor) == (1680_00, 10_00, 1670_00)
    assert [(x.grant_date, x.quantity, x.proceeds_minor) for x in sale.lines] == [
        (date(2026, 3, 1), 12, 480_00),
        (date(2023, 1, 13), 30, 1200_00),
    ]
    for private in ("Jane", "X0000000", "Sample Street", "CH0000"):
        assert private not in repr(sale)


def test_sale_parser_errors() -> None:
    assert parse_sale_confirmation("some letter").errors
    wrong_total = parse_sale_confirmation(sale_text(quantity=43))
    assert any("lots add up to 42" in e for e in wrong_total.errors)


def test_lots_are_traced_to_plan_years(plan: Repository) -> None:
    purchases, awards = plan.equity_plan()
    sale = parse_sale_confirmation(sale_text())
    allocate_lots(sale, purchases, awards)
    assert sale.errors == []
    assert [(lot.plan_year, lot.source, lot.quantity, lot.net_minor) for lot in sale.lots] == [
        (2023, LotSource.DELIVERY, 12, 477_14),  # 1670 x 12/42, fees split by quantity
        (2023, LotSource.PURCHASE, 30, 1192_86),  # the remainder: lots add up to the net
    ]

    unknown = parse_sale_confirmation(
        sale_text(
            [
                "Equity Plus   2 Feb 2024   42   40.00 CHF   1\u2009680.00 CHF   20.00 CHF   "
                "840.00 CHF   840.00 CHF"
            ]
        )
    )
    allocate_lots(unknown, purchases, awards)
    assert any("no purchase or delivery on 2024-02-02" in e for e in unknown.errors)

    oversold = parse_sale_confirmation(sale_text())
    allocate_lots(oversold, purchases, awards, {(2023, LotSource.DELIVERY): 1})
    assert any("13 delivery shares of plan year 2023 sold, only 12" in e for e in oversold.errors)


def test_sold_shares_count_at_net_proceeds(plan: Repository) -> None:
    account = plan.equity_account_id()
    assert account is not None
    purchases, awards = plan.equity_plan()
    sale = parse_sale_confirmation(sale_text())
    allocate_lots(sale, purchases, awards)
    plan.commit_equity_sale(account, sale)

    summary = equity_summary(plan, AS_OF)
    [stored] = summary.sales
    assert (stored.transaction_ref, stored.quantity, stored.net_minor) == ("TEST0001", 42, 1670_00)
    cycle = next(c for c in summary.cycles if c.plan_year == 2023)
    assert (cycle.sold, cycle.realized_minor) == (42, 1670_00)
    assert cycle.value_minor == 2480_00  # 1670 sold + 27 purchased still held x 30
    assert cycle.baseline_minor == 2002_86  # 1192.86 for the 30 sold + 27 x 30
    assert cycle.plan_extra_minor == 477_14  # the delivered shares' net proceeds
    assert cycle.gross_value_minor == 2704_40  # + 7.48 withheld notional x 30
    assert cycle.years < Decimal("3.44")  # most of the value was realised in August
    assert plan.equity_sold_quantities() == {
        (2023, LotSource.DELIVERY): 12,
        (2023, LotSource.PURCHASE): 30,
    }

    with pytest.raises(RefusedChangeError, match="already imported"):
        plan.commit_equity_sale(account, sale)
    plan.delete_equity_sale(stored.id)
    assert plan.equity_sales() == []
    unsold = next(c for c in equity_summary(plan, AS_OF).cycles if c.plan_year == 2023)
    assert unsold.value_minor == 2070_00  # back to the fixture's value at 30


def test_untraced_sale_is_refused(plan: Repository) -> None:
    account = plan.equity_account_id()
    assert account is not None
    with pytest.raises(RefusedChangeError):
        plan.commit_equity_sale(account, parse_sale_confirmation(sale_text()))  # no lots


def test_a_share_sale_counts_as_a_sale_in_the_cash_flow_statement(plan: Repository) -> None:
    from money_man.models.month import Month
    from money_man.services.cash_flow import month_inputs

    account = plan.equity_account_id()
    assert account is not None
    purchases, awards = plan.equity_plan()
    sale = parse_sale_confirmation(sale_text())
    allocate_lots(sale, purchases, awards)
    plan.commit_equity_sale(account, sale)
    [stored] = plan.equity_sales()
    month = Month.of(stored.sale_date)
    assert month_inputs(plan, month).net_buys_minor == -1670_00  # the net proceeds
    assert month_inputs(plan, month + 1).net_buys_minor == 0


def test_a_closed_account_is_not_in_the_exposure(plan: Repository) -> None:
    # Its last balance is on an earlier balance sheet than the latest one.
    closed = plan.create_account("Closed", AccountSide.ASSET, "cash", "X")
    plan.set_balance(date(AS_OF.year - 1, 1, 15), closed, 700_00)
    exposure = equity_summary(plan, AS_OF).exposure
    assert exposure is not None
    assert (exposure.net_worth_minor, exposure.liquid_minor) == (5000_00, 3000_00)
