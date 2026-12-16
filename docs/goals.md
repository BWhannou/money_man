# Goals (specification, not built yet)

A **Goals** screen that answers three questions each month:

1. Am I on track for this year's goals today, and by how much am I ahead or behind?
2. How much of that is my doing (money saved and invested) and how much is the market?
3. What do I do this month to stay on track?

Goals move out of the Forecast screen. The Forecast screen keeps the long-term picture; the
Goals screen judges the current year against a plan fixed at its start. Code to come:
`engine/goals.py` (extended), `engine/goal_plan.py`, `services.goal_board`,
`ui/goals_page.py`; schema 018.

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
year. A goal over several years (a balance by 2030) stays possible: it is judged on the
forecast only (no milestones) and shown in its own section, "Long-term goals".

## Milestones: the plan of the year

### When the plan is made

On the first visit to the Goals screen in a year (or when a goal is added during the year), the
app offers to **make the plan**: it runs the baseline forecast from the latest balance sheet of
the previous year (31 December or the closest snapshot before 1 January) and stores, for each
goal, the expected value at each month-end of the year (table `goal_plan_months`). A goal added
in the year is planned from the latest balance sheet, and its milestones before that date are
the actual values.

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
than 10 % of the target, the spread falls back to linear (`target x m / 12`) and the screen
says so.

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
vesting = matching shares vested (an income, but not cash saved)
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

Each month, when the balance sheet is saved, the app stores the baseline forecast it would
make from that date (table `forecast_runs`: date, assumptions, the monthly net worth and the
monthly audit totals for 24 months). Later, the Goals screen shows a **Forecast check**:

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
GOALS 2026                Plan of 2026-01-01 (re-planned once: salary change, 2026-04-01)
                          Balance sheet of 2026-12-14          [Year | Quarter | Month]

Net worth +40k     ████████████████░░  +36.2k  plan +38.5k   Behind 2.3k
                   saved +29.0k (plan 28.2k) · market +5.9k (plan 8.8k) · vesting +1.3k
                   Landing 31 Dec: +37.0k (range +34.5k to +38.1k)

Invested 30k       █████████████████░  27.5k   plan 28.8k    Behind 1.3k
                   December needs 2.5k · cash projection: 3.0k on 25 Dec ✓

Saving rate 35 %   Q4 38 % ✓ · Dec - (no payslip yet) · year 36 % ✓

Card ≤ 1.2k / m    Dec 840 ✓ · Q4 avg 1'090 ✓

Long-term goals    House 150k by 2030: baseline 2029-08, pessimistic 2031-02

Forecast check     made 2026-06-30: expected 412k, actual 405k (-1.7 %: saving -0.2 %, market -1.5 %)
```

- **Year** view: one row per goal, as above, with a small chart: the plan's monthly path, the
  actual path, the landing range.
- **Quarter** view: the current quarter's milestone, start and expected end per goal, and the
  past quarters of the year as ✓ or the gap.
- **Month** view: this month's expected change per goal and what has happened so far; the
  monthly action.
- Goals are added, edited and imported (the `YYYY Objectives` sheet) here; the Forecast screen
  keeps a link to the Goals screen and the projected month per scenario for long-term goals.

## Schema 018

- `goals`: rebuilt (a new metric list cannot be added to the CHECK in SQLite) with columns
  `year INTEGER` (null for a long-term goal), `category_id` (for the spending and giving
  metrics), and the metrics above; rows copied, `year` from `deadline`.
- `goal_plans`: `id`, `year`, `made_on`, `from_snapshot_date`, `assumptions` (JSON),
  `reason`, `superseded_by`.
- `goal_plan_months`: `plan_id`, `goal_id`, `month` (YYYY-MM), `expected_minor`,
  `expected_saved_minor`, `expected_market_minor`.
- `forecast_runs`: `id`, `made_on`, `snapshot_date` (unique), `assumptions` (JSON),
  `months` (JSON: month, net worth, saved, market for 24 months).
- `docs/data_dictionary.md` updated.

## Delivery order

1. Forecast: planned flows, employer pension contribution, monthly audit (trust, step 1).
2. Store a `forecast_runs` row with each monthly update.
3. New metrics (`invested`, `saved`, `saving_rate`, `spending_cap`, `money_given`), schema 018.
4. Plans and milestones, status, landing; the Goals screen with the Year view.
5. Effort/market split; Quarter and Month views; the monthly action and its link to the
   checklist.
6. The forecast check, once three months of runs exist.
7. The "not explained" check, and its average as a forecast spending line.
8. Phase 6: probability per goal.

**Exit criteria:** formula tests for the spread (shape, fallback, level goals), the status at a
mid-month date, the landing, the saved/market split (adds up to the change), and the needed
monthly amount; a re-plan keeps the old plan; a goal added in June is planned from June.

## Open questions

- **When the plan is made:** on 1 January from the December balance sheet (proposed), or on a
  date you choose (for example after the January payslip, which gives the year's salary).
- **Tolerance:** 2 % of the year's target, or a fixed amount (CHF 1'000)?
- **Bonus:** the plan assumes last year's bonus. Plan with it (proposed), or plan without it and
  count it as a surplus when it comes?
- **Unvested matching shares:** count in net-worth goals at vesting only (proposed, as today),
  or at their value after withholding from the grant?
