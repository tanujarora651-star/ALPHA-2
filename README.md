# ALPHA 2

An autonomous trading research and paper-trading system for BTC, ETH, SOL and BNB. It reads the live market, looks for setups, argues against them, sizes them under fixed risk limits, trades simulated money and records everything.

**It cannot place real orders.** No strategy has passed validation yet, so the main paper account stays in cash. Three experimental strategies trade a separate challenger account. See [docs/RESEARCH.md](docs/RESEARCH.md).

## Run it

**Windows:** install [Python 3.13](https://www.python.org/downloads/), then open `Start ALPHA 2.cmd`. Keep its window open (minimised is fine): closing it stops the bot. The password is printed once in the window. If you lose it, close the bot and run `start.ps1 --reset-password`.

**Docker:** put `ALPHA2_PASSWORD=...` in a `.env` file, then run `docker compose up -d --build`.

Open http://localhost:8420. The bot keeps running when the app is closed, for as long as the computer is on.

To watch recorded data instead (after the download step in the research guide): `python -m alpha2 --replay 2026-11-15 --delay 0.5` from `backend`.

## Documents

- [Status](docs/STATUS.md): what is built, tested, untested and missing
- [Research](docs/RESEARCH.md): strategy results and method
- [Operations and security](docs/OPERATIONS.md): deployment, backups, recovery, threat model

## Layout

| Path | Job |
|---|---|
| `backend/alpha2/feeds.py`, `archive.py`, `integrity.py` | Live, replay and historical data, and quality checks |
| `features.py`, `regime.py`, `brains.py`, `oracle.py` | Analysis and forecasts |
| `strategies.py`, `simulate.py`, `research.py`, `ml.py` | Strategies and their validation |
| `signals/` | Scalp and intraday setups on 1-minute data: rules, backtest, live paper recording and the leverage calculator. Read-only, with its own database; `--no-signals` turns it off |
| `adversary.py`, `shield.py` | Trade review and the risk engine |
| `exchange.py`, `oms.py`, `position.py` | Paper exchange, orders and exits |
| `engine.py`, `api.py`, `db.py` | Main loop, API and journal |
| `frontend/` | Installable web app. `frontend/out` is the finished build, kept in the repository so that running the bot does not need Node.js. After changing the app, run `npm ci && npm run build` there and commit `out` |
| `tests/` | `python -m pytest` |
