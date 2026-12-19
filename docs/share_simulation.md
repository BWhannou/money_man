# UBS share price simulation

The **Share price simulation** section of the Equity plan screen, added on 2026-12-19, below the vesting calendar. It is a model, not a forecast, and not advice: it shows how far the price could move, and what that means for the plan cycles not vested yet.

Code:
- `engine/share_simulation.py`: the formulas, with no database.
- `services/share_simulation.py`: the inputs, read from the database.
- `ui/share_simulation_view.py`: the section itself.
- Tests: `tests/test_share_simulation.py`.

## The model: geometric Brownian motion

Black-Scholes prices options on a share whose price follows a *geometric Brownian motion*: a constant drift plus random shocks whose size is set by the volatility. The section uses that same model, in two ways:

- **To simulate the price**, with the expected return you choose. This is the "real-world" view.
- **To price an option**, with the risk-free rate. This is the "risk-neutral" view, the one Black-Scholes uses.

The price after $T$ years is

$$S_T = S_0 \, \exp\!\Big(\big(\mu - q - \tfrac{\sigma^2}{2}\big)T + \sigma\sqrt{T}\,Z\Big), \qquad Z \sim N(0,1)$$

where $\mu$ is the expected total return (price plus dividends) and $q$ the dividend yield: dividends leave the share, so its price grows at $\mu - q$. So $\ln(S_T/S_0)$ is normal, with mean $(\mu - q - \sigma^2/2)T$ and standard deviation $\sigma\sqrt T$. The uncertainty grows with $\sqrt T$, not with $T$.

## Glossary: from the screen to the formulas

| On the screen | Symbol | Black-Scholes / option name | Formula | Code |
|---|---|---|---|---|
| Share price | $S_0$ | spot price | the latest price on the Equity plan screen | `EquitySummary.price` |
| Horizon, vests in | $T$ | time to expiry (years) | days to the vesting date / 365.25 | `CycleRisk.years` |
| Volatility | $\sigma$ | volatility (historical, not implied) | $\text{stdev}\big(\ln\frac{P_i}{P_{i-1}}\big)\times\sqrt{12}$ on monthly prices | `yearly_volatility` |
| Expected return (with dividends) | $\mu$ | total-return drift under the real-world measure | your choice, see below | — |
| Dividends | $q$ | continuous dividend yield (Merton) | over the last 12 months, $\ln\frac{TR_t}{TR_{t-12}} - \ln\frac{P_t}{P_{t-12}}$: total return minus price | `dividend_yield`, `measured_dividend` |
| Risk-free rate | $r$ | risk-free rate (drift under the risk-neutral measure) | setting `share_simulation.risk_free`, by default 0.5 % | `risk_free` |
| 5 %, 25 %, median, 75 %, 95 % lines | $S_T(q)$ | quantiles of the lognormal distribution | $S_0\,e^{(\mu-q-\sigma^2/2)T + \sigma\sqrt T\,z_q}$, with $z_{5\%} = -1.645$, $z_{25\%} = -0.674$ and $z_{50\%} = 0$ | `price_at` |
| Median in N years | $S_T(50\%)$ | median of the lognormal | $S_0\,e^{(\mu-q-\sigma^2/2)T}$, below the mean $S_0\,e^{(\mu-q) T}$ | `price_at(…, 0.5)` |
| Chance below today | $P(S_T < S_0)$ | $N(-d_2)$ at strike $K = S_0$, with $\mu$ in place of $r$ | $\Phi\!\Big(\frac{-(\mu-q-\sigma^2/2)T}{\sigma\sqrt T}\Big)$ | `chance_below` |
| Bought at | $\bar P$ | — | cycle cost / shares bought | `CycleRisk.average_price` |
| Shares at vesting | $n'$ | number of contracts | $n + m(1-t)$: bought, plus the matches kept after the withholding $t$ | `CycleRisk.shares` |
| Break-even | $K = S_{\text{be}}$ | **strike** | $\dfrac{\text{cost}}{n + m(1-t)}$ | `break_even` |
| Chance of a loss at vesting | $P(S_T < K)$ | $N(-d_2)$: the probability a put ends in the money, with $\mu$ in place of $r$ | $\Phi\!\Big(\frac{\ln(K/S_0) - (\mu-q-\sigma^2/2)T}{\sigma\sqrt T}\Big)$ | `chance_below` |
| Put (insurance) | $n' \times P$ | **European put**, Black-Scholes value | $P = K e^{-rT} N(-d_2) - S_0 e^{-qT} N(-d_1)$ | `put_value` |

