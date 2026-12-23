# Forecast (ROADMAP Phase 5)

A monthly, deterministic projection of every account, from the latest balance sheet, in
three scenarios plus any saved ones; and the goals, with their progress and the month each
scenario reaches them. Screen: **Forecast**. Code: `engine/forecast.py`, `engine/goals.py`,
`services.forecast_inputs`, `services.forecast_scenarios`, `services.goal_views`.

## Decisions (interview of 2026-12-15)

| Topic | Decision |
|---|---|
| Horizon | 10 years by default, adjustable (5, 10, 15, 20, 30) |
| Saving | Follows the cash projection: what the cash account holds above its ceiling is invested |
| Where it goes | Across target weights the user sets (Allocation) |
| Returns | One default per asset class, editable; an account can have its own rate |
| Scenarios | Differ by investment returns, salary growth and spending growth (inflation) |
| Goals | From the workbook's `2026 Objectives` sheet; target and stretch |

## Accounts and methods

Every active account of the latest balance sheet takes part, with one valuation method:

| Method | Default for type | Rate |
|---|---|---|
| Interest | cash, savings | the rate in the name, e.g. `Livret A (3%)`, else 0; plus the scenario's interest change |
| Equities | investment, brokerage | scenario (baseline 6 %) |
| Employer shares | employee equity | scenario (baseline 6 %) |
| Pillar 2 | retirement (other) | scenario (baseline 2.75 %) |
| Pillar 3a | retirement with "3a" in the name | scenario (baseline 4 %) |
| Property | real estate | scenario (baseline 0 %) |
| Loan | mortgage, loan | follows the loan's schedule |
| Unchanged | anything else (credit cards, private equity) | stays flat |

The method and an own rate can be set per account (table `account_valuation`); an own rate
replaces the scenario's rate in every scenario. The monthly valuation change is
`opening x ((1 + rate) ** (1/12) - 1)`.

## One month

Each month after the latest balance sheet, in this order:

1. valuation change of every asset;
2. salary: the latest net pay (the usual one if the latest payslip is the bonus month); the
   bonus (the month furthest above the median of the last 12 payslips, at least 10 %
   above) in its month; the payslip's pension contribution into pillar 2 and equity-plan
   contribution into the employee-equity account (the same payslip's as the net pay, so that
   a changed contribution counts once; medians when it is the bonus month); the
   employer's pension contribution into pillar 2 (setting `forecast.employer_pension_minor`,
   from the pension fund's insurance certificate: monthly old-age credit less the
   employee's contribution; edited on the Forecast screen);
3. fixed costs due that month and the card's average (last 3 complete months) out of the
   cash account; a saving fixed cost is a transfer into its account (`Paid into`), or into
   the allocation when it has none;
4. the SCPI loan: the year's distributions (last 12 months / 12) in, interest and insurance
   out, principal from cash to the loan; the loan's closing balance is the schedule's, at
   the latest EUR/CHF rate;
4b. the planned payments of the Cash projection screen (a final tax bill, a refund, each
   instalment of a plan), in
   their month; one dated after the balance sheet in its month counts in the first forecast
   month;
5. matching shares vesting that month: their value after withholding at today's price,
   grown at the employer-shares rate to the vest date;
6. the surplus: what the cash account holds above 1.1 x the average monthly outflow of the
   next 12 months (fixed spending and tax, card, loan payments, less the SCPI income), plus
   the one-off payments of the next 12 months, is moved to the allocation, split by the
   weights.

Salary and contributions grow by the salary growth, spending by the spending growth, in
steps every 12 months from the start. Amounts are nominal (not deflated).

## Scenarios

| | Pessimistic | Baseline | Optimistic |
|---|---|---|---|
| Equities | -2 pts | 6 % | +2 pts |
| Employer shares | -2 pts | 6 % | +2 pts |
| Pillar 2 | -1.5 pts | 2.75 % | +1.5 pts |
| Pillar 3a | -2 pts | 4 % | +2 pts |
| Property | -1 pt | 0 % | +1 pt |
| Interest rates | -0.25 pts | name's rate | +0.25 pts |
| Salary growth | -1.5 pts | 1.5 % | +1.5 pts |
| Spending growth (inflation) | +0.5 pts | 1.5 % | -0.5 pts |

