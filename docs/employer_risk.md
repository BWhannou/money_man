# Employer-share risk (UBS)

The **UBS risk** section of the Equity plan screen (added 2026-12-17): what depends on the
employer, three stress cases, the chance of a loss from the share's own history, and what
switching shares for a world index did over 12 months. Code: `engine/employer_risk.py`,
`services.employer_risk`, `ui/employer_risk_view.py`. History, not a forecast, and not advice:
the section shows ranges and costs; the decision stays with the user.

## Why a section of its own

A single yearly return hides three risks that come together: the price (a single bank
stock: about 32 % volatility a year since 1995, 44 % in 2007-2012, a fall of 87 % from May 2007
to July 2012), the plan (purchased shares locked 3 years; matches lost when leaving), and the
salary and bonus, paid by the same company and at risk in the same crisis.

## What depends on UBS

The owned shares at the latest price (the only line in net worth), the unvested matches
after withholding (contingent), the next 12 months of purchases (median monthly equity
deduction of the last 12 payslips x 12), the bonus (net, as found by the Cash projection:
the month furthest above the median net pay), and the gross salary (median of the last 12
payslips). Shares of net worth use the plan's exposure (the latest balance sheet).

## Stress cases

| Case | Price | Matches | Bonus | Job |
|---|---|---|---|---|
| Bad year | -30 % | -30 % | kept | kept |
| 2008-like | -70 % | -70 % | lost | kept |
| Bank failure | -95 % | lost | lost | lost |

Job lost: unemployment pay of 70 % of the insured salary (at most CHF 12'350 a month, CHF
148'200 a year) for 18 months; the pay lost is (gross salary - unemployment pay) x months,
before tax. Both numbers are editable (⋮ Assumptions, setting `employer_risk.job_loss`); 70 %,
18 months (400 daily allowances) and the cap are the federal rules as known on 2026-12-17,
to be checked. Severance pay is not counted. The note under the table compares the
unemployment pay with the Cash projection's monthly outflows. Each case shows how often a
12-month window of the history lost that much (UBS never lost 95 % in 12 months; the case
is Credit Suisse in 2023). Future purchases made cheaper by a fall, and pillar 2, are left
out.

## How likely a loss is

10'000 paths of 12 and 36 months drawn from the share's monthly total returns since 1995,
6 months at a time (a block bootstrap: a crisis keeps its run of bad months, which a normal
law would underrate: 4 monthly falls beyond 3 standard deviations against 0.5 expected).
Seeded (`SEED = 1`): the same history gives the same figures. Shown: the chance of losing
more than 20 % and more than half, the worst 1 in 20 (in CHF on the owned shares) and the
median. 36 months: how long a purchase stays locked.

## Switching to MSCI World, 12 months later

For every 12-month window both series have (from October 2004; USD/CHF starts in October
2003): the return of MSCI World in CHF less the share's. Shown: the share of windows where the
switch was better and its median gain, the median loss otherwise, the 1-in-10 extremes, the
median gap, the windows where the share lost more than half, and the windows by period (end
year 2004-2007, 2008-2012, 2013-2019, 2020 on). Amounts are on the next release (the shares
released and the matches vesting on the next vesting date, at today's price).

MSCI World in CHF: the price index in USD (`^990100-USD-STRD`) converted at each month's
USD/CHF (`CHF=X`), plus its dividends: the yearly gap between an MSCI World ETF's total return
(`URTH`, from 2012) and the index (about 1.9 %, net of the ETF's fees). Checked against the
user's ETF (UBS Core MSCI World, WRDUSW) over its 17 months: 22.5 % against 20.7 %.

Costs: the sale, from the recorded sales (fees and stamp tax over proceeds, about 0.56 %),
and buying the ETF, the user's assumption (setting `employer_risk.buy_cost`; empty: not
counted). Tax is left out: capital gains on private assets are not taxed in Switzerland, and
dividends are taxed in both cases.

## Data

`market_history` (schema 022): one row per series and month, the value as fetched (a level
or a rate), with its source and fetch date. ⋮ Update the price history replaces the five
series from Yahoo (`data/market_prices.RISK_SERIES`; only the symbols are sent); if one
fails, nothing is saved. Yahoo's monthly rows are dated the 1st and hold that month's close;
the current month holds the latest close. A refresh once a year (or after a large move) is
enough.

## Known limits

- The windows overlap: 267 windows are about 22 independent years; the shares are rough.
- 1998 is outside the switch table (no USD/CHF before October 2003), but inside the loss odds.
- Yahoo's adjusted close may not adjust for the 2008 rights issues: the fall then may look
  slightly larger than a shareholder's.
- The matches are valued with the plan's withholding assumption.
