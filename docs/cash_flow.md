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

Income (after tax, with the employer's money) = spending + saving + investment, so the
statement always balances; its last line checks it. The three are shown the same way, as
positive amounts (decided 2026-12-18): a negative one went backwards, e.g. investment in a
month when more was sold than bought, or saving when cash held from before was invested.

This differs from common usage, where "saving" means everything not spent. Here saving is
only the safety part; "saving and investment" together is what is not spent.

## The rules

- **Where the money goes decides its role.** An account of type `cash` or `savings` is
  saving; every other type (investment, brokerage, retirement, employee equity, real estate,
  private equity, other) is investment. Unlisted shares have no bank list and no trades: the
  transfers recorded into a private equity account, less those out, are what was invested. A standing order (a fixed cost of type Saving) follows the account
  it is paid into; without one, it counts as investment. A trade counts as investment unless
  it is in a cash or savings account. Where a UBS transaction list covers
  the day, the list decides; but a trade recorded in the app in the list's last 5 days, on a day
  the list has no trade, still counts: it was not booked yet when the list was downloaded.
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

The screen opens on each role's share of after-tax income (they add up to 100 %): one bar
for the year to date, and the month's shares under it. Goals can
target any of them each month (docs/goals.md): `saving_rate` and `investment_rate` at least
the target, `spending_rate` at most.

## Where else it is used

- **Goals:** `saved` is the saving role and `invested` the investment role (in all, or into
  one account); the split of a net-worth goal is "saving and investment" (income - spending)
  against "market and other".
- **Forecast:** a month's saving is the change of the cash and savings accounts without
  their interest; its investment is income - spending - saving.

## Check against the balance sheets ("not explained")

Saving is a remainder, so anything the app does not see lands in it. Under the shares, the
screen compares the statement's saving with what the balance sheets show was kept: the
cash and savings accounts less the credit cards (a card purchase is spending before the
bill is paid), between two balance sheets:

- the month: the latest balance sheet of the month before and the latest of the month
  (none when either is missing);
- the year to date: the latest balance sheet before 1 January and the latest of the month.

Not explained = the statement's saving - the change on the balance sheets.

- **Above 0:** money left cash and savings without being recorded: a transfer to an
  investment account not entered as a trade or a standing order, or spending the app does
  not see (another card, a current account, cash).
- **Below 0:** money came in without being recorded.

The balance sheets are taken mid-month and the statement runs by calendar month, so one
month is off by a few days of flows; read the year. A note warns when the year's gap is
above 5 % of after-tax income: the split between saving and investment is then not
reliable until the missing transfers are recorded. Code: `services.saving_check`.

On 2026-12-16 the year to November showed about CHF 29,300 not explained: no trade was
recorded in 2026, so the transfers to the investment accounts stayed in saving.

The goals spec planned to add the 12-month average of the gap to the forecast as
spending. Not done: the gap is mostly unrecorded transfers, not spending.

## Trips and one-offs (Revolut, Wise)

No Revolut statement is imported. The trips are what is missing between two balance sheets
(decided 2026-12-22):

`change of Boursorama and Revolut = sent to Wise + Revolut top-ups + SCPI distributions -
(loan + trips + back to UBS)`

- **One figure a month:** a period between two balance sheets counts in the month it ends
  in. A month without a balance sheet has none; the next period covers both.
- **Accounts:** the one paying the SCPI loan (Cash projection) and those named Revolut or
  Boursorama. A balance sheet where one of them was only carried over is skipped.
- **Sources:** top-ups from the card statements (set aside at import, whichever card), Wise (by its
  name or its payment reference, learned from the payments that name it: the bank may show your
  own name instead) and the money back from the UBS cash
  account statement, both needed up to the balance sheet, the loan from its
  schedule, the distributions as recorded.
- **Other money in:** a transfer from an investment (such as a crowdfunding repayment) must
  be recorded on Transfers, otherwise it lowers the trips.
- **A statement missing or too old** does not hide the figure: what it lacks counts as 0, and
  the screen warns, naming the file (decided 2026-12-22). Importing it corrects the month.
- **A negative month** is possible: the balances are typed by hand and some money arrives
  unseen. It is kept, so that the year adds up. Code: `services/trips.py`.

## Known limits (reviewed 2026-12-16)

- **Accounts for planned purchases** ("Investment for Clothes", Travel, Honeymoon and the
  like) count as investment because of their type, though their money is meant to be
  spent; the purchase later shows as spending. Kept on purpose.
- **A month without its payslip** has its costs without its income. The screen marks it
  "(incomplete)": its column is greyed, without shares or check, and the year column stops
  at the last month with a payslip ("Jan to Nov 2026").
- **The employer's pension contribution** is one amount from one pension certificate: a
  raise or a new contribution rate needs the setting updated (Forecast screen).
- **Exchange rates and prices:** the SCPI loan's interest and principal use the latest
  EUR/CHF rate, not the rate of the payment day; a vesting is valued at the latest stored
  share price on or before the vesting day, which may be some weeks old.
- **Tax is outside the three shares:** "spending 40 %" is of after-tax income; the income
  tax is not in it.
