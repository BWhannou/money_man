# Data Dictionary

Schema version `004_equity_plan_from_portal_export`. Update this file with every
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

An imported or entered cash movement: `direction` is `inflow` or `outflow`, `amount_minor`
is positive. `fingerprint` is unique and prevents repeat imports. `category` holds the raw
imported label; `category_id` the mapped category. `transfer_id` links a transaction that
is one leg of a transfer; linked transactions are excluded from income and expense totals.

## Estimated flows

Flows inferred from two snapshots of one account, stored for review:

```text
external_flow = balance_change - transfer_net - valuation_change
```

The database enforces this equation. `flow_type` is `estimated` or `reconciled`;
`confidence` is `low`, `medium`, or `high`; `reviewed` marks user approval.

## Categories and budgets

Categories are `income` or `expense`, optionally nested through `parent_id`. A budget is
one amount per category and month (`YYYY-MM`).

## Positions and prices

A position is one instrument in one account: `quantity` (decimal string), `cost_basis_minor`,
`asset_class`, optional `target_weight` (decimal string, 0–1). Prices are manual, one per
instrument and date, in centimes.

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

## Goals

`metric` is `net_worth`, `saving_rate`, `debt_balance`, or `account_balance` (the last
requires `account_id`). `target_minor` is in centimes; for `saving_rate` it is basis points.

## Import batches

Provenance for imported rows: `source_file`, `source_kind` (`workbook`, `csv`, `manual`),
`row_count`, and `status` (`staged`, `committed`, `rejected`).

## Scenarios

`assumptions` is JSON until the forecasting phase replaces it with typed models; `seed`
makes stochastic runs repeatable.
