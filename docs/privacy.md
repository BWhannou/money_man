# Privacy and Backup

## Stage 1 (desktop, local SQLite)

- The database is a single file, by default
  `money_management/financial_database/money_man.sqlite3`, outside the git repository.
  Set `MONEY_MAN_DB` to use another path.
- The folder is synchronized by the user's own Dropbox account. The app makes no other
  network calls and has no analytics or telemetry.
- Open the database from one PC at a time. The app closes the file when it is not writing.
- SQLite runs with the rollback journal, never WAL, so Dropbox never has to sync side files.
- The file is integrity-checked on every open.
- Before any schema migration on an existing database, a full copy is written to
  `financial_database/backups/money_man-<timestamp>-pre-<migration>.sqlite3`.
  The same backup will run before every import commit (Phase 1).
- Never commit personal financial data, databases, exports, backups, or credentials.
  `.gitignore` excludes `*.sqlite3`, `*.db`, their journal files, `exports/`, and `backups/`.
- Synthetic test data stays in `tests/fixtures/` and must never be replaced by real data.

## Restore

Close the app, then copy a file from `backups/` over `money_man.sqlite3`.

## Stage 2 (Supabase)

Data will leave the PC. Before any real data is uploaded: Row Level Security on every table,
credentials kept outside the repository, and this document updated.
