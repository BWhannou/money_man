from datetime import date

from money_man.data.repository import EntryRow
from money_man.engine.structure import account_groups
from money_man.models.account import AccountSide

DAY = date(2026, 12, 18)


def row(group: str, amount: int, side: AccountSide = AccountSide.ASSET, day: date = DAY):
    return EntryRow(day, f"{group}{amount}", "x", side, group, 0, amount)


def test_groups_in_the_waterfall_order() -> None:
    rows = [
        row("Real Estate", 131_00),
        row("Family Accounts", 131_00),
        row("Saving Accounts", 11_00),
        row("Checking Accounts", 9_00),
        row("Retirement Accounts", 136_00),
        row("Investment Accounts", 9_00),
        row("Investment Accounts", 0),
        row("Toys", 5_00),
        row("", 2_00),
        row("Mortgage Loan", 168_00, AccountSide.LIABILITY),
        row("Credit Cards", 1_00, AccountSide.LIABILITY),
        row("Real Estate", 999_00, day=date(2026, 11, 20)),  # another day: ignored
    ]
    groups = [(g.side, g.name, g.amount_minor) for g in account_groups(rows, DAY)]
    assert groups == [
        (AccountSide.ASSET, "Checking + saving", 20_00),
        (AccountSide.ASSET, "Investment Accounts", 9_00),
        (AccountSide.ASSET, "Retirement Accounts", 136_00),
        (AccountSide.ASSET, "Family Accounts", 131_00),
        (AccountSide.ASSET, "Real Estate", 131_00),
        (AccountSide.ASSET, "Other assets", 2_00),
        (AccountSide.ASSET, "Toys", 5_00),
        (AccountSide.LIABILITY, "Credit Cards", 1_00),
        (AccountSide.LIABILITY, "Mortgage Loan", 168_00),
    ]
