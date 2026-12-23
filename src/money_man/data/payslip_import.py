"""Read a UBS payslip PDF ("Décompte de paie", French).

Only the pay lines below the column header and the pay month are read. The name, address,
personnel number and bank account at the top and bottom of the page are never read or
stored; the payslip is stored as "Payslip YYYY-MM".

Read from the summary lines (the "Montant" or "Somme" column, a trailing "-" is a deduction):

- ``BRUT``: gross salary;
- ``Charges sociales``: all social charges, including ``Plan de rentes`` (the employee's
  pillar 2 contribution, kept apart because it is saved);
- ``Impôt à la source`` minus ``Impôt à la source payé``: the withholding tax of the month
  (the payslip shows the cumulative tax of the year and what was already paid);
- ``Contribution salaire EP``: the equity-plan contribution (saved: it buys UBS shares);
- ``Indemnités et retenues``: tax, equity plan and any other item; the rest is ``other``;
- ``Net à payer`` and its value date; on a final payslip that deducts an advance paid
  earlier in the month (``Acompte``), the advance is added back: the month's pay.

A line marked ``*`` (``Rappel mois précédent(s)``) corrects an earlier month: it is added to
the line it follows. ``Plan bonus`` (the pension fund's bonus plan) is a pension
contribution, like ``Plan de rentes``.

The identity gross - social charges - (tax + equity plan + other) = net pay is checked.
"""

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from ..models.money import amount_text, round_to_minor
from ..models.month import month_text

_AMOUNT = re.compile(r"(\d{1,3}(?:'\d{3})*\.\d{2})(-?)")
# Accented letters can come out garbled from the PDF: match them with ".".
_MONTHS = {
    "janvier": 1,
    "f.vrier": 2,
    "mars": 3,
    "avril": 4,
    "mai": 5,
    "juin": 6,
    "juillet": 7,
    "ao.t": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "d.cembre": 12,
}
_LABELS = {
    "gross": r"BRUT",
    "social": r"Charges sociales",
    "pension": r"Plan de rentes",
    "pension_bonus": r"Plan bonus",
    "tax": r"Imp.t . la source(?! pay)",
    "tax_paid": r"Imp.t . la source pay.",
    "equity": r"Contribution salaire EP",
    "equity_cash": r"Contribution Cash A\. EP",  # a cash buy-in into the equity plan
    "withheld": r"Indemnit.s et retenues",
    "net_pay": r"Net . payer",
    "advance": r"Acompte",
}


@dataclass
class Payslip:
    month: date  # first day of the pay month
    pay_date: date | None = None
    gross_minor: int = 0
    social_minor: int = 0  # all social charges, pension included (positive = deducted)
    pension_minor: int = 0  # employee pillar 2 contribution
    tax_minor: int = 0  # withholding tax of the month
    equity_minor: int = 0  # equity-plan contributions: from salary, plus any cash buy-in
    other_minor: int = 0  # other deductions (+) or allowances (-)
    net_pay_minor: int = 0
    source_ref: str = ""
    issues: list[tuple[str, str]] = field(default_factory=list)

    @property
    def errors(self) -> list[str]:
        return [message for severity, message in self.issues if severity == "error"]

    @property
    def social_excl_pension_minor(self) -> int:
        return self.social_minor - self.pension_minor


def _minor(text: str, sign: str) -> int:
    value = round_to_minor(float(text.replace("'", "")))[0]
    return -value if sign == "-" else value


def _last_amount(lines: list[str], label: str) -> int | None:
    """The line's amount, with the recall lines (``*``) of the same label added; None when
    the label is not there."""
    pattern = re.compile(rf"^\s*(\*\s*)?{label}(?=\s|$)", re.IGNORECASE)
    total = None
    for line in lines:
        if pattern.search(line):
            amounts = _AMOUNT.findall(line)
            if amounts:
                total = (total or 0) + _minor(*amounts[-1])
    return total


def parse_payslip(text: str) -> Payslip:
    title = re.search(r"compte de paie\s*:\s*(\S+)\s+(\d{4})", text, re.IGNORECASE)
    month = None
    if title:
        name = title.group(1).lower()
        number = next((n for key, n in _MONTHS.items() if re.fullmatch(key, name)), None)
        if number:
            month = date(int(title.group(2)), number, 1)
    if month is None:
        slip = Payslip(date(1900, 1, 1))
        slip.issues.append(("error", "No pay month ('Décompte de paie: <mois> <année>')."))
        return slip
    slip = Payslip(month, source_ref=f"Payslip {month_text(month)}")
    lines = text.splitlines()
    header = next((i for i, line in enumerate(lines) if re.search(r"Libell", line)), None)
    if header is None:
        slip.issues.append(("error", "No 'Libellé' column header: not a payslip."))
        return slip
    body = lines[header + 1 :]
    found = {key: _last_amount(body, label) for key, label in _LABELS.items()}
    for key in ("gross", "social", "net_pay"):
        if found[key] is None:
            slip.issues.append(("error", f"No {_LABELS[key]!r} line."))
    if slip.errors:
        return slip
    slip.gross_minor = found["gross"] or 0
    slip.social_minor = -(found["social"] or 0)
    slip.pension_minor = -(found["pension"] or 0) - (found["pension_bonus"] or 0)
    slip.tax_minor = -(found["tax"] or 0) - (found["tax_paid"] or 0)
    slip.equity_minor = -(found["equity"] or 0) - (found["equity_cash"] or 0)
    withheld = -(found["withheld"] or 0)
    slip.other_minor = withheld - slip.tax_minor - slip.equity_minor
    slip.net_pay_minor = (found["net_pay"] or 0) + (found["advance"] or 0)
    value = re.search(r"Valeur\s+(\d{2})\.(\d{2})\.(\d{4})", "\n".join(body))
    if value:
        slip.pay_date = date(int(value.group(3)), int(value.group(2)), int(value.group(1)))
    expected = slip.gross_minor - slip.social_minor - withheld
    if expected != slip.net_pay_minor:
        slip.issues.append(
            (
                "error",
                f"Gross - charges - deductions = {amount_text(expected)}, but the net pay is "
                f"{amount_text(slip.net_pay_minor)}.",
            )
        )
    if slip.other_minor:
        slip.issues.append(
            ("warning", f"Other deductions or allowances: {amount_text(slip.other_minor)}.")
        )
    return slip


def read_payslip(path: Path) -> Payslip:
    from pypdf import PdfReader

    text = "\n".join(page.extract_text(extraction_mode="layout") for page in PdfReader(path).pages)
    return parse_payslip(text)
