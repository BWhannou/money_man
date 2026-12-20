# Pillar 3a: units grown monthly, checked yearly

Added on 2026-12-20. The "Pillar 3a (UBS)" account is two accounts at UBS. The app keeps them as hidden sub-accounts, known by the last 4 digits of their account numbers:

| Sub-account | Holds | Receives |
|---|---|---|
| 4351 | Vitainvest Passive 100 Sustainable Q | the standing order "pillar3 UBS", 400 CHF a month |
| 8395 | Vitainvest World 100 Sustainable U | nothing since November 2025, except its yearly distribution |

The screens show the account as one, with one line per fund. A fund's units are the sum of its sub-accounts; the same fund can be in both.

Code:
- `engine/sub_accounts.py`: the calculations.
- `data/sub_account_store.py`: the sub-accounts, in table `sub_account_units` (schema 027).
- `data/pillar3a_import.py`: the PDF reader.
- `services/sub_accounts.py`: the increments and the check.
- `ui/pillar3a_dialog.py`: the check's dialog.
- Tests: `tests/test_pillar3a.py`.

## Each month

UBS credits the standing order at the end of month M and buys on the first business day of M+1. When the app starts, for each month since the last one counted:
- **units** = the payment × the fund's share in the account's rule (100 % Passive 100 Q) ÷ the fund's price on the 1st of M+1, or the latest price before it; to 3 decimals, as UBS counts them;
- they're added to the sub-account receiving the standing order and to the account's position, with the payment added to its cost;
- **no trade is recorded**: the fixed cost already records the money put in.

A month without a price waits until the prices are fetched. The estimate leaves out the quarterly administration fee (paid by selling a few hundredths of a unit), the yearly distribution (reinvested) and the few centimes UBS keeps in cash; the yearly check corrects them.

## Each December: the check

In UBS e-banking, each 3a account's "Account transactions", saved as PDF, in `Net Worth Data/Investments/pillar 3a` (its note says how). Then Investments, **Check the 3a (PDF)**, with both lists. For each sub-account and fund:

| Figure | What it is |
|---|---|
| checked | the units confirmed at the last check |
| + list | units bought + reinvested − sold in the list since that check |
| = implied | what the list implies now |
| app | the app's units: the last check's + the monthly estimates |
| gap | implied − app |

The purchases are also compared month by month, estimated against bought, for the receiving sub-account. Also shown since the last check: the money paid in, the fees and the distributions.

A fund in a list that the app doesn't have is flagged. A change of share class (key4 to Q in October 2026) isn't in the lists: the units then come from e-banking. You confirm or correct each fund's units and each sub-account's cash (the list's "Current balance"). Saving:
- makes a backup;
- sets the sub-accounts and the account's positions to the confirmed units;
- restarts the monthly increments after the list's month.

The first check, on 20.12.2026, took the app's units as the starting point: 218.458 World 100 U (8395), 34.64 Passive 100 Q (4351), cash 4.29 and 2.19. The checklist asks for the next one in December 2027.

## The Overview's year-on-year check

The same lists also check the Overview's split of net worth into new money and market. Saving the check records, over the lists' period (1 January two years back to the day they're printed), the 3a's money in and its market items, replacing those already there:
- **money in:** the payments ("entrée de paiement") and the transfers into the 3a ("solde reporté", "transfert 3a");
- **market:** the distributions and the interest. The fees stay in market, as a cost.

The Overview then counts the 3a as checked by "transaction list" instead of by the standing orders. For the windows ending in December 2025 and 2026, that was 5'434.15 instead of 4'843 and 4'400 instead of 4'805: the payments at year ends (556 on 31.12.2024, none in December 2025) differ from the standing order. The yearly UBS transaction-list step of the checklist leaves the 3a to its own step.

## Limits

- Only the last 4 digits of the account numbers are kept, not names or addresses.
- What you can change, and what follows:
  - **the fixed cost's amount:** counted from its next payment;
  - **the allocation rule:** used from the next 1st of the month. The new money is still counted in the sub-account receiving the standing order;
  - **a fund bought by hand** on Investments: its units stay. The increments add to the fund rather than recomputing it from the sub-accounts, and the December check shows the purchase in the list and puts it in its sub-account.
- A manual edit or a positions import changes the account's units but not the sub-accounts. The December check shows the difference and sets both.
- If the standing order ever went into both sub-accounts, each payment would need its own sub-account (a field of the fixed cost, to add then).
