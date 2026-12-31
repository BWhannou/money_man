# SCPI distributions against the cost of the loan, in CHF

A section of the Real estate screen, above the holding's own section, added on 2026-12-19. It compares what the SCPI distributes with what its loan costs, in CHF, the currency you live in. It also measures what the EUR/CHF rate changed.

Code:
- `engine/carry.py`: the calculations, with no database.
- `carry` in `services/real_estate.py`: the inputs, read from the database.
- `ui/real_estate_carry_view.py`: the section itself.
- Tests: `tests/test_real_estate_carry.py`.

## Data

- **Distributions:** the `scpi_distribution` rows of `income_receipts`, each in EUR with its CHF value at the rate of its payment day, as recorded when it was entered.
- **The loan:** the month-by-month schedule computed from its terms (`engine/loan.py`), with each month's interest, principal and insurance.
- **The monthly EUR/CHF rate:** series `EUR/CHF` in `market_history` (Yahoo `EURCHF=X`, column `Close`: CHF per EUR). It's fetched by **Update the EUR/CHF history (Yahoo)**, which replaces the whole series; only the symbol is sent. A month without a rate takes the last one before it.

## Per calendar year of payment

| Column | Formula |
|---|---|
| EUR/CHF | the average of the rates of the year's loan months |
| Distributions | the sum of their CHF values (the number of payments shown when it isn't 4) |
| Interest + insurance | the cost of the capital: each month's interest and insurance × that month's rate |
| Net | distributions − interest − insurance |
| Coverage | distributions ÷ (interest + insurance): how many times the distributions paid the cost |
| Principal | each month's principal × that month's rate. It isn't a cost, because it reduces the loan and so builds equity, but it's money added all the same |
| You add | interest + insurance + principal − distributions: what comes from your pocket |
| Rate effect | "you add" at the actual rates − "you add" at the reference rate. Negative means the exchange rate made the year lighter |

The **reference rate** is the rate of the purchase month (`purchase_date`, else the first loan month).

## Tiles

They show the last full year:
- Net and coverage.
- You add.
- The rate effect, with its sum since the purchase.
- **If the EUR rises 10 %:** "you add" in EUR × today's rate × 10 %. It's what a 10 % stronger euro would add each year while you pay more EUR than you receive, or save if you receive more than you pay.

## Balance sheet

At today's rate against the reference rate:
- the loan in CHF changes by loan × (rate − reference);
- the holding's value in CHF changes by value × (rate − reference);
- your equity in the operation changes by (value − loan) × (rate − reference).

While the loan is larger than the value, a falling euro helps you in CHF, and a rising one hurts.

## Limits

- **Before tax:** the distributions are taxed, depending on your French and Swiss tax situation, which the app doesn't know.
- **By year of payment:** each quarter is paid the month after it ends, so January holds the previous year's last quarter.
- **The rate is the month's close:** what you actually paid when converting CHF to EUR (Revolut, Wise) differs slightly, and the conversion fees aren't counted.
