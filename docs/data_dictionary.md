# Data Dictionary

Schema version `008_real_estate_and_loans`. Update this file with every
migration.

## Conventions

| Rule | SQLite now | PostgreSQL (Stage 2) |
|---|---|---|
| Keys are app-generated strings (UUIDs for new rows) | `TEXT` | `uuid` / `text` |
| Money is integer centimes (`*_minor`) | `INTEGER` | `bigint` |
| Dates are ISO-8601 (`YYYY-MM-DD`), months `YYYY-MM` | `TEXT` | `date` / `text` |
| Timestamps | `TEXT` | `timestamptz` |
| Booleans | `INTEGER` 0/1 | `boolean` |
| Share quantities and weights that may be fractional | `TEXT` decimal string | `numeric` |
| Structured assumptions | `TEXT` JSON | `jsonb` |

All amounts are in CHF (single-currency assumption). Python code uses `Decimal`; see
`money_man.models.money` for the conversion, which rejects more than two decimals.

## Accounts

| Field | Meaning |
|---|---|
| `id` | Stable identifier |
| `name` | Display name |
| `side` | `asset` or `liability` |
| `account_type` | cash, savings, investment, retirement, real_estate, employee_equity, credit_card, mortgage, loan, other |
| `currency` | Always `CHF` (kept for future multi-currency support) |
| `active` | 1 if shown in current views |
| `institution` | Optional |
| `updated_at` | Set by the application on write |
| `source_name` | Label in the imported workbook; unique; matches the account on re-import |
| `group_name` | Balance-sheet group (e.g. "Saving Accounts", "Closed accounts") |
| `sort_order` | Display order (workbook order; closed accounts after 1000) |

## Balance snapshots and entries

A snapshot is a dated set of observed account values (`snapshot_date` is unique). An entry
holds one account's value (`amount_minor`, positive for both assets and liabilities). An
account missing from a snapshot is not inferred.

## Transfers

A movement between two of the user's own accounts: `from_account_id` → `to_account_id`,
`amount_minor > 0`, the two accounts must differ. Transfers are never income, spending, or
saving. A cash-to-mortgage principal repayment is a transfer.

## Transactions

An imported or entered cash movement: `direction` is `inflow` (money into the account, net
worth up) or `outflow`, `amount_minor` is positive. The same holds for a liability: a card
purchase is an outflow of the card account, a card repayment an inflow.

- `fingerprint`: unique; SHA-256 of account, date, direction, amount, description, an extra
  source key (Revolut timestamp), and the occurrence number of identical rows in the file.
  It prevents repeat imports while keeping two identical purchases on one day.
