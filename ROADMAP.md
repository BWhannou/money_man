# Net Worth Android App - Project Roadmap

## 1. Product Goal

Build an offline-first Android application that recreates the useful net-worth overview in `Personal_Finance.xlsm`, then improves it with:

- a clear balance sheet;
- net-worth history and projections;
- asset-allocation and investment views;
- monthly income, expense, saving, and investment-rate tracking;
- snapshot-based estimates for net cash flow when exact transactions are unavailable;
- scenario modeling for salary, returns, inflation, savings, debt, and major purchases;
- a private local database with no automatic cloud dependency.

The first release should reproduce the workbook's core accounting behavior. It should not attempt to execute Excel macros or VBA.

## 2. Workbook Baseline

The workbook currently contains eight sheets:

| Sheet | Current role |
|---|---|
| `Balance sheet` | Assets, liabilities, net worth, salary assumptions, salary data, and selected portfolio values |
| `Budget` | Revenue, budget categories, card imports, and actual spending |
| `Graphs` | Pivoted net-worth and category history used for charts |
| `Amortization` | Loan assumptions and the monthly debt schedule |
| `Investments` | Asset allocation, target weights, positions, and market values |
| `PortfolioDetails` | Equity compensation and UBS share participation/performance |
| `snapshots` | Historical balance-sheet lines and budget/transaction records |
| `2026 Objectives` | Financial targets and planning notes |

Before implementation, create a small, anonymized workbook fixture containing representative assets, liabilities, transactions, and snapshots. Use it for regression tests because formula cells in the workbook do not provide a portable Excel engine.

## 3. Recommended Architecture

### Android framework

Use Flet for the Python UI and package it as an Android application. It provides cross-platform Python controls and a Flutter-based runtime suitable for cards, tables, charts, forms, and responsive layouts.

Keep the domain and persistence packages independent of Flet so the forecasting engine can be tested on the desktop and reused by future web or desktop clients.

### Core stack

- **Python 3.12** for application and modeling code.
- **Flet** for the Android interface.
- **SQLite** for local snapshots, transactions, accounts, and scenarios.
- **Pydantic** for typed configuration and validated import records.
- **Pandas** for optional CSV/XLSX transformation and historical analysis.
- **openpyxl** for explicit XLSX/XLSM import of stored values.
- **pytest** and **pytest-cov** for unit and data-validation tests.
- **Ruff** for linting and formatting.
- **Pyright** or a comparable typed-analysis tool for domain models.

### Package layout

```text
money_man/
  pyproject.toml
  README.md
  src/money_man/
    app.py
    models/
      account.py
      snapshot.py
      transaction.py
      investment.py
      scenario.py
      valuation.py
    data/
      database.py
      migrations/
      workbook_import.py
      csv_import.py
    engine/
      balance_sheet.py
      cash_flow.py
      forecast.py
      allocation.py
    valuation/
      base.py
      deterministic.py
      stochastic.py
    ui/
      pages/
      components/
      theme.py
  tests/
    fixtures/
    unit/
    integration/
  docs/
    data_dictionary.md
    import_workflows.md
  ROADMAP.md
```

## 4. Domain Model

Represent financial facts instead of spreadsheet cells.

### Accounts

- account ID and display name;
- account side: asset or liability;
- account type: cash, brokerage, retirement, real estate, credit card, loan, or other;
- currency and optional country or institution;
- active and date-created fields.

### Balance snapshots

Each dated snapshot contains account balances, not a single opaque net-worth number:

```text
Snapshot(date, entries[])
Entry(account_id, amount, currency, source)
Net worth = sum(asset entries) - sum(liability entries)
```

### Transactions

Transactions contain date, amount, direction, category, account, counterparty, description, and import provenance. Repeated imports must be detectable and prevented with import fingerprints.

Exact transaction entry is not required for every account. Each balance update may be a single current-value record for an account. When a later snapshot is entered, the app should estimate the net flow for that account as:

```text
Estimated net flow = current account value - previous account value
```

