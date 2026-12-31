"""Cash projection of the cash account (docs/cash_projection.md); invented figures."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import flet as ft
import pytest
from test_ui_headless import app, find, press, view, walk  # noqa: F401

from money_man.data.database import Database
from money_man.data.repository import Repository
from money_man.engine.cash_projection import (
    Pay,
    PlannedFlow,
    add_months,
    card_average,
    find_bonus,
    project,
)
from money_man.engine.fixed_costs import FixedCost
from money_man.models.account import AccountSide
from money_man.models.month import Month
from money_man.services.cash_projection import card_spending_by_month, cash_projection

M = Month.parse


def pays() -> list[Pay]:
    """A year of payslips: 5'000 a month, 8'000 in February (a 3'000 bonus)."""
    out = []
    for i in range(12):
        month = f"{2025 + (i + 11) // 12}-{(i + 11) % 12 + 1:02d}"  # 2025-12 .. 2026-11
        net = 8000_00 if month.endswith("-02") else 5000_00
        out.append(Pay(M(month), date(int(month[:4]), int(month[5:]), 20), net))
    return out


def test_bonus_found_and_dates_clipped() -> None:
    bonus = find_bonus(pays())
    assert bonus is not None and (bonus.month_number, bonus.extra_minor) == (2, 3000_00)
    assert find_bonus([Pay(M("2026-01"), None, 100), Pay(M("2026-02"), None, 101)]) is None
    assert (
        find_bonus(pays()[:-9] + [Pay(M(f"2026-0{m}"), None, 5000_00) for m in (3, 4)]) is not None
    )
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    rent = FixedCost("r", "Rent", "spending", "Housing", 1000_00, "monthly", M("2026-01"), None, 31)
    assert rent.pay_date(M("2027-02")) == date(2027, 2, 28)


def test_the_bonus_is_not_taxed_twice() -> None:
    # 500 withheld a month, 1'500 in February. Withheld again next year: 3'000 net. The
    # latest payslip without it (the tax is a cost apart): 3'000 + 1'000 of tax on the bonus.
    taxed = [replace(p, tax_minor=1500_00 if p.month.number == 2 else 500_00) for p in pays()]
    bonus = find_bonus(taxed)
    assert bonus is not None and bonus.extra_minor == 3000_00 and not bonus.before_tax
    last = replace(taxed[-1], net_pay_minor=5500_00, tax_minor=0)
    bonus = find_bonus([*taxed[:-1], last])
    assert bonus is not None and bonus.before_tax
    assert (bonus.extra_minor, bonus.usual_minor) == (4000_00, 5500_00)


def test_card_average_uses_the_complete_months() -> None:
    card = {M("2026-09"): 900_00, M("2026-10"): 1200_00, M("2026-11"): 600_00, M("2026-12"): 50_00}
    assert card_average(card, M("2026-12")) == 900_00
    assert card_average({}, M("2026-12")) == 0


def test_projection_flows_reserve_and_free_amount() -> None:
    rent = FixedCost("r", "Rent", "spending", "Housing", 2000_00, "monthly", M("2025-01"), None, 1)
    moto = FixedCost("m", "Moto", "spending", "Moto insurance", 600_00, "yearly", M("2025-11"))
    pot = FixedCost("p", "Pot", "saving", None, 500_00, "monthly", M("2025-01"), None, 21)
    tax = FixedCost("t", "Tax", "tax", None, 1000_00, "monthly", M("2026-10"), None, 10)
    card = {
        M(k): v
        for k, v in {
            "2026-09": 900_00,
            "2026-10": 1200_00,
            "2026-11": 600_00,
            "2026-12": 1500_00,
        }.items()
    }
    bill = PlannedFlow("x", date(2027, 3, 31), "Tax bill 2026", 9000_00, "outflow")
    p = project(
        date(2026, 12, 14),
        10000_00,
        date(2026, 12, 15),
        pays(),
        [rent, moto, pot, tax],
        card,
        [bill],
    )
    assert p.end == date(2027, 12, 14) and len(p.daily) == 366
    flows = {(f.day, f.label): f for f in p.flows}
    assert flows[(date(2026, 12, 18), "Salary (net pay)")].amount_minor == 5000_00  # 20th: Sunday
    assert flows[(date(2027, 2, 19), "Bonus (as last year, net)")].amount_minor == 3000_00
    assert flows[(date(2026, 12, 25), "Card bill (2026-11)")].amount_minor == -600_00  # actual
    running = flows[(date(2027, 1, 25), "Card bill (2026-12)")]
    assert running.amount_minor == -1500_00 and not running.estimated  # above the average
    assert flows[(date(2027, 2, 25), "Card bill (2027-01)")].amount_minor == -900_00  # average
    assert flows[(date(2027, 11, 1), "Moto")].amount_minor == -600_00
    assert (date(2026, 12, 1), "Rent") not in flows  # before the start
    assert flows[(date(2027, 3, 31), "Tax bill 2026")].amount_minor == -9000_00

    # Reserve: rent 12 x 2'000 + moto 600 + tax 12 x 1'000 + card bills, over 12 months.
    cards = sum(-f.amount_minor for f in p.flows if f.kind == "card")
    assert p.reserve_minor == round((24000_00 + 600_00 + 12000_00 + cards) / 12)
    low_day, low = p.lowest
    assert p.free_to_move_minor == low - p.reserve_minor
    assert sum(f.amount_minor for f in p.flows) == p.daily[-1][1] - 10000_00
    if p.first_below_reserve is not None:
        assert p.free_to_move_minor < 0


def test_projection_from_the_database(tmp_path: Path) -> None:
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repo = Repository(database)
        cash = repo.create_account("Cash", AccountSide.ASSET, "cash", "Checking")
        card = repo.create_account("Card", AccountSide.LIABILITY, "credit_card", "Cards")
        assert cash_projection(repo, cash) is None  # no balance yet
        repo.set_balance(date(2026, 12, 14), cash, 20000_00)
        from test_ledger import row, statement

        repo.commit_statement(card, statement(row(5, -100_00, "SHOP"), row(6, 500_00, "PAY")))
        assert card_spending_by_month(repo) == {M("2026-03"): 100_00}  # the payment is ignored
        repo.add_fixed_cost(
            "Rent", "spending", "Housing", 2000_00, "monthly", Month(2026, 1), None, 28
        )
        repo.add_planned_flow(date(2027, 4, 30), "Tax bill", 5000_00, "outflow")
        p = cash_projection(repo, cash, today=date(2026, 12, 15))
        assert p is not None and p.start == date(2026, 12, 14) and p.start_minor == 20000_00
        assert [f.label for f in p.flows][:2] == ["Rent", "Rent"]
        assert p.flows[0].day == date(2026, 12, 28)
        with pytest.raises(Exception, match="between 1 and 31"):
            repo.set_fixed_cost_day(repo.fixed_costs()[0].id, 32)


def test_cash_projection_screen(app) -> None:  # noqa: F811
    context, page, ids = app
    context.change(lambda r: r.set_balance(date(2026, 12, 14), ids["cash"], 15000_00))
    context.change(
        lambda r: r.add_fixed_cost(
            "Rent", "spending", "Housing", 2000_00, "monthly", Month(2026, 1)
        )
    )
    context.show(view("Cash projection"))
    texts = [str(c.value) for c in walk(context.body.content) if isinstance(c, ft.Text)]
    assert "Reserve (one month of outflows)" in texts and "Payments by month" in texts
    assert any(t.startswith("Ceiling (1.1 x the reserve)") for t in texts)
    assert any(t in ("Top-up needed", "Next transfer to investments") for t in texts)

    def add(label: str, amount: str, first: str, count: str = "1", estimated: bool = False):
        press(find(context.body.content, ft.OutlinedButton, "Add planned payment"))
        form = page.open_alert
        find(form, ft.TextField, "Label (e.g. Private Pilot License, Tax bill 2026)").value = label
        find(form, ft.TextField, "Amount each time (CHF)").value = amount
        find(form, ft.TextField, "First date (YYYY-MM-DD)").value = first
        find(form, ft.TextField, "Number of payments").value = count
        find(form, ft.Checkbox, "Estimated: the amounts may still change").value = estimated
        press(find(form, ft.FilledButton, "Save"))

    add("Tax bill", "4'000", "2027-03-31")
    assert page.last_message == "Tax bill added."
    add("Pilot licence", "2'500", "2027-03-31", "10", estimated=True)
    assert page.last_message == (
        "Pilot licence: 10 payments, CHF 25'000.00 from 2027-03-31 to 2027-12-31."
    )
    texts = [str(c.value) for c in walk(context.body.content) if isinstance(c, ft.Text)]
    assert "Tax bill" in texts and "Pilot licence" in texts and "estimated" in texts
    assert "10 payments, 10 left" in texts
    flows = context.read(lambda r: r.planned_flows())
    pilot = [f for f in flows if f.label == "Pilot licence"]
    assert [f.flow_date.month for f in pilot] == list(range(3, 13))
    assert pilot[1].flow_date == date(2027, 4, 30)  # the 31st falls on the month's last day
    assert pilot[2].title == "Pilot licence (3/10)" and all(f.estimated for f in pilot)

    # One payment changed once the schedule is known; the whole plan deleted at once.
    context.change(lambda r: r.update_planned_flow(pilot[0].id, date(2027, 3, 15), 3000_00))
    first = context.read(lambda r: r.planned_flows())[0]
    assert (first.label, first.flow_date, first.amount_minor) == (
        "Pilot licence",
        date(2027, 3, 15),
        3000_00,
    )
    context.change(lambda r: r.delete_planned_plan(pilot[0].plan_id))
    assert [f.label for f in context.read(lambda r: r.planned_flows())] == ["Tax bill"]


def test_loan_account_top_ups() -> None:
    from money_man.engine.cash_projection import project_loan_account

    start, end = date(2026, 12, 14), date(2027, 12, 14)
    instalments = [(add_months(date(2027, 1, 5), k), 1000_00) for k in range(12)]
    distributions = [(date(2027, m, 28), 1500_00) for m in (1, 4, 7, 10)]
    loan = project_loan_account("French", start, 2500_00, end, instalments, distributions)
    assert loan.floor_minor == 1000_00
    # 5 Jan: 1'500 left; 28 Jan: +1'500 = 3'000; 5 Feb: 2'000; 5 Mar: 1'000; 5 Apr: 0 < floor
    # -> top up to one instalment + the instalments before the next distribution (none
    # between 5 Apr and 28 Apr): 1'000.
    first_day, first = loan.top_ups[0]
    assert first_day == date(2027, 4, 5) and first == 1000_00
    assert all(a % 100_00 == 0 for _, a in loan.top_ups)
    assert loan.lowest_minor >= loan.floor_minor
    total_in = sum(f.amount_minor for f in loan.flows) + sum(a for _, a in loan.top_ups)
    assert total_in == -12 * 1000_00 + 4 * 1500_00 + sum(a for _, a in loan.top_ups)

    p = project(start, 20000_00, date(2026, 12, 15), pays(), [], {}, [], loan=loan)
    tops = [f for f in p.flows if f.kind == "top-up"]
    assert [(f.day, -f.amount_minor) for f in tops] == list(loan.top_ups)
    assert p.reserve_minor == round(sum(a for _, a in loan.top_ups) / 12)


def test_loan_account_from_the_database(tmp_path: Path) -> None:
    from decimal import Decimal

    from money_man.data.income_import import IncomeReceipt
    from money_man.engine.loan import LoanTerms
    from money_man.engine.real_estate import Loan
    from money_man.services.cash_projection import LOAN_ACCOUNT_KEY

    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repo = Repository(database)
        cash = repo.create_account("Cash", AccountSide.ASSET, "cash", "Checking")
        french = repo.create_account("French", AccountSide.ASSET, "cash", "Checking")
        debt = repo.create_account("Loan", AccountSide.LIABILITY, "mortgage", "Loans")
        repo.set_balance(date(2026, 12, 14), cash, 20000_00)
        repo.set_balance(date(2026, 12, 14), french, 500_00)
        repo.set_fx_rate("EUR", date(2026, 12, 14), Decimal("0.93"))
        terms = LoanTerms(Decimal(100000), Decimal("0.024"), 120, 0, date(2026, 1, 5))
        repo.save_loan(Loan(debt, "EUR", terms))
        repo.commit_income_receipts(
            [
                IncomeReceipt(
                    "a",
                    "scpi_distribution",
                    date(2026, 7, 31),
                    Decimal(1500),
                    "EUR",
                    1400_00,
                    Decimal("0.93"),
                    "entered",
                ),
            ]
        )
        before = cash_projection(repo, cash)
        assert before is not None and before.loan is None  # no loan account chosen
        repo.set_setting(LOAN_ACCOUNT_KEY, french)
        p = cash_projection(repo, cash, today=date(2026, 12, 15))
        assert p is not None and p.loan is not None and p.loan.name == "French"
        assert [d for d, _ in p.loan.top_ups][0] == date(2026, 12, 15)  # 500 < one instalment
        assert any(f.day == date(2027, 7, 31) for f in p.loan.flows if f.kind == "scpi")
        assert sum(1 for f in p.flows if f.kind == "top-up") == len(p.loan.top_ups)


def test_transfers_to_investments_keep_the_low_point_under_the_ceiling() -> None:
    from money_man.engine.cash_projection import CEILING_FACTOR, SWEEP_MINIMUM

    rent = FixedCost("r", "Rent", "spending", "Housing", 3000_00, "monthly", M("2025-01"), None, 1)
    salary = [Pay(M(f"2026-{m:02d}"), date(2026, m, 20), 5000_00) for m in range(1, 12)]
    p = project(date(2026, 12, 14), 30000_00, date(2026, 12, 15), salary, [rent], {}, [])
    assert p.reserve_minor == 3000_00 and p.ceiling_minor == round(3000_00 * CEILING_FACTOR)
    transfers = p.transfers
    assert transfers and transfers[0].day == date(2026, 12, 18)  # payday, a Friday
    assert all(-t.amount_minor >= SWEEP_MINIMUM and t.amount_minor % 100_00 == 0 for t in transfers)
    # After the first transfer, no day goes below the reserve, and each month's low point
    # (the day before payday) is at most the ceiling (plus the CHF 100 rounding).
    assert p.lowest[1] >= p.reserve_minor
    balances = dict(p.daily)
    assert balances[date(2027, 1, 19)] <= p.ceiling_minor + 100_00

    # A big bill ahead holds the transfers back: every day stays at or above the reserve.
    bill = PlannedFlow("b", date(2027, 6, 30), "Tax bill", 20000_00, "outflow")
    held = project(date(2026, 12, 14), 30000_00, date(2026, 12, 15), salary, [rent], {}, [bill])
    assert sum(t.amount_minor for t in held.transfers) > sum(t.amount_minor for t in transfers)
    assert held.lowest[1] >= held.reserve_minor


def test_estimated_instalments_in_the_projection() -> None:
    from money_man.engine.cash_projection import Flow, PlannedFlow

    licence = PlannedFlow(
        "p", date(2027, 3, 31), "Pilot licence", 2500_00, "outflow", "plan", True, 2, 10
    )
    assert licence.title == "Pilot licence (2/10)"
    assert Flow(licence.flow_date, licence.title, licence.signed_minor, "planned", True).estimated


def test_old_one_offs_become_plans_of_one(tmp_path: Path) -> None:
    from money_man.data.database import MIGRATIONS

    with Database(tmp_path / "old.sqlite3") as database:
        database.migrate([m for m in MIGRATIONS if m[0] < "021"])
        database.connection.execute(
            "INSERT INTO planned_flows(id, flow_date, label, amount_minor, direction) "
            "VALUES ('x', '2027-05-31', 'Tax bill', 320000, 'outflow')"
        )
        database.connection.commit()
        assert database.migrate()[0] == "021_planned_payment_plans"
        flows = Repository(database).planned_flows()
    assert [(f.plan_id, f.count, f.estimated) for f in flows] == [("x", 1, False)]


def test_transfers_are_split_like_the_forecast() -> None:
    from money_man.ui.cash_projection_page import _split

    weights = [("House", 88.0), ("Investment for PPL", 10.0), ("Investment for Driving", 2.0)]
    assert _split(6000_00, weights) == [
        ("House", 5280_00),
        ("Investment for PPL", 600_00),
        ("Investment for Driving", 120_00),
    ]
    assert sum(part for _, part in _split(1001_01, weights)) == 1001_01  # the rest goes last


def test_a_salary_dated_on_a_weekend_is_paid_the_friday_before() -> None:
    # The December payslip says 20.12.2026, a Sunday: the salary arrived on Friday 18.12,
    # already in that day's balance, so it is not expected again.
    pays = [
        Pay(M("2026-11"), date(2026, 11, 20), 6000_00),
        Pay(M("2026-12"), date(2026, 12, 20), 6000_00),
    ]
    p = project(date(2026, 12, 18), 10000_00, date(2026, 12, 18), pays, [], {}, [])
    salaries = [f.day for f in p.flows if f.kind == "salary"]
    assert date(2026, 12, 20) not in salaries and date(2026, 12, 18) not in salaries
    assert salaries[0] == date(2027, 1, 20)  # a Wednesday: on its day
    assert date(2027, 2, 19) in salaries  # 20.02.2027 is a Saturday: the Friday before

    # A balance taken the day before still sees it coming, on the Friday.
    p = project(date(2026, 12, 17), 10000_00, date(2026, 12, 17), pays, [], {}, [])
    assert [f.day for f in p.flows if f.kind == "salary"][0] == date(2026, 12, 18)


def test_the_budget_replaces_the_average_from_its_year() -> None:
    card = {M(f"2026-{m:02d}"): 900_00 for m in range(8, 12)}
    found = project(
        date(2026, 12, 21),
        9000_00,
        date(2026, 12, 21),
        pays(),
        [],
        card,
        [],
        card_ahead=(M("2027-01"), 1500_00),
    )
    bills = {f.label: -f.amount_minor for f in found.flows if f.kind == "card"}
    assert bills["Card bill (2026-12)"] == 900_00  # still the average of the last 3 months
    assert bills["Card bill (2027-01)"] == bills["Card bill (2027-10)"] == 1500_00
    assert found.card_average_minor == 1500_00
