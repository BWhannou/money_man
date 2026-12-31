# Cash projection: specification

Status: built (screen "Cash projection", `engine/cash_projection.py`). Written from the
interview of 2026-12-15.

## Goal

Keep enough cash in the UBS cash account to pay what goes out over the next 12 months (tax,
fixed costs, the card bill, transfers to savings), without holding more than needed. The
feature answers three questions:

1. Will the account fall below the safety reserve, and when?
2. How much can be moved out today (to savings or investments) safely?
3. What are the next payments, by date?

## Scope

- **One account**: the UBS cash account, chosen once on the screen (stored in settings).
- **Horizon**: 12 months, rolling, from the start date.
- **Resolution**: by day. Each flow has a date; the balance is computed for every day.
- **Currency**: CHF. The SCPI distributions and the SCPI loan go through the French EUR
  account: that account is projected separately and only its top-ups from the cash account
  are flows of this projection (see "The SCPI loan account").

## Start

The latest balance-sheet snapshot of the account (date S, amount B). Every projected flow
dated after S, up to S + 12 months, is applied. No balance is typed in.

## Flows

| Flow | Direction | Amount | Date |
|---|---|---|---|
| Salary | in | a month with an imported payslip: its net pay; a later month: the latest payslip's net pay | the payslip's pay date; later months on the same day (the 20th); a Saturday or Sunday is paid the Friday before (decided 2026-12-18: the payslip keeps the nominal 20th) |
| Bonus | in | last year's extra net pay in the bonus month (see below) | that month's pay day, next year |
| Fixed costs, type Spending | out | the amount in force that month | the cost's day of month, in the months it falls due |
| Fixed costs, type Income tax | out | same | same |
| Fixed costs, type Saving (standing orders to the pots, pillar 3a) | out | same | same |
| SC card bill | out | the month's card spending (see below) | the 25th of the following month |
| One-off flows | in or out | as entered | as entered |

**Fixed costs: day of month.** New field on each fixed cost, 1 to 31, default 1. A day after
the month's last day falls on the last day (31 → 28 February). All fixed costs are paid from
the UBS cash account. The pots' standing orders (Investment for Clothes, Driving, Tech,
Sport, Honeymoon, pillar 3a...) are entered as fixed costs of type Saving.

**Card bill.** The card's spending of month M (purchases less refunds, money into the card
ignored) is debited on the 25th of M + 1.
- For a month with imported card transactions: the actual amount. If the month is still
  running, the actual amount so far, or the usual month below if that is higher.
- For a future month: the year's budget of the cards and Revolut, or the real spending when it
  is above (docs/finance.md, "Spending ahead"); without a budget, the average of the last 3
  complete months of card spending.

**Bonus.** The bonus month is the month of the last 12 payslips whose net pay is furthest
above the usual net pay (the median of the 12). Extra = that month's net pay - the median.
It is projected in the same month next year, as the salary plus the extra (February 2026:
about CHF 5'200 extra). A month counts as a bonus month only if it is at least 10 % above
the median. Once the latest payslip has no income tax withheld (ordinary taxation), the
payslips before it count before their tax: the tax is a fixed cost or a bill of its own, and
the bonus must not be taxed twice. The label then says "before tax".

**Planned payments** (one-off flows, in instalments since 2026-12-17). Dated amounts entered
by hand: label, in or out, the amount of each payment, the first date, the number of
payments (1: a one-off) and how often (monthly, quarterly, yearly; a day past a month's end
falls on its last day). Examples: the final yearly tax bill or refund under ordinary
taxation, a known refund, a course paid in instalments (the Private Pilot License, from
2027). A plan can be marked **estimated**: its payments show "(est.)". One payment can be
changed later (date, amount) once the schedule is known. A past payment stops counting after
its date. A plan can become a project (Finance, Projects; docs/finance.md): its payments are
then shown here and changed there. Planned payments count here and in the forecast, never in the Cash flow statement:
a payment that is certain and recurring belongs in the fixed costs instead.

## The SCPI loan account (added 2026-12-15)

The SCPI loan is paid from a French account (chosen on the screen: "Account paying the SCPI
loan", setting `cash_projection.loan_account_id`) that lives on the SCPI distributions and
is topped up by hand from the cash account when needed. It is projected too, from its own
latest snapshot:

- out: the loan schedule's instalments (principal, interest, insurance; deferred months
  skipped), in CHF at the latest EUR/CHF rate, on their due dates;
- in: the SCPI distributions of the past 12 months repeated a year later (distributions
  already entered after the start count as entered);
- floor: one instalment. When the balance would fall below it, a top-up that day brings it
  to one instalment plus the instalments due before the next distribution, rounded up to
  CHF 100.

Each top-up is an outflow of the cash account ("Top-up to ...", estimated) and counts in the
reserve. Without a loan account chosen, the loan is left out.

## Reserve (the floor)

Reserve = **one month of outflows**: the average per month, over the 12-month horizon, of
fixed costs of type Spending and Income tax + the projected card spending + the loan
account's top-ups. Fixed costs of type Saving are not in the reserve (a standing order to a
pot can be stopped).