**Pillar 2** (reviewed 2026-12-23, ROADMAP Phase 6b; confidence: medium). The user's fund
credited 1.25 to 3.5 % a year from 2015 to 2020 and 7 to 9.5 % from 2021 to 2025, about 5 % on
average (press figures, not its annual reports). The Swiss average was 4.7 % in 2025
(Swisscanto study), a record after inflation; the legal minimum, on the compulsory part only,
goes from 1.25 to 2 % in 2027 (Federal Council, 2026-11-04). The baseline stays in the range of
2015 to 2020: five very good years cannot be carried on to 65, and the fund may change with
the employer. Pessimistic is near the weakest year, optimistic just below the average.

**Inflation and equities** (reviewed 2026-12-23, ROADMAP Phase 6b; confidence: medium). Chosen
by the user, typed on the Forecast screen: baseline inflation 1 %, 1.5 % in the pessimistic
scenario; equities 5 %. Swiss inflation: 2.1 % a year since 1900 (Pictet, 2026), about 0.6 %
since 2000 (secondary source), 0.9 % forecast for 2027 and 2028 (SNB, 2026-12-10). Equities
after inflation: Swiss 4.6 % a year since 1900 (Pictet), US 6.6 % (UBS Yearbook 2026); about
30 managers expect 5.4 % in CHF on average over the regions and 4.1 % for the US (Remaco, Q4
2026). 5 % less 1 % is 4 % after inflation, between the two. Pessimistic: 3 %, 1.5 % after
inflation: decades of poor markets, not a loss of value for 30 years (a judgement). Optimistic: 7 %. Pillar 3a at 4 %: equities less
the funds' costs, on average over the two accounts (AXA's contract fees are not known).

The baseline (setting `forecast.assumptions`) is edited on the screen; pessimistic and
optimistic follow it with the shifts above. A saved scenario keeps its own full assumptions
(no shift), and appears in the chart and the tables.

## Audit

For each account and year, in net-worth terms (a debt is negative, so repaying it is a
transfer in):

```text
closing = opening + income + transfers in - transfers out - spending + valuation change
```

Income comes from outside (salary, contributions, SCPI, vesting, one-off inflows); transfers
are between own accounts (savings, the surplus, loan principal); spending leaves (fixed
costs, tax, card, loan interest and insurance, one-off payments). The same audit is kept per
month (`ForecastResult.monthly_audit`, and `month_totals` for all accounts together, where
transfers cancel out and the change in net worth = income - spending + valuation change):
the goals' plan stores it month by month (docs/goals.md). The tests check the identity for
every account, year and month.

## Goals

Goals moved to the Goals screen (docs/goals.md, schema 019); this section describes the
long-term goals, which the Goals screen still judges this way.

Metrics: net worth; net worth increase since a date; account balance; account growth since a
date (market change and money put in both count); debt balance (at most). The value at the
start date is the latest balance sheet on or before it. Each goal shows its progress on the
latest balance sheet and, per scenario, the first month it is reached (target and stretch).
A goal whose deadline falls before the forecast's first month is judged on the latest
balance sheet only.

Import from the workbook (the latest `YYYY Objectives` sheet; column B the goal, C the
target, D the stretch; deadline 31 December of that year):

- "net worth" in the label: net worth increase over the year;
- an account named in the label ("house" -> House, "driving" -> Investment for Driving):
  its growth over the year when the label says save, increase or grow, else its balance at
  the deadline;
- anything else is skipped and listed (e.g. money sent to family).

## Limits

- The employer's contribution is the pension plan's monthly credit only; the bonus plan's
  credits (on the insured bonus salary) are not on the certificate and are left out.

- The card and fixed costs are the only spending; see the Cash flow screen's missing
  information (ROADMAP, possible improvements).
