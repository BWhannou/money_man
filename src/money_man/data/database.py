"""SQLite database initialization, migrations, and backups.

The database file lives in a Dropbox-synchronized PC folder, which drives three rules:

- the rollback journal (``journal_mode = DELETE``) is used, never WAL, because Dropbox can
  sync ``-wal``/``-shm`` side files out of step with the main file;
- the file is integrity-checked when opened;
- a timestamped backup is written before any migration changes an existing database.

The schema follows the portability rules in ROADMAP.md section 6 so that it can be recreated
in PostgreSQL (Supabase) later: UUID text keys, integer minor units, ISO-8601 date strings,
0/1 booleans, and JSON text.
"""

import re
import sqlite3
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

MIGRATIONS: tuple[tuple[str, str], ...] = (
    (
        "001_initial_schema",
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE accounts (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            side TEXT NOT NULL CHECK (side IN ('asset', 'liability')),
            account_type TEXT NOT NULL,
            currency TEXT NOT NULL DEFAULT 'CHF',
            active INTEGER NOT NULL DEFAULT 1,
            institution TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE balance_snapshots (
            id TEXT PRIMARY KEY,
            snapshot_date TEXT NOT NULL UNIQUE,
            source TEXT NOT NULL DEFAULT 'manual',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE balance_entries (
            snapshot_id TEXT NOT NULL,
            account_id TEXT NOT NULL,
            amount_minor INTEGER NOT NULL,
            source TEXT NOT NULL DEFAULT 'manual',
            PRIMARY KEY (snapshot_id, account_id),
            FOREIGN KEY (snapshot_id) REFERENCES balance_snapshots(id) ON DELETE CASCADE,
            FOREIGN KEY (account_id) REFERENCES accounts(id)
        );

        CREATE TABLE transactions (
            id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL,
            transaction_date TEXT NOT NULL,
            amount_minor INTEGER NOT NULL,
            direction TEXT NOT NULL CHECK (direction IN ('inflow', 'outflow')),
            category TEXT,
            description TEXT,
            fingerprint TEXT UNIQUE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (account_id) REFERENCES accounts(id)
        );

        CREATE TABLE scenarios (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            assumptions TEXT NOT NULL,
            seed INTEGER,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE INDEX idx_balance_entries_account
            ON balance_entries(account_id);
        CREATE INDEX idx_transactions_account_date
            ON transactions(account_id, transaction_date);
        """,
    ),
    (
        "002_transfers_budget_investments_equity_goals",
        """
        -- Existing tables: sync timestamps and notes. SQLite cannot add a column with a
        -- non-constant default, so the application sets updated_at on write.
        ALTER TABLE accounts ADD COLUMN updated_at TEXT;
        ALTER TABLE balance_snapshots ADD COLUMN note TEXT;
        ALTER TABLE balance_snapshots ADD COLUMN updated_at TEXT;
        ALTER TABLE balance_entries ADD COLUMN note TEXT;

        CREATE TABLE import_batches (
            id TEXT PRIMARY KEY,
            source_file TEXT NOT NULL,
            source_kind TEXT NOT NULL
                CHECK (source_kind IN ('workbook', 'csv', 'manual')),
            imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            row_count INTEGER NOT NULL DEFAULT 0 CHECK (row_count >= 0),
            status TEXT NOT NULL DEFAULT 'staged'
                CHECK (status IN ('staged', 'committed', 'rejected')),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE categories (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('income', 'expense')),
            parent_id TEXT REFERENCES categories(id),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (name, parent_id)
        );

        CREATE TABLE budgets (
            id TEXT PRIMARY KEY,
            category_id TEXT NOT NULL REFERENCES categories(id),
            month TEXT NOT NULL CHECK (length(month) = 7),
            amount_minor INTEGER NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (category_id, month)
        );

        -- A movement between two of the user's own accounts. Never income or spending.
        CREATE TABLE transfers (
            id TEXT PRIMARY KEY,
            transfer_date TEXT NOT NULL,
            from_account_id TEXT NOT NULL REFERENCES accounts(id),
            to_account_id TEXT NOT NULL REFERENCES accounts(id),
            amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
            note TEXT,
            source TEXT NOT NULL DEFAULT 'manual',
            import_batch_id TEXT REFERENCES import_batches(id),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK (from_account_id <> to_account_id)
        );

        ALTER TABLE transactions ADD COLUMN counterparty TEXT;
        ALTER TABLE transactions ADD COLUMN category_id TEXT REFERENCES categories(id);
        ALTER TABLE transactions ADD COLUMN import_batch_id TEXT
            REFERENCES import_batches(id);
        ALTER TABLE transactions ADD COLUMN transfer_id TEXT REFERENCES transfers(id);
        ALTER TABLE transactions ADD COLUMN updated_at TEXT;

        -- Flows inferred from two consecutive snapshots of one account, stored for review.
        -- external_flow = balance_change - transfer_net - valuation_change
        CREATE TABLE estimated_flows (
            id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL REFERENCES accounts(id),
            from_snapshot_id TEXT NOT NULL
                REFERENCES balance_snapshots(id) ON DELETE CASCADE,
            to_snapshot_id TEXT NOT NULL
                REFERENCES balance_snapshots(id) ON DELETE CASCADE,
            balance_change_minor INTEGER NOT NULL,
            transfer_net_minor INTEGER NOT NULL DEFAULT 0,
            valuation_change_minor INTEGER NOT NULL DEFAULT 0,
            external_flow_minor INTEGER NOT NULL,
            flow_type TEXT NOT NULL DEFAULT 'estimated'
                CHECK (flow_type IN ('estimated', 'reconciled')),
            confidence TEXT NOT NULL DEFAULT 'medium'
                CHECK (confidence IN ('low', 'medium', 'high')),
            reviewed INTEGER NOT NULL DEFAULT 0 CHECK (reviewed IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (account_id, from_snapshot_id, to_snapshot_id),
            CHECK (external_flow_minor =
                   balance_change_minor - transfer_net_minor - valuation_change_minor)
        );

        CREATE TABLE positions (
            id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL REFERENCES accounts(id),
            instrument_id TEXT NOT NULL,
            quantity TEXT NOT NULL,
            cost_basis_minor INTEGER NOT NULL DEFAULT 0,
            asset_class TEXT NOT NULL,
            target_weight TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (account_id, instrument_id)
        );

        CREATE TABLE prices (
            instrument_id TEXT NOT NULL,
            price_date TEXT NOT NULL,
            price_minor INTEGER NOT NULL CHECK (price_minor >= 0),
            source TEXT NOT NULL DEFAULT 'manual',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (instrument_id, price_date)
        );

        -- Employee share plan: shares bought from salary (ROADMAP.md section 5).
        CREATE TABLE equity_plan_purchases (
            id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL REFERENCES accounts(id),
            instrument_id TEXT NOT NULL,
            cycle TEXT NOT NULL,
            purchase_date TEXT NOT NULL,
            quantity INTEGER NOT NULL CHECK (quantity > 0),
            price_minor INTEGER NOT NULL CHECK (price_minor >= 0),
            import_batch_id TEXT REFERENCES import_batches(id),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        -- Matching shares granted for a purchase; contingent until vested.
        CREATE TABLE equity_plan_awards (
            id TEXT PRIMARY KEY,
            purchase_id TEXT NOT NULL REFERENCES equity_plan_purchases(id),
            quantity INTEGER NOT NULL CHECK (quantity >= 0),
            grant_date TEXT NOT NULL,
            vest_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'unvested'
                CHECK (status IN ('unvested', 'vested', 'forfeited', 'sold')),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK (vest_date >= grant_date)
        );

        CREATE TABLE goals (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            metric TEXT NOT NULL CHECK (metric IN (
                'net_worth', 'saving_rate', 'debt_balance', 'account_balance'
            )),
            account_id TEXT REFERENCES accounts(id),
            target_minor INTEGER NOT NULL,
            deadline TEXT,
            note TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK (metric <> 'account_balance' OR account_id IS NOT NULL)
        );

        CREATE INDEX idx_transfers_date ON transfers(transfer_date);
        CREATE INDEX idx_transfers_from ON transfers(from_account_id, transfer_date);
        CREATE INDEX idx_transfers_to ON transfers(to_account_id, transfer_date);
        CREATE INDEX idx_transactions_transfer ON transactions(transfer_id);
        CREATE INDEX idx_estimated_flows_account ON estimated_flows(account_id);
        CREATE INDEX idx_equity_awards_vest ON equity_plan_awards(vest_date, status);
        """,
    ),
    (
        "003_account_source_and_group",
        """
        -- source_name: the label of the account in the imported workbook, used to match the
        -- same account on re-import. group_name and sort_order: balance-sheet presentation.
        ALTER TABLE accounts ADD COLUMN source_name TEXT;
        ALTER TABLE accounts ADD COLUMN group_name TEXT;
        ALTER TABLE accounts ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0;
        CREATE UNIQUE INDEX idx_accounts_source_name ON accounts(source_name)
            WHERE source_name IS NOT NULL;
        ALTER TABLE balance_snapshots ADD COLUMN import_batch_id TEXT
            REFERENCES import_batches(id);
        """,
    ),
    (
        "004_equity_plan_from_portal_export",
        """
        -- Reshape the equity-plan tables to the UBS portal export (ROADMAP.md section 5):
        -- monthly purchases grouped by plan year, fractional notional awards of several
        -- kinds, cliff vesting on 1 March of plan year + 3. Both tables were still empty;
        -- the pre-migration backup keeps any earlier rows.
        DROP INDEX IF EXISTS idx_equity_awards_vest;
        DROP TABLE equity_plan_awards;
        DROP TABLE equity_plan_purchases;

        CREATE TABLE equity_plan_purchases (
            id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL REFERENCES accounts(id),
            instrument_id TEXT NOT NULL,
            plan_year INTEGER NOT NULL,
            purchase_date TEXT NOT NULL,
            quantity INTEGER NOT NULL CHECK (quantity > 0),
            price TEXT NOT NULL,
            restriction_date TEXT NOT NULL,
            outstanding_quantity INTEGER NOT NULL
                CHECK (outstanding_quantity BETWEEN 0 AND quantity),
            import_batch_id TEXT REFERENCES import_batches(id),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (instrument_id, purchase_date),
            CHECK (restriction_date >= purchase_date)
        );

        CREATE TABLE equity_plan_awards (
            id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL REFERENCES accounts(id),
            instrument_id TEXT NOT NULL,
            plan_year INTEGER NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('match', 'dividend_equivalent', 'delivery')),
            purchase_id TEXT REFERENCES equity_plan_purchases(id),
            quantity TEXT NOT NULL,
            outstanding_quantity TEXT NOT NULL,
            grant_date TEXT NOT NULL,
            vest_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'unvested'
                CHECK (status IN ('unvested', 'vested', 'forfeited')),
            import_batch_id TEXT REFERENCES import_batches(id),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK (vest_date >= grant_date),
            CHECK (kind <> 'match' OR purchase_id IS NOT NULL)
        );

        CREATE INDEX idx_equity_awards_vest ON equity_plan_awards(vest_date, status);
        CREATE INDEX idx_equity_awards_purchase ON equity_plan_awards(purchase_id);
        """,
    ),
    (
        "005_statement_import_and_budget",
        """
        -- Bank and card statements (ROADMAP.md Phase 3). amount_minor stays positive and
        -- direction says whether money entered (inflow) or left (outflow) the account.
        -- source_category: the bank's own category, used by category rules.
        -- excluded: neither income nor expense, e.g. a currency exchange inside an account.
        -- The 001 text column `category` is unused; category_id replaces it.
        ALTER TABLE transactions ADD COLUMN source_category TEXT;
        ALTER TABLE transactions ADD COLUMN excluded INTEGER NOT NULL DEFAULT 0
            CHECK (excluded IN (0, 1));
        ALTER TABLE transactions ADD COLUMN note TEXT;

        -- Statement imports: which account, and which dates the file covers. source_kind
        -- 'csv' stands for any statement file (CSV or XLSX); source_format names the layout.
        ALTER TABLE import_batches ADD COLUMN account_id TEXT REFERENCES accounts(id);
        ALTER TABLE import_batches ADD COLUMN source_format TEXT;
        ALTER TABLE import_batches ADD COLUMN period_start TEXT;
        ALTER TABLE import_batches ADD COLUMN period_end TEXT;

        -- "A transaction whose description (or bank category) matches pattern goes to
        -- category_id." Description rules win over bank-category rules.
        CREATE TABLE category_rules (
            id TEXT PRIMARY KEY,
            match_field TEXT NOT NULL
                CHECK (match_field IN ('description', 'source_category')),
            pattern TEXT NOT NULL CHECK (length(pattern) > 0),
            category_id TEXT NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (match_field, pattern)
        );

        -- For an account whose statements cover a whole period, the part of the estimated
        -- flow explained by its transactions (flow_type 'reconciled').
        ALTER TABLE estimated_flows ADD COLUMN exact_flow_minor INTEGER;

        CREATE INDEX idx_transactions_category ON transactions(category_id);
        CREATE INDEX idx_transactions_batch ON transactions(import_batch_id);
        CREATE INDEX idx_import_batches_account ON import_batches(account_id);
        """,
    ),
    (
        "006_instruments_positions_prices",
        """
        -- Investments (ROADMAP.md Phase 4). positions and prices were still empty; they are
        -- rebuilt so that a price is a decimal CHF amount per unit (centimes per unit would
        -- lose up to a few francs on a large position) and both reference an instrument.
        DROP TABLE positions;
        DROP TABLE prices;

        -- id: the ticker symbol (VT, UBSG). listing_currency is informative: every price
        -- stored here is in CHF (ROADMAP.md section 1).
        CREATE TABLE instruments (
            id TEXT PRIMARY KEY CHECK (length(id) > 0),
            name TEXT NOT NULL,
            instrument_type TEXT,
            listing_currency TEXT,
            expense_ratio TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE positions (
            id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL REFERENCES accounts(id),
            instrument_id TEXT NOT NULL REFERENCES instruments(id),
            quantity TEXT NOT NULL,
            cost_basis_minor INTEGER NOT NULL DEFAULT 0,
            asset_class TEXT NOT NULL,
            target_weight TEXT,
            import_batch_id TEXT REFERENCES import_batches(id),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (account_id, instrument_id)
        );

        CREATE TABLE prices (
            instrument_id TEXT NOT NULL REFERENCES instruments(id) ON DELETE CASCADE,
            price_date TEXT NOT NULL,
            price TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'manual',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (instrument_id, price_date)
        );

        -- Small user settings and assumptions, e.g. the equity-plan withholding rate.
        CREATE TABLE settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE INDEX idx_positions_account ON positions(account_id);
        """,
    ),
    (
        "007_equity_plan_sales",
        """
        -- Sales of plan shares (Equatex confirmations of sale). transaction_ref is the broker's
        -- transaction ID: it identifies the source document, and importing the same
        -- confirmation twice is refused.
        CREATE TABLE equity_plan_sales (
            id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL REFERENCES accounts(id),
            instrument_id TEXT NOT NULL REFERENCES instruments(id),
            transaction_ref TEXT NOT NULL UNIQUE,
            sale_date TEXT NOT NULL,
            settlement_date TEXT,
            quantity INTEGER NOT NULL CHECK (quantity > 0),
            price TEXT NOT NULL,
            proceeds_minor INTEGER NOT NULL,
            fees_minor INTEGER NOT NULL,
            net_minor INTEGER NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK (proceeds_minor - fees_minor = net_minor)
        );

        -- One line per lot sold, traced to the plan year it came from.
        CREATE TABLE equity_plan_sale_lots (
            sale_id TEXT NOT NULL REFERENCES equity_plan_sales(id) ON DELETE CASCADE,
            line INTEGER NOT NULL,
            plan_year INTEGER NOT NULL,
            source TEXT NOT NULL CHECK (source IN ('purchase', 'delivery')),
            grant_date TEXT NOT NULL,
            quantity INTEGER NOT NULL CHECK (quantity > 0),
            net_minor INTEGER NOT NULL,
            PRIMARY KEY (sale_id, line)
        );

        CREATE INDEX idx_equity_plan_sale_lots_year ON equity_plan_sale_lots(plan_year);
        """,
    ),
    (
        "008_real_estate_and_loans",
        """
        -- A real-estate holding valued from units x unit value less a liquidity haircut (SCPI
        -- shares: the withdrawal value). Decimals as text; amounts in ``currency``, converted
        -- to CHF with the latest price of the instrument '<currency>CHF' (CHF per unit).
        CREATE TABLE real_estate_holdings (
            account_id TEXT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            units TEXT NOT NULL,
            unit_value TEXT NOT NULL,
            currency TEXT NOT NULL DEFAULT 'CHF',
            haircut TEXT NOT NULL DEFAULT '0',
            value_date TEXT,
            purchase_unit_price TEXT,
            purchase_date TEXT,
            loan_account_id TEXT REFERENCES accounts(id) ON DELETE SET NULL,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        -- Terms of an amortizing loan (deferral months capitalize interest); the schedule is
        -- computed, not stored.
        CREATE TABLE loans (
            account_id TEXT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
            currency TEXT NOT NULL DEFAULT 'CHF',
            principal TEXT NOT NULL,
            annual_rate TEXT NOT NULL,
            term_months INTEGER NOT NULL CHECK (term_months > 0),
            deferral_months INTEGER NOT NULL DEFAULT 0
                CHECK (deferral_months >= 0 AND deferral_months < term_months),
            start_date TEXT NOT NULL,
            monthly_insurance TEXT NOT NULL DEFAULT '0',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        """,
    ),
    (
        "009_quote_symbols",
        """
        -- The Yahoo Finance symbol an instrument's price is fetched under (e.g. NUCL.SW).
        ALTER TABLE instruments ADD COLUMN quote_symbol TEXT;
        """,
    ),
    (
        "010_quote_prices",
        """
        -- A fetched price as quoted (e.g. 144.65 USD) next to its CHF value in ``price``.
        ALTER TABLE prices ADD COLUMN quote_price TEXT;
        ALTER TABLE prices ADD COLUMN quote_currency TEXT;
        """,
    ),
    (
        "011_investment_trades",
        """
        -- Buys and sells recorded in the app: the cash that went into (positive) or out of
        -- (negative) an investment account, so a change in its balance splits into money
        -- in or out and value change. ``cost_basis_change_minor`` is what the trade added
        -- to (buy) or removed from (sell) the cost basis, so a trade can be undone exactly.
        -- ``transfer_id``: the transfer recorded with it, from the account that paid (buy) or
        -- into the account that received the proceeds (sell), if one was named.
        CREATE TABLE investment_trades (
            id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL REFERENCES accounts(id),
            instrument_id TEXT NOT NULL REFERENCES instruments(id),
            trade_date TEXT NOT NULL,
            units TEXT NOT NULL,
            cash_minor INTEGER NOT NULL,
            cost_basis_change_minor INTEGER NOT NULL,
            transfer_id TEXT REFERENCES transfers(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE INDEX idx_investment_trades_account ON investment_trades(account_id, trade_date);

        -- Trades are recorded from this day on: earlier quarters have no split.
        INSERT OR IGNORE INTO settings(key, value)
            VALUES ('investments.trades_tracked_from', date('now'));
        """,
    ),
    (
        "012_payslips_and_income",
        """
        -- One payslip per month: amounts in centimes, deductions positive. No name, address,
        -- personnel number or bank account is stored. gross - social - tax - equity - other
        -- = net pay (checked by the importer).
        CREATE TABLE payslips (
            pay_month TEXT PRIMARY KEY,  -- YYYY-MM
            pay_date TEXT,
            gross_minor INTEGER NOT NULL,
            social_minor INTEGER NOT NULL,  -- social charges, pension included
            pension_minor INTEGER NOT NULL,  -- employee pillar 2 contribution (saved)
            tax_minor INTEGER NOT NULL,  -- withholding tax of the month
            equity_minor INTEGER NOT NULL,  -- equity-plan contribution (saved)
            other_minor INTEGER NOT NULL DEFAULT 0,
            net_pay_minor INTEGER NOT NULL,
            source_ref TEXT NOT NULL,
            CHECK (gross_minor - social_minor - tax_minor - equity_minor - other_minor
                   = net_pay_minor)
        );

        -- Income received outside the payslip, e.g. the SCPI's quarterly distributions:
        -- the amount as received and its CHF value at the month's exchange rate.
        CREATE TABLE income_receipts (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL CHECK (kind IN ('scpi_distribution')),
            receipt_date TEXT NOT NULL,
            amount TEXT NOT NULL,
            currency TEXT NOT NULL,
            chf_minor INTEGER NOT NULL,
            fx_rate TEXT,
            source TEXT NOT NULL,
            UNIQUE (kind, receipt_date, amount)
        );
        """,
    ),
    (
        "013_ignore_card_credits",
        """
        -- Money into a credit card (mostly repayments) is neither income nor expense by
        -- default. Kept as they are: credits linked to a transfer and refunds in an expense
        -- category. New imports do the same (Repository.commit_statement).
        UPDATE transactions SET excluded = 1, updated_at = CURRENT_TIMESTAMP
        WHERE direction = 'inflow' AND transfer_id IS NULL AND excluded = 0
          AND account_id IN (SELECT id FROM accounts WHERE account_type = 'credit_card')
          AND (category_id IS NULL
               OR category_id IN (SELECT id FROM categories WHERE kind = 'income'));
        """,
    ),
    (
        "014_fixed_costs",
        """
        -- Costs paid outside the credit card (rent, phone, subscriptions) and income tax
        -- under ordinary taxation. Entered once; due every 1, 3 or 12 months from
        -- start_month (YYYY-MM) until end_month. A new amount from a month ends the old row
        -- the month before and starts a new one, so past months keep their amounts.
        CREATE TABLE fixed_costs (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL CHECK (length(trim(name)) > 0),
            kind TEXT NOT NULL CHECK (kind IN ('spending', 'tax')),
            amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
            frequency TEXT NOT NULL CHECK (frequency IN ('monthly', 'quarterly', 'yearly')),
            start_month TEXT NOT NULL,
            end_month TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK (end_month IS NULL OR end_month >= start_month)
        );
        """,
    ),
    (
        "015_fixed_cost_categories",
        """
        -- Fixed costs get a category (spending only: engine.fixed_costs.CATEGORIES) and a
        -- third kind, saving (pillar 3a and other fixed saving, shown as saved). SQLite
        -- cannot change a CHECK, so the table is rebuilt; rows entered before get a category
        -- from their name, to be corrected on the Budget screen if wrong.
        CREATE TABLE fixed_costs_new (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL CHECK (length(trim(name)) > 0),
            kind TEXT NOT NULL CHECK (kind IN ('spending', 'tax', 'saving')),
            category TEXT,
            amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
            frequency TEXT NOT NULL CHECK (frequency IN ('monthly', 'quarterly', 'yearly')),
            start_month TEXT NOT NULL,
            end_month TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK (end_month IS NULL OR end_month >= start_month),
            CHECK ((kind = 'spending') = (category IS NOT NULL))
        );
        INSERT INTO fixed_costs_new(id, name, kind, category, amount_minor, frequency,
            start_month, end_month, created_at)
        SELECT id, name, kind,
            CASE
                WHEN kind <> 'spending' THEN NULL
                WHEN lower(name) LIKE '%moto%' THEN 'Moto insurance'
                WHEN lower(name) LIKE '%health%' OR lower(name) LIKE '%sant%'
                    OR lower(name) LIKE '%lamal%' OR lower(name) LIKE '%maladie%'
                    THEN 'Health insurance'
                WHEN lower(name) LIKE '%insurance%' OR lower(name) LIKE '%assurance%'
                    THEN 'Other insurance'
                WHEN lower(name) LIKE '%phone%' OR lower(name) LIKE '%wifi%'
                    OR lower(name) LIKE '%internet%' OR lower(name) LIKE '%mobile%'
                    OR lower(name) LIKE '%salt%' OR lower(name) LIKE '%swisscom%'
                    OR lower(name) LIKE '%sunrise%' THEN 'Telecom'
                WHEN lower(name) LIKE '%rent%' OR lower(name) LIKE '%loyer%'
                    OR lower(name) LIKE '%charges%' OR lower(name) LIKE '%electric%'
                    OR lower(name) LIKE '%serafe%' THEN 'Housing'
                WHEN lower(name) LIKE '%transport%' OR lower(name) LIKE '%sbb%'
                    OR lower(name) LIKE '%cff%' OR lower(name) LIKE '%parking%'
                    THEN 'Transport'
                ELSE 'Subscriptions'
            END,
            amount_minor, frequency, start_month, end_month, created_at
        FROM fixed_costs;
        DROP TABLE fixed_costs;
        ALTER TABLE fixed_costs_new RENAME TO fixed_costs;
        """,
    ),
    (
        "016_cash_projection",
        """
        -- Cash projection (docs/cash_projection.md). A fixed cost is paid on a day of the
        -- month (a day past the month's end falls on its last day). Planned flows: one-off
        -- amounts in or out of the projected cash account (e.g. the final tax bill).
        ALTER TABLE fixed_costs ADD COLUMN day_of_month INTEGER NOT NULL DEFAULT 1
            CHECK (day_of_month BETWEEN 1 AND 31);
        CREATE TABLE planned_flows (
            id TEXT PRIMARY KEY,
            flow_date TEXT NOT NULL,
            label TEXT NOT NULL CHECK (length(trim(label)) > 0),
            amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
            direction TEXT NOT NULL CHECK (direction IN ('inflow', 'outflow')),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX idx_planned_flows_date ON planned_flows(flow_date);
        """,
    ),
    (
        "017_forecast",
        """
        -- Deterministic forecast (ROADMAP Phase 5, docs/forecast.md).
        -- Valuation method per account (default from its type, editable): interest,
        -- equities, employer_shares, pension_2, pension_3a, property, loan, flat.
        -- annual_rate: decimal text, e.g. '0.03'; NULL = the scenario's rate for the method
        -- (for interest: the rate in the account's name, else 0).
        CREATE TABLE account_valuation (
            account_id TEXT PRIMARY KEY REFERENCES accounts(id),
            method TEXT NOT NULL CHECK (method IN ('interest', 'equities', 'employer_shares',
                'pension_2', 'pension_3a', 'property', 'loan', 'flat')),
            annual_rate TEXT,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        -- A fixed cost of type saving is paid into an account (pillar 3a, a pot).
        ALTER TABLE fixed_costs ADD COLUMN target_account_id TEXT REFERENCES accounts(id);
        -- Goals: two metrics more (an increase or a growth over a period from period_start),
        -- and a stretch target. The table is empty before this migration.
        DROP TABLE goals;
        CREATE TABLE goals (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL CHECK (length(trim(name)) > 0),
            metric TEXT NOT NULL CHECK (metric IN ('net_worth', 'net_worth_increase',
                'account_balance', 'account_growth', 'debt_balance')),
            account_id TEXT REFERENCES accounts(id),
            target_minor INTEGER NOT NULL,
            stretch_minor INTEGER,
            period_start TEXT,
            deadline TEXT,
            note TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK (metric NOT IN ('account_balance', 'account_growth', 'debt_balance')
                OR account_id IS NOT NULL),
            CHECK (metric NOT IN ('net_worth_increase', 'account_growth')
                OR period_start IS NOT NULL)
        );
        """,
    ),
    (
        "018_forecast_runs",
        """
        -- The baseline forecast as made on each monthly update (docs/goals.md, "Trusting the
        -- forecast"): one per balance-sheet date, remade while that balance sheet is the
        -- latest, then frozen. assumptions: JSON as the setting forecast.assumptions.
        -- months: JSON {"opening_net_worth": n, "months": [[YYYY-MM, net worth, income,
        -- spending, valuation change], ...]}, amounts in centimes, 24 months.
        CREATE TABLE forecast_runs (
            id TEXT PRIMARY KEY,
            snapshot_date TEXT NOT NULL UNIQUE,
            made_on TEXT NOT NULL,
            assumptions TEXT NOT NULL,
            months TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        """,
    ),
    (
        "019_goals_by_year",
        """
        -- Goals by calendar year, effort metrics, and the plan of each yearly goal
        -- (docs/goals.md). year: the goal runs from 1 January to 31 December of it; NULL: a
        -- long-term goal. category: the spending category of spending_cap (NULL: all
        -- spending) and money_given. saving_rate targets are in hundredths of a percent.
        CREATE TABLE goals_019 (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL CHECK (length(trim(name)) > 0),
            metric TEXT NOT NULL CHECK (metric IN ('net_worth', 'net_worth_increase',
                'account_balance', 'account_growth', 'debt_balance', 'invested', 'saved',
                'saving_rate', 'spending_cap', 'money_given')),
            account_id TEXT REFERENCES accounts(id),
            category TEXT,
            year INTEGER,
            target_minor INTEGER NOT NULL,
            stretch_minor INTEGER,
            period_start TEXT,
            deadline TEXT,
            note TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK (metric NOT IN ('account_balance', 'account_growth', 'debt_balance')
                OR account_id IS NOT NULL),
            CHECK (metric NOT IN ('net_worth_increase', 'account_growth')
                OR period_start IS NOT NULL),
            CHECK (metric NOT IN ('invested', 'saved', 'saving_rate', 'spending_cap',
                'money_given') OR year IS NOT NULL),
            CHECK (metric <> 'money_given' OR category IS NOT NULL)
        );
        INSERT INTO goals_019(id, name, metric, account_id, year, target_minor, stretch_minor,
            period_start, deadline, note, created_at)
        SELECT id, name, metric, account_id,
            CASE WHEN substr(deadline, 6) = '12-31'
                AND (period_start IS NULL OR period_start = substr(deadline, 1, 4) || '-01-01')
                THEN CAST(substr(deadline, 1, 4) AS INTEGER) END,
            target_minor, stretch_minor, period_start, deadline, note, created_at
        FROM goals;
        DROP TABLE goals;
        ALTER TABLE goals_019 RENAME TO goals;

        -- One plan per yearly goal in use (active = 1); earlier ones kept (active = 0).
        -- months: JSON [[YYYY-MM, share of the way, forecast saving since the start or
        -- null], ...] for the year's month-ends after from_snapshot_date's month.
        CREATE TABLE goal_plans (
            id TEXT PRIMARY KEY,
            goal_id TEXT NOT NULL REFERENCES goals(id),
            year INTEGER NOT NULL,
            made_on TEXT NOT NULL,
            from_snapshot_date TEXT NOT NULL,
            start_change_minor INTEGER NOT NULL,
            months TEXT NOT NULL,
            linear INTEGER NOT NULL CHECK (linear IN (0, 1)),
            reason TEXT,
            active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX goal_plans_goal ON goal_plans(goal_id, active);
        """,
    ),
    (
        "020_goal_role_shares",
        """
        -- The three roles of the cash flow statement (docs/cash_flow.md): goals on the
        -- investment share and the spending share of after-tax income, besides the saving
        -- share (saving_rate). goal_plans references goals, so both are rebuilt.
        CREATE TABLE goals_020 (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL CHECK (length(trim(name)) > 0),
            metric TEXT NOT NULL CHECK (metric IN ('net_worth', 'net_worth_increase',
                'account_balance', 'account_growth', 'debt_balance', 'invested', 'saved',
                'saving_rate', 'investment_rate', 'spending_rate', 'spending_cap',
                'money_given')),
            account_id TEXT REFERENCES accounts(id),
            category TEXT,
            year INTEGER,
            target_minor INTEGER NOT NULL,
            stretch_minor INTEGER,
            period_start TEXT,
            deadline TEXT,
            note TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK (metric NOT IN ('account_balance', 'account_growth', 'debt_balance')
                OR account_id IS NOT NULL),
            CHECK (metric NOT IN ('net_worth_increase', 'account_growth')
                OR period_start IS NOT NULL),
            CHECK (metric NOT IN ('invested', 'saved', 'saving_rate', 'investment_rate',
                'spending_rate', 'spending_cap', 'money_given') OR year IS NOT NULL),
            CHECK (metric <> 'money_given' OR category IS NOT NULL)
        );
        INSERT INTO goals_020(id, name, metric, account_id, category, year, target_minor,
            stretch_minor, period_start, deadline, note, created_at)
        SELECT id, name, metric, account_id, category, year, target_minor, stretch_minor,
            period_start, deadline, note, created_at
        FROM goals;
        CREATE TABLE goal_plans_020 (
            id TEXT PRIMARY KEY,
            goal_id TEXT NOT NULL REFERENCES goals_020(id),
            year INTEGER NOT NULL,
            made_on TEXT NOT NULL,
            from_snapshot_date TEXT NOT NULL,
            start_change_minor INTEGER NOT NULL,
            months TEXT NOT NULL,
            linear INTEGER NOT NULL CHECK (linear IN (0, 1)),
            reason TEXT,
            active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO goal_plans_020 SELECT id, goal_id, year, made_on, from_snapshot_date,
            start_change_minor, months, linear, reason, active, created_at FROM goal_plans;
        DROP TABLE goal_plans;
        DROP TABLE goals;
        ALTER TABLE goals_020 RENAME TO goals;
        ALTER TABLE goal_plans_020 RENAME TO goal_plans;
        CREATE INDEX goal_plans_goal ON goal_plans(goal_id, active);
        """,
    ),
    (
        "021_planned_payment_plans",
        """
        -- Planned payments in instalments (docs/cash_projection.md): the payments of one plan
        -- share a plan_id (a one-off is a plan of one payment); an estimated plan's amounts
        -- may still change. Still counted only in the cash projection and the forecast.
        ALTER TABLE planned_flows ADD COLUMN plan_id TEXT;
        UPDATE planned_flows SET plan_id = id;
        ALTER TABLE planned_flows ADD COLUMN estimated INTEGER NOT NULL DEFAULT 0
            CHECK (estimated IN (0, 1));
        CREATE INDEX idx_planned_flows_plan ON planned_flows(plan_id, flow_date);
        """,
    ),
    (
        "022_market_history",
        """
        -- Long monthly market series for the employer-share risk (docs/employer_risk.md):
        -- the share's total return, a world index, USD/CHF. Values as fetched (a level or a
        -- rate), replaced whole at each update; not prices of anything held.
        CREATE TABLE market_history (
            series TEXT NOT NULL,
            month TEXT NOT NULL CHECK (month GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
            value TEXT NOT NULL,
            source TEXT NOT NULL,
            fetched_on TEXT NOT NULL,
            PRIMARY KEY (series, month)
        );
        """,
    ),
    (
        "023_one_snapshot_per_month",
        """
        -- One balance-sheet snapshot per month (docs/data_dictionary.md). A month with several
        -- keeps its latest; that one's carried balances take the latest earlier balance of
        -- the month, so balances typed earlier in the month are kept. The month's forecast
        -- run and goal plans follow the kept date. migrate() backs the database up first.
        CREATE TEMP TABLE merged_023 AS
            SELECT s.id AS old_id, s.snapshot_date AS old_date,
                   k.id AS keep_id, k.snapshot_date AS keep_date
            FROM balance_snapshots s
            JOIN (SELECT substr(snapshot_date, 1, 7) AS month, MAX(snapshot_date) AS last
                  FROM balance_snapshots GROUP BY month HAVING COUNT(*) > 1) m
                ON substr(s.snapshot_date, 1, 7) = m.month
            JOIN balance_snapshots k ON k.snapshot_date = m.last
            WHERE s.snapshot_date < m.last;
        CREATE TEMP TABLE earlier_023 AS
            SELECT m.keep_id, e.account_id, e.amount_minor, e.source, e.note
            FROM merged_023 m JOIN balance_entries e ON e.snapshot_id = m.old_id
            WHERE m.old_date = (
                SELECT MAX(m2.old_date) FROM merged_023 m2
                JOIN balance_entries e2 ON e2.snapshot_id = m2.old_id
                WHERE m2.keep_id = m.keep_id AND e2.account_id = e.account_id
            );
        UPDATE balance_entries
            SET amount_minor = x.amount_minor, source = x.source, note = x.note
            FROM earlier_023 x
            WHERE balance_entries.snapshot_id = x.keep_id
              AND balance_entries.account_id = x.account_id
              AND balance_entries.source = 'carried';
        INSERT INTO balance_entries(snapshot_id, account_id, amount_minor, source, note)
            SELECT x.keep_id, x.account_id, x.amount_minor, x.source, x.note FROM earlier_023 x
            WHERE NOT EXISTS (SELECT 1 FROM balance_entries e
                              WHERE e.snapshot_id = x.keep_id AND e.account_id = x.account_id);
        DELETE FROM forecast_runs
            WHERE snapshot_date IN (SELECT old_date FROM merged_023)
              AND snapshot_date < (SELECT MAX(r.snapshot_date) FROM forecast_runs r
                  WHERE substr(r.snapshot_date, 1, 7) = substr(forecast_runs.snapshot_date, 1, 7));
        UPDATE forecast_runs
            SET snapshot_date = (SELECT keep_date FROM merged_023
                                 WHERE old_date = forecast_runs.snapshot_date)
            WHERE snapshot_date IN (SELECT old_date FROM merged_023);
        UPDATE goal_plans
            SET from_snapshot_date = (SELECT keep_date FROM merged_023
                                      WHERE old_date = goal_plans.from_snapshot_date)
            WHERE from_snapshot_date IN (SELECT old_date FROM merged_023);
        DELETE FROM balance_snapshots WHERE id IN (SELECT old_id FROM merged_023);
        DROP TABLE earlier_023;
        DROP TABLE merged_023;
        CREATE UNIQUE INDEX balance_snapshots_one_per_month
            ON balance_snapshots(substr(snapshot_date, 1, 7));
        """,
    ),
    (
        "024_instrument_isin",
        """
        -- An instrument's ISIN, so the UBS positions export (docs/import_workflows.md) finds
        -- the instrument it already knows, whatever its ticker.
        ALTER TABLE instruments ADD COLUMN isin TEXT;
        CREATE UNIQUE INDEX instruments_isin ON instruments(isin) WHERE isin IS NOT NULL;
        """,
    ),
    (
        "025_instrument_mix",
        """
        -- What a fund holds, by asset class, from its factsheet (weights add up to 1), so the
        -- Overview splits a mixed fund (Vitainvest: Swiss and global stocks, cash).
        CREATE TABLE instrument_mix (
            instrument_id TEXT NOT NULL REFERENCES instruments(id) ON DELETE CASCADE,
            asset_class TEXT NOT NULL,
            weight TEXT NOT NULL,
            as_of TEXT NOT NULL,
            PRIMARY KEY (instrument_id, asset_class)
        );
        """,
    ),
    (
        "026_account_flows",
        """
        -- Money put into an account (+) or taken out of it (-), from a bank's transaction
        -- list imported once a year (the UBS transaction list): it checks the year-on-year
        -- split of net worth into new money and market. Distributions (dividends, capital
        -- gains) are kept with amount_minor > 0 and kind 'distribution': they are market.
        CREATE TABLE account_flows (
            id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL REFERENCES accounts(id),
            flow_date TEXT NOT NULL,  -- booked: when a balance sees it
            trade_date TEXT NOT NULL,  -- what the imported period counts
            kind TEXT NOT NULL
                CHECK (kind IN ('money in', 'money out', 'distribution', 'other')),
            amount_minor INTEGER NOT NULL,
            description TEXT NOT NULL,
            isin TEXT,
            reference TEXT,
            import_batch_id TEXT NOT NULL REFERENCES import_batches(id),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX account_flows_account_date ON account_flows(account_id, flow_date);
        -- A trade recorded from a transaction list (the trades not recorded in the app): it
        -- did not change the position (the positions export holds its units), so undoing it
        -- only deletes it.
        ALTER TABLE investment_trades ADD COLUMN import_batch_id TEXT
            REFERENCES import_batches(id);
        """,
    ),
    (
        "027_sub_accounts",
        """
        -- An account kept as several accounts at the bank (the two UBS 3a accounts behind
        -- "Pillar 3a (UBS)"): each fund's units in each of them, known by the bank account
        -- number's last 4 digits. A position's units are the sum of its rows. Shown nowhere;
        -- the yearly check of the bank's transaction lists uses them (docs/pillar3a.md).
        -- The cash is the instrument 'CASH-CHF', in CHF.
        CREATE TABLE sub_account_units (
            account_id TEXT NOT NULL REFERENCES accounts(id),
            sub_account TEXT NOT NULL CHECK (length(sub_account) = 4),
            instrument_id TEXT NOT NULL REFERENCES instruments(id),
            units TEXT NOT NULL,  -- now: the last check's + the monthly estimates since
            checked_units TEXT NOT NULL,  -- confirmed at the last check
            PRIMARY KEY (account_id, sub_account, instrument_id)
        );
        """,
    ),
    (
        "028_projects",
        """
        -- Big projects (docs/finance.md): their payments are planned flows, which the cash
        -- projection, the budget and the forecast read once the project is decided. A flow
        -- without a project stays a planned payment of the cash projection. ``home``: the
        -- figures of a home purchase, as JSON.
        CREATE TABLE projects (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL CHECK (length(trim(name)) > 0),
            kind TEXT NOT NULL CHECK (kind IN ('spending', 'home')),
            status TEXT NOT NULL CHECK (status IN ('considering', 'decided', 'dropped')),
            budget_minor INTEGER CHECK (budget_minor > 0),
            home TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        ALTER TABLE planned_flows ADD COLUMN project_id TEXT REFERENCES projects(id);
        ALTER TABLE planned_flows ADD COLUMN note TEXT NOT NULL DEFAULT '';
        ALTER TABLE planned_flows ADD COLUMN paid INTEGER NOT NULL DEFAULT 0
            CHECK (paid IN (0, 1));
        CREATE INDEX idx_planned_flows_project ON planned_flows(project_id, flow_date);
        """,
    ),
    (
        "029_trips",
        """
        -- Trips (docs/cash_flow.md): a name and two dates. The Revolut lines of those days are
        -- linked to it and count as Travel; any other line is linked by hand. ``trip_by_hand``:
        -- the user settled the line (its trip, or its category), the dates no longer move it.
        -- ``original_amount``: before the conversion to CHF, e.g. 'EUR 12.50'.
        CREATE TABLE trips (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL CHECK (length(trim(name)) > 0),
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK (end_date >= start_date)
        );
        ALTER TABLE transactions ADD COLUMN trip_id TEXT REFERENCES trips(id);
        ALTER TABLE transactions ADD COLUMN trip_by_hand INTEGER NOT NULL DEFAULT 0
            CHECK (trip_by_hand IN (0, 1));
        ALTER TABLE transactions ADD COLUMN original_amount TEXT;
        CREATE INDEX idx_transactions_trip ON transactions(trip_id);
        """,
    ),
    (
        "030_project_lines",
        """
        -- A bank line can belong to a project, and take the place of one of its planned
        -- payments: it is then counted once (docs/finance.md). ``method``: how a ticked
        -- payment was made; 'card' without a line waits for its statement.
        ALTER TABLE transactions ADD COLUMN project_id TEXT REFERENCES projects(id);
        ALTER TABLE transactions ADD COLUMN payment_id TEXT REFERENCES planned_flows(id);
        CREATE INDEX idx_transactions_project ON transactions(project_id);
        CREATE UNIQUE INDEX idx_transactions_payment ON transactions(payment_id)
            WHERE payment_id IS NOT NULL;
        ALTER TABLE planned_flows ADD COLUMN method TEXT NOT NULL DEFAULT ''
            CHECK (method IN ('', 'transfer', 'card'));
        ALTER TABLE trips ADD COLUMN budget_minor INTEGER CHECK (budget_minor > 0);
        """,
    ),
)

_VERSION_PATTERN = re.compile(r"^[0-9]{3}_[a-z0-9_]+$")


class DatabaseIntegrityError(RuntimeError):
    """The database file failed SQLite's integrity check."""


class Database:
    def __init__(
        self,
        path: str | Path,
        *,
        backup_dir: str | Path | None = None,
        check_integrity: bool = True,
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.backup_dir = Path(backup_dir) if backup_dir else self.path.parent / "backups"
        self.connection = sqlite3.connect(str(self.path))
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute("PRAGMA journal_mode = DELETE")
        if check_integrity:
            self.check_integrity()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        self.close()

    def close(self) -> None:
        self.connection.close()

    def check_integrity(self) -> None:
        result = self.connection.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise DatabaseIntegrityError(f"{self.path}: {result}")

    def applied_versions(self) -> set[str]:
        tables = {
            row[0]
            for row in self.connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if "schema_migrations" not in tables:
            return set()
        return {row[0] for row in self.connection.execute("SELECT version FROM schema_migrations")}

    def backup(self, label: str) -> Path:
        """Copy the whole database to the backup folder and return the copy's path."""
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
        safe_label = re.sub(r"[^A-Za-z0-9_-]+", "-", label).strip("-") or "backup"
        target = self.backup_dir / f"{self.path.stem}-{stamp}-{safe_label}.sqlite3"
        counter = 1
        while target.exists():
            target = self.backup_dir / f"{self.path.stem}-{stamp}-{safe_label}-{counter}.sqlite3"
            counter += 1
        destination = sqlite3.connect(str(target))
        try:
            self.connection.backup(destination)
        finally:
            destination.close()
        return target

    def list_backups(self) -> list[Path]:
        """Backups of this database, newest first."""
        if not self.backup_dir.is_dir():
            return []
        return sorted(
            self.backup_dir.glob(f"{self.path.stem}-*.sqlite3"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )

    def restore(self, source: str | Path) -> Path:
        """Replace the database contents with a backup file.

        The backup is integrity-checked first, and the current state is itself backed up, so a
        restore can be undone. Returns the path of that pre-restore backup.
        """
        source = Path(source)
        if not source.is_file():
            raise FileNotFoundError(source)
        if source.resolve() == self.path.resolve():
            raise ValueError("cannot restore a database onto itself")
        backup_connection = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)
        try:
            result = backup_connection.execute("PRAGMA integrity_check").fetchone()[0]
            if result != "ok":
                raise DatabaseIntegrityError(f"{source}: {result}")
            undo = self.backup("pre-restore")
            backup_connection.backup(self.connection)
        finally:
            backup_connection.close()
        self.connection.execute("PRAGMA foreign_keys = ON")
        return undo

    def migrate(self, migrations: Iterable[tuple[str, str]] = MIGRATIONS) -> list[str]:
        """Apply pending migrations, each atomically, after backing up an existing schema."""
        applied = self.applied_versions()
        pending = [(version, sql) for version, sql in migrations if version not in applied]
        if not pending:
            return []
        if applied:
            self.backup(f"pre-{pending[0][0]}")

        newly_applied: list[str] = []
        for version, sql in pending:
            self._apply(version, sql)
            newly_applied.append(version)
        return newly_applied

    def _apply(self, version: str, sql: str) -> None:
        if not _VERSION_PATTERN.match(version):
            raise ValueError(f"invalid migration version: {version!r}")
        # executescript() commits any open transaction and then runs the script as given,
        # so the transaction boundaries are part of the script itself.
        script = (
            f"BEGIN;\n{sql}\nINSERT INTO schema_migrations(version) VALUES ('{version}');\nCOMMIT;"
        )
        try:
            self.connection.executescript(script)
        except sqlite3.Error:
            if self.connection.in_transaction:
                self.connection.rollback()
            raise