- `description`, `counterparty` (merchant), `source_category` (the bank's own category).
- `category_id`: the user's category. `category` (schema 001) is unused.
- `transfer_id`: the transaction is one leg of a transfer between own accounts.
- `excluded`: neither income nor expense (for example a currency exchange inside an account).
- `import_batch_id`: the statement import it came from; `note`: free text.

Each transaction is in exactly one bucket: transfer, excluded, income (income category, or
uncategorized inflow), or expense (expense category, or uncategorized outflow). So for a
month, `income - expenses + transfers + excluded = sum of signed transactions`.

## Estimated flows

Flows inferred from two snapshots of one account, stored for review:

```text
external_flow = balance_change - transfer_net - valuation_change
```

The database enforces this equation. `flow_type` is `estimated` or `reconciled`;
`confidence` is `low`, `medium`, or `high`; `reviewed` marks user approval.
`exact_flow_minor` (schema 005) is set, and `flow_type` is `reconciled`, when imported
statements of the account cover every day of the period: it is the sum of the account's
transactions in the period other than transfer legs. The estimate itself is unchanged, and
`external_flow - exact_flow` is shown as unexplained. Saving totals use the estimate only, so
nothing is counted twice.

## Categories and budgets

Categories are `income` or `expense`, optionally nested through `parent_id` (unused so far);
names are unique, case ignored. A budget row is one amount per category and month
(`YYYY-MM`); it applies from that month until a later row for the same category.

`category_rules` (schema 005): `match_field` is `description` (the lower-case `pattern` is
contained in merchant + description) or `source_category` (equal to the bank category, case
ignored). Description rules win over bank-category rules; the longest description pattern
wins. Rules are applied on import and when one is added, to uncategorized rows only.

## Positions and prices

Schema 006 rebuilt these tables (they were empty).

- `instruments`: `id` is the ticker symbol (`VT`, `UBSG`); `name`, `instrument_type`,
  `listing_currency` (informative only), `expense_ratio` (decimal string, 0.0006 = 0.06 %).
- `positions`: one instrument in one account: `quantity` (decimal string),
  `cost_basis_minor`, `asset_class` (free text, e.g. "Global stocks"), optional
  `target_weight` (decimal string, 0–1, share of that account's portfolio),
  `import_batch_id`. Unique per account and instrument.
- `prices`: one per instrument and date; `price` is a decimal string in **CHF per unit**
  (a foreign-listed fund is stored at its CHF value); `source` is `manual`, `workbook`, or
  `portal`. A position is valued at `quantity x` its latest price, rounded once to the
  centime; the account's positions reconcile with its balance-sheet balance within half a
  centime per position.

## Settings

`settings`: key/value text, e.g. `equity_plan.withholding_rate` (the user's withholding
assumption; absent means "use the rate measured on past deliveries").

## Equity plan (UBS Equity Plus)

Mirrors the portal export `PortfolioDetails.csv`; see ROADMAP.md section 5.

- `equity_plan_purchases`: one monthly purchase of whole shares. `plan_year` groups the
  purchases that vest together; `price` is the per-share cost as a decimal string (3 decimals);
  `restriction_date` is 1 March of `plan_year` + 3; `outstanding_quantity` drops to 0 when
  the shares are released.
- `equity_plan_awards`: notional shares (RSUs), quantities as decimal strings.
  `kind` is `match` (1 per 3 purchased, linked to its `purchase_id`), `dividend_equivalent`
  (yearly award on unvested notional shares), or `delivery` (whole shares delivered at vesting,
  net of withholding). `status` is `unvested`, `vested`, or `forfeited`. Unvested awards are
  excluded from headline net worth by default.
- Both reference the instrument `UBSG`; the export's market price is stored in `prices` on
  the export date (`source = 'portal'`). A re-import replaces the whole plan (the export is
  the full history); ids are derived from plan year, kind, and date, so they are stable.
- `equity_plan_sales` (schema 007): one Equatex confirmation of sale. `transaction_ref` is the
  broker's transaction ID (unique: a confirmation cannot be imported twice); `sale_date` is the
  execution date; `price` is CHF per share (decimal string); `proceeds_minor - fees_minor =
  net_minor` (fees: commissions, exchange fees, stamp tax).
- `equity_plan_sale_lots`: the sale's lines, each traced to a `plan_year` and a `source`:
  `purchase` (released purchased shares, grant date = purchase date) or `delivery` (grant
  date = the delivery date). `net_minor` is the lot's share of the net proceeds, fees split by
  quantity; the lots add up to the sale. Sold shares count at these net proceeds in the
  per-plan-year return; a re-import of the plan export keeps the sales.

## Real estate and loans (schema 008)

- `real_estate_holdings`: one per asset account. Value = `units` x `unit_value` x
  (1 - `haircut`) in `currency` (SCPI: the withdrawal value, "valeur de retrait"); optional
  `purchase_unit_price` and `purchase_date`; `loan_account_id` links the financing loan.
- `loans`: terms of an amortizing loan per liability account: `principal`, `annual_rate`
  (0.024 = 2.4 %), `term_months` (deferral included), `deferral_months` (no payment, interest
  capitalized monthly), `start_date` (month 1), `monthly_insurance`, `currency`. The
  schedule is computed (engine/loan.py), not stored; the balance on a day is the opening
  balance of that calendar month's instalment, as in the workbook.
- Exchange rates are prices of the instrument `<CUR>CHF` (e.g. `EURCHF`, CHF per EUR) in
  `prices`. All balance-sheet amounts stay in CHF.

## Goals

`metric` is `net_worth`, `saving_rate`, `debt_balance`, or `account_balance` (the last
requires `account_id`). `target_minor` is in centimes; for `saving_rate` it is basis points.

## Import batches

Provenance for imported rows: `source_file`, `source_kind` (`workbook`, `csv`, `manual`),
`row_count`, and `status` (`staged`, `committed`, `rejected`). For statements (`csv` stands
for any statement file, CSV or XLSX) schema 005 adds `account_id`, `source_format`
(`swisscard`, `ubs_card`, `revolut`), and `period_start`/`period_end`: the first and last
transaction dates, used for statement coverage. Only the file name is stored.

## Scenarios

`assumptions` is JSON until the forecasting phase replaces it with typed models; `seed`
makes stochastic runs repeatable.
