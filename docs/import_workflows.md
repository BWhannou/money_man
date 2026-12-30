# Import and Privacy Workflow

## Synthetic fixture

Tests use `tests/fixtures/balance_sheet.json`. It contains invented accounts, snapshots,
transfers, prices, and equity-plan cycles only, plus the expected totals the tests check. It must not be replaced with personal workbook or bank data.

## Workbook import (`money-man-import`)

1. Read stored values only (`openpyxl`, `data_only=True`); formulas and macros are never run.
   The workbook is never modified.
2. `Balance sheet`: accounts are the labelled rows under the mapped group headers
   (Checking, Saving, Investment, Retirement, Family Accounts, Real Estate; Credit Cards,
   Mortgage Loan). Their sum must match `Total Assets` / `Total Liabilities`, otherwise an
   account sits outside the mapped groups and the import is refused.
3. `snapshots` columns A:D (Date, BS side, Item, Amount): the dated balance history.
   - an item not on the Balance sheet becomes a closed account (group "Closed accounts");
   - a row on the other side than its account (e.g. an overdraft listed as a liability) is
     imported with its sign flipped; net worth is unchanged;
   - a blank amount is imported as 0;
   - amounts are rounded to the centime (half to even); float noise is not reported.
4. `Graphs` columns A:D: the workbook's net worth per date. Each imported snapshot must
   match it within half a centime per rounded amount, otherwise the import is refused.
   Refresh the pivot table in Excel if it is out of date.
5. The preview prints counts, the last reconciled dates, warnings, and errors. Nothing is
   written without `--commit`.
6. On commit: back up a non-empty database, then write everything in one transaction with an
   `import_batches` record. Accounts are matched on `source_name`; a rename in the app is
   kept. Workbook snapshots are replaced; a snapshot entered in the app on the same date is
   kept and the workbook one skipped.

## Statement import (`money-man-import-statement`, Transactions screen)

1. The layout is detected from the header: Swisscard CSV (English or
   French export), UBS credit-card CSV (French
   export checked; English and German headers mapped by name), Revolut statement (XLSX or
   CSV). Other files are refused.
   The UBS current account is read from its CSV or its English "Account transactions" PDF.
   The PDF checks every balance against the next (a gap is an error) and holds at most 500
   transactions. It never names Revolut: a plain "credit" from the account holder's own name
   is assumed to come from there. Those of days no earlier statement covers are listed in the
   preview, to untick; on days already covered the earlier import is kept. The CSV names
   Revolut, so prefer it. The CSV also has the payment references, by which a payment to Wise
   under the holder's own name is known (setting `trips.wise_references`, learned from the
   payments that name Wise); the PDF has none and misses it.
2. Rows are read into date, positive amount, direction, description, merchant, and bank
   category. Not read: card and account numbers, cardholder names.
3. Skipped and reported: rows that are not final (pending, declined), rows in a currency
   other than CHF (Revolut's are converted, see below), other Revolut products than `Current`,
   the UBS total row. Garbled accents in Swisscard files (`GENÃˆVE`) are repaired.
4. Preview: row count, period, money in and out, and every skipped group. Errors (an
   unreadable date or amount) block the import.
5. Commit, into the chosen account: a backup first; rows whose fingerprint already exists are
   skipped (an overlapping statement imports only its new rows); category rules applied;
   each row matched to a recorded transfer of the same account, direction, and amount up to
   4 days apart. One import batch per file; "Undo" removes its rows.

6. Into a credit-card account, money in (repayments, cashback) is marked excluded, neither
   income nor expense. Kept as they are: a credit linked to a transfer, and a refund that a
   rule puts in an expense category (it lowers spending). "Count as income or spending" on
   Transactions undoes it for one row. Migration 013 applied the same rule to the card
   credits imported before.
7. A card payment into Revolut (its description or merchant says so) is marked excluded too,
   when the app has a Revolut account: it is a transfer, and the Revolut statement has what
   is spent from there ([cash_flow.md](cash_flow.md)). Only the rows being imported are marked; the
   same menu undoes it for one row.

### Revolut: every currency together

Revolut exports one file per currency. Pick them all in one import: they are read as one
account, in CHF.

- **Rates:** an exchange is in two files, once on each side, at the same second. Each row takes
  the rate of the nearest exchange of its currency; a currency bought with EUR goes through
  EUR. The original amount is kept (`original_amount`) and shown under the description.
- **Exchanges** are not imported. One found on one side only is reported: a currency's file is
  missing, or the money went to Revolut savings or a cash fund. Rows in a currency without any
  exchange are skipped, with a warning.
- **The user's own money** (top-ups by card, savings, investments, transfers to and from the
  user's own name) is marked excluded. The name is guessed from the file, confirmed in the
  preview, and kept in the setting `revolut.own_name`. All its words must match: a relative
  with the same surname is someone else.
- **Categories:** the rules, then the merchant's name (`MERCHANTS` in
  `engine/card_categories.py`), as Revolut gives no merchant type. Cash withdrawals go to
  "Cash". Money to or from people has none.
