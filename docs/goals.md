# Goals

Built on 2026-12-16 (schema 019), except the per-goal chart of the Year view, the forecast
check: see "Delivery order". Code: `engine/goals.py`,
`engine/goal_plan.py`, `goal_board.py`, `ui/goals_page.py`, `data/forecast_store.py`.

## As built: where it differs from the first draft

- **A plan stores a shape, not amounts.** Each yearly goal has its own plan (a goal added in
  June is planned from June): the share of the way expected at each month-end, the change
  already made when the plan was made, and the forecast's saving path. The amounts follow
  the target, so editing a target moves the milestones but not their timing. A re-plan
  keeps the earlier plan, inactive, with its reason.
- **Three roles (2026-12-16, docs/cash_flow.md):** the cash flow statement splits after-tax
  income into spending (living), saving (safety: kept in cash and savings accounts) and
  investment (future freedom: everything else). `saved` follows the saving role, `invested`
  the investment role, and `saving_rate`, `investment_rate`, `spending_rate` the shares of
  after-tax income. The employer's pension contribution and vested matching shares are
  income and investment.
- **Saving and investment, and market:** the first part of a net-worth goal's change is the
  cash flow statement's saving and investment (income - spending: payslips, card, fixed
  costs, the employer's pension contribution, vested shares) since 1 January, months with a
  payslip only; the rest is "market and other" (market, and any spending the app does not
  see). The Flows screen's estimates were not used: for an account without recorded trades
  they count market moves as saving. The plan's part comes from the forecast's income -
  spending, which counts the same things.
- **Tolerance:** 2 % of the year's target *change* (for a level goal such as a net worth of
  500k: of the rise the year asks for, not of 500k).
- **Spending cap:** on all spending, one category, or the card's total (all its
  categories). A saving-rate target is stored in hundredths of a percent (35 % = 3500).
- **Amount or share:** investment, saving and spending can each be a goal in CHF or in % of
  income. The form shows the unit of the measure chosen, and "40 %" typed for a CHF measure is
  refused with the name of the % one. A share is judged on the year so far.
