# Data Dictionary

Schema version `017_forecast`. Update this file with every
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
| `account_type` | cash, savings, investment, retirement, real_estate, private_equity (unlisted shares, at cost), employee_equity, credit_card, mortgage, loan, other |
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

One snapshot per month (schema 023, a unique index on the month). A balance set on another
day of a month that already has a snapshot backs the database up (`pre-replace-snapshot-...`)
and moves that snapshot to the new day with its balances, so the new date replaces the old
one; the month's forecast run and the goal plans made from it follow the date. A workbook
import replaces the month's snapshot only when it came from the workbook. Schema 023 merged
the months that had several: the latest kept, its carried balances taken from the latest
earlier one of the month.

## Transfers

A movement between two of the user's own accounts: `from_account_id` → `to_account_id`,
`amount_minor > 0`, the two accounts must differ. Transfers are never income, spending, or
saving. A cash-to-mortgage principal repayment is a transfer. A buy or sale of an
investment names the account that paid or received the money and records its own transfer
(note "Buy of ..." or "Sale of ..."): it is not entered again on the Transfers screen.

## Transactions

An imported or entered cash movement: `direction` is `inflow` (money into the account, net
worth up) or `outflow`, `amount_minor` is positive. The same holds for a liability: a card
purchase is an outflow of the card account, a card repayment an inflow.

- `fingerprint`: unique; SHA-256 of account, date, direction, amount, description, an extra
  source key, and the occurrence number of identical rows in the file.
  For Revolut: the time, type, currency, original amount and text instead.
  It prevents repeat imports while keeping two identical purchases on one day.