- **Again:** a row is known by its original amount, time and text, not by its CHF amount: a
  later export may have a nearer exchange. Overlapping files picked together count once.
- **Period:** from the files' names (the days every currency covers), else the rows.

A card repayment can also be marked as a transfer from the paying account: an existing
matching transfer is reused, otherwise one is recorded, and the paying account's line is
linked too if its statement was imported.

## Budget import (`money-man-import-budget`)

Reads the workbook's Budget sheet by its labels: the Revenue lines (income categories), the
"Category | Expected Amount" table (expense categories), and the Swiss Card
"Registered Category | Category" table (bank-category rules; a bank category pointing to
several categories is skipped). Budgets apply from `--from-month` (default: this month).
Existing categories are matched by name. Not imported: the target saving rate and the
planned investments. Preview first, `--commit` to write, after a backup.

## Equity plan import (`money-man-import-equity`, Equity plan screen)

Reads the UBS equity portal export `PortfolioDetails.csv`. Everything above the column header
row (participant name, user ID, disclaimer) is skipped; only a date ("25 Oct 2026") is taken
from it as the export date. Rows: `shares`/`Purchase` = purchase; an RSU `Award` granted on a
purchase date of the same plan year for exactly 1/3 of it = its match; other RSU awards =
dividend equivalents; `shares`/`Award` = delivery at vesting. Nothing outstanding means
vested if the vesting date has passed, forfeited otherwise. The preview shows, per plan year,
shares bought and still restricted, matched, dividend equivalents, delivered, and the
measured withholding. The commit replaces the plan, after a backup.

The export also gives the employer-shares balance: the outstanding plus available quantities
of the `shares` rows (purchases and delivered shares; RSUs are not counted, as they are not
shares yet) times the UBS share price, fetched from Yahoo (`UBSG.SW`) during the import and
saved with it. If Yahoo cannot be reached, the latest stored price is used, then the
export's own price, and the preview says which. The preview shows that value next to the
balance-sheet amount, and the commit records it as the account's balance on the day of the
export month's update: the latest snapshot in that month, or the export date if the month
has none. So a fresh export each month updates the new month's balance sheet.
`--keep-balance` (or unticking the box on the screen) leaves the balance alone.

## Payslip import (`money-man-import-payslip`, Cash flow screen "Import payslips")

Reads UBS payslip PDFs ("Décompte de paie"). Only the pay lines below the "Libellé" column
header and the pay month in the title are read: the name, address, personnel number and bank
account are never read or stored. From the summary lines: `BRUT` (gross), `Charges sociales`
(of which `Plan de rentes`, the pillar 2 contribution), `Impôt à la source` less `Impôt à la
source payé` (the month's withholding tax), `Contribution salaire EP` and `Contribution Cash A. EP` (equity plan, from salary and as a cash buy-in),
`Indemnités et retenues` (any rest is "other"), `Net à payer` and its value date. The
importer checks gross - social charges - deductions = net pay and refuses a payslip that does
not add up. The preview lists each month; the commit (after a backup) stores them. A new
payslip supersedes the one stored for its month (for example a corrected payslip), and the
preview and the result say which months are replaced. Of several files for one month in the
same import, the last one is kept.

## SCPI income (Cash flow screen, ⋮ "Add SCPI income")

Each distribution is entered by hand when it arrives: the date and the amount in EUR. It is
valued in CHF at the EUR/CHF close of its month (Yahoo history, `EURCHF=X`), else at the
latest stored rate (the message says so), or at a rate typed in the form. The form lists the
latest distributions, each with a delete button. The same date and amount are stored once.

Past distributions can be imported once from the workbook with `money-man-import-scpi-income`, which
reads the distributions table of the workbook's `snapshots` sheet (columns `dateOp`, `label`,
`amount`, in EUR) and values each in CHF at the EUR/CHF close of its month (Yahoo history,
`EURCHF=X`), else at the latest stored rate (the preview says so). Distributions already
stored are kept, so it can be re-run after adding a row to the workbook.

