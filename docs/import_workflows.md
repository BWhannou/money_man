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

1. The layout is detected from the header: Swisscard CSV, UBS credit-card CSV (French
   export checked; English and German headers mapped by name), Revolut statement (XLSX or
   CSV). Other files are refused.
2. Rows are read into date, positive amount, direction, description, merchant, and bank
   category. Not read: card and account numbers, cardholder names.
3. Skipped and reported: rows that are not final (pending, declined), rows in a currency
   other than CHF, other Revolut products than the one chosen (default `Current`), the UBS
   total row. A Revolut fee becomes its own row; a Revolut currency exchange is marked
   excluded. Garbled accents in Swisscard files (`GENÃˆVE`) are repaired.
4. Preview: row count, period, money in and out, and every skipped group. Errors (an
   unreadable date or amount) block the import.
5. Commit, into the chosen account: a backup first; rows whose fingerprint already exists are
   skipped (an overlapping statement imports only its new rows); category rules applied;
   each row matched to a recorded transfer of the same account, direction, and amount up to
   4 days apart. One import batch per file; "Undo" removes its rows.

A card repayment arrives as money into the card account. Mark it as a transfer from the
paying account: an existing matching transfer is reused, otherwise one is recorded, and the
paying account's line is linked too if its statement was imported.

## Budget import (`money-man-import-budget`)

Reads the workbook's Budget sheet by its labels: the Revenue lines (income categories), the
"Category | Expected Amount" table (expense categories), and the Swiss Card
"Registered Category | Category" table (bank-category rules; a bank category pointing to
several categories is skipped). Budgets apply from `--from-month` (default: this month).
Existing categories are matched by name. Not imported: the target saving rate and the
planned investments. Preview first, `--commit` to write, after a backup.

## Snapshots

For accounts without transaction detail, users enter the current value. Consecutive
snapshots derive an estimated net balance change. The UI must label the result as an
estimate and exclude it from exact transaction totals until reconciled.
