from dataclasses import replace
from datetime import date
from decimal import Decimal

from money_man.data.budget_import import parse_budget_sheet
from money_man.engine.budget import (
    RuleSpec,
    TransactionRow,
    TransferMove,
    budget_for_month,
    match_category,
    monthly_summary,
)
from money_man.engine.cash_flow import FlowEstimate, attach_exact_flows, covers

FOOD, RENT, SALARY = "food", "rent", "salary"
CATEGORIES = {FOOD: ("Food", "expense"), RENT: ("Rent", "expense"), SALARY: ("Salary", "income")}


def tx(n: int, day: int, signed: int, category: str | None = None, **kw) -> TransactionRow:
    return TransactionRow(
        id=f"t{n}",
        account_id=kw.pop("account", "cash"),
        transaction_date=date(2026, 3, day),
        amount_minor=abs(signed),
        direction="inflow" if signed > 0 else "outflow",
        description=kw.pop("description", f"row {n}"),
        category_id=category,
        category_kind=CATEGORIES[category][1] if category else None,
        **kw,
    )


def test_rules_description_beats_bank_category_and_longest_wins() -> None:
    rules = [
        RuleSpec("source_category", "grocery stores", FOOD),
        RuleSpec("description", "coop", FOOD),
        RuleSpec("description", "coop pronto fuel", RENT),
    ]
    assert match_category(rules, "COOP PRONTO FUEL 12", None, "GROCERY STORES") == RENT
    assert match_category(rules, "Coop-123 Lausanne", None, None) == FOOD
    assert match_category(rules, "Market", None, "Grocery Stores") == FOOD
    assert match_category(rules, "Market", None, None) is None


def test_budget_applies_from_its_month_until_changed() -> None:
    rows = [(FOOD, "2026-01", 500_00), (FOOD, "2026-04", 600_00), (RENT, "2026-05", 1500_00)]
    assert budget_for_month(rows, "2025-12") == {}
    assert budget_for_month(rows, "2026-03") == {FOOD: 500_00}
    assert budget_for_month(rows, "2026-05") == {FOOD: 600_00, RENT: 1500_00}


def test_month_reconciles_and_transfers_are_not_income_or_spending() -> None:
    rows = [
        tx(1, 1, 5000_00, SALARY),
        tx(2, 2, -1500_00, RENT),
        tx(3, 3, -120_00, FOOD),
        tx(4, 4, 20_00, FOOD),  # refund
        tx(5, 5, -45_00),  # uncategorized spending
        tx(6, 6, 10_00),  # uncategorized income
        tx(7, 7, -1000_00, transfer_id="tr1"),
        tx(8, 8, 50_00, excluded=True),
        replace(tx(9, 1, -999_00, FOOD), transaction_date=date(2026, 4, 1)),  # next month
    ]
    budgets = [(FOOD, "2026-01", 400_00), (SALARY, "2026-01", 5000_00)]
    moves = [
        TransferMove(date(2026, 3, 7), "cash", "investment", 1000_00),
        TransferMove(date(2026, 3, 8), "cash", "savings", 200_00),
    ]

    summary = monthly_summary("2026-03", rows, CATEGORIES, budgets, moves)

    assert summary.income_minor == 5010_00
    assert summary.expense_minor == 1500_00 + 100_00 + 45_00
    assert summary.transfer_net_minor == -1000_00
    assert summary.excluded_net_minor == 50_00
    signed_total = sum(t.signed_minor for t in rows[:8])
    assert (
        summary.income_minor
        - summary.expense_minor
        + summary.transfer_net_minor
        + summary.excluded_net_minor
        == signed_total
    )
    assert summary.saving_minor == 3365_00
    assert summary.saving_rate == Decimal("0.6717")
    assert summary.invested_minor == 1000_00  # savings account is not an investment
    assert summary.investment_rate == Decimal("0.1996")
    lines = {line.name: line for line in summary.lines}
    assert lines["Food"].actual_minor == 100_00 and lines["Food"].remaining_minor == 300_00
    assert lines["Rent"].budget_minor is None
    assert lines["Uncategorized spending"].actual_minor == 45_00
    assert lines["Uncategorized income"].actual_minor == 10_00
    assert summary.uncategorized == 2
    assert summary.transaction_count == 8


