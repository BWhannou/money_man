# Finance screen

The finance department on top of the accounting (ROADMAP Phase 5d). The accounting screens
record, check and explain; the Finance screen says what to do now and, slice by slice,
whether the year is on track.

It is split in **tabs**, like the Investments screen: Summary first, then Freedom, Budget,
Returns, Risk, Tax, Next franc and Projects. Only the open tab is computed. **Summary** holds the actions and,
below, one line per tab with its key figure, green or red when there is a target or a limit
to judge it by; a click opens the tab. Both read the same views (`services/finance.py`,
`ui/summary_view.py`), computed once. An action done on this screen opens its
tab. Code: `TABS` in `ui/finance_page.py`; the next slices add theirs there.

## Actions

Each action has one shape: **what to do** (with the amount and the date), **why**, and a
button to the **screen where it is done**. They are sorted urgent first, then by date.

- **Urgent** (red): the account would go below zero, or the action is due within 7 days.
- **To plan** (amber): due later.

Actions come only from the user's own rules and targets: the cash reserve, the Financial
Freedom gap, the budget, the risk limits, the pillar 3a room and the accounts to declare
now; the goals as the next slices arrive. An action never picks an investment or says where money should come from.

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
13th pension counts, the withdrawal rate (3.5 %, reviewed below), whether the pension contributions after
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

**With the year's budget** (`services/freedom_budget.py`): the same calculation, the money in
of each year from the budget's coming from the Budget tab instead of the last 12 months:

- a year's money in = expected income - spending - the planned payments of that year - the
  loan's repayments; from the budget's year on, income grows with the salary growth and
  spending with the inflation (Baseline). Until that year, today's pace;
- it goes to the mandatory contributions, then the standing orders of the last 12 months,
  then to the other accounts as today's pace splits it;
- it assumes that all of it is put in the counted accounts: money kept in cash or in a goal
  account makes Freedom later.

It is shown next to today's pace, which still sets the action and the Summary's line. Each
has its own "needed": it depends on how the accounts are filled.

The returns are each account's Forecast method and rate in each scenario (Pessimistic,
Baseline, Optimistic); inflation and salary growth are the scenario's too. They are fixed
assumptions until the methodology department (ROADMAP Phase 6b) models them.

**The withdrawal rate** (reviewed 2026-12-23, ROADMAP Phase 6b; confidence: medium). 3.5 % by
default, 4 % before: that rule comes from US history. For 30 years, rising with inflation:

| Source | Rate |
|---|---|
| Pfau 2010 (1900-2008), Switzerland: worst case, best mix in hindsight, no fees | 3.59 %; 4 % failed in 5.0 % of the periods |
| The same, US / France | 4.02 % / 1.25 % |
| Morningstar, US, 90 % chance of success | 3.9 % for 2026, 4.1 % for 2027 |
| Anarkulova, Cederburg, O'Doherty, Sias 2025, 38 developed countries, 5 % risk of ruin | 2.31 % |

A simulation with the Baseline (20'000 lives of 30 years; 60 % equities at 4 % and 40 % bonds at
0.3 % after inflation, swings of 17 % and 5 % a year, correlation 0.1, independent years; no fees
or tax) runs out of money in about 26 % of the cases at 4 %, 14 % at 3.5 % and 6 % at 3 %. With
the Pessimistic returns (1.5 % and -0.3 %): 56, 39 and 21 %. The AVS is paid for life and the
spending can adapt, which it does not count: hence 3.5 % rather than 3 %.

**Stress test** (`engine/freedom_stress.py`, folded in the tab; ROADMAP Phase 6b step 1): in
the Baseline, for today's pace or the year's budget, each assumption moved alone and the value
from which the target date is missed (bisection on the gap at that date):

| Assumption | Moved by |
|---|---|
| Inflation | +1 point (it raises the budget's spending, the need and the AVS) |
| Returns, all accounts | -1 point |
| Withdrawal rate | -0.5 point |
| Spending in retirement | +20 % |
| Salary growth | -2 points (the money in and the pension contributions) |
| Pension contributions | they stop at Freedom |
| AVS | -20 % |
| Account values today | -30 % |

"Several together" takes typed values. The budget's money in is computed again each time.
Nothing is stored, and nothing says how likely a case is. Returns stay the same when inflation
moves, which is harsh: they often follow it in part.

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
| Adjustable | the categories of the cards and Revolut | the last 12 months raised by the Forecast's Baseline inflation, or the amount typed under "Edit amounts" |
| One-off | planned payments of the year (Cash projection), tax bills left out | their amounts; a bank line linked to a project counts instead of its planned payment |

- **Last 12 months:** December to November before the year, so that the default does not move
  once the year has started. Uncategorized spending joins "Other".
- **A month counts** when it is over and every card's statements reach its last day (a
  purchase on or after it). Once a Revolut statement is imported, the next ones
  are waited for too. The screen says which statement stops the count.
