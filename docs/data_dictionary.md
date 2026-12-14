# Phase 0 Data Dictionary

## Accounts

| Field | Meaning |
|---|---|
| `id` | Stable local identifier |
| `name` | User-facing account name |
| `side` | `asset` or `liability` |
| `account_type` | Cash, brokerage, mortgage, property, pension, credit card, or other |
| `currency` | ISO 4217 currency code |
| `active` | Whether the account is eligible for current views |
| `institution` | Optional institution name |

## Balance snapshots

A snapshot is a dated set of observed account values. An account may be absent from a
snapshot and is not inferred in that case. Snapshot-derived flows are estimates, not
confirmed transactions.

## Transactions

A transaction is a user-confirmed or imported cash movement. The `fingerprint` identifies
a likely duplicate import and must not replace user-entered provenance.

## Scenarios

Scenario assumptions are JSON at the phase-zero boundary. They become typed valuation
models in the forecasting phase.

## Money values

Database balances and transaction amounts use integer minor units. Public Python models
use `Decimal` values to avoid binary floating-point currency errors.
