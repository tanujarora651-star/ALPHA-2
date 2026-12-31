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
pip install -r requirements-research.txt
python -m alpha2.archive ../data BTCUSDT ETHUSDT SOLUSDT BNBUSDT
python -m alpha2.research ../data/parquet /tmp/research dev
python -m alpha2.oracle ../data/parquet /tmp/research
```