## Transfers to investments (the ceiling, added 2026-12-15)

The cash account should not hold more than it needs. Ceiling C = **1.1 x the reserve**,
applied to each month's **low point** (the balance just before payday): every month's low
point stays between the reserve R (the floor) and C. Just after the salary the account
holds about one month more.

On each projected payday d, after the salary and the transfers already planned:

    excess = min( lowest balance from d to the next payday   - C,
                  lowest balance from d to the horizon's end - R )

If the excess is at least **CHF 1'000**, it is moved to investments on d, **rounded down to
CHF 100**. The second term keeps every later day above the reserve: a big payment ahead
(a tax bill, the yearly pillar 3a payment) holds the transfers back until it is paid. A
smaller excess stays in the account until a later payday. The transfers are planned in
date order and each is taken into account for the next.

Constants: `CEILING_FACTOR`, `SWEEP_MINIMUM`, `SWEEP_ROUNDING` in
`engine/cash_projection.py`.

## Results

- **Chart**: the projected daily balance over 12 months, after the planned transfers (green
  dots), with a band from the reserve to the ceiling.
- **Shortfall warning**: the first day the balance goes below the reserve, by how much, and
  the lowest point (date, amount). Also any day below zero.
- **Next transfer to investments**: its date and amount, and the total over 12 months.
- **Top-up needed**: if the balance would fall below the reserve, the amount (min over the
  horizon of balance - reserve) and the first day it happens.
- **Payments by month**: each month's money in, out, to investments and its lowest balance
  (red below the reserve). A click opens the month: each payment with the balance after it,
  and each transfer to investments split by the Forecast's allocation weights (the same
  split as the forecast's).

## Screen

A new screen **Cash projection** in the navigation: account picker (once), the start
(snapshot date and balance), the results above, and the planned payments (add, change one
payment, mark estimated or certain, delete a plan).

## Data changes

- `fixed_costs.day_of_month` INTEGER NOT NULL DEFAULT 1, CHECK 1-31 (new migration).
- `planned_flows`: id, flow_date, label, amount_minor (> 0), direction (in, out),
  created_at (new migration); `plan_id` and `estimated` (schema 021).
- Setting `cash_projection.account_id`.

## Not in scope

- Interest on the account; weekends and holidays (a flow on a Sunday stays on Sunday).
- Salary raises or changes: the latest payslip's net pay is used until a new payslip.
- Investment returns.

## Decisions confirmed on 2026-12-15

1. The bonus month and amount are found from the payslips, as above.
2. A running month's card bill uses the higher of the actual spending so far and the
   3-month average.
3. The reserve excludes the Saving fixed costs.
4. A day 29-31 falls on the month's last day in shorter months.
