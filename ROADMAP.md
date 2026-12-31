# Net Worth App - Project Roadmap

## 1. Product Goal

Build a personal net-worth application that recreates the useful overview in `Personal_Finance.xlsm`, then improves it with:

- a clear balance sheet;
- net-worth history and projections;
- asset-allocation, investment, and employee-equity views;
- monthly income, expense, saving, and investment-rate tracking;
- snapshot-based estimates for net cash flow when exact transactions are unavailable;
- scenario modeling for salary, returns, inflation, savings, debt, and major purchases;
- progress tracking against financial objectives.

The app does not execute Excel macros or VBA. It reproduces the workbook's accounting behavior with explicit, tested Python calculations.

### Delivery stages

| Stage | Platform | Storage | Outcome |
|---|---|---|---|
| **Stage 1 (v1)** | Desktop (Flet, Windows) | SQLite file in the local PC folder | Workbook replaced for day-to-day use |
| **Stage 2** | Desktop + Android (Flet) | PostgreSQL hosted by Supabase | Same data on phone and PC |

v1 is complete at the end of Phase 5; Phase 5d (decision support) and Phase 6 (stochastic forecasting) close Stage 1. Stage 2 starts only after v1 is in regular use.

### Simplifying assumptions

- **Single user.** No sharing, roles, or household accounts.

### Non-goals

- automatic bank or broker synchronization;
- tax filing, and choosing for the user: the app shows the tax room (3a, pension buy-in) and
  what each option would save, never which one to take;
- personalized investment advice: options are compared side by side, never recommended;
- executing workbook formulas or macros.

## 2. Workbook Baseline

| Sheet | Current role | Destination |
|---|---|---|
| `Balance sheet` | Assets, liabilities, net worth, salary assumptions, selected portfolio values | Accounts, snapshots, scenario assumptions |
| `Budget` | Revenue, budget categories, card imports, actual spending | Categories, budgets, transactions |
| `Graphs` | Pivoted net-worth and category history | Derived; recalculated, not imported |
| `Amortization` | Loan assumptions and monthly debt schedule | Loan valuation assumptions |
| `Investments` | Asset allocation, target weights, positions, market values | Positions, prices, target allocation |
| `PortfolioDetails` | Equity compensation and UBS share participation/performance | Equity plan purchases and matching awards (§5) |
| `snapshots` | Historical balance-sheet lines and transaction records | Snapshots, transactions |
| `2026 Objectives` | Financial targets and planning notes | Goals |

Before implementation, create a small, anonymized workbook fixture containing representative assets, liabilities, transactions, equity-plan cycles, and snapshots. Use it for regression tests; workbook acceptance values live with the fixture, not in the UI.

## 3. Architecture

### Stack

- **Python 3.12** (or the newest version supported by the pinned Flet release).
- **Flet** for the UI. Stage 1 runs it as a desktop app; Stage 2 packages the same UI for Android.
- **SQLite** (Stage 1) and **PostgreSQL on Supabase** (Stage 2), behind one repository interface.
- **Standard-library `dataclasses` and `decimal`** for domain models. Avoid compiled dependencies in the domain and engine packages so they stay portable to Android.
- **openpyxl** for XLSX/XLSM import of stored values; **pandas** optional, import-side only.
- **pytest**, **pytest-cov**, **Ruff**, and **Pyright**.

Keep the domain, engine, and persistence packages independent of Flet so they can be tested headless.

### Storage location (Stage 1)

The database is a single SQLite file in the local PC folder (`money_management/financial_database/money_man.sqlite3`), outside the git repository. Because that folder is synchronized by Dropbox:

- use the default rollback journal, **not WAL mode** (Dropbox can sync `-wal`/`-shm` files out of step with the main file);
- open the database from one machine at a time and close the connection when the app exits;
- write a timestamped backup copy before every migration and every import commit;
- make the database path configurable (environment variable or settings file).

### Package layout

```text
money_man/
  pyproject.toml
  README.md
  ROADMAP.md
  src/money_man/
    app.py
    models/          account, balance, transaction, transfer, investment,
                     equity_plan, goal, scenario
    data/
      database.py    connection, migrations
      repository.py  storage-neutral interface (SQLite now, Supabase later)
      workbook_import.py
      csv_import.py
    engine/          balance_sheet, cash_flow, forecast, allocation, equity_plan
    valuation/       base, deterministic, stochastic (Phase 6)
    ui/              pages/, components/, theme.py
  tests/
    fixtures/
  docs/
    data_dictionary.md
    import_workflows.md
    privacy.md
```

The layout is a target; modules are added in the phase that needs them.

## 4. Domain Model

Represent financial facts, not spreadsheet cells. Money is stored as integer centimes (`amount_minor`) and computed with `Decimal`; never binary floating point.

### Accounts

ID, display name, side (asset or liability), type (cash, brokerage, retirement, real estate, employee equity, credit card, loan, other), institution, active flag, created date. Currency is always `CHF`.

### Balance snapshots

```text
Snapshot(date, entries[])
Entry(account_id, amount, source)
Net worth = sum(asset entries) - sum(liability entries)
```

A balance update may be a single current-value entry for one account; individual transactions are never mandatory.

### Transactions

Date, amount, direction, category, account, counterparty, description, and import provenance. Repeat imports are prevented with a unique import fingerprint.

### Transfers

A transfer moves money between two of the user's own accounts (cash to brokerage, cash to pillar 3a, salary account to mortgage repayment). It is stored once, with a source account, destination account, date, and amount.

- Transfers are **not** income, spending, or saving. They net to zero in net worth and are excluded from category totals.
- An imported transaction that matches a transfer leg is linked to the transfer and excluded from income/expense totals.
- A loan repayment from a cash account is a transfer: cash decreases, the liability decreases, and net worth is unchanged (the interest part is an expense).

### Snapshot-derived flows

When only balances are known, the app estimates each account's flow between two snapshots, separating what is known:

```text
Balance change     = closing value - opening value
External flow      = balance change
                     - transfers in + transfers out
                     - estimated valuation change (market return, interest, depreciation)
```

The external flow is what entered or left the user's own perimeter (salary saved, spending). Summed over all accounts it gives the estimated saving for the period; transfers cancel out.

Every flow carries a type, and the UI always shows it:

| Flow type | Meaning |
|---|---|
| exact | imported or entered transaction |
| transfer | movement between own accounts |
| estimated | derived from snapshots; not confirmed |
| reconciled | exact transactions plus a residual adjustment |

Estimates for volatile assets (equities, real estate) are flagged as low confidence and are never presented as confirmed savings. Observed balances and inferred flows are both stored, so estimates can later be replaced with exact transactions.

### Investments

Positions: instrument ID, quantity, cost basis, asset class, expected return, expense ratio, optional target weight. Prices are entered manually with a date.

### Goals

Objectives from the `2026 Objectives` sheet: name, metric (net worth, saving rate, debt balance, account balance), target value, deadline, and computed progress.

