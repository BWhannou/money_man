"""Read positions from the workbook's Investments sheet (ROADMAP.md Phase 4).

Layout, found by labels and formulas rather than fixed cells:

- the header row holds "Saving Repartition" (target weight), "Cost (+ Commission)",
  "Volume", "Price", "Current Value", "Expense Ratio";
- each position row has an Excel linked "Stocks" value in the column left of the target
  weight; its ticker, name, type, and listing currency are read from the workbook's rich-data
  parts (openpyxl only sees ``#VALUE!``);
- column B holds ``=SUM(Dx:Dy)`` over the rows of an asset class whose label is in column A
  of one of those rows;
- the table ends at the row whose Price column says "Total".

The sheet keeps cost and current value in USD and converts with the USD/CHF rate of the
Balance sheet (the linked "USD/CHF" value). Everything stored is CHF: value x rate, and the
price is that value divided by the quantity. The employer's own share (UBSG) is left out:
the equity plan tracks it.
"""

import re
import warnings
import zipfile
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from ..models.money import round_to_minor

EMPLOYER_TICKER = "UBSG"
_NS = {
    "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "rd": "http://schemas.microsoft.com/office/spreadsheetml/2017/richdata",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}
_PRICE_STEP = Decimal("0.000001")
_RATIO_STEP = Decimal("0.000001")


def _ratio(value: Decimal | None) -> Decimal | None:
    """Weights and expense ratios without float noise (0.0055000000000000005 -> 0.0055)."""
    return None if value is None else value.quantize(_RATIO_STEP).normalize()


@dataclass(frozen=True)
class StagedPosition:
    instrument_id: str
    name: str
    instrument_type: str | None
    listing_currency: str | None
    asset_class: str
    quantity: Decimal
    price: Decimal  # CHF per unit
    value_minor: int
    cost_basis_minor: int
    target_weight: Decimal | None
    expense_ratio: Decimal | None


@dataclass
class InvestmentsImport:
    source_file: str
    usd_chf: Decimal | None = None
    positions: list[StagedPosition] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def total_minor(self) -> int:
        return sum(p.value_minor for p in self.positions)


# --- Excel linked data types -----------------------------------------------------------------


def linked_values(path: Path, sheet_name: str) -> dict[str, dict[str, str]]:
    """Cell reference -> properties of its linked data value (Ticker symbol, Name, ...)."""
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        if "xl/metadata.xml" not in names or "xl/richData/rdrichvalue.xml" not in names:
            return {}
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        sheet = next(
            (s for s in workbook.iter(f"{{{_NS['m']}}}sheet") if s.get("name") == sheet_name),
            None,
        )
        if sheet is None:
            return {}
        rid = sheet.get(f"{{{_NS['r']}}}id")
        target = next((r.get("Target") or "" for r in rels if r.get("Id") == rid), "")
        sheet_xml = archive.read("xl/" + target.lstrip("/").removeprefix("xl/")).decode()

        metadata = ET.fromstring(archive.read("xl/metadata.xml"))
        types = [t.get("name") for t in metadata.find("m:metadataTypes", _NS) or []]
        rich_blocks = []
        for future in metadata.findall("m:futureMetadata", _NS):
            if future.get("name") == "XLRICHVALUE":
                rich_blocks = [
                    int(bk.find(".//rd:rvb", _NS).get("i"))  # type: ignore[union-attr]
                    for bk in future.findall("m:bk", _NS)
                ]
        value_meta = []
        block = metadata.find("m:valueMetadata", _NS)
        for bk in block.findall("m:bk", _NS) if block is not None else []:
            rc = bk.find("m:rc", _NS)
            value_meta.append((types[int(rc.get("t")) - 1], int(rc.get("v"))))  # type: ignore

        structures = [
            [k.get("n") for k in s.findall("rd:k", _NS)]
            for s in ET.fromstring(archive.read("xl/richData/rdrichvaluestructure.xml"))
        ]
        values = []
        for rv in ET.fromstring(archive.read("xl/richData/rdrichvalue.xml")):
            keys = structures[int(rv.get("s"))]  # type: ignore[arg-type]
            values.append(dict(zip(keys, [v.text or "" for v in rv], strict=False)))

    cells: dict[str, dict[str, str]] = {}
    for match in re.finditer(r'<c r="([A-Z]+\d+)"[^>]*?\bvm="(\d+)"', sheet_xml):
        kind, index = value_meta[int(match.group(2)) - 1]
        if kind != "XLRICHVALUE":
            continue
        value = values[rich_blocks[index]]
        if "%cvi" in value:  # a linked entity pointing at its core record
            value = values[int(value["%cvi"])]
        cells[match.group(1)] = value
    return cells


# --- The sheet -------------------------------------------------------------------------------


def _number(value: Any) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
        return None
    return Decimal(repr(value)) if isinstance(value, float) else Decimal(value)


def _column(letter: str) -> int:
    index = 0
    for char in letter:
        index = index * 26 + ord(char) - 64
    return index


def _letter(index: int) -> str:
    letters = ""
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def parse_investments(
    values: list[tuple[Any, ...]],
    formulas: list[tuple[Any, ...]],
    linked: dict[str, dict[str, str]],
    usd_chf: Decimal | None,
    source_file: str = "",
) -> InvestmentsImport:
    staged = InvestmentsImport(source_file, usd_chf)
    if usd_chf is None or usd_chf <= 0:
        staged.errors.append("No USD/CHF rate found on the Balance sheet.")
        return staged

    def cell(rows: list[tuple[Any, ...]], r: int, c: int) -> Any:
        return rows[r][c] if r < len(rows) and c < len(rows[r]) else None

    header = next(
        (
            (r, row)
            for r, row in enumerate(values)
            if any(str(v or "").strip() == "Saving Repartition" for v in row)
        ),
        None,
    )
    if header is None:
        staged.errors.append("No 'Saving Repartition' header on the Investments sheet.")
        return staged
    top, labels = header
    columns: dict[str, int] = {}
    for c, label in enumerate(labels):
        text = " ".join(str(label or "").split())
        for key, wanted in (
            ("target", "Saving Repartition"),
            ("cost", "Cost (+ Commission)"),
            ("volume", "Volume"),
            ("price", "Price"),
            ("value", "Current Value"),
            ("expense", "Expense Ratio"),
        ):
            if text == wanted and key not in columns:
                columns[key] = c
    missing = {"target", "cost", "volume", "value"} - columns.keys()
    if missing:
        staged.errors.append(f"Investments sheet: columns not found: {', '.join(sorted(missing))}.")
        return staged

    # Asset classes: B = SUM(Dx:Dy) spans the class; its label is in column A of those rows.
    classes: dict[int, str] = {}
    for r, row in enumerate(formulas):
        formula = str(row[1] if len(row) > 1 else "" or "")
        match = re.fullmatch(r"=SUM\([A-Z]+(\d+):[A-Z]+(\d+)\)", formula.replace("$", ""))
        if not match:
            continue
        first, last = int(match.group(1)) - 1, int(match.group(2)) - 1
        label = next(
            (str(cell(values, i, 0)).strip() for i in range(first, last + 1) if cell(values, i, 0)),
            f"Class {r + 1}",
        )
        for i in range(first, last + 1):
            classes[i] = label

    # The linked value sits left of the target weight: 0-based index - 1, as a letter.
    instrument_column = _letter(columns["target"])
    for r in range(top + 1, len(values)):
        if str(cell(values, r, columns.get("price", -1)) or "").strip() == "Total":
            break
        ref = f"{instrument_column}{r + 1}"
        info = linked.get(ref)
        if info is None:
            continue
        ticker = (info.get("Ticker symbol") or "").strip()
        if not ticker:
            staged.errors.append(f"Investments row {r + 1}: the linked value has no ticker.")
            continue
        if ticker == EMPLOYER_TICKER:
            staged.notes.append(
                f"Row {r + 1}: {ticker} left out; the equity plan import tracks employer shares."
            )
            continue
        quantity = _number(cell(values, r, columns["volume"])) or Decimal(0)
        value_usd = _number(cell(values, r, columns["value"])) or Decimal(0)
        cost_usd = _number(cell(values, r, columns["cost"])) or Decimal(0)
        target = _ratio(_number(cell(values, r, columns["target"])))
        if quantity <= 0 and not target:
            staged.notes.append(f"Row {r + 1}: {ticker} has no units and no target; skipped.")
            continue
        value_chf = value_usd * usd_chf
        expense = (
            _ratio(_number(cell(values, r, columns["expense"]))) if "expense" in columns else None
        )
        staged.positions.append(
            StagedPosition(
                instrument_id=ticker,
                name=(info.get("Name") or info.get("_DisplayString") or ticker).strip(),
                instrument_type=info.get("Instrument type") or None,
                listing_currency=info.get("Currency") or None,
                asset_class=classes.get(r, "Other"),
                quantity=quantity,
                price=(value_chf / quantity).quantize(_PRICE_STEP) if quantity else Decimal(0),
                value_minor=round_to_minor(value_chf)[0],
                cost_basis_minor=round_to_minor(cost_usd * usd_chf)[0],
                target_weight=target,
                expense_ratio=expense,
            )
        )
    if not staged.positions:
        staged.errors.append("No position with a linked instrument on the Investments sheet.")
    return staged


def read_investments(path: Path) -> InvestmentsImport:
    from openpyxl import load_workbook

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        value_book = load_workbook(path, read_only=True, data_only=True)
        formula_book = load_workbook(path, read_only=True, data_only=False)
        try:
            if "Investments" not in value_book.sheetnames:
                staged = InvestmentsImport(path.name)
                staged.errors.append("The workbook has no 'Investments' sheet.")
                return staged
            values = [tuple(r) for r in value_book["Investments"].iter_rows(values_only=True)]
            formulas = [tuple(r) for r in formula_book["Investments"].iter_rows(values_only=True)]
            balance = [tuple(r) for r in value_book["Balance sheet"].iter_rows(values_only=True)]
        finally:
            value_book.close()
            formula_book.close()

    rate = linked_rate(path, balance, "USD/CHF")
    return parse_investments(values, formulas, linked_values(path, "Investments"), rate, path.name)


def linked_rate(path: Path, balance: list[tuple], name: str) -> Decimal | None:
    """The value next to the Balance sheet's linked cell named ``name`` (e.g. "EUR/CHF")."""
    for ref, info in linked_values(path, "Balance sheet").items():
        if (info.get("_DisplayString") or info.get("Name") or "").strip() == name:
            column, row = re.fullmatch(r"([A-Z]+)(\d+)", ref).groups()  # type: ignore[union-attr]
            r, c = int(row) - 1, _column(column)  # the value is in the next column
            return _number(balance[r][c]) if r < len(balance) and c < len(balance[r]) else None
    return None