The terms of Black-Scholes:

$$d_1 = \frac{\ln(S_0/K) + (r - q + \sigma^2/2)\,T}{\sigma\sqrt T}, \qquad d_2 = d_1 - \sigma\sqrt T$$

where $N$ (written $\Phi$ above) is the cumulative standard normal distribution. With dividends, the share is in effect replaced by its forward price $F = S_0 e^{(r-q)T}$, the price the market expects at expiry once the dividends are paid out. This is Merton's extension of Black-Scholes; with $q = 0$ it is Black-Scholes itself.

The dividend yield needs the "UBSG price" series (Yahoo `UBSG.SW`, column `Close`), fetched with the other series by **Update the price history** in the UBS risk section. Until then the section counts $q = 0$ and says so.

## Break-even: why it is a strike

A cycle buys $n$ shares for a cost $C$ and earns $m$ matching shares, 1 for 3 bought plus the dividend equivalents. At vesting, the plan withholds a share $t$ of the matches. It was 36 % on the two cycles already vested, measured as $1 - \text{delivered}/\text{due}$. On the vesting day the cycle is worth

$$V_T = \big(n + m(1-t)\big)\,S_T = n'\,S_T$$

It loses money exactly when $V_T < C$, that is when $S_T < C/n' = K$. So the loss on the cycle is

$$\max(C - V_T,\,0) = n' \times \max(K - S_T,\,0)$$

That is the payoff of $n'$ European puts at strike $K$, expiring on the vesting day. This is why "chance of a loss at vesting" and the put use the same $K$.

## Put (insurance)

A put is the right to sell a share at the strike price $K$ on the expiry date. If you held a put on each of the $n'$ shares at your break-even price, any loss on the cycle would be paid back exactly by the puts:

- **Price above the break-even:** the puts expire worthless, and the cycle is in profit.
- **Price below the break-even:** each put pays $K - S_T$, which brings the cycle back to what you paid.

The **Put (insurance)** column is the Black-Scholes price of those puts today. It's what it would cost now to make sure the cycle can't lose money, a francs value for the risk the "chance of a loss" only gives as a probability.

- **Nothing is bought:** the column is a measure of the risk.
- **These options may not exist:** a put on exactly these dates and strikes would have to be found on the market, at a market price set by the *implied* volatility, not the historical one used here.
- **Hedging may be restricted:** employee plans often limit hedging of plan shares. See the plan rules.

Why the probability uses $\mu$ while the put uses $r$: an option's price does not depend on the expected return. It is set by the cost of reproducing the option with the share and cash, which makes the share drift at $r$ in the formula. The probability that you will actually lose depends on what you expect the share to do, so it uses $\mu$.

## Expected return: the uncertain input

The volatility can be measured fairly well from the history. The expected return can't: with $\sigma \approx 28\,\%$, five years of history pin down the average return only to within about $\pm\sigma/\sqrt{5} \approx \pm 12\,\%$ a year. The section offers:

- **The risk-free rate,** the default: no reward assumed for the risk.
- **The past return** over 5 or 10 years, or since 1995. It is computed as the yearly log return plus $\sigma^2/2$, which converts the log return into the drift $\mu$.
- **Your own value,** for example the risk-free rate plus an equity risk premium. That premium is an assumption.

## Reliability: the backtest

The model is replayed at every month of the history, using only the data known then:
- the volatility, measured over the chosen window;
- the past return, if that's the choice.

Each starting month gets a score $u = \Phi\big((\ln\frac{S_{t+h}}{S_t} - (\mu - \sigma^2/2)h)/(\sigma\sqrt h)\big)$: where the actual outcome fell among the model's percentiles. If the model were right, $u$ would be uniform, so about 5 % of the outcomes would fall below the 5 % line, 50 % between 25 % and 75 %, and 90 % between 5 % and 95 %. The section shows these shares next to what the model announced, with the selected volatility, expected return and horizon (`backtest`).

On UBS since 1995 (5-year volatility, risk-free drift), seen on 2026-12-19:

| | Model | 1 year | 3 years |
|---|---|---|---|
| Below the 5 % line | 5 % | 6 % | 11 % |
| Between 5 % and 95 % | 90 % | 90 % | 76 % |
| Above the 95 % line | 5 % | 5 % | 12 % |

- **At 1 year the bands held.**
- **At 3 years, real moves were twice as frequent at both extremes,** the 2008 crash and the recoveries. So a 3-year chance of a loss should be read as a lower bound.
- **The starting months overlap:** a 3-year horizon has only about 8 independent periods, so the figures are rough.

