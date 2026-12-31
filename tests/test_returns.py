"""The Finance screen's returns (Phase 5d slice 4): hand-calculated cases, made-up data."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from money_man.data.database import Database
from money_man.data.flow_store import FlowImport
from money_man.data.repository import Repository
from money_man.data.ubs_transactions_import import UbsTransaction, UbsTransactionList
from money_man.engine.fixed_costs import SAVING
from money_man.engine.returns import (
    DailyIndex,
    money_weighted_return,
    pension_interest,
)
from money_man.engine.year_on_year import AccountYear, check_year
from money_man.models.account import AccountSide
from money_man.models.month import Month
from money_man.services.returns import (
    AccountReturn,
    return_years,
    returns_view,
    save_pension_rate,
)
from money_man.services.year_check import (
    FormerOwner,
    former_owners,
    save_former_owners,
    set_loss_account,
)

START, END = date(2025, 12, 31), date(2026, 12, 31)


def test_return_without_flows_and_with_a_late_payment() -> None:
    assert money_weighted_return(START, END, 1000_00, 1100_00, []) == pytest.approx(0.10)
    # 1'000 more on the last day earns nothing: still 10 %.
    late = [(END, 1000_00)]
    assert money_weighted_return(START, END, 1000_00, 2100_00, late) == pytest.approx(0.10)
    # 1'000 for the whole year and 1'000 for 73 of 365 days, at 21 %.
    flow = [(date(2026, 10, 19), 1000_00)]
    last = round(1000_00 * 1.21 + 1000_00 * 1.21**0.2)
    assert money_weighted_return(START, END, 1000_00, last, flow) == pytest.approx(0.21, abs=1e-5)


def test_a_rent_paid_out_counts_and_a_loss_is_everything() -> None:
    # The value stays, 50 paid out on the last day: 5 %.
    assert money_weighted_return(START, END, 1000_00, 1000_00, [(END, -50_00)]) == pytest.approx(
        0.05
    )
    assert money_weighted_return(START, END, 1000_00, 0, []) == -1.0
    assert money_weighted_return(START, END, 0, 0, []) is None


def pension(january_next: int | None) -> dict[date, int]:
    # 100 a month, 900 in March (bonus): December = 10'000 + 11 x 100 + 800.
    values, balance = {}, 10_000_00
    for month in range(1, 13):
        balance += 0 if month == 1 else 900_00 if month == 3 else 100_00
        values[date(2025, month, 19)] = balance
    if january_next is not None:
        values[date(2026, 1, 19)] = january_next
    return values


def test_pension_interest_is_the_january_rise_beyond_a_usual_month() -> None:
    assert pension(None)[date(2025, 12, 19)] == 11_900_00
    found = pension_interest(pension(12_500_00), 2025)  # +600: 100 of a month, 500 of interest
    assert found is not None and found.interest_minor == 500_00
    assert found.rate == pytest.approx(0.05)
    assert pension_interest(pension(None), 2025) is None  # not credited yet
    # January still had the old certificate: it shows in February, two usual months later.
    late = {**pension(12_000_00), date(2026, 2, 19): 12_600_00}
    found = pension_interest(late, 2025)
    assert found is not None and found.interest_minor == 500_00


def test_index_in_chf() -> None:
    index, fx = {"2025-12": 100.0, "2026-12": 120.0}, {"2025-12": 0.80, "2026-12": 0.88}
    world = DailyIndex.of(index, fx, END)
    assert world.change(START, END) == pytest.approx(0.32)
    assert DailyIndex.of({"2025-12": 100.0}, fx, END).change(START, END) is None
    assert world.level(date(2025, 12, 30)) is None  # before the first value
    # The month in progress: its value is the fetch day's, and stands in for a month.
    running = DailyIndex.of(index, fx, date(2026, 12, 19))
    assert running.level(date(2026, 12, 22)) == pytest.approx(105.6)
    assert running.level(date(2027, 1, 20)) is None
    assert DailyIndex(()).change(START, END) is None


def test_the_same_money_in_the_index() -> None:
    # 100 to 121 in 365 days: after 292 of them, 100 x 1.21^0.8.
    world = DailyIndex(((START, 100.0), (END, 121.0)))
    assert world.level(date(2026, 10, 19)) == pytest.approx(100 * 1.21**0.8)
    assert world.same_money(START, END, 1000_00, []) == pytest.approx(0.21, abs=1e-6)
    # An index growing evenly gives its own return whenever the money comes in.
    late = [(date(2026, 10, 19), 1000_00), (date(2026, 11, 2), -300_00)]
    assert world.same_money(START, END, 1000_00, late) == pytest.approx(0.21, abs=1e-5)
    # One that rose 21 % before July, then stayed flat: money added in July earned nothing.
    middle = date(2026, 7, 1)
    early = DailyIndex(((START, 100.0), (middle, 121.0), (END, 121.0)))
    found = early.same_money(START, END, 1000_00, [(middle, 1000_00)])
    assert found == money_weighted_return(START, END, 1000_00, 2210_00, [(middle, 1000_00)])
    assert found is not None and found < 0.15
    assert world.same_money(date(2025, 1, 1), END, 1000_00, []) is None  # index not known


def test_the_yearly_check_gives_its_flows_by_day() -> None:
    day = date(2026, 6, 1)
    account = AccountYear(
        "a", "Pension", "retirement", {START: 100_00, END: 170_00}, (), (), [(day, 50_00, "x")]
    )
    found = check_year([account], START, END).accounts[0]
    assert found.flows == ((day, 50_00),) and found.money_in_minor == 50_00


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        yield Repository(database)


def by_name(repository: Repository, year: int) -> dict[str, AccountReturn]:
    view = returns_view(repository, year)
    assert view is not None
    return {a.name: a for a in view.accounts}


def test_the_year_goes_from_december_to_the_last_balance_sheet(repo) -> None:
    cash = repo.create_account("Current", AccountSide.ASSET, "cash", "X")
    third = repo.create_account("Pillar 3a", AccountSide.ASSET, "retirement", "X")
    fund = repo.create_account("Fund", AccountSide.ASSET, "investment", "X")
    odd = repo.create_account("Lending", AccountSide.ASSET, "other", "X")
    for day, values in (
        (date(2025, 11, 20), (900_00, 1_00, 1_00, 1_00)),
        (date(2025, 12, 20), (900_00, 1000_00, 500_00, 40_00)),
        (date(2026, 6, 20), (900_00, 1050_00, 500_00, 30_00)),
    ):
        for account, amount in zip((cash, third, fund, odd), values, strict=True):
            repo.set_balance(day, account, amount)
    assert return_years(repo) == [2026]  # 2025 has no December before it
    repo.add_transfer(date(2026, 6, 20), cash, third, 30_00)
    found = by_name(repo, 2026)
    assert "Current" not in found  # cash has no return here
    assert found["Pillar 3a"].result_minor == 20_00
    assert found["Pillar 3a"].rate == pytest.approx(0.02)
    assert found["Fund"].rate is None and "no transaction list" in found["Fund"].why
    assert found["Lending"].rate is None and "not recorded" in found["Lending"].why
    set_loss_account(repo, odd, True)
    repo.set_balance(date(2026, 12, 20), odd, 0)
    lost = by_name(repo, 2026)["Lending"]
    assert (lost.rate, lost.result_minor, lost.why) == (-1.0, -40_00, "loss")


def test_the_typed_pension_rate_replaces_the_estimate(repo) -> None:
    account = repo.create_account("Pillar 2", AccountSide.ASSET, "retirement", "X")
    repo.set_balance(date(2024, 12, 19), account, 9_500_00)
    for day, amount in pension(None).items():
        repo.set_balance(day, account, amount)
    assert by_name(repo, 2025)["Pillar 2"].result_minor is None  # shows in January
    repo.set_balance(date(2026, 1, 19), account, 12_500_00)
    estimated = by_name(repo, 2025)["Pillar 2"]
    assert estimated.result_minor == 500_00 and estimated.why == "estimated interest"
    save_pension_rate(repo, 2025, 0.04)
    typed = by_name(repo, 2025)["Pillar 2"]
    assert (typed.result_minor, typed.rate) == (400_00, 0.04)
    save_pension_rate(repo, 2025, None)
    assert by_name(repo, 2025)["Pillar 2"].result_minor == 500_00


def test_a_portfolio_that_was_under_another_account(repo) -> None:
    # The new portfolio's 100 was under "Travel" until 20.12.2024, then under "Home"; "Home"
    # was an old portfolio, sold on 27.12 and paid on 03.01.
    home = repo.create_account("Home", AccountSide.ASSET, "investment", "X")
    travel = repo.create_account("Travel", AccountSide.ASSET, "investment", "X")
    old = repo.create_account("Old", AccountSide.ASSET, "investment", "Closed accounts")
    switch = date(2024, 12, 20)
    for account, first, last in ((home, 500_00, 220_00), (travel, 100_00, 60_00)):
        repo.set_balance(switch, account, first)
        repo.set_balance(date(2025, 12, 20), account, last)

    def listed(account: str, rows: list[tuple[date, date, str, int]]) -> None:
        portfolio = UbsTransactionList(f"0000 00000000 {account[:4].upper()}")
        for traded, booked, kind, amount in rows:
            units = Decimal(1)
            portfolio.transactions.append(
                UbsTransaction(traded, booked, kind, kind, "X", "Fund", amount, units, "")
            )
        period = (date(2024, 1, 1), date(2025, 12, 20))
        repo.commit_ubs_transactions("x.csv", [FlowImport(account, portfolio, period)])

    listed(
        home,
        [
            (date(2024, 12, 19), date(2024, 12, 23), "money in", 30_00),  # Travel's, in its 100
            (date(2025, 6, 20), date(2025, 6, 23), "money in", 100_00),
        ],
    )
    listed(old, [(date(2024, 12, 27), date(2025, 1, 3), "money out", 500_00)])
    listed(travel, [(date(2025, 1, 5), date(2025, 1, 7), "money in", 50_00)])
    assert by_name(repo, 2025)["Home"].result_minor == 220_00 - 500_00 - 130_00  # wrong
    owners = [
        FormerOwner(home, travel, switch, 100_00),
        FormerOwner(old, home, date(2025, 1, 31), since=date(2023, 12, 20)),
    ]
    save_former_owners(repo, owners)
    assert former_owners(repo) == owners
    found = by_name(repo, 2025)
    # Home: 220 - 500 + 500 sold - 100 switched in - 100 bought = 20.
    assert found["Home"].result_minor == 20_00
    # Its list starts on 01.01.2024, but is known to miss nothing since 20.12.2023.
    repo.set_balance(date(2023, 12, 20), home, 480_00)
    assert by_name(repo, 2024)["Home"].result_minor == 20_00
    # Travel: 60 - 100 + 100 switched out - 50 bought = 10.
    assert found["Travel"].result_minor == 10_00


def test_money_put_in_on_the_last_day_has_no_return_yet() -> None:
    assert money_weighted_return(START, END, 0, 1000_00, [(END, 1000_00)]) is None


def test_the_overall_return_takes_the_accounts_as_one(repo) -> None:
    from test_ui_headless import walk

    from money_man.ui.returns_view import overall_tile, percent

    third = repo.create_account("Pillar 3a", AccountSide.ASSET, "retirement", "X")
    loan = repo.create_account("Lost loan", AccountSide.ASSET, "other", "X")
    fund = repo.create_account("Fund", AccountSide.ASSET, "investment", "X")  # no list
    order = ("Order", SAVING, None, 100_00, "monthly", Month(2026, 6))
    repo.add_fixed_cost(*order, Month(2026, 6), target_account_id=third)
    set_loss_account(repo, loan, True)
    for day, values in (
        (date(2025, 12, 31), (1000_00, 500_00, 70_00)),
        (date(2026, 12, 31), (1250_00, 0, 90_00)),
    ):
        for account, value in zip((third, loan, fund), values, strict=True):
            repo.set_balance(day, account, value)
    view = returns_view(repo, 2026)
    assert view is not None and view.overall is not None and view.funds is not None
    # 3a: +250 of which 100 put in = +150; the loan: -500.
    assert view.funds.accounts == 1 and view.funds.result_minor == 150_00
    assert view.funds.rate == by_name(repo, 2026)["Pillar 3a"].rate
    assert view.overall.accounts == 2 and view.overall.result_minor == -350_00
    assert view.overall.rate is not None and -0.24 < view.overall.rate < -0.22  # of about 1'550
    assert view.not_known == 1
    texts = [str(getattr(c, "value", "")) for c in walk(overall_tile(view))]
    assert "-350; 2 accounts, 1 not known" in texts
    assert percent(-0.00001) == "0.0 %" and percent(-0.012) == "-1.2 %"


def test_what_a_property_must_earn_to_cover_its_loan(repo) -> None:
    from money_man.engine.loan import LoanTerms
    from money_man.engine.real_estate import Holding, Loan
    from money_man.ui.returns_view import tiles

    home = repo.create_account("Shares", AccountSide.ASSET, "real_estate", "X")
    debt = repo.create_account("Shares loan", AccountSide.LIABILITY, "mortgage", "X")
    repo.save_loan(
        Loan(debt, "CHF", LoanTerms(Decimal(2000), Decimal("0.03"), 120, 0, date(2025, 12, 31)))
    )
    repo.save_holding(
        Holding(home, "Shares", Decimal(1), Decimal(1040), "CHF", Decimal(0), loan_account_id=debt)
    )
    for day, value in ((date(2025, 12, 31), 1000_00), (date(2026, 12, 31), 1040_00)):
        repo.set_balance(day, home, value)
    view = returns_view(repo, 2026)
    assert view is not None and view.hurdle is not None
    # A little less than 3 % of 2'000 owed: over 5 % of the 1'000 it is worth.
    assert 55_00 < view.hurdle.cost_minor < 60_00
    assert view.hurdle.needed == pytest.approx(view.hurdle.cost_minor / 1000_00, abs=1e-4)
    assert by_name(repo, 2026)["Shares"].rate == pytest.approx(0.04)
    from test_ui_headless import walk

    texts = [str(getattr(c, "value", "")) for c in walk(tiles(view))]
    assert "Shares needs" in texts and "to cover its loan" in texts
    assert "Shares loan" not in texts  # the loan's rate alone is no longer a tile
