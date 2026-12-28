# Monthly Routine

How to keep the balance sheet up to date in the app. The app is where the figures live; the
workbook is no longer used (its history was imported once). Files to import are kept in the
"Net Worth Data" folder, in a folder per screen (its README.txt lists them with examples);
each file picker opens in its own folder.

## Rules

- **One date per month.** A month has one snapshot. The Monthly update form and the equity
  export use the snapshot already in the month; the "Set the balance" buttons (Investments,
  Equity plan) use today: the month's snapshot then moves to today, its balances kept, after
  a backup.
- **Prices only come from Yahoo Finance.** Investments, the UBS share and the EUR/CHF rate are
  fetched; there is no manual price entry. Only ticker symbols are sent to Yahoo.
- **Every buy and sale of an investment is recorded in the app**, on the day it happens:
  Investments screen, Buy or Sell on the position. Enter the CHF cost of a buy (fees
  included) or the CHF proceeds of a sale (after fees), and the account that paid or
  received the money. This is what splits an investment account's change into money put in
  or taken out, and value change (see below). Do not record the same money again as a
  transfer: the trade records its own transfer.

## Each month

The **This month** screen follows these steps. For each one it shows what the app sees
(Done, To do, Not due yet), or a box to tick when the app cannot see it (transfers, fixed
costs, the review), and a button to the screen where it is done. Ticks are kept per month.
The app sees: the portal export imported this month; every price fetched since the month
began; every account of the month's balance sheet updated; the month's payslip (Not due yet
before the usual payday); an SCPI distribution three months after the last; the card
statement up to the end of the previous month, and both UBS statements up to the balance
sheet (for the trips); a buy recorded, or the cash projection's
transfer or top-up.

1. **UBS shares.** Download `PortfolioDetails.csv` from the UBS equity portal; on Equity plan,
   "Import portal export". The import fetches the UBS share price from Yahoo and sets the
   UBS shares balance (shares held x that price).
2. **Investment prices.** On Investments, "Fetch prices (Yahoo)"; check the names and the
   changes in the preview, then save. Money put into a key4 pot (when the current account
   is above the ceiling): "Invest by the rule" in the pot's tab (Buy on each ETF for House). **In December**, export each UBS
   portfolio's positions and "Import UBS export": it sets the units the purchases only
   estimate (required once a calendar year).
3. **Real estate.** On Real estate, update the SCPI withdrawal value under "Edit holding" if
   it changed. The EUR/CHF rate comes with the price fetch; the loan follows its schedule.
4. **Monthly update.** On Balance sheet, "Monthly update": type each bank, card and pension
   balance; check the pre-filled lines (investments at their prices, SCPI, loan, UBS shares);
   save. An empty field keeps the previous value, marked "not updated". Saving also stores
   the forecast made from this balance sheet (Forecast screen, "Forecast runs kept"), to be
   compared later with what happens. The forecast uses the payslips, fixed costs and planned
   payments known at that moment.
   On the Balance sheet, the pre-filled accounts carry a blue "computed" badge (hover it for
   how), and the progress line counts only the accounts typed by hand. A computed value is
   never saved on its own: when today's value differs, the line shows it, and the next
   Monthly update saves it once confirmed.
5. **Other money moved between your own accounts** (e.g. savings to current account, a card
   repayment): record it on Transfers. Otherwise the Flows screen counts it as saving or
   spending.
6. **Payslip.** On Cash flow, "Import payslips" with the month's payslip PDF.
7. **SCPI income.** When a distribution arrives (quarterly), on Cash flow, ⋮ "Add SCPI income":
   the date and the amount in EUR. It is converted at the month's EUR/CHF close from Yahoo,
   or at a rate you type.
8. **SC card statement** (the discretionary spending): import it on Transactions. Each
   purchase is sorted into a category by the card's merchant type (once, "Set up the default
   categories": Groceries, Restaurants and bars, Shopping, Travel, Transport, Moto and car,
   Health, Leisure and hobbies, Digital and subscriptions, Other); a new merchant type is
   learned at import. Correct a transaction's category on Transactions if needed. Money into the card (repayments) is marked "not income or spending" at
   import; a credit that a rule puts in an expense category (a refund) still lowers spending.
   For the trips (docs/cash_flow.md), import two more files on Transactions, downloaded a few
   days after the balance sheet so that both reach its date: the **UBS card statement** (the
   Revolut top-ups) and the **UBS cash account statement** (CSV, or PDF: Wise, the money back from
   Revolut). A date is reached when the file has a purchase on or after it.
