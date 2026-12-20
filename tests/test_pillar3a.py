"""The pillar 3a kept as sub-accounts: the transaction list reader, the monthly increments
and the yearly check. Invented accounts, funds and figures."""

from datetime import date
from decimal import Decimal as D
from pathlib import Path

from money_man.checklist import _pillar3a
from money_man.data.database import Database
from money_man.data.pillar3a_import import parse_pillar3a_list, same_fund
from money_man.data.repository import Repository
from money_man.engine.sub_accounts import increments
from money_man.models.account import AccountSide
from money_man.models.month import Month
from money_man.services.sub_accounts import apply_due_increments, check_lists

FUND_A = "UBS (CH) Example - Growth Fund Q"
FUND_B = "UBS (CH) Example - Bond Fund U"


def listing(account: str, created: str, cash: str, body: str) -> str:
    return (
        f"Pillar 3 - UBS Fisca 3a CHF {cash}\nAccount no. F30000{account} Current balance\n"
        f"Created on   {created}\nAccount transactions\n{body}\nPage 1/1"
    )


RECEIVING = listing(
    "1111",
    "20.12.2027",
    "1.50",
    """02
February 2027
Tuesday A achat de parts 4.000 x UBS (CH) Example - Growth Fund Q -400.00
Purchase
29
January 2027
Friday E entrÃ©e de paiement 400.00 Credit
16
March 2027
Monday R
réinvestissement 0.100 x UBS (CH) Example - Growth
Fund Q
-10.00
Reinvestment
D
distribution UBS (CH) Example - Growth Fund Q - 10.000 x 1.00
10.00
Dividend
23
March 2027
Tuesday F frais d'administration 01.01.2027 - 31.03.2027 -0.50 Deposit Fees
24
March 2027
Wednesday
vente de parts 0.005 x UBS (CH) Example - Growth Fund Q
0.50
Sale
01
January 2027
Friday A achat de parts 3.900 x UBS (CH) Example - Growth Fund Q -400.00
Purchase
05
December 2026
Saturday A achat de parts 9.000 x UBS (CH) Example - Growth Fund Q -900.00
Purchase""",
)


def test_the_list_is_read() -> None:
    found = parse_pillar3a_list(RECEIVING)
    assert (found.sub_account, found.created, found.cash_minor) == ("1111", date(2027, 12, 20), 150)
    kinds = [(t.day, t.kind, t.units) for t in found.trades]
    assert (date(2027, 2, 2), "purchase", D("4.000")) in kinds
    assert (date(2027, 3, 16), "reinvestment", D("0.100")) in kinds
    assert (date(2027, 3, 24), "sale", D("0.005")) in kinds
    assert found.funds() == [FUND_A]
    assert found.payments == [(date(2027, 1, 29), 400_00)]
    assert found.fees == [(date(2027, 3, 23), -50)]
    assert found.distributions == [(date(2027, 3, 16), FUND_A, 10_00)]
    assert same_fund(FUND_A, "UBS (CH) Example - Growth Fund Q")
    moved = parse_pillar3a_list(
        listing(
            "3333",
            "20.12.2027",
            "0.00",
            "Time period: Current year and last 2 years\n05\nOctober 2026\nSaturday S solde "
            "reporte 403.25 Payment Inbound\n11\nFebruary 2027\nTuesday T transfert 3a Selon "
            "le plan de distribution fonds libres 18.15\nPayment",
        )
    )
    assert moved.transfers == [(date(2026, 10, 5), 403_25), (date(2027, 2, 11), 18_15)]
    assert moved.period == (date(2025, 1, 1), date(2027, 12, 20))
    assert not same_fund(FUND_A, "UBS (CH) Example - Growth Fund by UBS key4")


def test_increments_start_the_month_after_the_payment() -> None:
    prices = {date(2026, 12, 31): D("100"), date(2027, 1, 31): D("125")}

    def price_on(_: str, day: date) -> D | None:
        before = [p for d, p in sorted(prices.items()) if d <= day]
        return before[-1] if before else None

    paid = [(Month(2026, 12), 400_00), (Month(2027, 1), 400_00), (Month(2027, 2), 400_00)]
    found, reached = increments(paid, {"A": D(1)}, price_on, Month(2026, 12), date(2027, 2, 15))
    assert [(i.day, i.units) for i in found] == [
        (date(2027, 1, 1), D("4.000")),  # December's payment, at the price of 31.12
        (date(2027, 2, 1), D("3.200")),  # January's, at 125
    ]
    assert reached == Month(2027, 2)  # February's payment buys on 1 March: not yet