### Scenarios

Horizon, salary growth, bonus, inflation, saving and investment rates, return by asset class, debt interest and extra repayments, one-off income or spending, tax assumptions, and equity-plan participation.

## 5. Employee Equity Plan Analysis

Source: the UBS equity portal export `Net Worth Data/PortfolioDetails.csv` (plan "Equity Plus"),
which supersedes the workbook's `PortfolioDetails` sheet. The export starts with the
participant's name and user ID: the importer skips them and never stores them.

### Plan mechanics (observed in the export, 2022-2026)

- **Monthly purchases.** Shares (`UBS Group Reg. Share`) are bought from salary each month at
  that month's price: whole shares, 12 purchases per plan year ("participation year").
- **Matching award.** Each purchase gets, on the same date, **1 notional share per 3 bought**
  as restricted stock units (`UBS GRP Notional Div Share`). The match is **fractional**
  (26 bought -> 8.667 RSUs), not rounded.
- **Cliff vesting by plan year.** All awards of plan year *Y* vest on **1 March of Y + 3**,
  whatever the month of purchase: a January purchase waits about 3 years 2 months, a December
  purchase about 2 years 3 months (about 2.7 years on average).
- **Purchased shares are restricted** until the same date (column "Restriction date").
- **Dividend equivalents.** Every spring each unvested award line receives a small extra
  award (about 2-3 % a year of the notional quantity).
- **Delivery at vesting (assumption, unconfirmed).** On each vesting date the export lists 12
  whole-number "Award" rows: 71 shares for plan year 2022 (against 113.707 notional shares:
  107.667 matched + 6.040 dividend equivalents) and 105 for 2023 (against 161.364: 152.333 +
  9.031). Read as **shares delivered net of withholding**, this means **about 35-38 % withheld**
  (37.6 % and 34.9 %), plausibly income tax and social charges paid in shares. The export
  does not label these rows; the assumption is kept as the working hypothesis.
  *To confirm with the March 2025 and March 2026 payslips or the portal's transfer history.*
- **Forfeiture** (leaving before vesting) is not visible in the export; assumed to apply to
  unvested awards. *To confirm.*