- **Budget to date:** fixed and one-off amounts in the month they are due, adjustable ones
  spread evenly.
- **Landing** = spent + the budget of the months left. **Left** = budget - spent.
- **Left a month** = left / the months of the year not counted yet, for each adjustable
  category and, in the group's line, for the everyday spending (the adjustable categories
  without Travel).
- **Travel goes by trip**, not by month: *free* = left - what the trips of the year still have
  to spend of their budgets (a trip over keeps nothing). A trip booked early is no overrun:
  Travel is over when its spending and the trips planned exceed the year's budget.
- **What this budget leaves** = the after-tax income expected (the cash flow statement for the
  months with a payslip, the Baseline forecast for the others, less the income tax in the
  fixed costs) - the budget (the landing once months count). Against the year's net worth
  goal, the rest would have to come from the markets.

**Action** (one, even for several reasons): the everyday spending more than 5 % and at least
CHF 300 over its budget to date, or an adjustable category more than 10 % and at least CHF 200
over (Travel: by its own rule above).

### Spending ahead

The monthly spending of the cards and Revolut that the Forecast, the Cash projection and the
Goals count on, the same for the three (2026-12-31):

1. the year's budget of the adjustable categories / 12 (from December, the next year's);
2. from 3 complete months of the year, the real spending a month when it is **above** the
   budget; below it, the budget stays (the trips may still come). Travel goes by trip: it is
   above only when what is spent and planned exceeds its year's budget;
3. after the year, the same amount raised by the inflation. One-off payments are apart.

Without an amount typed for the year, nor card statements covering the 12 months its defaults
come from, the average of the card's last 3 complete months is used, as before. That average
left out Revolut and the months with trips. Code: `services/spending_pace.py`.

**Limits:** the app does not see the fixed and one-off payments themselves; it counts them as
paid when due, so a fixed cost that changes moves the budget with it. A planned payment made
by card is counted twice (in its category too) unless that transaction is marked as not
spending. Code: `engine/budget_plan.py`, `services/budget.py`; typed amounts are in the
setting `budget.<year>` (the `budgets` table is the old monthly import, not used here).

## Returns and costs

What each account earned over a year and what it cost, next to the world index and the loan's
rate. The year goes from the last balance sheet of the December before to the year's last.

- **Result** = change of the balance - money put in + money taken out, the same figure as the
  Overview's yearly check (`engine/year_on_year.py`), plus what was paid out: the SCPI's
  distributions, and the dividends of an account whose positions have no cash line (its
  balance cannot hold them).
- **Return:** money-weighted (`engine/returns.py`), for the period, not annualized. When money
  comes in or goes out does not distort it.
- **World index:** MSCI World with dividends (the URTH series) in CHF, from the history fetched
  for the employer risk, over the same days as the accounts. It is known at month ends; the
  days between are estimated, with the same growth every day.
