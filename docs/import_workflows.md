# Import and Privacy Workflow

## Synthetic fixture

Tests use `tests/fixtures/balance_sheet.json`. It contains invented accounts and values
only. It must not be replaced with personal workbook or bank data.

## Workbook import

1. Copy the workbook outside the repository.
2. Read only supported sheets and stored values.
3. Build domain records in a staging database.
4. Show account mapping and validation results.
5. Commit atomically only after approval.
6. Preserve unsupported formulas and macros as warnings, never as guessed values.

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