This value is initially an unexplained balance change, not a transaction amount. When known price or valuation changes are available, a better estimate can separate market effects:

```text
Estimated contribution or withdrawal =
  closing value
  - opening value
  - estimated investment return
  - realized or unrealized valuation adjustment
```

Likewise, a liability balance change is not a spending or borrowing transaction until debt interest and repayments are considered. The app should therefore retain an estimate subtype:

- net balance change;
- estimated cash contribution or withdrawal;
- estimated borrowing or principal repayment;
- exact transaction;
- reconciled transaction plus adjustment.

The UI must explain whether a flow is directly observed or estimated. For high-volatility investments and real estate, estimated transactions should carry a lower confidence and should not be presented as exact savings.

For positive asset accounts and non-debt liabilities, define the sign consistently and clearly label whether the calculated flow is an increase or decrease. Do not present an inferred flow as an imported or confirmed transaction. Store both the observed balances and the inferred flow so that users can later replace estimates with exact transactions.

At the account level, snapshot-only updates should support:

- entering the current value without entering individual transactions;
- showing the value change since the previous snapshot;
- estimating monthly or yearly net contributions to savings and investments;
- estimating net debt repayment or borrowing from liability value changes;
- attaching a note, source, or currency to the snapshot;
- reviewing inferred flows before including them in cash-flow totals.

The MVP may use snapshot-derived estimates as its primary cash-flow method. Exact imports should refine estimates; they should not be mandatory.

### Investments

Positions contain ticker or instrument ID, quantity, cost, market value, asset class, expected return, expense ratio, and optional target allocation. Market prices may be entered manually in the MVP; automatic quote retrieval can be added later.

### Scenarios

A forecast scenario contains assumptions for:

- horizon;
- salary growth;
- bonus or irregular income;
- inflation;
- saving and investment rates;
- portfolio return by asset class;
- debt interest and extra repayments;
- one-off income or spending;
- tax and currency assumptions.

## 5. Excel and CSV Import

Create a reviewed import pipeline:

1. Import the workbook only into an isolated staging structure.
2. Read stored values and named ranges through `openpyxl`.
3. Map each supported sheet to domain records.
4. Recalculate workbook-derived totals in Python with explicit, tested formulas.
5. Show import validation and the number of created/updated records.
6. Commit atomically only after the user approves the preview.
7. Preserve the original workbook as an external reference; do not modify it.

Initial import scope:

- balance-sheet account names and snapshots;
- investment position information;
- loan assumptions and amortization schedule;
- CSV transaction imports;
- budget categories and planned amounts.

Excel formula names, macros, array formulas, and pivot tables are not source data. Unsupported formulas must be reported rather than guessed.

## 6. Forecasting Engine

Implement a monthly projection as a deterministic, auditable calculation:

```text
Opening balance
+ cash contribution
+ investment return
+ debt repayment
- withdrawal or spending
= closing balance
```

Separate assets, liabilities, and cash flow:

```text
Net worth(t) = assets(t) - liabilities(t)

Asset value(t) =
  opening asset value
  + contributions
  + realized or accrued return
  - withdrawals

Liability balance(t) =
  opening liability balance
  + interest accrued
  - principal paid
```

Use a valuation engine to model every asset and liability rather than applying a single return to net worth. Each account or position selects a valuation method:

```text
Valuation result =
  opening value
  + contributions or withdrawals
  + valuation change
  - deductions, fees, or taxes
  + any explicit model adjustment
```

### Deterministic valuation

Use deterministic valuation for accounts whose future value follows an explicit formula or contractual assumptions:

- cash and savings: fixed or variable annual interest accrual;
- term deposits: maturity value and reinvestment assumptions;
- fixed-income investments: coupon or yield assumptions;
- loans and mortgages: fixed or scheduled interest rates, deferral periods, insurance, and principal payments;
- property or private assets: explicit annual growth or depreciation assumptions;
- pension or insurance products: scheduled contributions and disclosed return assumptions.

The deterministic engine must support:

