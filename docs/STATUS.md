# Status

Version 0.1.0, 31 December 2026. This is a first working slice of the full directive, not the whole of it.

## Built and tested

| Area | Tested how |
|---|---|
| Historical data with checksums | 7 years for four markets downloaded and audited; tampered-file test |
| No look-ahead | Every feature, regime, score and signal recomputed with the future removed, on 15m, 1h and 4h |
| 19 strategy families and a fusion portfolio | Walk-forward 2022-25 and a one-time 2026 holdout |
| Regimes, six scored analyst engines, forecasts | Causality tests; measured against later returns |
| Risk engine | 5,000 random cases, each limit on its own, small accounts, invalid inputs |
| Adversarial review | Each main objection tested for its verdict |
| Orders and protection | Lost replies, partial fills, rejected stops, duplicate signals, orphan positions, restart |
| Paper trading equals backtest | Same signals through both, within 0.02R |
| Live prices | Ran on Binance public spot data with a Coinbase cross-check, including two forced kills |
| Emergency stop, pause, limits | Automated tests, and clicked in a real browser against the live bot |
| App | 13 screens at phone and desktop size |
| Scalp and intraday signals | No look-ahead on 1m, 3m, 5m and 15m; the live desk matches the backtest trade for trade; faults, restarts and duplicates; used in a browser at iPhone and desktop size on live spot prices |
| Docker image and Windows start script | Started on GitHub's machines, where the bot reached live prices |
| Automated test suite | 131 tests, also run on GitHub for every push |

## Built but not proven

- **Binance futures live feed.** It started and read closes on the owner's Windows PC on 31 December 2026. It has not yet run for days, and Binance refuses the build server's location (error 451).
- **Long live paper trading.** The live feed has run for minutes, not weeks. Six weeks of recorded futures data (15 November to 29 December 2026) were played through the full bot in two parts. The main account made no trades. The challenger closed 9, too few to judge. Six of them also exist in the backtest and match it within 0.01R. In the other three, the backtest was already holding a trade that the bot had rejected or not seen.
- **Installing on a real iPhone or Android phone.** Checked only at phone size in desktop Chrome.

- **Scalp and intraday setups.** All lost money in the history test. Live paper recording works but has only just started. The desk has run on Binance spot prices, not yet on the futures feed.

## Not built

- Real-money trading, exchange keys and the two live modes. By design, until a strategy passes.
- Trailing-stop and conditional order types beyond market, stop and take-profit. Trailing is done by moving the stop.
- News, on-chain, ETF flow, options and paid data providers.
- Macro data beyond the Federal Reserve's meeting calendar.
- Claude, OpenAI, Gemini or Grok integration.
- Scanning more than four markets, and gold.
- Automatic retraining, challenger promotion and strategy-decay alerts. Trades and forecasts are recorded, and forecast accuracy is scored.
- Quantum Lab. Of the experimental ideas, only a Kalman filter and gradient-boosted trees were tested against simpler models.
- Neural networks, XGBoost, hidden Markov models, pairs trading, and funding or basis arbitrage.
- Alerts to a closed app, and backups stored away from the server.
- A public web address.

## Differences from the directive

- SQLite instead of PostgreSQL, TimescaleDB and Redis. One process and four markets do not need them, and it runs on Windows without setup.
- The name is ALPHA 2, as requested, instead of ALPHA TERMINAL.
- The app has 13 screens instead of 15. News and Quantum Lab are left out because they would be empty, and the journal sits inside Positions.