## Equity sale import (`money-man-import-equity-sale`, Equity plan screen)

Reads Equatex "Confirmation of sale" PDFs (default: every PDF in "Net Worth Data/Equity plan/sales"). Only
the figures are read: transaction ID, instrument, execution and settlement dates, quantity,
sale price, proceeds, total debits, net proceeds, and the lot lines (grant date, quantity,
proceeds). The letter head (name, address, user ID) and the payee bank account are not, and
the file name, which contains the user ID, is not stored. Checks: the lots add up to the
quantity, proceeds minus debits equal the net proceeds, quantity x price is the proceeds.
Each lot is traced by its grant date to a purchase or a delivery of the imported plan;
a lot that matches neither, or more shares sold than the plan holds, is an error. A
confirmation already imported is skipped. Each commit makes a backup first.

## Investments import (`money-man-import-investments`, Investments screen)

Reads the workbook's Investments sheet. The instruments are Excel linked "Stocks" values that
openpyxl reads as `#VALUE!`; their ticker, name, type, and currency come from the workbook's
rich-data parts. Asset classes come from the `=SUM(Dx:Dy)` formulas in column B. The sheet
keeps values in USD; they are converted with the Balance sheet's linked USD/CHF rate. The
employer share (UBSG) is left to the equity plan; rows without units and without target are
skipped. The preview compares the total with the chosen account's balance; `--account` and
`--as-of` (price date) apply on `--commit`, which replaces that account's positions.

## UBS positions export (Investments screen, "Import UBS export")

In UBS e-banking, export each portfolio's positions (CSV; a key4 pot, a custody account).
One or more files at once. Each portfolio goes into an account, chosen once and remembered
(setting `ubs.portfolio.<number>`). Each security is matched with an instrument the app
knows: by ISIN; by the symbol Yahoo's search gives for the ISIN (a ticker such as `VT`); by
the same number of units in the account; else a new instrument named by its ISIN. The
preview shows each match, units and cost before and after.

The import sets each position's units and cost to UBS's (cost value in CHF, whole francs),
keeps the allocation rules and asset classes, sets a fund no longer listed to 0 units, and
keeps the fund account's cash as `CASH-CHF`. UBS's price is stored on its date unless one
is already there (a foreign security at the export's exchange rate). A backup is made first.
The import is recorded per account (`import_batches`, format `ubs_positions`): the accounts
table shows the date, and December's checklist asks for this year's export. Between
exports, units come from purchases (by the rule or by hand): estimates the export corrects.

## UBS transaction list (Investments screen, "Import UBS transactions", yearly)

In December, in UBS e-banking, export each portfolio's transactions (CSV) from 01.12 of the
previous year to today, all transaction types. One or more files at once; each portfolio
goes into its account, chosen once and remembered (the same setting as the positions
export). Per row: a trade ("Purchase from issue", "Sale", "Redemption") is units x price, to
the centime ("Trans. value" is rounded to the franc); a distribution ("Dividend...",
"Capital gain...") is the amount in "Number/Amt.". Purchases count as money in, sales and
redemptions as money out, distributions as market (they stay in the portfolio); any other
row (a fee) is listed in the preview and left out. A backup is made first; importing the
same period again replaces the account's flows of that period.

The list also checks the trades recorded in the app during the year (Investments screen,
"Invest" or a purchase by hand): a bank trade matches a recorded one of the same fund and
direction within 7 days, and within CHF 1 or for the same number of units. The preview lists the bank's trades not recorded, the
amounts that differ and the app's trades the bank does not have. "Correct the app's trades
to the bank's" records the missing ones, sets the differing ones to the bank's amount and
units, and removes the others (with their transfer), so the cash flow statement's
"Investment buys less sales" is the bank's for the period, backwards. Positions are left as
they are (the positions export sets them); a trade recorded this way is only deleted by
"Undo". For 2026, when no trade was recorded, this records the year's trades at once.
A trade of a fund sold before the positions export adds the fund as an instrument,
without a position. A trade recorded in the app in the list's last 7 days that the bank
has not booked yet is listed as pending and kept, never removed. The preview and the
account's Trades section net the trades per day.

The Overview checks the year account by account: investment accounts with their lists
(imported yearly, a list keeps checking the windows that end up to a year after its last
day, the trades recorded in the app covering the time since; a trade of its last 7 days
that the bank has not booked yet counts too);
the others (pension, 3a, the equity plan, real estate, loans) with what the app records
of the money put in (payslips and the employer's part, standing orders, vested shares less
sales, the loan schedule, transfers). "Count as a loss" on an account's row (a
crowdfunding loan not repaid) puts its change apart from the market, as a loss.