def test_sub_accounts_grow_monthly_and_the_check_resets_them(tmp_path: Path) -> None:
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repo = Repository(database)
        account = repo.create_account("Pillar 3a", AccountSide.ASSET, "retirement", "Pension")
        for instrument, name in (("A", FUND_A), ("B", FUND_B)):
            repo.upsert_instrument(instrument, name, "Fund", "CHF")
        repo.save_position(account, "A", D("10"), 1000_00, "Stocks", D(1))
        repo.save_position(account, "B", D("50"), 5000_00, "Bonds")
        repo.set_price("A", date(2026, 12, 18), D("100"))
        repo.add_fixed_cost(
            "3a", "saving", None, 400_00, "monthly", Month(2026, 1), None, 31, account
        )
        other = listing("2222", "20.12.2026", "3.00", "")
        first_lists = [
            parse_pillar3a_list(RECEIVING.replace("20.12.2027", "20.12.2026")),
            parse_pillar3a_list(
                other.replace(
                    "Page",
                    f"16\nMarch 2026\nMonday D distribution {FUND_B} - 50.000 x 0.10 5.00\nPage",
                )
            ),
        ]
        # The first check: the app's units are the starting point.
        first = check_lists(repo, account, first_lists)
        assert first.receiving == "1111"
        units = {
            (f.sub_account, f.instrument_id): f.implied
            for c in first.lists
            for f in c.funds
            if f.instrument_id
        }
        assert units == {("1111", "A"): D("10"), ("2222", "B"): D("50")}
        repo.save_sub_account_check(
            account, units, {"1111": D("1.5"), "2222": D(3)}, date(2026, 12, 20), first.receiving
        )
        assert _pillar3a(repo, Month(2026, 12)).status == "done"  # type: ignore[union-attr]
        assert _pillar3a(repo, Month(2027, 12)).status == "todo"  # type: ignore[union-attr]
        # Each month's payment adds units on the 1st of the next, once.
        assert apply_due_increments(repo, date(2027, 2, 10)) == 2
        assert apply_due_increments(repo, date(2027, 2, 10)) == 0
        held = {p.instrument_id: p.quantity for p in repo.list_positions(account)}
        assert held == {"A": D("18"), "B": D("50"), "CASH-CHF": D("4.5")}
        # A year later: the list's trades since the check against the app's estimate.
        check = check_lists(repo, account, [parse_pillar3a_list(RECEIVING)], date(2027, 2, 10))
        fund = next(f for f in check.lists[0].funds if f.instrument_id == "A")
        assert fund.checked == D("10") and fund.app == D("18")
        assert fund.traded == D("3.900") + D("4.000") + D("0.100") - D("0.005")
        assert fund.gap == D("-0.005")
        months = {p.month: (p.estimated, p.bought) for p in check.lists[0].purchases}
        assert months[Month(2027, 1)] == (D("4.000"), D("3.900"))
        repo.save_sub_account_check(
            account,
            {("1111", "A"): fund.implied},
            {"1111": D("1.5")},
            date(2027, 12, 20),
            check.receiving,
            check.flows,
            check.period,
        )
        # The list's money in and distributions check the Overview's year-on-year split.
        assert check.period == (date(2026, 12, 5), date(2027, 12, 20))
        flows = [(f.flow_date, f.kind, f.amount_minor) for f in repo.account_flows()]
        assert flows == [
            (date(2027, 1, 29), "money in", 400_00),
            (date(2027, 3, 16), "distribution", 10_00),
        ]
        assert repo.flow_periods()[0].covers(date(2026, 12, 20), date(2027, 12, 19))
        held = {p.instrument_id: p.quantity for p in repo.list_positions(account)}
        assert held["A"] == D("17.995") and held["B"] == D("0")  # B was not in the lists
        # A purchase recorded by hand keeps its units through the next increment.
        position = next(p for p in repo.list_positions(account) if p.instrument_id == "A")
        repo.buy_units(position.id, D("2"), 200_00, date(2027, 12, 22))
        assert apply_due_increments(repo, date(2028, 1, 2)) == 1
        held = {p.instrument_id: p.quantity for p in repo.list_positions(account)}
        assert held["A"] == D("23.995")  # 17.995 + 2 by hand + 4 on 1 January