Position on 25 Oct 2026 (price CHF 38.32): 810 purchased shares outstanding (plan years
2024-2026, restricted) and about 280 unvested RSUs. The workbook's "UBS shares" balance
(CHF 30'893) corresponds to the purchased shares only.

### Economics of one purchase

The "net" figures below rest on the **unconfirmed** withholding assumption above (about 37 %
of the match withheld). If it is wrong, the gross figures apply.

For 3 shares bought at price `P`, with the share price changed by `r` at vesting, over the
average 2.7-year wait:

```text
Cost                           = 3P
Value at vesting, gross        = (3 + 1) P (1 + r)
Value at vesting, net of tax   = (3 + 0.63) P (1 + r)    # assumption, unconfirmed: ~37 % withheld
Value without the plan         = 3P (1 + r)
```

| Price change `r` | Gross return | Gross p.a. | Net return* | Net p.a.* |
|---|---|---|---|---|
| -25 % | 0.0 % | 0.0 % | -9.2 % | -3.5 % |
| 0 % | +33.3 % | +11.2 % | +21.0 % | +7.3 % |
| +10 % | +46.7 % | +15.2 % | +33.1 % | +11.2 % |
| +25 % | +66.7 % | +20.8 % | +51.2 % | +16.6 % |

\* Unconfirmed: assumes about 37 % of the match is withheld at vesting.

- With a flat share price the match is worth about **+7 % a year after withholding
  (unconfirmed)**, +11 % gross; December purchases do better than January ones because they
  wait less.
- Break-even price fall: **-17 % net (unconfirmed)**, -25 % gross.
- Dividend equivalents add a little on top (not included above).
- Without the match (forfeited), the return is the plain share return on 3P, and the shares
  could not be sold during the restriction period.

### Risks to show in the app

- **Concentration:** salary, bonus, purchased shares, and unvested matches all depend on one employer. Show employer stock as a percentage of net worth and of liquid assets.
- **Forfeiture:** unvested matches are contingent on employment. Show the amount at risk by vesting date.
- **Liquidity:** purchased shares are restricted until 1 March of plan year + 3; show them as restricted until then.
- **Tax (unconfirmed assumption):** about 37 % of vested shares appear to be withheld at vesting; private capital gains are generally tax-free in Switzerland, dividends are taxable. Keep the withholding rate an explicit, editable assumption, measured from past deliveries.

### Net-worth treatment

- Purchased shares: asset at current market value, included in net worth.
- Unvested matching shares: shown on a separate "unvested" line at current market value, **excluded from headline net worth by default**, with a setting to include them.
- On the vesting date the matching share becomes an ordinary owned position (income event, not a transfer).

### Data and views

- `equity_plan_purchases`: plan year, purchase date, quantity (whole shares), price, restriction date, outstanding quantity.
- `equity_plan_awards`: plan year, kind (`match`, `dividend_equivalent`, `delivery`), linked purchase for matches, quantity (fractional), grant date, vest date, outstanding quantity, status (unvested, vested, forfeited).
- Views: vesting calendar, value per cycle at the current price, realized and projected return per cycle versus a no-plan baseline, concentration percentage, and amount at risk if employment ends today.
- Forecast: future plan purchases as a contribution, matches as conditional inflows on vest dates (scenario toggle: stay / leave on a given date).

## 6. Database Definition

The schema is designed for SQLite now and PostgreSQL (Supabase) in Stage 2. Portability rules:

- primary keys are UUID strings generated by the app (`TEXT` in SQLite, `uuid` in PostgreSQL);
- money is integer centimes (`INTEGER` → `bigint`);
- dates are ISO-8601 strings (`TEXT` → `date`/`timestamptz`);
- booleans are `0/1` (`INTEGER` → `boolean`);
- structured assumptions are JSON text (`TEXT` → `jsonb`);
- every table has `created_at` and `updated_at` to support later synchronization;
- use only SQL that both engines accept, or keep one migration file per dialect with the same version number;
- no SQLite-only features (no `WITHOUT ROWID`, no reliance on dynamic typing).

### Tables

| Table | Key columns | Notes |
|---|---|---|
| `schema_migrations` | version, applied_at | exists |
| `accounts` | id, name, side, account_type, currency (`CHF`), institution, active | exists |
| `balance_snapshots` | id, snapshot_date (unique, one per month since schema 023), source, note | exists |
| `balance_entries` | snapshot_id, account_id, amount_minor, source | exists |
| `transactions` | id, account_id, date, amount_minor, direction, category_id, counterparty, description, fingerprint (unique), import_batch_id, transfer_id | extend existing table |
| `transfers` | id, date, from_account_id, to_account_id, amount_minor, note, source | new |
| `estimated_flows` | id, account_id, from_snapshot_id, to_snapshot_id, balance_change_minor, transfer_net_minor, valuation_change_minor, external_flow_minor, flow_type, confidence | new; derived but stored for review |
| `categories` | id, name, kind (income, expense), parent_id | new |
| `budgets` | id, category_id, month, amount_minor | new |
| `positions` | id, account_id, instrument_id, quantity, cost_basis_minor, asset_class, target_weight | new |
| `prices` | instrument_id, price_date, price_minor, source | new |
| `equity_plan_purchases` | id, account_id, plan_year, purchase_date, quantity, price (decimal), restriction_date, outstanding_quantity | new (revised in 004) |
| `equity_plan_awards` | id, plan_year, kind, purchase_id, quantity (decimal), grant_date, vest_date, outstanding_quantity, status | new (revised in 004) |
| `goals` | id, name, metric, target_minor, deadline | new |
| `scenarios` | id, name, assumptions (JSON), seed | exists |
| `import_batches` | id, source_file, imported_at, row_count, status | new; provenance for every imported row |

`docs/data_dictionary.md` holds column-level definitions and must be updated with each migration.

### Stage 2: Supabase migration

- the same tables in PostgreSQL, with a `user_id uuid` column and Row Level Security policies restricting every row to its owner;
- a one-off migration tool that copies the SQLite file to Supabase and verifies row counts and net-worth totals per snapshot;
- the repository interface gets a Supabase implementation; domain and engine code do not change;
- Supabase credentials are never committed; the anon key is used only together with RLS.

## 7. Workbook and CSV Import

1. Import into an isolated staging structure.
2. Read stored cell values (not formulas) through `openpyxl`.
3. Map each supported sheet to domain records with explicit mappings.
4. Recalculate derived totals in Python.
5. Show validation results and created/updated record counts.
6. Back up the database, then commit atomically after the user approves the preview.
7. Never modify the original workbook.

Formulas, macros, array formulas, and pivot tables are not source data. A cell whose stored value is missing or unsupported is reported, not guessed.

## 8. Forecasting Engine

A monthly, deterministic, auditable projection per account:

```text
Asset value(t)     = opening value + contributions - withdrawals + valuation change - fees/taxes
Liability(t)       = opening balance + interest accrued - principal repaid
Net worth(t)       = sum(asset values) - sum(liabilities)
```

Contributions and withdrawals are cash flows; valuation change is return. They are always kept separate.

Each account or position selects its valuation method; account type is never used as a proxy.

### Deterministic valuation (v1)

- cash and savings: fixed or scheduled interest;
- term deposits and fixed income: maturity value, coupon, reinvestment;
- loans and mortgages: rate schedules, amortization, extra and one-off repayments, interest-only periods; payments split into interest, principal, and fees;
- property and private assets: explicit growth or depreciation;
- pension (pillar 2/3a) and insurance: scheduled contributions and stated return;
- equities: a single expected annual return per asset class;
- employee equity plan: purchases and conditional vesting (§5).

Supports monthly and annual compounding, changing rates, fees and taxes, maturity dates, and nominal versus inflation-adjusted values.

v1 forecasting delivers monthly and annual periods, salary and expense growth, saving-rate effects, loan amortization, pessimistic/baseline/optimistic scenarios, and the projected date at which a goal is reached.

### Common engine interface

```text
initialize(opening value)
validate assumptions
project one month
apply contribution or withdrawal
apply valuation change
apply fees or taxes
return closing value and audit breakdown
```

### Stochastic valuation (Phase 6)

After deterministic forecasting is stable: Monte Carlo on asset-class aggregates with log-normal returns, volatility, correlation, rebalancing, and seeded reproducible runs. Output: median path, percentile bands, probability of reaching a goal or ending below a floor, and drawdown summaries, alongside the deterministic baseline.

## 9. Screens

1. **Overview:** current net worth, month and year changes, asset/liability totals, quarterly relative change in net worth, balance-sheet structure charts and key ratios, saving rate, as-of date, goal progress.
2. **Balance Sheet:** grouped assets and liabilities, snapshot changes, quick single-account update, record transfers, inferred flows for review, account management.
3. **Cash Flow:** monthly income and expenses, exact versus estimated versus transfer flows, budget versus actual, saving and investment rate, transaction list, import status.
4. **Investments:** positions, cost basis, allocation versus target, unrealized gain/loss, manual prices.
5. **Equity Plan:** cycles, vesting calendar, unvested value, return per cycle versus no-plan baseline, concentration, amount at risk.
6. **Forecast:** horizon, assumption controls, deterministic chart with three scenarios, goal dates, save and compare scenarios.

## 10. Delivery Phases

### Stage 1 - Desktop with local SQLite

#### Phase 0 - Project setup (done)

- [x] Python package, Ruff, pytest, Pyright;
- [x] configurable database path outside the repository (`MONEY_MAN_DB`); rollback journal, no WAL;
- [x] integrity check on open; atomic migrations; backup before migrating an existing database;
- [x] schema `002`: transfers, estimated flows, categories, budgets, positions, prices,
  equity plan, goals, import batches;
- [x] synthetic fixture with transfers, prices, and equity-plan cycles, plus expected totals;
- [x] privacy, backup, and data-dictionary documentation;
- [x] minimal Flet desktop window showing the database status;
- [x] Python 3.12 and Flet 1.1; virtual environment kept outside Dropbox.

**Exit criteria:** `pytest` and `ruff check` pass; the app opens a desktop window connected to a database file in the PC folder.

#### Phase 1 - Read-only workbook overview (done)

- [x] import accounts (Balance sheet groups) and the 42-date balance history (`snapshots` A:D),
  with preview, explicit layout mapping, and errors that block the commit;
- [x] closed accounts (history only), side-flipped rows, blank and sub-centime amounts handled
  and reported;
- [x] net worth calculated independently of Excel and reconciled with the `Graphs` pivot;
- [x] Overview screen: net worth, changes, assets/liabilities, history chart, balance sheet;
- [x] real workbook committed into `financial_database` (2026-12-14), including the Balance
  sheet's current values as a 2026-12-14 snapshot.

Result on the real workbook: 34 accounts, 42 snapshots, 1'149 balances; all 42 dates reconcile.
Differences are at most 0.01 CHF, from rounding 152 sub-centime amounts (tolerance: half a
centime per rounded amount).

**Exit criteria:** net worth per imported snapshot matches the workbook to the centime; at least one historical chart renders.

#### Phase 2 - Editable balance sheet and transfers (done)

- [x] account management (add, rename, regroup, archive at zero balance, delete only without
  history) and dated snapshots (a new date carries the previous values forward, marked
  "not updated");
- [x] transfers between own accounts (Transfers screen);
- [x] estimated flows from consecutive snapshots, net of transfers, stored in
  `estimated_flows` and refreshed after every change; market-dependent accounts shown as low
  confidence (Flows screen);
- [x] quick update of a single account (pencil icon on each balance-sheet line);
- [x] backup, restore, and CSV export (Data screen and `money-man-backup`, `money-man-restore`,
  `money-man-export`); a backup before every deletion and restore, and confirmation dialogs.

**Exit criteria:** a transfer between two accounts leaves estimated saving unchanged; the full balance sheet can be updated and restored from a backup.

#### Phase 3 - Budget and transactions (done)

- [x] statement import (Swisscard CSV, UBS credit-card CSV, Revolut XLSX/CSV) with preview,
  fingerprint deduplication, import batches, and undo; CHF rows only;
- [x] categories, budgets (from the workbook's Budget sheet or the app), category rules,
  monthly actuals, saving and investment rate (Budget screen, since replaced by Cash flow);
- [x] transaction legs linked to transfers (automatically when a transfer is recorded, or
  "Mark as transfer"); exact and estimated flows side by side on the Flows screen, saving
  totals from balances only, so nothing is counted twice.

Open: card statements give the purchase side only. A full income picture needs the UBS
current-account statement (salary); its layout is not supported yet. Non-CHF Revolut
pockets are skipped.

**Exit criteria:** repeat imports create no duplicates; monthly totals reconcile to imported transactions; transfers do not appear in income or expense totals.

#### Phase 4 - Investments and equity plan (done)

- [x] instruments, positions, decimal CHF prices, asset classes, target allocation; import
  from the Investments sheet (linked Excel stock values decoded; USD converted to CHF);
  Investments screen with reconciliation to the balance sheet, price updates, and "set the
  balance to the positions value";
- [x] equity-plan purchases and awards imported from `PortfolioDetails.csv` (participant
  header skipped);
- [x] Equity Plan screen (§5): return per plan year against a no-plan baseline, measured and
  editable withholding, vesting calendar, unvested value at risk, employer concentration.

Result on the real files (imported on 14 Dec 2026): the 11 House positions total
CHF 87'466.42, equal to House on the balance sheet; the plan has 55 purchases and 167
awards, 810 restricted shares, about 280 unvested notional shares, and a measured
withholding of 37.6 % (2022) and 34.9 % (2023).

Sales: Equatex confirmations of sale (PDF) are imported and traced to plan years; sold
shares count at their net proceeds. The two real confirmations: 71 delivered 2022 shares sold on 6 Mar 2025
and 562 shares of plan year 2023 (457 purchased, 105 delivered) sold on 11 Aug 2026.

Open: including unvested shares in headline net worth (a setting) is not built yet;
released or delivered shares with no imported sale are assumed still held (the Equity plan
screen lists them).

**Exit criteria:** portfolio total reconciles to the investment accounts on the balance sheet; equity-plan returns per cycle match a hand-calculated fixture.

#### Phase 4b - Balance-sheet structure and real estate (done)

- [x] Overview: the net-worth history line replaced by the quarterly relative change (bars,
  the quarter in progress lighter, average compounded growth); key ratios (debt to assets, loan to value, cash reserve in months of
  outflows (the Cash projection's reserve, since 2026-12-17; before: card spending only), employer shares, liquid assets); what is owned and owed (assets against debts
  plus net worth); change in
  net worth per year by category; liquidity buckets (now, days, restricted until a date,
  pension, illiquid); allocation looking through investment positions;
- [x] Real estate screen: the SCPI valued as units x withdrawal value less a liquidity haircut,
  in EUR converted at a stored EUR/CHF rate; the financing loan from its terms (deferral with
  capitalized interest, annuity, insurance), its balance, cost, yearly schedule and
  break-even against today's value; check and update of both balance-sheet lines; import
  from the workbook's Amortization and Balance sheet sheets (schema 008).

- [x] Monthly update form (every account on one date, computed values pre-filled); prices
  only from Yahoo Finance (schema 009-010: symbol per instrument, quoted price and
  currency), including the UBS share at the portal-export import; Buy and Sell on positions;
  Investments: the quarterly change of the account, today's units at past month-end
  prices; buys and sales recorded with their cash and transfer (schema 011), splitting each
  quarter from then on into money in or out and value change (Modified Dietz return). The
  workbook never recorded investment cash flows, so earlier quarters stay unsplit. Routine
  in `docs/monthly_routine.md`.
- [x] Cash flow screen (replaces the Budget screen; budget versus actual removed): a personal
  cash flow statement (earned, spent, saved) for the month and the year to date, from
  payslips (PDF import, schema 012), the SCPI distributions (entered by hand, valued at each
  month's EUR/CHF), the SC card's discretionary spending by category (money into the card
  ignored, schema 013), fixed costs by category with ordinary income tax and pillar 3a
  (schema 014-015), the recorded trades and the SCPI loan schedule; pension and equity-plan
  contributions count as saved.

Limit: the yearly change shows where net worth changed, not how much was saving versus market
movement: that split needs the valuation models of Phase 5.

Possible improvements (not scheduled):

- Longer "today's units at past prices" history: Yahoo's line for the UBS Core MSCI World
  ETF (`WRDUSW.SW`) starts in July 2025, which sets the chart's start. Before an
  instrument's first price, a proxy on the same index (iShares Core MSCI World Acc,
  `SWDA.SW`, since 2009) could be scaled to that first price, with the estimated months
  marked on the chart.
- Cash flow statement, information it does not see yet. The inputs (payslips, SCPI
  distributions, the SC card, fixed costs) miss three kinds of money:
  1. one-off payments from the bank account (a repair or a trip paid by transfer, medical
     costs not refunded, money given, cash withdrawals);
  2. money in outside the payslip and the SCPI (equity-plan sale proceeds, dividends,
     interest, tax or insurance refunds);
  3. the final yearly tax bill or refund under ordinary taxation, which differs from the
     instalments entered as fixed costs.

  Proposal: a check rather than another monthly input. Compare the statement's "Left in
  cash" (what should have stayed in the accounts) with the actual change of the cash and
  savings accounts' balances between two monthly snapshots; show the gap as "Not
  explained". Add a form "Add one-off income or spending" (date, amount, label, income or
  spending, category), like the SCPI form, to record what the gap reveals.
- Cost of investing (asked 2026-12-20; now in Phase 5d, slice 4). What the investments cost each year, account by
  account and in total, in CHF and as a share of the money invested:
  1. one-off costs, paid when buying or selling: stamp duty, brokerage and trade fees,
     foreign-exchange margins (UBS transaction lists, the equity plan's sale fees);
  2. ongoing costs: each fund's expense ratio (TER, already stored per instrument) applied
     to its average value, and the account fees (the 3a's quarterly administration fees,
     paid by selling units; custody fees).
  Recorded yearly at the December check, from the imported transaction lists; shown as a
  yearly table with its trend, and its effect on the forecast (return net of costs).

- [x] Cash projection screen (schema 016): 12-month daily projection of the UBS cash account (salary,
  bonus, fixed costs with a day of month, card bill on the 25th, one-off flows), a reserve
  of one month of outflows, the shortfall warning, the amount free to move out, the
  upcoming payments. Specification: `docs/cash_projection.md`.

#### Phase 5 - Deterministic forecasting and goals (completes v1)

Specification: `docs/forecast.md` (schema 017).

- [x] valuation methods per account (interest, equities, employer shares, pillar 2, pillar
  3a, property, loan schedule, unchanged), default from the account type, editable with an
  own rate;
- [x] Flows screen: for investment accounts, the valuation change of a period from the
  recorded trades (balance change - net money in), instead of 0, from
  `investments.trades_tracked_from`;
- [x] monthly cash-flow sequencing: salary and bonus, pension and equity-plan contributions,
  fixed costs and card spending, SCPI loan and distributions, vesting of matching shares,
  the surplus above the cash ceiling invested by target weights;
- [x] three scenarios (returns, salary growth, spending growth), saved scenarios,
  comparison, yearly audit per account;
- [x] goals imported from `2026 Objectives` with progress and projected month (target and
  stretch).

**Exit criteria:** formula-level tests for each valuation method; scenario changes produce auditable account-level results.

#### Phase 5b - Monthly routine and goals

- [x] This month screen: the routine of `docs/monthly_routine.md` as a checklist, each step's
  status found from the data (portal export, prices, balance sheet, payslip, SCPI
  distribution, card statement, cash projection) or ticked by hand (setting
  `checklist.YYYY-MM`; no schema change);
- [x] Goals screen (`docs/goals.md`, schema 019): yearly goals with quarterly and monthly
  milestones from a plan per goal (made in December, or from the latest balance sheet when
  added later; re-plan with a reason), effort goals (invested, saved, saving rate, spending
  cap, money given), the saved/market split, the landing at year end, the monthly action
  (also in the checklist), the December "Plan next year" checklist step, long-term goals.
  Not built: the small chart per goal of the Year view;
- [x] forecast trust, step 1: the one-off flows of the cash projection and the employer's
  pension contribution (pension fund certificate, a setting) in the forecast; the audit kept
  per month;
- [x] forecast runs (schema 018): the baseline forecast from each monthly update's balance
  sheet, 24 months, frozen once a newer balance sheet exists;
- [ ] forecast trust, next: the forecast check (expected against actual, split into saving
  and market), once three months of runs exist.
- [x] the "not explained" check (`docs/cash_flow.md`): the cash flow statement's saving
  against the change of the cash and savings accounts less the cards on the balance sheets,
  month and year to date.
- [x] Overview: the balance sheet table removed; the account detail is on the Balance sheet
  screen.
- [x] Balance sheet screen restyled: net worth, assets and liabilities tiles; how many accounts
  were updated since the previous snapshot; groups shaded with their share of the side;
  changes in green or red by their effect on net worth; "not updated" as a badge; zero
  balances greyed; the less used actions in a "More" menu.
- [x] Balance sheet: the accounts the app computes (investment positions, employer shares,
  SCPI and its loan) marked "computed", with today's value when it differs; the progress line
  counts only the accounts typed by hand. Computed values are still confirmed in the Monthly
  update.
- [x] Cash flow screen restyled: after-tax income with one bar in the three roles' colours;
  the statement as a table with shaded section totals, the fixed costs and the card folded
  (a click opens their categories); the check and the contingent shares in
  cards; the explanations folded under "How this is computed"; fixed costs grouped by
  category with their monthly total and their actions in a menu; categories with their share
  of the card's spending. Shared look in `ui/table_style.py`.
- [x] Cash projection: planned payments in instalments (schema 021; a one-off is a plan of
  one), estimated or certain, one payment changeable; payments grouped by month (in, out, to
  investments, lowest balance; a click opens the month), transfers split by the Forecast's
  allocation; the chart's reserve-to-ceiling band and transfer dots; the table style; the
  assumptions folded.
- [x] Overview: the cash reserve in months of the Cash projection's outflows (it was card
  spending only).
- [x] Equity plan: UBS risk section (docs/employer_risk.md, schema 022): what depends on
  UBS, three stress cases with job loss, loss odds from a block bootstrap of the share's
  history since 1995, and switching to MSCI World over 12 months, with its costs.
- [x] One balance-sheet snapshot per month (schema 023): a balance set on another day moves
  the month's snapshot to that day, after a backup; months with several merged. Equity plan:
  "Set the balance" button for the shares in the plan, as on Investments.
- [x] Overview restyled in the table style: what is owned and owed as a table under its two
  bars; the yearly change as a ruled table; how soon assets could be used as a ladder with
  the amount usable by each step (the card bills deducted from Available now, the employer
  shares by release date); the allocation grouped by family (stocks, real estate, pension,
  cash, bonds, other) with bars to scale (they were all drawn full length).
- [x] Investments from units: the UBS positions export imported per portfolio (schema 024:
  instruments by ISIN, Yahoo symbol found by ISIN, UBS's cost), every key4 pot valued from
  units x Yahoo prices like House; an allocation rule per account and "Invest by the rule"
  (new money only, whole units for ETFs); a table of every investment and pension account
  (valued from units, or typed: pillar 2, AXA 3a); the yearly export in December's checklist.
  One tab per account; money put in fund by fund for House (Buy and Sell per ETF), split by
  the rule for every other account (Invest by the rule, Sell per fund).
- [x] Overview from the positions: the UBS 3a itemised (only pillar 2 and the AXA 3a stay
  "mix not known", by name), mixed funds split by their factsheet (`instrument_mix`), the
  part of each line held in pension accounts, and the funds' yearly costs (TER x value)
  per account.
- [x] Investments "All accounts": By fund (one line per fund across accounts, opened onto
  its accounts; price year to date, gain on cost, ongoing costs; the typed pension
  accounts after) or By account (balance check, rule, last UBS export). Fetch prices also
  adds month-end history for a held fund without a price at the end of last year.
- [x] The workbook is no longer used: its import buttons removed (Investments, Real estate,
  Goals; the command-line importers remain); the file pickers open in "Net Worth Data".
- [x] Imports work in the browser version (the file is read from a temporary copy) and say
  what went wrong instead of doing nothing.
- [x] Cash flow statement: spending, saving and investment all shown positive; a last line
  checks that they add up to the after-tax income. Cash projection: a payday on a weekend
  is paid the Friday before.
- [x] Fixed costs: the first month can be changed; costs ended or not yet started are folded
  under "Ended" and "Starts later".
- [x] Overview: year-on-year change of net worth (tile and monthly chart), split into new
  money (the statement's saving + investment) and market and other, with the 12-month
  average; the split needs a payslip for each month. "What you own and what you owe" is a
  waterfall by account group, in % of assets. The per-year change chart was removed.
- [x] Phone access: `money-man-web` listens on this computer only; `--phone` also on the
  home network, with a passcode and remembered devices (docs/privacy.md).
- [x] Imports in the browser list the files of their "Net Worth Data" folder, newest first
  ("Browse..." for another); This month's import steps open their import directly.
- [x] One look (`ui/theme.py`): pumpkin for the app (menu, buttons, fields), blue for a rise
  and red for a fall on every screen, one tile style, one text scale, each screen's actions
  on its title row (rarer ones in the menu).

#### Phase 5d - Finance department (decision support)

Phases 0 to 5b built the accounting department: it records, checks and explains. This phase
adds the finance department: what a CFO needs to decide where the next franc goes and whether
the year is on track. Phase 6 then puts probabilities on the same decisions (the odds of
reaching Financial Freedom by its date). Done before Phase 5c (decided 2026-12-20). One
rule throughout: the app compares options with the user's own figures, it never recommends
one.

Built in vertical slices (decided 2026-12-21): each slice goes end to end (data,
calculation, screen, tests, docs) and is usable on its own once finished; each starts with
a mockup. The slices live as sections of a new "Finance" screen, so the accounting screens
stay as they are. Returns are the Forecast scenarios' fixed returns per asset class
(Baseline by default, the three shown side by side) until the methodology department
(Phase 6b) models them.

- [x] **Slice 1 - The Finance screen and its actions (skeleton).** The new "Finance" screen
  with the CFO page's frame and its "Actions" section: what to do now, each action with its
  reason, its amount and its date, and a link to the screen where it is done. The first
  action is the Cash projection's top-up warning (the account falls below its reserve, or
  below zero: how much, before when), also shown on the Overview; the later slices add
  their own actions (a budget overrun, a goal behind, the Freedom gap, a tax room left).
  Actions come from the user's own rules and targets (reserve, budget, goals); they never
  pick an investment. The Cash projection already carries the transfers that pay the loan
  and the taxes (as fixed costs), and This month already warns of a shortfall: this slice
  builds the frame the other slices fill (decided 2026-12-21). Needs: nothing.
  Done 2026-12-21: `engine/actions.py`, `ui/finance_page.py`, docs/finance.md.
- [x] **Slice 2 - Financial Freedom.** Definition (decided 2026-12-20): the day the money
  already invested for retirement, left to grow with nothing more added, will reach what
  retirement needs ("Coast FI"). From then on, the whole income can go to living and to
  safety (cash and savings); only the mandatory pension contributions taken from the
  salary go on. Parameters (settings, changed on the screen):
  - the target date: 7 years from when it is set (end of 2033);
  - the retirement age (by default the standard one, 65) and the birth date (a setting in
    the database, never in the repository);
  - the accounts that count toward it: the balance sheet's groups "Retirement Accounts"
    and "Family Accounts" (chosen 2026-12-20), so an account moved into or out of them
    follows; the other groups are cash, safety and project money;
  - the yearly spending in retirement: by default the last 12 months' spending of the
    cash flow statement, raised by the Forecast's "Spending growth (inflation)" up to
    retirement; a typed amount replaces it;
  - the pensions expected then (AVS, from its estimate), which reduce what the capital
    must cover;
  - the withdrawal rate: 3.5 % by default (2026-12-23; 4 % before), an assumption the
    methodology department (Phase 6b) will refine; the returns from the
    Forecast scenarios, applied to each counted account's mix, after costs, on the same
    basis as the spending (nominal: both include inflation).

  Shows: the capital retirement needs, what the counted accounts must be worth on the
  target date to grow into it, the gap against today's path and the investing needed each
  year to close it, the date reached at today's pace, whether the year's goals are on
  that path, and the long-term goal "Financial Freedom" (1'500'000 today) against the
  required figure; under the three scenarios. Needs: the AVS estimate (optional), the
  withdrawal rate.
  Done 2026-12-21 (`engine/freedom.py`, `ui/freedom_view.py`, docs/finance.md): each
  account grows at its own rate (exact method); the AVS estimate and the 4 % rate are
  settings. Left for slice 10: the comparison with the year's goals and with the long-term
  goal "Financial Freedom".
- [x] **Slice 3 - Budget.** Spending per category, fixed or adjustable; each month against
  the actual figures, with the year's landing. The goals are results; the budget is how to
  reach them. By default each category is last year's actual spending, raised by the
  Forecast's "Spending growth (inflation)"; a category's amount can be typed instead; the
  year's one-off spending comes from the Cash projection's planned payments (not typed
  twice; 2027: the PPL training, 10'410). Needs: the amounts to change.
  Done 2026-12-22 (`engine/budget_plan.py`, `services/budget.py`, `ui/budget_view.py`,
  docs/finance.md): typed amounts, the year to date and its landing, what the budget leaves
  against the net worth goal, an action for a category well over its budget. The trips
  were estimated from the balances until 2026-12-30; Revolut is now imported from its
  statements, with trips by date (docs/cash_flow.md).
- [x] **Slice 4 - Returns and costs.** Done 2026-12-22 (`engine/returns.py`,
  `services/returns.py`, `ui/returns_view.py`, docs/finance.md). Still to come: the trade
  costs, from the UBS cash account statement, and the AXA 3a's contract fees. As planned: The return of each account per year, money-weighted
  from the account flows, after costs, next to a reference index and to the loan's rate;
  the cost of investing (from "Possible improvements"): one-off costs (stamp duty, trade
  fees) and ongoing costs (TER, custody, the 3a's fees), per year. Needs: the yearly flows
  (imported in December).
- [x] **Slice 5 - Risk.** Done 2026-12-22 (`engine/risk.py`, `services/risk.py`,
  `ui/risk_view.py`, docs/finance.md), with a crash of every stock at once, the unhedged
  currencies and the user's own limits. As planned: one view: the
  double UBS risk (shares and salary from the same employer), the total EUR exposure (SCPI,
  Boursorama, Livret A), the months of spending the cash covers, the UBS stress cases
  gathered there. Needs: nothing.
- [x] **Slice 6 - Tax.** Done 2026-12-22 (`engine/tax.py`, `services/tax.py`,
  `ui/tax_view.py`, docs/finance.md), from the return until the assessment comes, with the
  list of the accounts to declare. As planned: the marginal rate from the last assessment,
  the 3a room left this year, the pension buy-in room from the certificate, what each would
  save, the wealth tax.
  Needs: the last tax assessment.
- [x] **Slice 7 - The loan and where the next franc goes.** Done 2026-12-22
  (`engine/next_franc.py`, `services/next_franc.py`, `ui/next_franc_view.py`,
  docs/finance.md); still open: whether the loan's interest is deductible, left out until
  known. As planned: the loan's conditions (rate
  fixed and until when, end date, early-repayment penalty, whether its interest is
  deductible in France); then the options side by side: repaying the loan early (its rate,
  certain, in EUR), the 3a, a pension fund buy-in, investing by the rule, the cash reserve.
  For each: the effect after tax, how long the money is locked, the risk, the effect on
  the Financial Freedom date. No recommendation. Needs: the loan's conditions. Depends on
  slices 2, 4 and 6.
- [x] **Slice 8 - Big projects** (2026-12-22). The Projects tab: spending with a payment plan
  free to change and a Paid tick, read by the Cash projection, the budget and the Forecast
  once decided; a home purchase with the own money, the banks' affordability test and the
  effect on net worth and the Freedom date. Later: deciding a home purchase (the forecast
  with the home and its mortgage), the tax on pension money withdrawn. Extended 2026-12-30:
  a card or Revolut line takes the place of a planned payment, so that it counts once; the
  trips are listed there with their budget; two checks in This month.
- [ ] **Slice 9 - Protection.** What the disability, death and liability insurance cover,
  and the gaps (typed in, kept current). Needs: the policies.
  Received 2026-12-21: the household (liability) and motorcycle policies; details kept
  outside the repository. Still needed: disability and death cover.
- [ ] **Slice 10 - Bringing it together.** Started 2026-12-22: the Finance screen is split in
  tabs, with a Summary tab (the actions, then one line per tab). The CFO page completed, at the top of the
  Finance screen: each indicator against its target, with an alert when off track (saving
  rate, the counted accounts against the Freedom path, return after costs, cost of debt
  against the assets' return, cash runway, concentration on UBS and on EUR, the estimated
  Freedom date), below the actions of slice 1 (the actions come first, decided
  2026-12-21); the December review: a one-page yearly
  report (income, spending, saving, market, against the budget and the goals) and a
  decision log (decision, date, reason, when to review it), with a December checklist
  step; the phase's exit criteria checked.

Order: slice 1 first (the frame, small), slice 2 next (the core: slices 7, 8 and 10 depend
on it); slices 3, 6 and 9 stand alone and can move with the user's inputs; slice 7 after 2,
4 and 6; slice 10 last.

**Exit criteria:** for any decision on where money goes, or on a big project, the app shows
from the user's own data its effect on net worth, cash, risk and tax, and on the Financial
Freedom date: no figure the decision needs lives outside the app. Each month it says whether
the year is on track against the budget and the goals, and which lever is off. The return
calculations, the option comparison and the budget-to-actual reconciliation are tested
against hand-calculated cases.

#### Phase 5c - Phone-friendly layout (later)

Phone access works (Phase 5b), but the screens are laid out for a computer: rows of
fixed-width cells (tables about 700 px wide), a permanent side menu, charts with 9 to 12
bars. On a phone (about 390 px) they need sideways scrolling. Planned in two steps:

1. **Usable everywhere:** below phone width, the side menu becomes a menu button, margins
   shrink, and wide tables scroll sideways inside their own box instead of the whole page.
   Mostly in the shared table helpers (`ui/table_style.py`) and the shell.
2. **Comfortable where it matters:** on the screens used on the phone (to choose: e.g.
   Overview, This month, Cash projection, Transactions), tables drop the columns they mark
   as secondary, tiles stack, charts show fewer bars.

A phone-first design (cards instead of tables) is left to the Android client (Phase 8).

**Exit criteria:** every screen opens on a 390 px wide browser without content cut off;
the chosen screens read without sideways scrolling; headless tests build them at that
width.

#### Phase 6 - Stochastic forecasting

Moved from Stage 2: it needs the Phase 5 engine, not the cloud or the phone.

- Monte Carlo engine (§8) on asset-class aggregates, with percentile bands, goal
  probabilities, and drawdowns; return, volatility, and correlation per asset class are
  editable long-run assumptions (the history is too short to estimate them).

**Exit criteria:** seeded runs are reproducible; percentile and drawdown calculations are tested.

#### Phase 6b - Methodology department (next)

Noted 2026-12-21; brought forward 2026-12-22, before Phase 5d slice 9 (Protection), to test
the assumptions behind the Financial Freedom date and know their weaknesses. A department that models the long-run assumptions the
other departments use, with its method and sources shown, so each figure is argued rather
than typed. Until then they are fixed and shown as assumptions.

Each assumption gets a **source**, a **range** and a **confidence** level, next to its value.
The user decides which figures replace today's.

**Steps**

- [x] 1. (2026-12-23) Stress test in the Freedom tab, for today's pace and the year's budget: each
  assumption moved alone, its break-even (how wrong it can be before the target year is
  missed), and several moved together. No new data; it tells where precision matters.
- [x] 2. (2026-12-23, docs/forecast.md) Returns after inflation, by what each account holds, after fees (topics 1 and 3).
- [x] 3. (2026-12-23, 3.5 %, docs/finance.md) The withdrawal rate in CHF, with the order of good and bad years (topics 2 and 13).
- [ ] 4. Swiss pension rules and tax in retirement (topics 5, 6, 9 and 10).
- [ ] 5. The mix that changes with age, then volatility and probabilities with Phase 6
  (topics 4, 7 and 13).

The spending in retirement, the money going in and the salary growth (topics 8, 11 and 12)
are the user's own figures: step 1 shows their effect, and they are reviewed with it.

What Financial Freedom needs from it, most important first (listed 2026-12-21; the effect of
1 to 3 and of the AVS indexation was tested on the Baseline, the rest is judgement):

1. **Returns after inflation:** inflation and returns set together, since Freedom depends on
   the gap between them. Inflation (the Forecast's "Spending growth") also raises the
   spending in retirement and the AVS pension.
2. **The withdrawal rate** for this case: in CHF, for a retirement of about 30 years, with
   the mix held then. It was 4 % until 2026-12-23, now 3.5 %; the 4 % rule comes from
   US history.
3. **Returns by what each account holds**, after fees: a 100 % equity 3a is not a mixed 3a,
   and a single stock (UBS) is not a market.
4. **A mix that changes with age:** today's mix is kept until 65; reducing equities before
   retirement would raise the amount needed.
5. **Pension rules:** how the AVS is indexed, the interest credited by the pension fund, and
   pillar 2 taken as a pension (conversion rate) or as capital.
6. **Tax in retirement:** on pensions and on capital withdrawals; ignored today, so the need
   is probably understated.
7. **Volatility and correlation**, and what "pessimistic" means: today's Pessimistic shifts
   give returns below inflation for 30 years (equities 2 %, 3a and UBS shares 1 %, inflation
   2.5 %), so Freedom is never reached in it. Phase 6 then gives a probability of reaching
   Freedom instead of a yes or no; its long-run assumptions could be the first part.

Added 2026-12-22, after moving each assumption alone (one point on returns or inflation is
enough to miss the target year):

8. **The spending in retirement:** the amount itself, and how health costs and housing change
   with age.
9. **Pension contributions until 65:** they are counted after Freedom, which assumes a similar
   salary until then. Without them Freedom comes years later.
10. **The AVS amount**, not only its indexation: lower with fewer or smaller contributions
    after Freedom.
11. **The money going in each year:** today's pace repeats the last 12 months; the budget's
    path invests everything the budget leaves.
12. **Salary growth:** a smaller effect.
13. **A market fall, and the order of the years:** a fall just before or just after 65 hurts
    more than the same fall later.

The Forecast scenarios, the Financial Freedom target and the option comparison then use
its figures instead of the fixed ones.

### Stage 2 - Cloud and Android

#### Phase 7 - Supabase backend

- PostgreSQL schema with `user_id` and RLS;
- Supabase repository implementation and authentication;
- SQLite → Supabase migration tool with verification;
- revised privacy section (data leaves the PC).

**Exit criteria:** the desktop app runs against Supabase with identical totals to the SQLite version for every snapshot.

#### Phase 8 - Android client

- start with a packaging spike: a signed APK that authenticates, reads from Supabase, and draws one chart;
- adapt layouts for narrow screens; offline read cache if needed;
- test cold start, rotation, large history, and low memory.

**Exit criteria:** a signed APK installs, signs in, and shows the same Overview as the desktop app.

## Year-on-year split from account flows (done 2026-12-18: UBS transaction lists)

The split of the year-on-year change into new money and market is computed today from the
statement (after-tax income - spending): unrecorded spending inflates new money, and it
needs a payslip for every month. Planned: split account by account, market = change in
value - money put in + money taken out; transfers between own accounts cancel. Rules
decided with the user:

- the employer's pension contributions are new money;
- gifts would be a separate bar ("gifts"; none today);
- dividends and interest left in the account are market.

Source: the banks' transaction lists (first: a UBS portfolio export, fund purchases),
mapped to the app's accounts. Cash and card accounts need none: their whole change counts
as new money.

- [x] UBS transaction list import (yearly), `account_flows`, the check on the Overview
  (tile line and table), December's checklist step.
- [ ] Import the other UBS portfolios' lists; flows of the accounts outside UBS (pillar 2
  contributions, AXA pillar 3a, House, BOA, SCPI, Wiseed; the SCPI loan from its schedule).
- [x] The other accounts (pension, 3a, equity plan, real estate, loans) checked with what
  the app records; an account can be counted as a loss (a loan not repaid), apart from
  the market (2026-12-18).
- [x] Cash flow statement: the yearly list corrects the app's trades to the bank's
  (record the missing, fix the amounts, remove the others; positions unchanged), so the
  statement's investment is the bank's. 2026: the trades are recorded from the list
  (none were recorded); from 2027 they are recorded during the year and the list checks
  them.

## 11. Verification

Automated tests cover at minimum:

- net worth, group totals, and snapshot aggregation;
- transfers netting to zero and exclusion from category totals;
- snapshot-derived flows net of transfers and valuation change;
- transaction deduplication and import partial failures;
- budget category sums;
- loan interest/principal schedules, changing rates, extra repayments;
- deterministic accrual for cash, deposits, pension, and property;
- equity-plan cycle returns, vesting, forfeiture, and concentration;
- contribution timing and monthly compounding;
- scenario differences;
- SQLite/Supabase parity (Stage 2).

Reconciliation against the workbook is exact to the centime unless a test documents a specific tolerance.

### Code health (review of 2026-12-18)

About 25'000 lines, 299 tests, 90 % of the code covered, lint and type checks clean. To do,
by value:

- [x] The browser version listened on every network address without a login: now this
  computer only, `--phone` with a passcode (Phase 5b).
- [x] One `Month` type (`models/month.py`) for month arithmetic and the YYYY-MM text: the
  helpers that did the same job now use it, and no code cuts dates or month text by
  character position any more.
- [x] Months passed as `Month` between modules wherever months are computed on: fixed
  costs, the cash projection, the cash flow statement, the year-on-year split, the
  checklist and the goals board (2026-12-18). Kept as YYYY-MM text by choice, since they
  only pass months through to storage or the screen: the ledger and budget, the forecast
  and its runs, the month pickers. The database keeps the text; dialogs parse what is
  typed.
- [x] Amounts: CHF crosses modules in centimes (`*_minor`); every franc/centime conversion
  goes through a named function in `models/money.py` (`to_minor`, `round_to_minor`,
  `from_minor`, `amount_text`, `chart_value`, `round_to_francs`). The `* 100` and `/ 100`
  left are percentages, London prices in pence, and goal targets (francs or hundredths
  of a percent on one scale).
- [ ] Stricter lint (`DTZ` for naive dates, `RUF`, `SIM`, `C4`) and strict type checking of
  `engine/`.
- [x] A GitHub Actions workflow running lint, types and tests on every push
  (`.github/workflows/ci.yml`, Windows); the tests cannot reach the network (a guard in
  `tests/conftest.py`).
- [x] Pinned dependency versions: `requirements-lock.txt` (every package at its exact
  version), used by the CI; updated on purpose only. `yfinance` in particular changes
  without warning.
- [ ] Split the largest modules (`portfolio_store.py`, `database.py` with every migration
  inside, `cli.py`) and move each migration to its own file.
- [ ] One shared fold (open/close) component instead of three (statement, fixed costs, By
  fund).
- [ ] Tests for the Data screen (backup, restore: 38 %), the investments import and the price
  fetch (70 %).

## 12. Security and Privacy

- Stage 1: all data stays in the local PC folder (synchronized only by the user's own Dropbox); no network calls or analytics.
- the database file, exports, and backups are never committed (`.gitignore` already excludes `*.sqlite3`, `exports/`, `backups/`);
- development fixtures are synthetic;
- every imported value keeps its import batch for provenance;
- Stage 2 moves data to Supabase: RLS on every table, credentials outside the repository, and the privacy document updated before any real data is uploaded.

## 13. Risks and Mitigations

| Risk | Mitigation |
|---|---|
| Dropbox corrupts or conflicts the SQLite file | No WAL, single machine at a time, backup before writes, integrity check on open |
| Excel formula differences | Reimplement calculations; test against fixtures |
| Workbook layout changes | Explicit mappings; fail validation with actionable diagnostics |
| Floating-point money errors | Integer centimes and `Decimal` |
| Transfers counted as saving or spending | Explicit transfer records; tests for zero net effect |
| Equity plan rules misunderstood | Confirm ratio, vesting, and tax treatment against plan documents; keep them configurable |
| Employer-stock concentration underestimated | Concentration metric on Overview and Equity Plan screens |
| SQLite → PostgreSQL drift | Portability rules (§6); parity tests in Stage 2 |
| Forecast false precision | Show assumptions and ranges; label projections |
| Android packaging instability | Packaging spike at the start of Phase 8; pinned Flet version |
| Personal data leakage | Synthetic fixtures; secret scanning; RLS in Stage 2 |

## 14. Next Step

v1 is complete with Phase 5. Next: use it monthly; Phase 6b (the methodology department,
brought forward on 2026-12-22, starting with the stress test of the Freedom tab); then the end
of Phase 5d (the finance department: slices 1 to 8 done; slice 9, protection, then slice 10,
bringing it together), the code health items of §11, Phase 5c (phone-friendly layout) and
Phase 6 (stochastic forecasting).