9. **Fixed costs.** Only when one changes: on Cash flow, under "Fixed costs", add a new one,
   give one a new amount from a month, or end it (its ⋮ menu). Each is entered once with how often it is
   paid (monthly, quarterly, yearly). Spending has a category: Housing (rent, charges,
   electricity, Serafe), Health insurance, Moto insurance, Other insurance (household,
   liability), Telecom, Subscriptions, Transport. Income-tax instalments of ordinary
   taxation have the type "Income tax", pillar 3a payments the type "Saving". Costs paid by
   card are already in the card statement: do not add them here.
   Give each its day of the month (the cash projection uses it), and enter the standing
   orders from the UBS cash account to the savings pots and pillar 3a as type "Saving".
10. **Check** the Cash flow screen's statement and the Overview.
11. **Cash projection.** After the balance-sheet update: on payday, make the planned
   transfer to investments (the excess over the ceiling, 1.1 x one month of outflows, at
   the month's low point), or top up before the date shown. Record the buy on Investments. Add known planned payments when they are known: the final tax bill, or a plan of
   instalments (the pilot licence), marked estimated until the amounts are final.
12. **Goals.** Look at where each goal stands against its plan and what this month needs
   (Goals screen; the invested goal's monthly need is also in the checklist's cash step).
   In December, enter next year's goals and "Make the plan" before 1 January. Once a year,
   review the forecast's assumptions and allocation weights.

## The cash flow statement (Cash flow screen)

Four inputs: the payslips, the SCPI distributions, the SC card's statements (discretionary
spending) and the fixed costs (by category, plus income tax and pillar 3a). The SCPI loan comes
from its schedule and investment buys and sales from the recorded trades. For the chosen
month and for the year to date:

- **Income**: gross salary, less social charges, withholding tax, the pension contribution
  and the equity-plan contribution (both saved), = net pay; plus SCPI distributions and other
  income (transactions in an income category) = cash income. Money into the credit card is
  ignored; other money in without a category is not counted and is reported under the
  statement. Less the income tax of ordinary taxation (fixed costs of type "Income tax")
  = cash income after tax.
- **Spending**: the fixed costs due that month by category, the card's transactions by
  category (largest first), plus the SCPI loan's interest and insurance (from its schedule,
  at the latest EUR/CHF rate).
- **After-tax income** = cash income after tax + the pension and equity plan deducted from
  pay + the employer's pension contribution + matching shares vested.
- **Saving** (safety): standing orders into savings accounts and the rest kept in cash.
- **Investment** (future freedom): pension (employee and employer), equity plan, matching
  shares vested, pillar 3a and other standing orders into investment accounts, investment
  buys less sales (recorded trades), SCPI loan principal repaid.
- **Shares of after-tax income**: spending, saving and investment, adding up to 100 %
  (docs/cash_flow.md). A note gives the unvested matching shares: contingent, not counted
  until they vest.

A month without its payslip yet is marked "(incomplete)": its column is greyed, and the year
column stops at the last month with a payslip. A year missing payslips is reported under
the statement.

## Investment accounts: money in and out versus value change

The quarterly change of an investment account's balance mixes two things: money put in or
taken out, and the change in value of what is held. The workbook did not record the first,
so the quarters before trades were recorded in the app cannot be split.

From the day trades are recorded (the setting `investments.trades_tracked_from`, set when the
app was updated: 15 December 2026), the Investments screen splits each quarter that starts
on or after that day:

- **Bought** and **Sold**: the cash of the trades in the quarter;
- **Value change** = end balance - start balance - bought + sold;
- **Return**: the value change over the starting balance plus each trade weighted by the
  share of the quarter it was invested (Modified Dietz);
- a **Since** row covers the whole period since tracking started.

The split uses the balance-sheet balances, so set the investment account's balance after
each trade, or at least at each monthly update. A trade entered by mistake is reversed with
Undo in the Trades list: units, cost basis and its transfer are restored.

Not covered yet: dividends paid out in cash by distributing funds (they are value change
that leaves the account) and fees charged outside a trade.
