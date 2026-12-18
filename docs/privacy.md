# Privacy and Backup

## Stage 1 (desktop, local SQLite)

- The database is a single file, by default
  `money_management/financial_database/money_man.sqlite3`, outside the git repository.
  Set `MONEY_MAN_DB` to use another path.
- The folder is synchronized by the user's own Dropbox account. The only other network
  call is the price fetch (Investments screen, `money-man-fetch-prices`), and only when the
  user starts it: it sends ticker symbols (e.g. `VT`, `NUCL.SW`, `EURCHF=X`) to Yahoo
  Finance through the `yfinance` library, never quantities, values, or account details.
  No analytics or telemetry.
- Open the database from one PC at a time. The app closes the file when it is not writing.
- SQLite runs with the rollback journal, never WAL, so Dropbox never has to sync side files.
- The file is integrity-checked on every open.
- Before any schema migration on an existing database, a full copy is written to
  `financial_database/backups/money_man-<timestamp>-pre-<migration>.sqlite3`.
  The same backup runs before every import commit, snapshot or transfer deletion, and restore.
- Never commit personal financial data, databases, exports, backups, or credentials.
  `.gitignore` excludes `*.sqlite3`, `*.db`, their journal files, `exports/`, and `backups/`.
- Synthetic test data stays in `tests/fixtures/` and must never be replaced by real data.
- Importers keep only financial figures: the equity export's participant header, and the
  sale confirmations' name, address, user ID, payee bank account, and file name (which holds
  the user ID), are never stored. Payslips: only the pay lines and the pay month are read;
  the name, address, personnel number and bank account are never read or stored, and a
  payslip is stored as "Payslip YYYY-MM". Keep the payslip PDFs outside the repository.

## Restore

In the app: Data screen, Restore next to a backup. From a terminal: `money-man-restore` lists the
backups, `money-man-restore <file>` restores one. Either way the backup is integrity-checked
first and the current database is saved as a `pre-restore` backup, so a restore can be undone.

The equity portal export starts with the participant's name and user ID; the importer skips
everything above the column header and stores neither.

Statement files hold card and account numbers and the cardholder's name. The importer never
reads those columns, and only the file name (not its folder) is stored. Keep the statement
files themselves outside the repository.

CSV exports (Data screen or `money-man-export`) go to `financial_database/exports/`. They hold
personal data: keep them out of git and delete them when no longer needed.

## Stage 2 (Supabase)

Data will leave the PC. Before any real data is uploaded: Row Level Security on every table,
credentials kept outside the repository, and this document updated.

## Opening Money Man from a phone (decided 2026-12-18)

Code: `money_man/access.py`, `ui/unlock.py`, Data screen (Phone access).

- `money-man-web` listens on this computer only (127.0.0.1): no other device can connect.
- `money-man-web --phone` also listens on the network, and starts only once a passcode is
  set (Data, Phone access, on this computer). It prints the address to open on the phone.
- This computer is never asked for the passcode. Another device enters it once per browser
  session, or once for good with "Remember this device": its browser keeps a random key
  whose hash only is stored. Data lists remembered devices and forgets them; a new passcode
  forgets them all.
- The passcode is stored as a salted scrypt hash. Five wrong tries lock the device's address
  for five minutes.
- The connection is plain HTTP: the passcode and the figures cross the Wi-Fi unencrypted.
  Use it on the home Wi-Fi only. Windows: the home Wi-Fi is a Private network and the
  firewall lets Python accept connections on Private networks only, so `--phone` cannot be
  reached on a public Wi-Fi. For use away from home, encrypted: a private network app such
  as Tailscale (not set up).