- **Investment into one account** (optional): the buys less sales in it, the standing
  orders paid into it, for the employee-equity account the payslip's equity-plan
  contributions and the matching shares vested, and for the pillar 2 account the payslip's
  and the employer's pension contributions; its plan follows that account's forecast (the
  allocation's surplus, the standing orders and the contributions into it). Without an
  account: the cash flow statement's investment.
- **Before 1 January the plan is updated, not re-planned:** "Update the plan" remakes it from
  the latest balance sheet without a reason, and it does not count as a re-plan. From
  1 January, a change needs "Re-plan" with a reason. A first plan made during the year is
  not a re-plan either.
- **Three lines per goal** (Year view, 2026-12-31): *Now* (done so far, and expected by the
  plan), *To do* (what is missing / the months left; for a share, the share of the income
  left), *Forecast* (the landing, with the budget or at the current pace when that is above
  it). Code: `ui/goal_text.py`.
- **Before February** (or before the year's first figures) the status comes from the landing:
  "On course", or "Short by ..." ("Over by ..." for an at-most goal). 0 done against 0 expected
  is no "On track".
- **Long-term goals were removed** from the screens (2026-12-31): every goal has a year.
  Financial Freedom follows the long term (docs/finance.md).
- **The year's actual values:** balance-sheet goals on the latest balance sheet; investment
  into one account up to today (recorded trades, standing orders on their pay day,
  contributions on the pay day, vesting on its day); the cash flow goals (investment in all
  included) from each complete month, and the running month once its payslip is in.
- **Landing:** money given lands at its run rate (so far / months done x 12); the others at
  the actual change plus the forecast (pessimistic, baseline, optimistic) to 31 December.

A **Goals** screen that answers three questions each month:

1. Am I on track for this year's goals today, and by how much am I ahead or behind?
2. How much of that is my doing (money saved and invested) and how much is the market?
3. What do I do this month to stay on track?

Goals move out of the Forecast screen. The Forecast screen keeps the long-term picture; the
Goals screen judges the current year against a plan fixed at its start. Code to come:
`engine/goals.py` (extended), `engine/goal_plan.py`, `services.goal_board`,
`ui/goals_page.py`; schema 019 (018 holds the forecast runs, built).

## Decisions (2026-12-16)

| Topic | Decision |
|---|---|
| Goal year | The calendar year, 1 January to 31 December |
| When the plan is made | In December, before 1 January, for the coming year |
| Tolerance | 2 % of the year's target (on track within ± 2 %) |
| Bonus | The plan includes it, from last year's bonus month and amount |
| Unvested matching shares | Count in net-worth goals only once vested, at their delivered value |

## Principles

- **Yearly goals are the source.** Quarterly and monthly milestones are derived from them,
  never typed.
- **The plan is frozen.** The milestones come from the baseline forecast computed when the
  year's plan is made, and they are stored. A forecast recomputed every month from the
  latest balances always says "on track", because it starts again from where you are. Only
  a frozen plan can say "behind".
- **Effort and market apart.** Every outcome goal (net worth, an account's growth) shows
  how much of the change was saved and how much was market movement. The monthly action
  comes from what you control.
- **The forecast earns trust by being checked.** Each month the app compares what the plan
  expected with what happened and explains the gap by driver (see "Trusting the forecast").

## Goal kinds and metrics

| Kind | Metric | Value over the year | Notes |
|---|---|---|---|
| Outcome | `net_worth` | net worth at the date | existing |
| Outcome | `net_worth_increase` | net worth - net worth at 1 January | existing |
| Outcome | `account_balance` | the account's balance | existing |
| Outcome | `account_growth` | balance - balance at 1 January | existing |
| Outcome | `debt_balance` | the debt's balance, at most the target | existing |
| Effort | `invested` | investment buys less sales since 1 January, plus fixed saving to investment and pillar 3a accounts | new; from the recorded trades and the fixed costs of type Saving |
| Effort | `saved` | the cash flow statement's "saved and invested" since 1 January | new; from the cash flow statement |
| Effort | `saving_rate` | saved / after-tax income, year to date and per month | new; the cash flow statement's rate |
| Effort | `spending_cap` | spending of one category (or all) per month, at most the target | new; from the card and the fixed costs |
| Effort | `money_given` | outflows of one category since 1 January | new; the "money sent to family" line the workbook import skips today |

An effort goal is what you decide each month. An outcome goal is what you get from your effort
plus the market. A year usually has one outcome goal (net worth increase) and two or three
effort goals that lead to it.

Every goal keeps: name, metric, account or category when the metric needs one, year, target,
optional stretch, note. `period_start` and `deadline` become 1 January and 31 December of the
year. Goals over several years were removed on 2026-12-31.

## Milestones: the plan of the year

### When the plan is made

The plan of year Y is made **in December of Y - 1**, once the next year's goals are entered.
From 1 December the Goals screen offers "Plan next year" (and the This month checklist adds
the step in December). The app runs the baseline forecast from the latest balance sheet
(December's monthly update) through 31 December of Y and stores, for each goal, the expected
value at each month-end of Y (table `goal_plan_months`). The forecast's months of December
Y - 1 are only the run-up: the milestones start from its value at 31 December Y - 1.

- The actual starting point of the year is the latest balance sheet on or before 1 January
  (the December update); an increase or a growth is measured from it.
- Not planned by 1 January: the screen asks for the plan at its first visit in January, made
  from the latest balance sheet in the same way, and shows the plan's date.
- A goal added during the year is planned from the latest balance sheet; its milestones before
  that date are the actual values.

**Re-planning** is explicit: a button, a required reason ("salary changed", "moved house"),
and the old plan kept in the history. The screen shows the date of the plan in use and how
many times it was re-planned.

### How the target is spread over the months

The forecast gives the shape, the target gives the size. For a goal whose metric starts at 0
on 1 January (an increase, a growth, money invested, saved or given):

```text
F(m)       = the forecast's value of the metric at the end of month m (F(0) = 0)
expected(m) = target x F(m) / F(12)
```

So a bonus in March, the matching shares vesting on 1 March and the quarterly SCPI
distributions show up in the months they happen, and the year still adds up to the target.
If F(12) <= 0 (the forecast does not reach the goal at all) or the shape goes backwards by more
than 10 % of the target, the spread falls back to linear (`target x m / 12`). So it does when
F(12) covers less than half of the target: one small transfer in February must not ask for the
whole target in February.

For a goal on a level (`net_worth`, `account_balance`, `debt_balance`), the same rule applies to
the change from the 1 January value to the target.

For per-month goals (`saving_rate`, `spending_cap`) there is no spread: each month is judged
against the target alone; the quarter and the year are judged on their totals.

Quarterly milestones are the month-end values of March, June, September and December.

### Where you stand

On the latest balance sheet (date D, inside month m):

```text
expected(D) = expected(m - 1) + (expected(m) - expected(m - 1)) x (day of D / days in m)
gap         = actual(D) - expected(D)          # debt goals: expected - actual
```

| Status | Rule |
|---|---|
| Ahead | gap >= +2 % of the year's target |
| On track | within ± 2 % of the year's target |
| Behind | gap <= -2 % of the year's target |
| Reached | the target is reached (stretch: shown separately) |

The 2 % tolerance is a setting (`goals.tolerance`).

### Landing at year end

```text
landing = actual(D) + baseline forecast from D to 31 December (today's forecast, not the plan)
```

with the pessimistic and optimistic landings as a range. This is the "will I make it" line:
the plan says where you should be; the landing says where the current course leads.

## Effort and market

For an outcome goal, the change since 1 January splits into:

```text
change  = saved + market + vesting + other
saved   = the external flows of the Flows screen over the year (money that entered or left
          your accounts from outside: salary kept, spending), net of transfers
market  = the valuation changes (investment accounts from the recorded trades, the employer
          shares, the SCPI value, interest)
vesting = matching shares vested, at their delivered value (an income, but not cash
          saved); unvested ones count nowhere until they vest
other   = what the snapshots cannot split (low-confidence flows), shown as is
```

The same split is stored in the plan (the forecast's monthly audit: income, spending,
transfers, valuation). The screen then says, for example: "Behind by CHF 2.3k: saving
+CHF 0.8k ahead of plan, market -CHF 3.1k". A goal behind only because of the market needs no
action; a goal behind on saving does.

This needs the forecast to record the audit **per month**, not only per year (today:
`ForecastResult.audit` is keyed by year).

## The monthly action

For each effort goal that adds up over the year (`invested`, `saved`, `money_given`):

```text
needed this month = (target - actual since 1 January) / months left, this one included
```

shown next to the cash projection's answer: the next transfer to investments and its date, or
the top-up needed. When the cash projection cannot fund what the goal needs, the screen says
by how much, and from which month it can (the projection's planned transfers, added up).

The "This month" checklist shows the same line in its cash-projection step.

## Trusting the forecast

The goals are only as good as the forecast that spreads them. Three things make it
trustworthy, in this order.

### 1. Close the known gaps (before the Goals screen)

From `docs/forecast.md`, "Limits", the forecast is biased in known directions:

| Gap | Fix |
|---|---|
| One-off payments of the cash projection (the final tax bill) are not in the forecast | add the planned flows to the forecast's cash account in their month |
| The employer's pension contribution is not on the payslip | a setting: employer contribution per month (or a ratio to the employee's), paid into pillar 2 |
| Spending outside the card and the fixed costs is invisible | the "not explained" check (ROADMAP, possible improvements): the gap between what should have stayed in cash and what did; its 12-month average becomes a spending line in the forecast |

### 2. Track the forecast against what happened

**Built (schema 018):** saving the Monthly update stores the baseline forecast made from that
balance sheet (table `forecast_runs`: the balance sheet's date, the day made, the
assumptions, and for 24 months the net worth, income, spending and valuation change;
`engine/forecast_runs.py`, `services.record_forecast_run`). A balance edited with the pencil
remakes the run of the latest balance sheet if it has one, and never starts one. Once a
newer balance sheet exists the run is frozen, so later knowledge (a payslip, a new fixed
cost) never leaks into it. The Forecast screen says how many runs are kept.

Later, the Goals screen shows a **Forecast check**:

| Made on | Horizon | Expected net worth | Actual | Gap | Saving gap | Market gap |
|---|---|---|---|---|---|---|
| 2026-06-30 | 6 months | ... | ... | -1.7 % | -0.2 % | -1.5 % |

- The **saving gap** measures the model (salary, spending, fixed costs). It should stay small:
  above 1 % of net worth over 6 months, the screen names the line that drifted (card spending
  above the 3-month average, a missing fixed cost, a payslip change).
- The **market gap** measures the markets: no model predicts it; it is the reason for the
  ranges.

The history starts with the first stored run; earlier months are not reconstructed (the
payslips and fixed costs did not exist in the app before December 2026).

### 3. Ranges and probability (Phase 6)

The pessimistic and optimistic scenarios give the range of the landing. Phase 6's Monte Carlo
adds the **probability of reaching each goal** by its deadline, from the same frozen plan
inputs; the Goals screen gets a column for it once Phase 6 exists. The Monte Carlo varies the
market only; saving stays deterministic, checked by the forecast check above.

## Screen

```text
GOALS 2026                Plan of 2025-12-20 (re-planned once: salary change, 2026-04-01)
                          Balance sheet of 2026-12-14          [Year | Quarter | Month]

Net worth +40k     ████████████████░░  +36.2k  plan +38.5k   Behind 2.3k
                   saved +29.0k (plan 28.2k) · market +5.9k (plan 8.8k) · vesting +1.3k
                   Landing 31 Dec: +37.0k (range +34.5k to +38.1k)

Invested 30k       █████████████████░  27.5k   plan 28.8k    Behind 1.3k
                   December needs 2.5k · cash projection: 3.0k on 25 Dec ✓

Saving rate 35 %   Q4 38 % ✓ · Dec - (no payslip yet) · year 36 % ✓

Card ≤ 1.2k / m    Dec 840 ✓ · Q4 avg 1'090 ✓

Forecast check     made 2026-06-30: expected 412k, actual 405k (-1.7 %: saving -0.2 %, market -1.5 %)
```

- **Year** view: one row per goal, as above, with a small chart: the plan's monthly path, the
  actual path, the landing range.
- **Quarter** view: the current quarter's milestone, start and expected end per goal, and the
  past quarters of the year as ✓ or the gap.
- **Month** view: this month's expected change per goal and what has happened so far; the
  monthly action.
- Goals are added and edited here (the workbook's `YYYY Objectives` sheets were imported
  once; the command-line importer remains); the
  Forecast screen links here.

## Schema 019

Schema 018 (`forecast_runs`) is built; see "Track the forecast against what happened" and
`docs/data_dictionary.md`.

- `goals`: rebuilt (a new metric list cannot be added to the CHECK in SQLite) with columns
  `year INTEGER` (null for a long-term goal), `category_id` (for the spending and giving
  metrics), and the metrics above; rows copied, `year` from `deadline`.
- `goal_plans`: `id`, `year`, `made_on`, `from_snapshot_date`, `assumptions` (JSON),
  `reason`, `superseded_by`.
- `goal_plan_months`: `plan_id`, `goal_id`, `month` (YYYY-MM), `expected_minor`,
  `expected_saved_minor`, `expected_market_minor`.
- `docs/data_dictionary.md` updated.

## Delivery order

1. Forecast: planned flows, employer pension contribution, monthly audit (trust, step 1).
   Done.
2. Store a `forecast_runs` row with each monthly update. Done (schema 018).
3. New metrics (`invested`, `saved`, `saving_rate`, `spending_cap`, `money_given`), schema 019.
   Done.
4. Plans and milestones, status, landing; the Goals screen with the Year view; "Plan next
   year" from 1 December, and the matching December step in the This month checklist.
   Done, except the small chart per goal in the Year view (not built).
5. Effort/market split; Quarter and Month views; the monthly action and its link to the
   checklist. Done.
6. The forecast check, once three months of runs exist.
7. The "not explained" check: built on the Cash flow screen (docs/cash_flow.md). Its
   average as a forecast spending line was dropped: the gap is mostly unrecorded transfers.
8. Phase 6: probability per goal.

**Exit criteria:** formula tests for the spread (shape, fallback, level goals), the status at a
mid-month date, the landing, the saved/market split (adds up to the change), and the needed
monthly amount; a re-plan keeps the old plan; a goal added in June is planned from June.

The questions of the first draft are answered under "Decisions".