The Overview then checks the year-on-year split: for each account whose imported period
covers the whole year window, market = change in value - money put in (dated by booking,
which is what a balance sees). Cash, savings and card accounts have no market part; the
other accounts are listed as not checked yet. The tile shows "checked: n of m accounts";
once every account with a market part is checked, it shows the checked split instead of the
statement's estimate. Money is assumed to come from outside the portfolio: a dividend
reinvested by a later purchase is counted twice (once as market, once as money in), a small
error. December's checklist asks for this year's lists.

## Pillar 3a check (Investments screen, "Check the 3a (PDF)", yearly)

Each UBS 3a account's transaction list, saved as PDF from UBS e-banking ("Account
transactions"). Read: the account number's last 4 digits, the list's date, the cash balance,
the units bought, sold and reinvested per fund, the payments in, the administration fees,
the distributions. Not read: names, addresses, the full account number. The check compares
them with the units the app estimated each month and sets the confirmed ones, after a
backup: `docs/pillar3a.md`.

## Real-estate import (`money-man-import-real-estate`, Real estate screen)

Reads the workbook's Amortization sheet (loan amount, annual rate, total term, deferral, monthly
insurance, and the first schedule date) and, on the Balance sheet, the values next to
"Haircut" (the multiplier 0.945 means a 5.5 % haircut), "Valeur de retrait" and "Number of
shares", the row whose loan cell refers to the Amortization sheet (asset name in column A,
loan name left of the loan cell), and the linked EUR/CHF rate. The preview compares the
computed CHF values with the balance sheet's. The commit stores the holding, the loan terms,
and the rate, after a backup; the accounts are matched by name.

## Snapshots

For accounts without transaction detail, users enter the current value. Consecutive
snapshots derive an estimated net balance change. The UI must label the result as an
estimate and exclude it from exact transaction totals until reconciled.

## Price fetch (`money-man-fetch-prices`, Investments screen "Fetch prices (Yahoo)")

Fetches the latest daily close from Yahoo Finance for the held positions, the FX rates
(`EURCHF` and the like) and the employer share. Only the ticker symbols are sent. Each
instrument remembers the Yahoo symbol it was found under; without one, the SIX listing
`<ID>.SW` is tried before the bare `<ID>` (a bare European ETF ticker can be an unrelated US
security), and FX instruments use `<ID>=X`. Quotes in another currency are converted with
Yahoo's `<CUR>CHF=X` rate of the same fetch (pence are divided by 100). The preview shows
Yahoo's name, the close, the CHF price and the change since the stored price, and warns
about moves above 15 %, often a wrong listing. Correct a symbol with
`--symbol ID=SYMBOL` or the dialog's "Symbol corrections". Saving writes the prices dated by
the close, source `yahoo`; balances are then set with Monthly update or the "Set the balance" button of the
Investments or Equity plan screen.

"Fetch price history (Yahoo, 5 years)" on the Investments screen stores the last close of
each month for the account's held positions, converted to CHF at the same month's
`<CUR>CHF=X` close. It feeds the chart "Today's units at past prices": the units held today
at each month's prices, from the first month in which every held instrument has a price
(the chart names the instrument whose history starts last). Above it, "Quarterly change in
value" shows the relative change of the account's balance per quarter, and "Money in and out
versus value change" splits it from the day trades are recorded in the app (see
[monthly_routine.md](monthly_routine.md)).
