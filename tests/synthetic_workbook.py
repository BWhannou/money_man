"""A synthetic workbook in the layout of Personal_Finance.xlsm. Invented values only."""

from datetime import datetime
from pathlib import Path
from typing import Any

JAN = datetime(2026, 1, 15)
FEB = datetime(2026, 2, 15)

# Net worth of the Balance sheet's current values: 109000.625 - 80200.004
CURRENT_NET_WORTH = 28800.621


def sheets() -> dict[str, list[list[Any]]]:
    balance = [[None] * 9 for _ in range(16)]

    def put(row: int, column: str, value: Any) -> None:
        balance[row - 1]["ABCDEFGHI".index(column)] = value

    put(1, "A", "Current Assets")
    put(1, "D", "Current Liabilities")
    put(1, "H", "Net Worth")
    put(1, "I", CURRENT_NET_WORTH)
    put(2, "A", "Checking Accounts")
    put(2, "D", "Credit Cards")
    put(3, "A", "Test current account")
    put(3, "B", 1000.5)
    put(3, "D", "Test credit card")
    put(3, "E", 200)
    put(4, "A", "Test second account")
    put(4, "D", "Other card")
    put(6, "A", "Saving Accounts")
    put(7, "A", "Test savings")
    put(7, "B", 5000)
    put(8, "A", "Total Current Assets")
    put(8, "B", 6000.5)
    put(8, "D", "Total Current Liabilities")
    put(8, "E", 200)
    put(10, "A", "Long Term Assets")
    put(10, "D", "Long Term Liabilities")
    put(11, "A", "Family Accounts")
    put(12, "A", "UBS shares")
    put(12, "B", 3000.125)
    put(13, "A", "Real Estate")
    put(13, "D", "Mortgage Loan")
    put(14, "A", "Test property")
    put(14, "B", 100000)
    put(14, "D", "Test mortgage")
    put(14, "E", 80000.004)
    put(16, "A", "Total Assets")
    put(16, "B", 109000.625)
    put(16, "D", "Total Liabilities")
    put(16, "E", 80200.004)

    history = [
        ["Date", "BS side", "Item", "Amount"],
        # Recorded on the wrong side: imported as -50 on the asset side.
        [JAN, "Liability", "Test current account", 50],
        [JAN, "Asset", "Test savings", 4000.333],
        # Not on the Balance sheet any more: a closed account.
        [JAN, "Asset", "Closed fund", 700],
        [JAN, "Liability", "Test mortgage", 81000],
        [JAN, "Liability", "Test credit card", None],
        # Binary floating-point noise, not real rounding.
        [FEB, "Asset", "Test current account", 1200.1000000000001],
        [FEB, "Asset", "Test savings", 4100],
        [FEB, "Asset", "UBS shares", 2500],
        [FEB, "Liability", "Test mortgage", 80500],
        [FEB, "Liability", "Test credit card", 150.25],
    ]

    graphs = [
        ["Sum of Amount", "Column Labels", None, None],
        ["Row Labels", "Asset", "Liability", "Diff"],
        [JAN, 4700.333, 81050, -76349.667],
        [FEB, 7800.1, 80650.25, -72850.15],
        ["Grand Total", None, None, None],
    ]
    return {"Balance sheet": balance, "snapshots": history, "Graphs": graphs}


def write(path: Path, data: dict[str, list[list[Any]]] | None = None) -> Path:
    import openpyxl

    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for name, rows in (data or sheets()).items():
        sheet = workbook.create_sheet(name)
        for row in rows:
            sheet.append(row)
    workbook.save(path)
    return path
