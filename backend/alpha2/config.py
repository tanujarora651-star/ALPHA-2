"""Fixed parameters. Research gates here were written BEFORE any backtest was run."""
from __future__ import annotations
from dataclasses import dataclass, asdict

VERSION = "0.1.0"
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"]
TF_MIN = {"5m": 5, "15m": 15, "1h": 60, "4h": 240}


@dataclass(frozen=True)
class Costs:
    taker: float = 0.0005      # Binance USD-M regular-user taker rate; used on every fill
    slippage: float = 0.0002   # per side, on top of the fee

    def scaled(self, k: float) -> "Costs":
        return Costs(self.taker * k, self.slippage * k)


@dataclass(frozen=True)
class Exit:
    stop_atr: float
    tps_r: tuple[float, float, float]
    fracs: tuple[float, float, float] = (1 / 3, 1 / 3, 1 / 3)
    trail_atr: float = 0.0     # 0 = no trailing; trailing starts after TP1
    breakeven_after_tp1: bool = True
    max_bars: int = 48         # in signal-timeframe bars


TREND = Exit(2.0, (1.5, 3.0, 5.0), trail_atr=3.0, max_bars=96)
REVERT = Exit(1.5, (0.8, 1.2, 1.8), breakeven_after_tp1=False, max_bars=24)


@dataclass(frozen=True)
class Gates:
    """A strategy is VALIDATED only if every gate passes."""
    dev_end: str = "2026-01-01"          # data from here on is the holdout, read once
    first_test: str = "2022-01-01"
    fold_months: int = 6
    min_trades: int = 150
    min_profit_factor: float = 1.10
    min_mean_r_lower95: float = 0.0      # one-sided 95% day-clustered bootstrap bound
    min_deflated_sharpe: float = 0.95    # corrected for the number of trials
    min_positive_folds: float = 0.60
    cost_stress: float = 1.5             # must still be positive at 1.5x costs
    holdout_min_trades: int = 20
    holdout_min_mean_r: float = 0.0


@dataclass
class RiskLimits:
    risk_per_trade: float = 0.0025
    daily_loss: float = 0.015
    weekly_loss: float = 0.03
    max_drawdown: float = 0.05
    max_leverage: float = 3.0
    max_positions: int = 3
    max_same_direction: int = 2          # the four markets move together
    max_total_risk: float = 0.01
    max_spread_bps: float = 5.0
    max_expected_slippage_bps: float = 10.0
    max_atr_pct_percentile: float = 0.98
    min_liq_to_stop: float = 2.5         # liquidation at least 2.5x further than stop
    consecutive_losses: int = 3
    cooldown_minutes: int = 240
    max_entries_per_hour: int = 4
    max_data_age_s: float = 30.0
    maintenance_margin: float = 0.005

    # Absolute ceilings. The app can tighten limits, never go past these.
    CEILING = {"risk_per_trade": 0.005, "daily_loss": 0.015, "weekly_loss": 0.03,
               "max_drawdown": 0.05, "max_leverage": 3.0, "max_positions": 4,
               "max_same_direction": 3, "max_total_risk": 0.015}

    def dict(self):
        return asdict(self)
