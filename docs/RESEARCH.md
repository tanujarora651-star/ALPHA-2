# Research results

**No strategy passed validation.** The main paper account therefore stays in cash.

All results are in R (the amount risked per trade) after a 0.05% taker fee and 0.02% slippage on every fill, plus actual funding.
Data: Binance USD-M 5-minute bars for BTC, ETH, SOL and BNB from 2020 to 29 December 2026, each file checked against Binance's checksum.

## Method

1. The pass rules in `backend/alpha2/config.py` (`Gates`) were committed before the first backtest ran (commit a60dfb4).
2. 77 configurations were tested. For each half-year from 2022 to 2025, the configuration was chosen using earlier trades only.
3. 2026 was held out and read once. `research/holdout_ledger.json` records when, and the code refuses to read it again.
4. Entries are at the next 5-minute open. If a stop and a target fall inside the same bar, the stop is assumed to fill first.

## Strategies

| Strategy | Trades 2022-25 | Mean R | 90% range | Trades 2026 | Mean R 2026 | Status |
|---|---|---|---|---|---|---|
| choch_reversal | 446 | +0.197 | +0.056 to +0.345 | 108 | -0.126 | retired |
| lightgbm | 1585 | +0.075 | -0.003 to +0.155 | 398 | -0.131 | retired |
| bos_continuation | 716 | +0.065 | -0.052 to +0.186 | 205 | -0.104 | retired |
| donchian_breakout | 1371 | +0.059 | -0.029 to +0.147 | 163 | -0.008 | retired |
| crowd_fade | 1060 | +0.059 | +0.004 to +0.117 | 190 | -0.128 | retired |
| fvg_retest | 784 | +0.050 | -0.048 to +0.155 | 204 | -0.047 | retired |
| ts_momentum | 675 | +0.049 | -0.067 to +0.167 | 161 | +0.030 | experimental |
| kalman_trend | 332 | +0.048 | -0.109 to +0.209 | 67 | +0.087 | experimental |
| alpha_fusion | 2669 | +0.019 | -0.028 to +0.066 | 298 | -0.127 | retired |
| trend_pullback | 635 | +0.012 | -0.093 to +0.121 | 149 | +0.095 | experimental |
| funding_fade | 685 | -0.000 | -0.075 to +0.079 | 167 | -0.217 | retired |
| cvd_divergence | 66 | -0.007 | -0.188 to +0.183 | 25 | -0.067 | retired |
| oi_flush | 441 | -0.011 | -0.090 to +0.063 | 18 | -0.116 | retired |
| squeeze_breakout | 433 | -0.015 | -0.138 to +0.107 | 111 | -0.222 | retired |
| order_block | 324 | -0.045 | -0.179 to +0.090 | 88 | +0.045 | retired |
| liquidity_sweep | 1127 | -0.074 | -0.137 to -0.007 | 281 | -0.177 | retired |
| random_entry | 2437 | -0.088 | -0.155 to -0.018 | 601 | -0.283 | control |
| bollinger_reversion | 898 | -0.140 | -0.203 to -0.072 | 232 | +0.036 | retired |
| session_orb | 5463 | -0.184 | -0.223 to -0.142 | 1355 | -0.148 | retired |
| absorption | 248 | -0.214 | -0.319 to -0.104 | 86 | -0.162 | retired |
| vwap_reversion | 564 | -0.219 | -0.299 to -0.138 | 176 | -0.116 | retired |

`random_entry` is a control with no information. Before costs it averaged -0.002R in 2022-25, as it should if the simulator leaks nothing.
`choch_reversal` shows why the holdout matters: it was the best strategy on 2022-25 and lost money in 2026.

"Experimental" means positive in both periods but not statistically distinguishable from luck. These trade the challenger paper account only.

## Scalp and intraday setups (1-minute data)

**None passed.** All 12 combinations of setup and style lost money after costs, so the Signals screen answers NO TRADE. It still records each setup live, on paper, to measure it.