def test_no_income_means_no_rate() -> None:
    summary = monthly_summary("2026-03", [tx(1, 1, -10_00, FOOD)], CATEGORIES)
    assert summary.saving_rate is None


def test_coverage() -> None:
    d = date
    ranges = [(d(2026, 1, 1), d(2026, 1, 31)), (d(2026, 2, 1), d(2026, 2, 28))]
    assert covers(ranges, d(2026, 1, 5), d(2026, 2, 20))
    assert not covers(ranges, d(2026, 1, 5), d(2026, 3, 1))
    assert not covers(
        [(d(2026, 1, 1), d(2026, 1, 10)), (d(2026, 1, 12), d(2026, 2, 1))],
        d(2026, 1, 2),
        d(2026, 1, 20),
    )


def test_exact_part_of_an_estimated_flow() -> None:
    flow = FlowEstimate(
        "card",
        "Card",
        "credit_card",
        date(2026, 1, 31),
        date(2026, 2, 28),
        -500_00,
        300_00,
        0,
        -800_00,
        "medium",
    )
    other = FlowEstimate(
        "cash",
        "Cash",
        "cash",
        date(2026, 1, 31),
        date(2026, 2, 28),
        200_00,
        0,
        0,
        200_00,
        "medium",
    )
    transactions = [
        ("card", date(2026, 2, 3), -750_00, False),
        ("card", date(2026, 2, 10), 300_00, True),  # repayment = transfer leg: not counted
        ("card", date(2026, 1, 31), -99_00, False),  # before the period
    ]
    coverage = {"card": [(date(2026, 1, 25), date(2026, 3, 2))]}

    card, cash = attach_exact_flows([flow, other], transactions, coverage)

    assert card.exact_flow_minor == -750_00 and card.unexplained_minor == -50_00
    assert card.flow_type == "reconciled"
    assert cash.exact_flow_minor is None and cash.flow_type == "estimated"
    assert card.external_flow_minor == flow.external_flow_minor  # estimate unchanged


def budget_rows() -> list[tuple]:
    return [
        ("Revenue", None, None, None, None),
        (None, "Amount", "Date", "Target Saving Rate", 0.3),
        ("Salary", 6000, None, None, None),
        ("Side job", 250.5, None, None, None),
        ("Total", 6250.5, None, None, None),
        (None,) * 5,
        ("Expenses Budget", None, None, None, None),
        ("Category", "Expected Amount", "Actual Amount", "Registered Category", "Category"),
        ("Rent", 1800, 0, "GROCERY STORES", "Food"),
        ("Food", 700, 0, "CAFES", "Food"),
        ("Fun", None, 0, "CAFES", "Fun"),
        ("Total", 2500, 0, None, None),
        ("Investment", "Expected Amount", None, None, None),
    ]


def test_budget_sheet() -> None:
    staged = parse_budget_sheet(budget_rows(), "synthetic.xlsx")

    assert [(line.name, line.kind, line.amount_minor) for line in staged.lines] == [
        ("Salary", "income", 6000_00),
        ("Side job", "income", 250_50),
        ("Rent", "expense", 1800_00),
        ("Food", "expense", 700_00),
        ("Fun", "expense", 0),
    ]
    assert staged.rules == [("GROCERY STORES", "Food")]
    notes = " ".join(staged.notes)
    assert "CAFES" in notes and "0.3" in notes and "investments" in notes
    assert not staged.errors


def test_budget_sheet_errors() -> None:
    rows = [row for row in budget_rows() if row[0] != "Revenue"]
    rows[7] = ("Rent", "lots", 0, None, None)
    staged = parse_budget_sheet(rows)
    assert len(staged.errors) == 2