- `description`, `counterparty` (merchant), `source_category` (the bank's own category).
- `category_id`: the user's category. `category` (schema 001) is unused.
- `transfer_id`: the transaction is one leg of a transfer between own accounts.
- `excluded`: neither income nor expense (for example a currency exchange inside an account,
  or money into a credit card: set at import, and by migration 013 for older rows).
- `import_batch_id`: the statement import it came from; `note`: free text.
- Schema 030: `project_id` and `payment_id` (the `planned_flows` payment the line takes the
  place of, one line at most); `planned_flows.method` ('' not said, 'transfer', 'card');
  `trips.budget_minor`, optional.
- Schema 029: `trip_id` (table `trips`: `name`, `start_date`, `end_date`, never overlapping),
  `trip_by_hand` (1: the user chose the trip or the category, the dates no longer move the
  line), `original_amount` (Revolut, before the conversion to CHF, e.g. `EUR 12.50`).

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

- `instrument_mix` (schema 025): what a mixed fund holds, from its factsheet:
  `instrument_id`, `asset_class`, `weight` (decimal string; a fund's weights add up to 1),
  `as_of` (the factsheet date). The Overview splits the fund's value this way (Vitainvest:
  Swiss stocks, Global stocks, Cash); a fund without a mix counts whole as its position's
  asset class. Set with the pie button on a position (Investments).

- `instruments`: `id` is the ticker symbol (`VT`, `UBSG`); `name`, `instrument_type`,
  `listing_currency` (informative only), `expense_ratio` (decimal string, 0.0006 = 0.06 %),
  `quote_symbol` (schema 009: the Yahoo Finance symbol the price is fetched under, e.g.
  `NUCL.SW`, `EURCHF=X`). Schema 024 adds `isin` (unique when set): the UBS positions
  export finds an instrument by it. A fund first met in that export is named by its ISIN
  (`CH1110134157`) and priced under the symbol Yahoo's search gives for the ISIN
  (`0P0001MXA5.SW`); its type is `ETF` when its name says so, else `Fund`. `CASH-CHF`
  (type `Cash`) is the cash kept in an investment account (a key4 fund account): worth
  CHF 1 a unit, never fetched.
- `positions`: one instrument in one account: `quantity` (decimal string),
  `cost_basis_minor`, `asset_class` (free text, e.g. "Global stocks"), optional
  `target_weight` (decimal string, 0–1): the account's **allocation rule**, the share of
  new money this fund gets (set with "Edit rule"; the shares of an account add up to 100 %).
  Nothing is rebalanced: a fund outside the rule keeps its units. A purchase "by the rule"
  buys each fund at its latest price, to 0.001 unit (whole units for an ETF, the rest kept
  as `CASH-CHF`), one buy and transfer per fund. Money put into an account is
  always split by its rule, except for an account set to `by_hand` in
  `investments.money_in.<account>` (House: Buy on each ETF, the weights are targets to
  compare with); no screen changes it;
  `import_batch_id`. Unique per account and instrument.
- `prices`: one per instrument and date; `price` is a decimal string in **CHF per unit**
  (a foreign-listed fund is stored at its CHF value); `source` is `yahoo` (fetched; the
  only source from now on), `yahoo-history` (month-end closes for the Investments charts,
  converted at that month's exchange rate; never replace a price already stored that day), or `manual`, `workbook`, `portal` (older rows; the portal price
  is stored only when no newer price exists). Schema 010 adds `quote_price` and
  `quote_currency`: the fetched price as quoted (e.g. 144.65 USD), shown next to the CHF
  price. A position is valued at `quantity x` its latest price, rounded once to the
  centime; the account's positions reconcile with its balance-sheet balance within half a
  centime per position.
- `investment_trades` (schema 011): a buy or sale recorded in the app (Buy and Sell on a
  position). `trade_date`, `units` (decimal string, negative for a sale), `cash_minor`: the
  money put in (+, the CHF cost of a buy, fees included) or taken out (-, the CHF proceeds of
  a sale, after fees); `cost_basis_change_minor`: what it added to or removed from the
  position's cost basis (a sale removes it pro rata: average cost), so Undo restores the
  position exactly; `transfer_id`: the transfer recorded with it from the paying account or
  into the receiving one, deleted with it on Undo. The trades split an account's balance
  change into money in or out and value change, from `investments.trades_tracked_from` on
  (see [monthly_routine.md](monthly_routine.md)).

## Payslips and income (schema 012)

- `payslips`: one per month (`pay_month` YYYY-MM): `gross_minor`, `social_minor` (all social
  charges, the pension included), `pension_minor` (the employee's pillar 2 contribution,
  "Plan de rentes"), `tax_minor` (the month's withholding tax: the payslip's cumulative tax
  less what was already paid), `equity_minor` (the equity-plan contribution), `other_minor`
  (other deductions, or allowances if negative), `net_pay_minor`, `pay_date` (value date),
  `source_ref` ("Payslip YYYY-MM"). A CHECK enforces gross - social - tax - equity - other =
  net pay. Re-importing a month replaces it.
- `income_receipts`: income received outside the payslip; `kind` is `scpi_distribution`.
  `amount` and `currency` as received, `chf_minor` at `fx_rate` (the EUR/CHF close of the
  month, else the latest stored rate). Unique per kind, date and amount, so a re-import adds
  only new distributions.

The cash flow statement (Cash flow screen) reads these with the transactions, the trades and the
SCPI loan schedule: see [monthly_routine.md](monthly_routine.md).


## Fixed costs (schema 014)

`fixed_costs`: costs paid outside the credit card, entered once.

- `name`; `kind`: `spending`, `tax` (income tax under ordinary taxation, shown with the
  income as tax, not as spending) or `saving` (a standing order: saving when paid into a
  cash or savings account, else investment, e.g. pillar 3a; docs/cash_flow.md).
- `category`: spending only, one of Housing, Health insurance, Moto insurance, Other
  insurance, Telecom, Subscriptions, Transport. The statement shows one line per category.
- `amount_minor`: paid each time it falls due, positive.
- `frequency`: `monthly`, `quarterly` or `yearly`; due in `start_month` (YYYY-MM) and every
  1, 3 or 12 months after, up to `end_month` (blank: still running).
- A new amount from a month ends the row the month before and starts a new one, so past
  months keep their amounts.
- `day_of_month` (schema 016): 1-31, default 1; the day it is paid, for the cash
  projection. Past the month's end it falls on the month's last day.
- `target_account_id` (schema 017): for a saving, the account it is paid into (the forecast
  moves it there from the cash account); blank: invested by the forecast's allocation.

## Planned flows (schema 016)

`planned_flows`: one-off amounts in or out of the projected cash account (the final tax bill
or refund, an expected expense): `flow_date`, `label`, `amount_minor` (positive),
`direction` (`inflow`, `outflow`). Schema 021: `plan_id`, shared by the payments of one plan
of instalments (a one-off is a plan of one; older rows got their own id), and `estimated`
(0/1, the plan's amounts may change: "(est.)" in the projection). Schema 028: `project_id`
(the project it belongs to, else empty), `note` and `paid` (0/1, ticked by the user).
`projects`: `name`, `kind` (`spending`, `home`), `status` (`considering`, `decided`,
`dropped`), `budget_minor` (optional) and `home` (a home purchase's figures, JSON). Setting
`cash_projection.account_id`: the account
projected (default: the first active cash account). Setting `cash_projection.loan_account_id`: the account paying the
SCPI loan, projected for its top-ups (none: the loan is left out).

## Settings

`settings`: key/value text, e.g. `equity_plan.withholding_rate` (the user's withholding
assumption; absent means "use the rate measured on past deliveries"), and
`investments.trades_tracked_from` (the day migration 011 ran: buys and sales are recorded
from then on, so only later quarters are split into money in or out and value change).
Also: `forecast.employer_pension_minor` (the employer's monthly pillar 2 contribution in
centimes, from the pension fund's certificate; the forecast adds it to pillar 2) and
`checklist.YYYY-MM` (JSON list of the This month steps ticked by hand in that month).
`employer_risk.job_loss` (JSON `{"rate": 0.7, "months": 18}`: the unemployment pay and how
long, for the Bank failure case) and `employer_risk.buy_cost` (buying the ETF, a share of the
amount, e.g. `0.003`; absent: not counted). See docs/employer_risk.md.

## Market history (schema 022)

`market_history`: long monthly series for the employer-share risk, keyed by `series` and
`month` (`YYYY-MM`): `value` (decimal string, a total-return level, an index or a rate),
`source` (`yahoo`), `fetched_on`. A fetch replaces a whole series. Series: `UBSG total
return`, `MSCI World (USD)`, `USD/CHF`, `URTH total return`.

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
  (0.024 = 2.4 %), `term_months` (deferral included), `deferral_months` (no payment; the
  interest is set aside, bears none itself and is repaid first, as in the bank's schedule), `start_date` (month 1), `monthly_insurance`, `currency`. The
  schedule is computed (engine/loan.py), not stored; the balance on a day is the opening
  balance of that calendar month's instalment, as in the workbook.
- Exchange rates are prices of the instrument `<CUR>CHF` (e.g. `EURCHF`, CHF per EUR) in
  `prices`. All balance-sheet amounts stay in CHF.

## Goals (schema 017, rebuilt by 019 and 020)

`goals`: `name`, `metric`, `account_id`, `category`, `year`, `target_minor`,
`stretch_minor` (optional, beyond the target), `period_start`, `deadline`, `note`.

- `metric`: `net_worth`; `net_worth_increase` (net worth less net worth at `period_start`);
  `account_balance`; `account_growth` (the account's balance less its balance at
  `period_start`: market change and money put in both count); `debt_balance` (reached when
  the debt is at most the target); and, for yearly goals only, `invested` (the investment
  role), `saved` (the saving role: kept in cash and savings accounts), the shares of
  after-tax income `saving_rate`, `investment_rate` (each month, at least) and
  `spending_rate` (each month, at most; added by 020; targets in hundredths of a percent),
  `spending_cap` (each month, at most), `money_given` (docs/goals.md, docs/cash_flow.md).
- `year`: a yearly goal runs from 1 January to 31 December of it (`period_start` 1 January
  for an increase or a growth, `deadline` 31 December); NULL for a long-term goal. 019 gave a
  year to the goals that ran over one calendar year.
- `category`: the spending category of `spending_cap` (NULL: all spending; `Credit card (all
  its categories)`: the card's total) and of `money_given` (required).
- `account_id` is required for the three account metrics and optional for `invested` (money
  put into that account; none: the cash flow statement's investment); `period_start` for a long-term
  increase or growth. The value at `period_start` is the latest snapshot on or before it
  (else the first snapshot).
- Imported goals have a stable id (from the year and the name): importing again updates them.

`goal_plans` (019): the plan of a yearly goal: `goal_id`, `year`, `made_on`,
`from_snapshot_date` (the balance sheet it starts from), `start_change_minor` (the change
since 1 January already made then; 0 for a plan made before the year), `months` (JSON
`[[YYYY-MM, share of the way, forecast saving and investment (income - spending) since the start or null], ...]` for the year's
month-ends after the start's month), `linear` (1: the straight line replaced the forecast's
shape), `reason` (of a re-plan), `active` (1: in use; earlier plans kept with 0). Deleting a
goal deletes its plans. Setting `goals.tolerance` (default 0.02): on track within this share
of the year's target change.

## Forecast (schema 017)

- `account_valuation`: per account set by hand, `method` (`interest`, `equities`,
  `employer_shares`, `pension_2`, `pension_3a`, `property`, `loan`, `flat`) and
  `annual_rate` (decimal text, e.g. `0.03`; NULL: the scenario's rate for the method; for
  interest the rate in the account's name, e.g. `Livret A (3%)`). An account without a row
  uses the default of its type.
- Setting `forecast.assumptions`: the baseline as JSON: `returns` (per method),
  `interest_shift`, `salary_growth`, `spending_growth`, `allocation` (account id -> weight),
  `horizon_years`.

## Forecast runs (schema 018)

`forecast_runs`: the baseline forecast as made on a monthly update (docs/goals.md), one per
balance sheet: `snapshot_date` (unique; the balance sheet it starts from), `made_on`,
`assumptions` (JSON as `forecast.assumptions`, horizon 2 years), `months` (JSON:
`{"opening_net_worth": n, "months": [[YYYY-MM, net worth, income, spending, valuation
change], ...]}`, 24 months, centimes; per month the net worth changes by income - spending +
valuation change). Remade while its balance sheet is the latest, then left as made.

## Account flows (schema 026)

`account_flows`: money put into an account or taken out of it, from a bank's transaction
list imported once a year (`source_format` `ubs_transactions` in `import_batches`, with the
list's `period_start`/`period_end` in trade dates). Per row: `account_id`, `flow_date` (the
booking date, which a balance sees), `trade_date` (which the period counts), `kind`
(`money in`, `money out`, `distribution`, `other`), `amount_minor` (+ in, - out; a
distribution's amount, > 0), `description`, `isin`, `reference` and `import_batch_id`.
Importing a period again replaces the account's flows of that period. Used by the
year-on-year check (engine/year_on_year.py, `check_year`).

## Sub-accounts (schema 027)

`sub_account_units`: an account kept as several accounts at the bank (the two UBS 3a
accounts behind "Pillar 3a (UBS)"): per sub-account (the bank account number's last 4
digits) and instrument, `units` (the last check's + the monthly estimates since) and
`checked_units` (confirmed at the last check). A position's units are the sum of its rows.
Settings `sub_accounts.<account id>.checked_on`, `.applied_through` (the last purchase month
counted) and `.receiving` (the sub-account of the standing order). See `docs/pillar3a.md`.

## Import batches

Provenance for imported rows: `source_file`, `source_kind` (`workbook`, `csv`, `manual`),
`row_count`, and `status` (`staged`, `committed`, `rejected`). For statements (`csv` stands
for any statement file, CSV or XLSX) schema 005 adds `account_id`, `source_format`
(`swisscard`, `ubs_card`, `revolut`), and `period_start`/`period_end`: the first and last
transaction dates, used for statement coverage. Only the file name is stored.

## Scenarios

Saved forecast scenarios: `name` (unique by use; Baseline, Pessimistic and Optimistic are
reserved) and `assumptions`, JSON in the same form as the setting `forecast.assumptions`;
`seed` will make stochastic runs repeatable (Phase 6).
