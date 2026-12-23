# Money Man

A personal finance app for one person: what you own and owe, where the money goes, what is
coming, and what your choices would change. Everything is in Swiss francs, in a SQLite
database on your own computer. It runs on Windows as a desktop app, or in the browser, also
from your phone on the home Wi-Fi.

It is in monthly use. The finance department (Phase 5d) is being built, slice by slice; the
cloud database and the Android app (Stage 2) come later. See [ROADMAP.md](ROADMAP.md).

## Requirements

- Python 3.12 or newer
- SQLite 3 (included with Python)

## Setup

The virtual environment lives **outside Dropbox**: Dropbox locks files while syncing, which
breaks `pip` inside a synced folder. `requirements-lock.txt` pins the exact versions.

```powershell
py -3.12 -m venv $env:LOCALAPPDATA\venvs\money_man
& $env:LOCALAPPDATA\venvs\money_man\Scripts\Activate.ps1
python -m pip install -c requirements-lock.txt -e ".[ui,dev]"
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

After a code change, restart the app: it applies the new database migrations when it starts.

## Commands

Day to day, everything is done in the app. These are for the first import, backups and
checks. With the environment activated:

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
money-man-fetch-prices          # preview the latest prices from Yahoo Finance in CHF (--commit);
                                # prices only: positions change with Buy and Sell
money-man-import-payslip FILE.pdf ...  # preview UBS payslips (--commit)
money-man-import-scpi-income    # preview the workbook's SCPI distributions in CHF (--commit)
```

Re-running the import is safe: accounts are matched on their workbook name and workbook
snapshots are replaced. `--current-as-of YYYY-MM-DD` also imports the Balance sheet's current
values as a snapshot on that date.

The database defaults to `..\financial_database\money_man.sqlite3` (next to this repository,
outside git). Override it with `$env:MONEY_MAN_DB = "C:\path\to\file.sqlite3"`. Pending schema
migrations run on start; an existing database is backed up to `backups\` first.

## Screens

| Screen | What it shows |
|---|---|
| **Overview** | Net worth, its quarterly and year-on-year change (new money, market, loss), the structure of the balance sheet, key ratios; the first open action |
| **Finance** | The finance department: actions and decisions, in tabs (below) |
| **This month** | The monthly routine as a checklist: what is done, to do or not due yet, with a button to import each file or open the screen |
| **Goals** | Each yearly goal against its plan: ahead or behind, saved versus market, the landing at year end; long-term goals |
| **Balance sheet** | Every account on one date; the monthly update in one form, pre-filled where the app can compute the value; manage accounts |
| **Cash flow** | Income, spending, saving and investment, for the month and the year, from the payslips, the card, the fixed costs and the SCPI distributions |
| **Cash projection** | The cash account day by day over 12 months: the reserve, what is free to move out, a shortfall and its date, the planned payments |
| **Forecast** | Net worth over 10 years (adjustable) in pessimistic, baseline, optimistic and saved scenarios, with the assumptions and a yearly audit |
| **Transactions** | Import card and account statements, categorize them, mark transfers |
| **Investments** | Positions, allocation against its target, prices from Yahoo, Buy and Sell, return and value change, the pillar 3a's yearly check |
| **Equity plan** | UBS Equity Plus: return per plan year, sales, vesting calendar, the risk of the employer's share, a share price simulation |
| **Real estate** | The SCPI's value after its exit cost, its loan, and its distributions against the loan's cost |
| **Transfers** | Money moved between your own accounts |
| **Flows** | Estimated saving per period, net of transfers |
| **Data** | Backup, restore, export, phone access |

The tabs of **Finance** ([docs/finance.md](docs/finance.md)):

| Tab | Question it answers |
|---|---|
| **Summary** | What to do now, and one line per tab |
| **Freedom** | When could the money saved carry you to retirement without saving more? |
| **Budget** | What will the year cost, and is it on track? |
| **Returns** | What did each account earn, what does it cost, and how does it compare with an index? |
| **Risk** | What if the salary stops, or the markets fall? Where is the money concentrated? |
| **Tax** | How much tax to expect, what a pillar 3a payment saves, which accounts to declare |
| **Next franc** | What the same amount becomes if it repays the loan, is invested, or is kept |
| **Projects** | What a big spending or a home purchase changes, and its payments |

The app compares and computes; it never recommends an investment.

## Project boundaries

- All amounts are CHF, stored as integer centimes and computed with `Decimal`.
- Transfers between own accounts are never income, spending, or saving.
- Recorded transactions and snapshot-derived estimates remain separate.
- Synthetic fixtures only; personal data, databases, and backups are never committed.
- The app only goes online to fetch prices and exchange rates (Yahoo) and option prices (Eurex);
  it sends no personal data. The database's folder is synchronized by your own Dropbox account.
- Every buy and sale of an investment is recorded in the app (Buy and Sell), with its cash:
  it splits an investment account's change into money in or out and value change.

## Checks

GitHub runs them on every push (`.github/workflows/ci.yml`); locally, before a commit:

```powershell
ruff format --no-cache src tests
ruff check --no-cache .
pyright src
pytest -p no:cacheprovider
```

## Documentation

| Document | Content |
|---|---|
| [monthly_routine.md](docs/monthly_routine.md) | What to do each month to keep the app up to date |
| [finance.md](docs/finance.md) | The Finance screen, tab by tab, with its formulas |
| [cash_flow.md](docs/cash_flow.md), [cash_projection.md](docs/cash_projection.md), [forecast.md](docs/forecast.md), [goals.md](docs/goals.md) | How each of these screens is computed |
| [employer_risk.md](docs/employer_risk.md), [share_simulation.md](docs/share_simulation.md) | The employer's share: risk and simulation |
| [real_estate_carry.md](docs/real_estate_carry.md), [pillar3a.md](docs/pillar3a.md) | The SCPI against its loan; the pillar 3a's units |
| [import_workflows.md](docs/import_workflows.md), [data_dictionary.md](docs/data_dictionary.md) | Each import's rules; the database |
| [privacy.md](docs/privacy.md) | Where the data lives, and phone access |
