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

## CSV import

1. Detect or select the account and column mapping.
2. Normalize date and amount values.
3. Calculate a fingerprint from stable source fields.
4. Preview new and duplicate rows.
5. Import only approved rows.

## Snapshots

For accounts without transaction detail, users enter the current value. Consecutive
snapshots derive an estimated net balance change. The UI must label the result as an
estimate and exclude it from exact transaction totals until reconciled.
