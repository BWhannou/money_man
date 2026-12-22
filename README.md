# Money Man

Personal net-worth tracking and scenario planning. Stage 1 is a desktop app with a local
SQLite database; Stage 2 moves the data to Supabase and adds an Android client.

This repository is in Phase 0 (project setup). See [ROADMAP.md](ROADMAP.md).

## Requirements

- Python 3.12 or newer
- SQLite 3 (included with Python)

## Setup

The virtual environment lives **outside Dropbox**: Dropbox locks files while syncing, which
breaks `pip` inside a synced folder.

```powershell
py -3.12 -m venv $env:LOCALAPPDATA\venvs\money_man
& $env:LOCALAPPDATA\venvs\money_man\Scripts\Activate.ps1
python -m pip install -c requirements-lock.txt -e ".[ui,dev]"
pytest -p no:cacheprovider
ruff check --no-cache .
pyright
```

In VS Code, select `%LOCALAPPDATA%\venvs\money_man\Scripts\python.exe` as the interpreter.

## Run

The commands below are small programs in the virtual environment's `Scripts` folder
(`%LOCALAPPDATA%\venvs\money_man\Scripts`), which is not on the `PATH`: typed alone in a new
terminal, they are "not recognized". Three ways to start the app:

| How | Desktop app | Browser, this computer only | Browser, and your phone on the home Wi-Fi |
|---|---|---|---|
| Double-click in this folder | `money-man.cmd` | `money-man-web.cmd` | `money-man-phone.cmd` |
| Command Prompt, from anywhere | `"%LOCALAPPDATA%\venvs\money_man\Scripts\money-man.exe"` | `"%LOCALAPPDATA%\venvs\money_man\Scripts\money-man-web.exe"` | the same, then ` --phone` |
| A terminal with the environment activated (`Activate.ps1`, see Setup), or with the `Scripts` folder on the `PATH` | `money-man` | `money-man-web` | `money-man-web --phone` |

`money-man-web.cmd` passes options on (`money-man-web.cmd --phone`, `--port N`). The browser
version is a small web server in its window: keep the window open, Ctrl+C or closing it
stops the app. `--phone` starts only once a passcode is set (Data, Phone access, on this
computer) and prints the address to open on the phone; the rules are in
[docs/privacy.md](docs/privacy.md). Every command takes `--help`.

With the environment activated:

```powershell
money-man-import                # preview the import of ..\Net Worth Data\Archive\Personal_Finance.xlsm
money-man-import --commit       # write it (backs up an existing database first)
money-man                       # open the app (or: python -m money_man.app)
money-man-web                   # the same app in the browser, http://localhost:8551 (--port N),
                                # this computer only; --phone: also your phone (passcode);
                                # same database: do not edit in both at once
money-man-backup                # copy the database to ..\financial_database\backups\
money-man-restore               # list backups; money-man-restore <file> restores one
money-man-export                # CSV of accounts, balances, transfers, transactions to ..\financial_database\exports\
money-man-import-budget         # preview the categories and card rules of the Budget sheet (--commit)
money-man-import-statement FILE --account "SC credit card"   # preview, then add --commit
money-man-import-investments    # preview the Investments sheet's positions (--account House --commit)
money-man-import-equity         # preview ..\Net Worth Data\Equity plan\PortfolioDetails.csv (--commit)
money-man-import-equity-sale    # preview the Equatex sale confirmations (PDF) in ..\Net Worth Data\Equity plan\sales (--commit)
money-man-import-real-estate    # preview the SCPI holding and its loan from the workbook (--commit)
money-man-fetch-prices          # preview the latest prices from Yahoo Finance in CHF (--commit)
money-man-import-payslip FILE.pdf ...  # preview UBS payslips (--commit)
money-man-import-scpi-income    # preview the workbook's SCPI distributions in CHF (--commit)
                                # prices only come from Yahoo; positions change with Buy/Sell
```

The app has fourteen screens: **Overview** (net worth, quarterly change, key ratios, and the structure of the
balance sheet: a waterfall of what is owned and owed by account group, liquidity, allocation; the year-on-year change split into new money and market), **This month** (the monthly
routine as a checklist: each step done, to do, or not due yet, found from the data where the app
can see it, else ticked; a button to each step's screen), **Goals** (each yearly goal
against a plan made from the forecast: ahead, on track or behind, saved versus market, the
landing at year end, what this month needs; Year, Quarter and Month views; re-plan with a
reason; long-term goals), **Balance sheet** ("Monthly
update": every account in one form on one date, pre-filled where the app can compute the
value; update one balance with the pencil icon; manage accounts with the settings icon), **Cash flow** (a cash flow statement
for the month and the year to date: salary from the payslips down to net pay, SCPI
distributions, fixed costs and card spending by category, ordinary income tax, what was
then saving (kept in cash and savings accounts) and investment (everything else, with the
employer's pension contribution and vested matching shares), each role's share of after-tax
income (docs/cash_flow.md); the fixed costs; the card's spending categories), **Cash projection** (the cash account day by day over 12
months: salary, bonus, fixed costs, card bills, planned payments one-off or in instalments; a
reserve of one month of outflows, the amount free to move out, the shortfall date, the
payments by month), **Forecast**
(net worth month by month over 10 years, adjustable, in pessimistic, baseline, optimistic and
saved scenarios; goals with progress and the month each scenario reaches them; assumptions,
allocation of the surplus, growth method per account, yearly audit per account), **Transactions** (import a Swisscard,
UBS card, or Revolut statement; categorize; mark transfers), **Investments** (positions,
allocation versus target, prices fetched from Yahoo with their quote currency, Buy and Sell,
reconciliation with the balance sheet, the quarterly change of the account split into money
in or out and value change once trades are recorded, the trades, and today's units at past
month-end prices), **Equity plan**
(UBS Equity Plus: return per plan year, sales, vesting calendar, amount at risk,
concentration; UBS risk: stress cases, the chance of a loss, and switching to MSCI World,
from the share's history since 1995, docs/employer_risk.md; share price simulation: price
bands, each cycle's break-even, chance of a loss and put value, and a backtest,
docs/share_simulation.md), **Real estate** (SCPI value
after haircut, its loan's schedule and cost, equity in the operation; its distributions
against the loan's interest and insurance in CHF, with the exchange rate's effect,
docs/real_estate_carry.md),
**Transfers** (money moved between your own accounts), **Flows** (estimated saving per
period, net of transfers), and **Data** (backup, restore, export).

Re-running the import is safe: accounts are matched on their workbook name and workbook
snapshots are replaced. `--current-as-of YYYY-MM-DD` also imports the Balance sheet's current
values as a snapshot on that date.

The database defaults to `..\financial_database\money_man.sqlite3` (next to this repository,
outside git). Override it with `$env:MONEY_MAN_DB = "C:\path\to\file.sqlite3"`. Pending schema
migrations run on start; an existing database is backed up to `backups\` first.

## Project boundaries

- All amounts are CHF, stored as integer centimes and computed with `Decimal`.
- Transfers between own accounts are never income, spending, or saving.
- Recorded transactions and snapshot-derived estimates remain separate.
- Synthetic fixtures only; personal data, databases, and backups are never committed.

- Every buy and sale of an investment is recorded in the app (Buy and Sell), with its cash:
  it splits an investment account's change into money in or out and value change.

See [docs/monthly_routine.md](docs/monthly_routine.md) for keeping the balance sheet up to
date, [docs/data_dictionary.md](docs/data_dictionary.md) and [docs/privacy.md](docs/privacy.md).