- annual, monthly, and daily compounding modes;
- fixed and changing interest-rate schedules;
- delayed principal or interest;
- capitalized unpaid interest;
- extra repayments and one-off repayments;
- fees, insurance, taxes, and fixed deductions;
- amortization and maturity dates;
- nominal and inflation-adjusted values.

Loan calculations must distinguish interest, principal, insurance, and total payment. Savings and investment contributions must remain cash flows separate from the valuation change.

### Stochastic valuation

Use stochastic valuation for market-dependent assets, especially stocks and funds:

- geometric Brownian motion or log-normal return assumptions;
- configurable arithmetic or geometric annual return;
- annualized volatility;
- correlation between asset classes or positions;
- monthly or annual rebalance to a target allocation;
- optional dividend yield and distributions;
- known contribution and withdrawal timing;
- reproducible random seeds.

The first stochastic implementation should model asset-class aggregates rather than thousands of individual securities. Each aggregate can have expected nominal return, volatility, and correlation inputs. Portfolio positions remain linked to an asset-class aggregate for the simulation.

The stochastic engine should produce not only one simulated path but:

- a median path;
- percentile bands such as 10th, 25th, 75th, and 90th;
- probability of reaching a target net worth;
- probability of ending below a floor;
- loss and maximum-drawdown summaries;
- a deterministic baseline path using the same cash flows.

Monte Carlo simulations must be seeded and stored with the scenario definition so results can be repeated. Results must include the number of simulations, horizon, return model, assumptions, and generated-at date.

### Engine contract

All valuation implementations should expose the same interface:

```text
initialize(opening value)
validate assumptions
project monthly period
apply contribution or withdrawal
apply valuation change
apply fees or taxes
return closing value and audit breakdown
```

The forecast engine must combine each valuation result with exact or snapshot-estimated cash flows, then calculate:

```text
Net worth(t) = deterministic asset values
             + stochastic asset values
             - deterministic liability balances
```

The engine should never use a balance-sheet account type as a proxy for its valuation method. Valuation methods are account or position properties and may differ within the same account type.

Use nominal and real-value projections. Preserve cash flows and transfer timing rather than distributing one annual change to a month with no explanation.

The MVP must include:

- monthly and annual forecast periods;
- salary and expense growth;
- saving-rate effects;
- deterministic interest and loan amortization;
- stochastic market-return assumptions;
- pessimistic, baseline, and optimistic scenarios;
- Monte Carlo portfolio simulations after deterministic modeling is stable.

## 7. Android MVP

### Screen 1: Overview

- current net worth;
- month-over-month and year-over-year changes;
- asset and liability totals;
- net-worth history chart;
- saving rate and investment contribution summary;
- as-of date.

### Screen 2: Balance Sheet

- assets grouped by account type;
- liabilities grouped by account type;
- current amounts and snapshot changes;
- quick-update a single account with no transaction detail;
- show inferred net flow between snapshots;
- add, edit, and archive accounts;
- add or update dated balances.

### Screen 3: Cash Flow

- monthly income and expenses;
- observed account-value changes and their estimated net flows;
- a clear distinction between confirmed transactions and estimates;
- actual versus budgeted category totals;
- saving and investment rate;
- transaction list and category filter;
- CSV/import status.

### Screen 4: Investments

- position values and cost basis;
- allocation by asset class;
- target-versus-current allocation;
- return and unrealized gain/loss;
- manual position and price entry.

### Screen 5: Forecast

- horizon selector;
- salary, savings, inflation, fees, and debt controls;
- deterministic valuation assumptions per account;
- stochastic return, volatility, correlation, and seed controls;
- percentile and confidence interval selection;
- baseline chart;
- pessimistic/baseline/optimistic bands;
- projected date or age for a target value;
- save and compare scenarios.

## 8. Delivery Phases

### Phase 0 - Project setup

- replace the R project with a Python package;
- define tooling and quality gates;
- add schema migration support;
- create the anonymized workbook fixture;
- document privacy and backup behavior.

### Phase 1 - Read-only workbook overview

- import balance-sheet snapshots and account names;
- calculate net worth independently of Excel;
- implement overview cards and net-worth history;
- verify calculations against workbook values.

