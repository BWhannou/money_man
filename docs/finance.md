# Finance screen

The finance department on top of the accounting (ROADMAP Phase 5d). The accounting screens
record, check and explain; the Finance screen says what to do now and, slice by slice,
whether the year is on track.

## Actions

Each action has one shape: **what to do** (with the amount and the date), **why**, and a
button to the **screen where it is done**. They are sorted urgent first, then by date.

- **Urgent** (red): the account would go below zero, or the action is due within 7 days.
- **To plan** (amber): due later.

Actions come only from the user's own rules and targets: the cash reserve, the Financial
Freedom gap and the budget now; the goals and the tax room as the next slices arrive. An action
never picks an investment or says where money should come from.

While an action is open, the **Overview** shows the first one in a line at the top, with a
link to Finance.

### Top up the cash account

From the Cash projection (docs/cash_projection.md), which already carries the payslips, the
fixed costs (taxes included), the planned payments and the transfers that pay the loan.

- **When:** the projected balance falls below the account's reserve within the next 12
  months.
- **Amount:** the reserve minus the lowest projected balance, so one top-up keeps the account
  above its reserve to the end of the projection, not only to the first dip.
- **Due:** the first day below the reserve (today if that day has passed).

This month's step "Cash: move the surplus to investments, or top up" reads the same
projection, so the two always agree.

## Financial Freedom

"Coast FI": the day the money already in the counted accounts, left to grow with nothing
more added, will reach what retirement needs. From then on the whole income can go to
living and to safety; only the mandatory pension contributions of the payslip go on.

**Settings** (button "Settings"; kept in the database as `freedom.settings`, never in the
repository): the birth date (nothing is computed without it), the retirement age (65), the
target year (7 years ahead), the yearly spending in retirement (empty: the last 12 months),
the AVS pension a month in today's francs (empty: none, the cautious case) and whether the
13th pension counts, the withdrawal rate (4 %), whether the pension contributions after
Freedom count, and the balance sheet groups counted ("Retirement Accounts", "Family
Accounts").

**The calculation** (`engine/freedom.py`), in the francs of each date (nominal):

1. *Need at 65* = (spending - AVS pension), both raised by the Forecast's inflation up to the
   first pension (the month after the 65th birthday), / the withdrawal rate.
2. *Needed on a date*: the amount that, spread over the counted accounts as they are that
   day and each growing at its own return, reaches the need at 65 once the mandatory
   contributions still to come are counted:
   `needed x sum(share x (1 + return)^years left) = need - mandatory contributions at 65`.
   Each account at its own rate gives a lower figure than one blended rate (the high-return
   accounts compound more), and it assumes the mix stays as it is.
3. *Mandatory contributions*: the pension account's payslip contributions (employee and
   employer) over the last 12 months, raised each year by the salary growth, growing at the
   pension account's rate until 65. A switch leaves them out.
4. *At today's pace*: each account grows at its return and receives what went into it over
   the last 12 complete months (transfers, trades, standing orders, payslips, vested shares,
   less sales), raised by the salary growth. A net outflow (a sale) is taken from the other
   accounts' voluntary money in, so the total stays what really went in.
5. *Reached*: the first year end where the accounts at today's pace are at or above what is
   needed that day; "already" when today. *Gap* at the target date; when behind, *extra a
   year*: the same amount added each year to the target that closes it.

The returns are each account's Forecast method and rate in each scenario (Pessimistic,
Baseline, Optimistic); inflation and salary growth are the scenario's too. They are fixed
assumptions until the methodology department (ROADMAP Phase 6b) models them.

**Action:** when the Baseline is behind at the target date, "Invest CHF ... more a year to
reach Financial Freedom by ..." joins the actions. It never says what to invest in.

## Budget

The year's spending, by category. The goals are results; the budget is how to reach them.
**Taxes, saving and investing are not in it.** From December the screen shows the next
year's budget, to decide it; from January, what is spent against it. The **year selector**
opens the year before: its spending is then the year's cash flow, next to what was planned.
It appears once the card statements go back to the start of that year's 12 base months (from
December 2027, for 2027).

| Kind | Lines | Budget of the year |
|---|---|---|
| Fixed | fixed costs of type spending, SCPI loan interest and insurance | the amounts due in the year (fixed costs list, loan schedule) |
| Adjustable | the card's categories, the trips | the last 12 months raised by the Forecast's Baseline inflation, or the amount typed under "Edit amounts" |
| One-off | planned payments of the year (Cash projection), tax bills left out | their amounts |

- **Last 12 months:** December to November before the year, so that the default does not move
  once the year has started. Uncategorized spending joins "Other".
- **A month counts** when it is over and every card's statements reach its last day (a
  purchase on or after it). The screen says which statement stops the count. The trips also
  need their two statements and a balance sheet (docs/cash_flow.md), so they may stop earlier.
- **Budget to date:** fixed and one-off amounts in the month they are due, adjustable ones
  spread evenly.
- **Landing** = spent + the budget of the months left. **Left** = budget - spent.
- **What this budget leaves** = the after-tax income expected (the cash flow statement for the
  months with a payslip, the Baseline forecast for the others, less the income tax in the
  fixed costs) - the budget (the landing once months count). Against the year's net worth
  goal, the rest would have to come from the markets.

**Action:** an adjustable category more than 10 % and at least CHF 200 over its budget to
date. The trips are left out: their estimate is not reliable month by month.

**Limits:** the app does not see the fixed and one-off payments themselves; it counts them as
paid when due, so a fixed cost that changes moves the budget with it. A planned payment made
by card is counted twice (in its category too) unless that transaction is marked as not
spending. Code: `engine/budget_plan.py`, `services/budget.py`; typed amounts are in the
setting `budget.<year>` (the `budgets` table is the old monthly import, not used here).

## Coming next

The other indicators (returns, risk, tax...) with the next slices.