| Setup | Trades | Won | Before costs, R | After costs, R | 90% range | Profit factor | Net result | Worst fall | Costs it could bear | Result |
|---|---|---|---|---|---|---|---|---|---|---|
| flow_imbalance, intraday | 255 | 46% | +0.155 | -0.031 | -0.176 to +0.110 | 0.95 | -2% | -5% | 0.118% | failed |
| vwap_reclaim, intraday | 5,091 | 42% | +0.064 | -0.121 | -0.156 to -0.087 | 0.81 | -80% | -80% | 0.049% | failed |
| trend_pullback, intraday | 7,994 | 41% | +0.028 | -0.168 | -0.198 to -0.138 | 0.75 | -97% | -97% | 0.020% | failed |
| simple_momentum, intraday | 15,476 | 41% | +0.018 | -0.172 | -0.194 to -0.152 | 0.75 | -100% | -100% | 0.013% | control |
| random_entry, intraday | 7,217 | 40% | +0.002 | -0.187 | -0.224 to -0.152 | 0.73 | -97% | -97% | 0.001% | control |
| fvg_retest, intraday | 2,290 | 41% | -0.001 | -0.191 | -0.239 to -0.141 | 0.71 | -67% | -67% | -0.000% | failed |
| vwap_reclaim, scalp | 2,698 | 46% | +0.052 | -0.203 | -0.237 to -0.168 | 0.64 | -75% | -75% | 0.029% | failed |
| breakout, intraday | 4,881 | 40% | -0.006 | -0.209 | -0.245 to -0.170 | 0.71 | -93% | -93% | -0.004% | failed |
| random_entry, scalp | 6,961 | 48% | +0.035 | -0.231 | -0.266 to -0.197 | 0.62 | -98% | -98% | 0.018% | control |
| fvg_retest, scalp | 2,642 | 45% | +0.011 | -0.238 | -0.269 to -0.206 | 0.60 | -80% | -80% | 0.006% | failed |
| sweep_reclaim, intraday | 2,660 | 39% | -0.039 | -0.239 | -0.287 to -0.189 | 0.67 | -80% | -80% | -0.027% | failed |
| trend_pullback, scalp | 8,126 | 45% | +0.009 | -0.244 | -0.271 to -0.215 | 0.59 | -99% | -99% | 0.005% | failed |
| breakout, scalp | 3,056 | 46% | +0.018 | -0.252 | -0.288 to -0.217 | 0.59 | -86% | -86% | 0.009% | failed |
| simple_momentum, scalp | 16,240 | 47% | +0.012 | -0.255 | -0.276 to -0.234 | 0.59 | -100% | -100% | 0.007% | control |
| sweep_reclaim, scalp | 1,635 | 47% | -0.019 | -0.276 | -0.328 to -0.228 | 0.55 | -68% | -68% | -0.011% | failed |
| flow_imbalance, scalp | 44 | 45% | -0.160 | -0.404 | -0.661 to -0.162 | 0.38 | -4% | -4% | -0.092% | failed |

Net result and worst fall assume 0.25% risked per trade. A real round trip costs about 0.14%.

- **Order.** Rules, exits, costs and pass marks are in `backend/alpha2/signals/model.py`, committed (02c6a1e) before the first backtest. Its hash is stored in `research/signals.json`, stamped on every live record and checked by a test.
- **Data.** Binance USD-M futures 1-minute bars and funding, 2021 to 2025, checksum-verified. 3m to 4h candles are built from real minutes, and a candle missing any minute is dropped.
- **Selection.** Each half-year of 2022 to 2025 used only the setting that was best on trades already closed. 60 new settings plus the 77 older ones count in the correction for luck.
- **2026 was not used.** It was opened once for the older strategies, so it is no longer unseen.
- **Fills.** Entry at the first minute that opens inside the zone, otherwise missed. Stop first if stop and target share a minute. A target needs a trade beyond it. All fills pay taker fee and slippage. Entering a minute later was also tested.
- **Controls.** Random entries earned +0.002R (intraday) and +0.035R (scalp) before costs. Flow imbalance (intraday) came closest to break-even, but on 255 trades, nearly all before 2024. The best setup with thousands of trades, VWAP reclaim (intraday), earned +0.064R before costs, about a third of what costs took.
- **Setups with tight stops are skipped** when costs exceed 35% of the risk. Without that filter the scalps lose about 1R per trade.

Weak points: slippage is an assumption, not measured from order books. Order book, spread and open interest were not tested on history; they are shown as background only. Stops are assumed to fill at their price unless a minute opens beyond them. The four markets move together, so ranges come from resampling whole weeks. The last 24 hours shown on a first start are worked out afterwards and never count.

**What would change the answer:** a setup must pass every history test, then 100 finished live paper trades on at least 20 different days with the low end of the range above zero. Live evidence has only just started and proves nothing yet.

## Known weaknesses of this research

- The deflated Sharpe test is very strict here, because the many strategies that lose to costs widen the spread it corrects for. With the narrower spread expected from pure chance, the best strategy would score about 0.45 against the required 0.95, so the verdict does not change.
- The correlation measure used to weight the analyst engines had a bias that was found and fixed during development, before the holdout was opened. The `alpha_fusion` portfolio was also added at that point.
- Funding for December 2026 was not yet published, so holdout trades in that month carry no funding cost.
- Slippage is a fixed assumption, not measured from historical order books.
- The four markets move together, so the trade counts overstate how much independent evidence there is.

## Forecast ranges

Fitted on data up to 2024, tested on 2025 and 2026.

| Horizon | 80% range held | 90% range held | Direction skill |
|---|---|---|---|
| 5 min | 79.6% | 89.5% | +0.03% |
| 15 min | 79.7% | 89.7% | +0.07% |
| 30 min | 79.4% | 89.7% | +0.07% |
| 1 h | 79.5% | 89.7% | +0.06% |
| 4 h | 78.9% | 89.6% | +0.01% |
| 12 h | 78.9% | 89.6% | -0.11% |
| 24 h | 79.6% | 90.0% | -0.25% |

The ranges are reliable. The direction forecast is not useful. The 1-minute horizon is not built, because the base data is 5-minute bars.

## Reproduce

```
cd backend
python -m alpha2.signals.research fetch ../data/m1
python -m alpha2.signals.research run ../data/m1 ../research/signals.json
pip install -r requirements-research.txt
python -m alpha2.archive ../data BTCUSDT ETHUSDT SOLUSDT BNBUSDT
python -m alpha2.research ../data/parquet /tmp/research dev
python -m alpha2.oracle ../data/parquet /tmp/research
```