**Exit criteria:** the app renders a 2026 balance-sheet summary and at least one historical net-worth chart from imported data.

### Phase 2 - Editable balance sheet

- add SQLite persistence;
- add account management;
- add dated balance snapshots;
- calculate and expose inferred flows from consecutive snapshots;
- allow an account snapshot to be entered in a few taps;
- implement backups and data export;
- protect against accidental deletion.

**Exit criteria:** a user can update the full balance sheet offline, derive estimated flows from account-value changes, and restore it from a backup.

### Phase 3 - Budget and transactions

- import supported CSV formats;
- categorize transactions;
- calculate monthly actuals and saving/investment rate;
- combine exact imported data with snapshot estimates without double counting;
- show category budgets and variance.

**Exit criteria:** repeat imports are deduplicated, monthly totals reconcile to the imported transactions, and unexplained account-value changes remain visibly identified as estimates.

### Phase 4 - Investments

- implement positions and asset classes;
- calculate target-versus-current allocation;
- support manual prices and cost basis;
- add investment history snapshots.

**Exit criteria:** the portfolio total reconciles to the investment asset in the balance sheet.

### Phase 5 - Forecasting

- implement the valuation-engine interface;
- implement deterministic cash, real-estate, pension, and amortization valuation;
- implement stochastic asset-class and portfolio valuation;
- implement monthly valuation and cash-flow sequencing;
- implement scenario percentiles and target probabilities;
- add saved scenarios;
- compare scenarios;
- add Monte Carlo mode.

**Exit criteria:** deterministic forecasts have formula-level tests, stochastic forecasts are seeded and reproducible, and scenario changes produce auditable account-level results.

### Phase 6 - Android packaging

- adapt layouts for narrow screens;
- package and sign the Android build;
- test on API levels supported by the selected Flet runtime;
- test cold start, large history, rotation, and low-memory behavior;
- document installation and update procedures.

**Exit criteria:** a signed debug APK or release can be installed, start offline, and complete a backup/import cycle.

## 9. Verification and Acceptance

At minimum, automated tests must cover:

- net worth and account-group totals;
- balance-sheet snapshot aggregation;
- transaction deduplication;
- budget category sums;
- debt interest and principal schedules;
- snapshot-derived account flow calculations;
- exact-versus-estimated flow handling;
- deterministic cash, deposit, pension, and amortization accrual;
- changing rates and extra loan repayments;
- stochastic seeded return sequences;
- asset-class correlation and rebalancing behavior;
- percentile, target-probability, and maximum-drawdown calculations;
- monthly forecast compounding;
- contribution timing;
- currency conversion behavior;
- import validation and partial failures;
- pessimistic/baseline/optimistic deterministic differences.

Workbook acceptance values must be stored with the test fixture rather than embedded as assumptions in the UI.

## 10. Security and Privacy

- keep all financial data on the device by default;
- use Android scoped storage and app-private database storage;
- encrypt exports only with a documented, user-selected mechanism;
- never commit personal data or export files;
- use no analytics or network dependencies in the MVP;
- add a clear reset and backup workflow;
- retain import provenance for every transformed value.

## 11. Risks and Mitigations

| Risk | Mitigation |
|---|---|
| Excel formula differences | Reimplement domain calculations and test both with fixtures |
| Workbook layout changes | Use explicit mappings and fail validation with actionable diagnostics |
| Mobile chart complexity | Start with two chart types and add advanced interactions later |
| Floating-point currency errors | Store money in integer minor units or Decimal values |
| Forecast false precision | Show assumptions and ranges; label projections clearly |
| Large spreadsheet history | Use SQLite aggregation and paginate transaction views |
| Android packaging instability | Pin Flet and Android build tool versions in the project |
| Personal data leakage | Keep development fixtures synthetic and add secret scanning |

## 12. Recommended First Implementation

Create the Python package, SQLite schema, import fixture, and read-only Overview screen first. Do not begin advanced simulation until balance-sheet totals are deterministic and reconcile to the workbook fixture.