- **Same in index:** what the same money would have earned in the world index, put in and
  taken out on the same days, as a money-weighted return like the account's. The
  difference is judged for the accounts in funds (investment accounts and pillar 3a): green or
  red beyond 1 point, black within it. It is grey where the index is no fair reference (the
  property, the employer's shares). The Summary's dot does the same for the largest investment
  account. Red means behind the index over the period, not that something must change.
- **Overall return** (tile): the accounts whose return is known, taken as one: their starting
  values, their flows on their days and their final values added up. The pension fund, the
  cash and the loan's interest are left out; the tile says how many accounts are not known.
  *Your funds*: the same for the accounts in funds, with the same money in the index.
- **The property's hurdle** (tile "... needs"): the return at which its result is the interest
  and insurance paid on its loan over the same days, at the latest exchange rate. The loan's
  rate alone would be too low a hurdle when more is owed than the property is worth.
- **Fund fees:** the expense ratio of today's funds on the average balance of the year. They
  are already in the fund prices, so in the return.
- **Trade costs:** stamp duty and brokerage are not in the UBS transaction list, so they are
  "not known" and not deducted. The sale fees of the UBS shares are known and deducted.
- **A portfolio that changed account:** when a bank portfolio's balance was under another
  account in the past, the setting `year_check.former_owners` says which one, until when and
  for what value it changed (`FormerOwner`, `services/year_check.py`). The lists stay as the
  bank gives them; the yearly check and the returns read them by the account of the time, so
  importing a list again changes nothing.
- **Not known:** an investment account without a transaction list from the start of the
  year, and an account whose movements the app does not record. A closed account marked as a
  loss shows -100 %.

**Pillar 2:** the fund credits its interest on 31 December, so it shows in the January balance
sheet. The year's interest is estimated as the rise from December to January less the usual
monthly rise (the median of the year's, so that the bonus month does not count), on the
January balance. Until then: "known in January". The button "Pension
interest" takes the rate the fund publishes, which replaces the estimate (setting
`returns.pension_rates`).

**Limits:** the dividends of the UBS shares and the 3a's fees outside its funds are not shown
separately. Code: `services/returns.py`.

## Risk

What could go wrong and what it would cost, from the latest balance sheet.

- **Stress cases:** the employer's three (docs/employer_risk.md, which keeps the details), and
  after the 2008-like one, **the same crash everywhere**: every other stock (investment
  accounts and pillar 3a, at their balance) at the worst 12 months of MSCI World in CHF. In
  2008 both fell together, which the employer's cases alone do not show. In brackets, the
  share of net worth; matches, bonus and pay are not in net worth.
- **Euro:** the real estate and loans in euros and the cash, savings, private equity and "Other"
  accounts ticked under "Settings" (setting `risk.euro_accounts`; by default the account paying a euro loan), less
  what is owed. A 10 % fall changes the net by a tenth of it.
- **Other currencies:** the positions listed in another currency, a proxy for not hedged: a
  world fund also holds Swiss shares, and a fund listed in CHF may not be fully hedged.
- **If the salary stops:** the months of outflows (the Cash projection's month) covered by
  cash and savings less the cards, then with the investment accounts sold, then with them
  sold after the crash. No income is counted; the unemployment pay is given next to it.
- **Loan / real estate:** all loans over all real estate; above 100 %, selling does not repay.

**Limits** ("Settings", setting `risk.limits`, empty by default): the employer shares' largest
share of net worth and the smallest number of months in cash. **Action:** only when a limit
the user set is passed. Code: `engine/risk.py`, `services/risk.py`, `ui/risk_view.py`.

## Tax

For a single person in the canton of Vaud, from the last return typed under "Tax return"
(setting `tax.return`), replaced by its final assessment's figures when it comes. The app
does not read the return itself.

- **Rates:** the official 2026 tables (Vaud income and wealth, federal form 58c) with the
  canton's coefficient of 155 %, the commune's as typed, and the canton's reduction: 5 % on
  the income tax in 2026, 12 % on income and wealth from 2027 (vote of 27.09.2026). New
  tables go in `engine/tax.py` each year; until then the last ones known are used.
- **Tax on the next CHF 100:** measured over CHF 1'000 more than the return's income.
- **What a deduction saves:** this year and next at the return's income. The pillar 3a is
  already deducted in it, so its saving is the tax without it less the tax with it. Buy-ins
  are examples, up to the pension certificate's largest one.
- **Pillar 3a room:** the year's maximum less the planned payments (the fixed saving paid
  into a 3a account); what the bank received may differ.
- **Accounts to declare:** every account of the latest balance sheet but the pension ones.
  "Accounts" ticks those the last return held and names the document of each (setting
  `tax.accounts`). An account empty at the end of the return's year is "New since". Euro
  accounts are those of the Risk section's settings.
- **Wealth tax:** on the net of the list, every account in full. How SCPI shares and their
  loan are taxed is to confirm with the tax office.

**Actions:** in December, the pillar 3a room when CHF 100 or more is left; from January to
March, the accounts the last return did not hold, until that year's return is typed. Code:
`engine/tax.py`, `services/tax.py`, `ui/tax_view.py`.

## Next franc

**The loan** (the first real-estate holding with one still running): what is left, the rate
and the end from the Real estate screen; "Loan conditions" holds what the contract says of an
early repayment (setting `loan.conditions`): the amount free of penalty in 12 months, and the
most the lender may ask above it. "If the holding were sold" is its value after the exit cost
less the loan.

**Uses of the same amount**, typed on the screen (CHF 5'000 to start with), worth at the end
of the Freedom target year in the three Forecast scenarios:

- **Repay the loan:** the amount less the penalty, grown at the loan's rate: the interest no
  longer paid, the same in every scenario, at an unchanged exchange rate. The note below gives
  the months gained and the interest saved with the same monthly payment. Whether the interest
  is deductible is not known, so its tax is left out.
- **Pillar 3a, pension fund buy-in:** the amount at the account's rate, plus the tax saved
  (the Tax section's calculation, this year's) kept as cash without interest. No value when
  the amount is above the room left. The tax on withdrawal is not deducted.
- **Invest by the rule:** the largest investment account's rate.
- **Keep as cash:** the current account's rate.

Each says how long the money is locked and whether it counts for Financial Freedom; the last
note says which bring the Baseline's Freedom date closer. The order is not a ranking and
nothing is recommended. Code: `engine/next_franc.py`, `services/next_franc.py`,
`ui/next_franc_view.py`.

## Coming next

The other tabs (big projects, protection...) with the next slices.

## Projects

The big spending the user chooses. A project is **being considered** (counted nowhere, only
its effect is shown), **decided** (its payments count in the Cash projection, the budget and
the Forecast) or **dropped** (what was paid still counts, the rest no longer does).

**Spending.** Any number of payments, each with its date, amount, note and a **Paid** tick;
the total is their sum, compared with an optional budget. A quick fill adds equal payments;
"Change the ones left" moves what is not paid by some months, or spreads it over another
number of payments. "Paid so far" counts the ticks only. A decided project's payment whose
date has passed without a tick is "to confirm", here and in the monthly checklist (a
reminder, never a block); it no longer counts in the projections, like any past payment. A
payment still to come cannot be ticked: change its date first. The effect compares the
Baseline net worth at the end of the Freedom target year and the lowest cash balance of the
next 12 months, without and with the payments.

Each payment is stored once, as a planned flow with its `project_id` (schema 028). The Cash
projection shows a project's payments and does not change them; its menu "Make it a project"
moves a plan there with the same dates and amounts (past payments are ticked).

**Each payment counts once** (schema 030). A ticked payment asks how it was paid:

- *by bank transfer*: UBS transfers are not imported, so the tick counts the planned amount;
- *by card or Revolut*: the payment is also on a statement. Its line takes the place of the
  planned payment (date and real amount) and leaves its category for "Projects". The lines
  offered are within 31 days and 25 % of the planned amount; any other can be linked from
  Transactions ("Trip or project");
- *line not imported yet*: the payment waits, counted at its planned amount.

A line linked to the project without a planned payment adds to its cost ("not planned"). In the
budget, the one-off line compares what was planned with what was paid, and the lines of the
projects leave the adjustable categories, the 12 months before included. In the Cash
projection a payment with its line is left out (it is in the card bill), and the project's
lines do not raise the average of the bills to come. Unlinking unticks the payment and gives
the line its usual category back.

Two checks in This month: the lines of the last 12 months without a category, and the payments
waiting for their card line. They do not see a payment ticked "by bank transfer" by mistake
that is also on a card.

**Trips** are shown here too (docs/cash_flow.md): those to come, with an optional budget, and
those made, by year, each opening on its lines, with the Travel spending that has no trip. A
trip stays in the Travel category: its budget is a share of the Travel budget, never added to
it. A project is decided, under way (something paid) or done (everything paid).

**Home purchase.** Only considered for now. All the figures are typed and can be changed:

- own money needed = price x (down payment + purchase costs); 20 % and 5 % to start with;
- the accounts ticked bring it in order, the pension fund at most the down payment less 10 %
  of the price, and none of the costs;
- the banks' test = (mortgage x 5 % + price x 1 % + the yearly repayment that brings the
  mortgage to two thirds of the price in 15 years) / gross income, limit one third. Usual
  figures: each bank has its own;
- net worth effect = - the costs - the growth the own money no longer earns + the home's own
  growth + each year (the rent - the interest - the upkeep), at the mortgage rate typed. The
  interest is taken on the whole mortgage;
- Freedom takes the own money out of today's balances and keeps the spending as it is.

Not counted: the tax on pension money withdrawn, the home's own taxes. Checked 2026-12-22: the
transfer tax in Vaud is usually 3.3 % (canton 2.2 %, commune 1.1 % at most; vd.ch), to which
the notary and the land register are added; a pension fund withdrawal is at least CHF 20'000,
once every 5 years, for the main home (bsv.admin.ch).

Code: `engine/projects.py`, `data/project_store.py`, `services/projects.py`,
`services/trips.py`, `ui/projects_view.py`, `ui/trips_view.py`, `ui/link_field.py`.
