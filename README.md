# Money Man

Money Man is an offline-first personal net-worth application planned for Android.

This repository is in the foundation phase. It currently provides the core data model,
SQLite migration support, and synthetic fixture infrastructure. The Flet interface and
workbook import arrive in later roadmap phases.

## Requirements

- Python 3.9 or newer
- SQLite 3 (included with Python)

## Setup

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
pytest
ruff check .
```

## Project boundaries

- Financial data stays in a local SQLite database.
- Synthetic fixtures must contain no personal financial data.
- Domain calculations must use integer minor units or `Decimal`, not binary floating point.
- Recorded transactions and snapshot-derived estimates remain separate.
- The valuation engine will use deterministic and stochastic implementations in a later phase.

See [ROADMAP.md](ROADMAP.md) for the implementation plan.
