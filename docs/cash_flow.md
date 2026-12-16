# Cash flow: three roles for every franc

Decided on 2026-12-16. Code: `engine/cash_flow_statement.py`, `services.month_inputs`,
`ui/cash_flow_view.py`.

The cash flow statement splits after-tax income into three roles, to show the trade-off
between them:

| Role | Shown as | What it is | Includes |
|---|---|---|---|
| Living | **Spending** | money consumed | fixed costs, card spending, the SCPI loan's interest and insurance |
| Safety | **Saving** | money kept in cash and savings accounts | standing orders into savings accounts, and the rest kept in cash |
| Future freedom | **Investment** | money put anywhere else | pension (employee and employer), equity plan contribution, matching shares vested, standing orders into other accounts (pillar 3a, investment accounts), investment buys less sales, the SCPI loan principal repaid |

Spending + saving + investment = after-tax income, so the statement always balances.

This differs from common usage, where "saving" means everything not spent. Here saving is
only the safety part; "saving and investment" together is what is not spent.

## The rules

- **Where the money goes decides its role.** An account of type `cash` or `savings` is
  saving; every other type (investment, brokerage, retirement, employee equity, real estate,
  other) is investment. A standing order (a fixed cost of type Saving) follows the account
  it is paid into; without one, it counts as investment. A trade counts as investment unless
  it is in a cash or savings account.
- **Saving is what remains:** cash income after the ordinary tax, the spending, and every
  outflow to investments. Buying investments with cash held from before makes a month's
  saving negative: money moving from safety to freedom.
- **Income tax is not a role.** Ordinary income tax (fixed costs of type Income tax) and the
  payslip's withholding tax come off before the income is split.
- **The loan:** interest and insurance are spending; the principal repaid is investment.
- **Interest on savings accounts** is not counted as income unless it is in an income
  category.

## The employer's money

- **The employer's pension contribution** (CHF per month, from the pension certificate, set
  on the Forecast screen) is income and investment, in each month with a payslip. It never
  passes through cash.
- **Matching shares (UBS Equity Plus)** are share-based compensation. Until they vest they
  are a **contingent asset**: not in the statement and not in net worth, shown only as a note
  under the cash flow statement and the balance sheet. At vesting they become **non-cash
  income**: the shares delivered (after the tax withheld in shares), at the latest price on
  or before the vesting day, count as income and investment in that month.
- **New awards** (matching shares and dividend equivalents granted in the month, and in the
  year to date) are shown under the statement as "Contingent (not counted)": the notional
  shares and their value at the grant-day price, less the tax usually withheld in shares
  (the measured or set withholding of the Equity plan screen), with their vesting date.

The vesting month and the bonus month show a high income and investment share; read the
year-to-date column for the trend.

## Shares of after-tax income

The statement shows each role's share of after-tax income (they add up to 100 %). Goals can
target any of them each month (docs/goals.md): `saving_rate` and `investment_rate` at least
the target, `spending_rate` at most.

## Where else it is used

- **Goals:** `saved` is the saving role and `invested` the investment role (in all, or into
  one account); the split of a net-worth goal is "saving and investment" (income - spending)
  against "market and other".
- **Forecast:** a month's saving is the change of the cash and savings accounts without
  their interest; its investment is income - spending - saving.