## Checked against the market (2026-12-18)

UBS options trade on Eurex (product UBSN, CHF, 100 shares a contract, expiries up to 5 years). On 18.12.2026, with UBS at 37.23:

| Listed put | Settlement (bid / ask) | Model, no dividend, 27.7 % | Implied volatility | Forward from the prices of matching calls and puts |
|---|---|---|---|---|
| Strike 32, 15.06.2029 | 4.56 (4.12 / 4.81) | 3.55 | 29.2 % | 35.29, about −2.1 % a year |
| Strike 24, 16.06.2028 | 1.02 (0.85 / 1.07) | 0.44 | 34.5 % | 36.59, about −1.2 % a year |

The market charged more than the model for two reasons:
- **Dividends:** the forward is below the spot price. The model now accounts for this with $q$.
- **The volatility skew:** the further below today's price a strike is, the higher the volatility the market uses to price it. This is the price of crash risk, the same thin tail the backtest found.

The market's $N(-d_2)$ is a risk-neutral probability: it includes the premium paid for insurance, so it's not the market's forecast of a loss.

## At market prices

The **Fetch option prices** button fetches the listed UBS options expiring just after each vesting date and keeps them as the last fetch, in the setting `share_simulation.options`. Code: `data/option_prices.py`, `market_view` in the service, and `market_risk` in the engine.

- **Eurex first:** product UBSN, in CHF, the daily settlement price of every strike. The data comes from the JSON address that eurex.com's own product page loads (`/api/v1/overallstatistics/55894`). It is not a published API, so it can change without notice.
- **Yahoo if Eurex fails:** the New York listing `UBS`, in USD, the middle of bid and ask where both are quoted. Strikes and prices are converted to CHF at the ratio of the two closing prices. The volatility is converted to CHF with $\sigma_{USD}^2 = \sigma_{CHF}^2 + \sigma_{FX}^2 + 2\rho\,\sigma_{CHF}\sigma_{FX}$, using the USD/CHF volatility and its correlation with UBS measured over 5 years (`chf_volatility`). The dividend is the measured one, because a USD forward contains US interest rates. Yahoo's expiries are sparse and stop earlier.
- **Only the product code and the dates are sent.**

For each cycle, with the chain whose expiry is the first after its vesting date:

| Column | Formula |
|---|---|
| Implied vol | the $\sigma$ at which Black 76 gives the listed put's price, per listed strike (`implied_volatility`), interpolated linearly at the break-even (`volatility_at`) |
| Dividend | $q = r - \ln(F/S_0)/T$, with the forward $F$ from put-call parity $C - P = (F - K)e^{-rT}$: the median over the three strikes closest to the spot (`implied_forward`) |
| Put, market | Black 76: $e^{-rT}\big(K N(-d_2) - F N(-d_1)\big)$ on the forward at the vesting date $F_v = S_0 e^{(r-q)T_v}$, at the break-even and the implied volatility, times the shares at vesting |
| Loss chance (model) | the model's chance of a loss at vesting, as in the cycles table: the historical volatility and the expected return chosen; with the risk-free rate it is the model's risk-neutral chance, directly comparable to the next column |
| Loss chance (market) | $N(-d_2)$ with those inputs: risk-neutral, including the insurance premium |
| Listed put, cost in contracts | the listed strike nearest the break-even and its price, for $\lceil n'/100 \rceil$ contracts of 100 shares |

The gap between "Put, model" and "Put, market" is the volatility the market uses beyond the historical one. It is largest for strikes far below the price (the skew). On 18.12.2026 the gap was small for the 2026 cycle (786 against 806 CHF) and about double for the 2025 cycle (186 against 344 CHF).

## What the model leaves out

- **Jumps and crises:** the model's tails are thinner than reality's; see the backtest.
- **Volatility changes over time:** it was 44 % in 2007–2012. The model uses one figure, the historical volatility, not the implied volatility of the market, which is higher for low strikes (the skew).
- **The dividends paid on the shares bought, and the dividend equivalents still to come on the matches:** the price model accounts for the dividends leaving the share, but the break-even does not count the cash you receive. Counting it would lower the break-even a little, so the chance of a loss is slightly pessimistic.
- **The backtest runs on the total-return series,** dividends reinvested, so it needs no dividend correction.
- **Leaving UBS before vesting:** the matches are lost, and the break-even becomes the full purchase price.
- **The cycle still buying,** the 2026 one until early 2027: its average price, and so its strike, will move.
