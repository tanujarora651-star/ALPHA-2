"""Capital protection. Deterministic, and no other module can override it: the order
manager only accepts a plan together with an approval issued here."""
from __future__ import annotations
import math
from dataclasses import dataclass, field
from .config import Costs, RiskLimits


@dataclass(frozen=True)
class Filters:
    tick: float
    step: float
    min_notional: float
    source: str = "assumed"


# Used only when the exchange's own filters cannot be read. Shown as "assumed" in the app.
ASSUMED = {"BTCUSDT": Filters(0.1, 0.001, 100), "ETHUSDT": Filters(0.01, 0.001, 20),
           "SOLUSDT": Filters(0.01, 1, 5), "BNBUSDT": Filters(0.01, 0.01, 5)}


@dataclass
class Account:
    equity: float
    day_start: float
    week_start: float
    peak: float
    positions: list = field(default_factory=list)      # dicts: symbol, side, notional, risk
    consecutive_losses: int = 0
    cooldown_until: int = 0
    entries_last_hour: int = 0
    killed: bool = False
    entries_blocked: str = ""


@dataclass
class Market:
    bid: float
    ask: float
    age_s: float
    vol_rank: float
    est_slippage_bps: float
    healthy: bool = True


@dataclass
class Verdict:
    approved: bool
    reasons: list
    qty: float = 0.0
    notional: float = 0.0
    risk_usd: float = 0.0
    leverage: float = 0.0
    liquidation: float = 0.0
    margin: float = 0.0


def liquidation_price(entry, side, leverage, mm):
    """Isolated-margin approximation."""
    return entry * (1 - side * (1 / leverage - mm))


def account_blocks(a: Account, lim: RiskLimits, now_ms: int) -> list[str]:
    b = []
    if a.killed:
        b.append("Emergency stop is active")
    if a.entries_blocked:
        b.append(a.entries_blocked)
    if a.equity <= a.day_start * (1 - lim.daily_loss):
        b.append(f"Daily loss limit of {lim.daily_loss:.1%} reached")
    if a.equity <= a.week_start * (1 - lim.weekly_loss):
        b.append(f"Weekly loss limit of {lim.weekly_loss:.1%} reached")
    if a.equity <= a.peak * (1 - lim.max_drawdown):
        b.append(f"Drawdown limit of {lim.max_drawdown:.1%} reached; needs a manual reset")
    if now_ms < a.cooldown_until:
        b.append(f"Cooling down after {lim.consecutive_losses} losses in a row")
    if a.entries_last_hour >= lim.max_entries_per_hour:
        b.append("Entry rate limit reached")
    return b


def check(symbol: str, side: int, entry: float, stop: float, a: Account, m: Market, lim: RiskLimits, flt: Filters,
          costs: Costs, now_ms: int) -> Verdict:
    r = account_blocks(a, lim, now_ms)
    vals = (entry, stop, m.bid, m.ask, a.equity)
    if side not in (1, -1) or not all(math.isfinite(v) and v > 0 for v in vals) or (entry - stop) * side <= 0:
        return Verdict(False, r + ["Invalid order: price, stop or side makes no sense"])
    if not m.healthy:
        r.append("Market data is not healthy")
    if m.age_s > lim.max_data_age_s:
        r.append(f"Price is {m.age_s:.0f}s old")
    spread = (m.ask - m.bid) / ((m.ask + m.bid) / 2) * 1e4
    if spread > lim.max_spread_bps or spread < 0:
        r.append(f"Spread is {spread:.1f} bps")
    if m.est_slippage_bps > lim.max_expected_slippage_bps:
        r.append(f"Expected slippage is {m.est_slippage_bps:.1f} bps")
    if not math.isfinite(m.vol_rank) or m.vol_rank > lim.max_atr_pct_percentile:
        r.append("Volatility is extreme or unknown")
    if len(a.positions) >= lim.max_positions:
        r.append("Maximum number of positions is open")
    if any(p["symbol"] == symbol for p in a.positions):
        r.append(f"Already in {symbol}; averaging in is not allowed")
    if sum(p["side"] == side for p in a.positions) >= lim.max_same_direction:
        r.append("Too many positions in the same direction in correlated markets")
    # size so that a stop-out, with fees and slippage both ways, loses the allowed amount
    per_unit = abs(entry - stop) + (entry + stop) * (costs.taker + costs.slippage)
    budget = a.equity * lim.risk_per_trade
    if m.vol_rank > 0.9:
        budget *= 0.5
    qty = math.floor(budget / per_unit / flt.step + 1e-9) * flt.step
    open_notional = sum(p["notional"] for p in a.positions)
    cap = max(0.0, a.equity * lim.max_leverage - open_notional)
    if qty * entry > cap:
        qty = math.floor(cap / entry / flt.step + 1e-9) * flt.step
    qty = round(qty, 8)
    notional, risk = qty * entry, qty * per_unit
    if qty <= 0 or notional < flt.min_notional:
        need = flt.min_notional / entry * per_unit / lim.risk_per_trade
        r.append(f"Safe size rounds to ${notional:,.2f}, below the exchange minimum of ${flt.min_notional:g}; needs about ${need:,.0f} of equity")
    elif round(qty / flt.step) < 3:
        r.append(f"Safe size of {qty:g} cannot be split across three targets, so the tested exit plan would not apply")
    if sum(p["risk"] for p in a.positions) + risk > a.equity * lim.max_total_risk + 1e-9:
        r.append("Total open risk limit reached")
    lev = max(1.0, (open_notional + notional) / a.equity)
    liq = liquidation_price(entry, side, lim.max_leverage, lim.maintenance_margin)
    if abs(entry - liq) < lim.min_liq_to_stop * abs(entry - stop):
        r.append("Liquidation price is too close to the stop")
    return Verdict(not r, r, qty, notional, risk, lev, liq, notional / lim.max_leverage)


def tighten(current: RiskLimits, change: dict) -> RiskLimits:
    """User edits. Values above the fixed ceilings are refused."""
    d = current.dict()
    for k, v in change.items():
        if k not in RiskLimits.CEILING:
            raise ValueError(f"{k} cannot be changed")
        v = type(d[k])(v)
        if not (0 < v <= RiskLimits.CEILING[k]):
            raise ValueError(f"{k} must be above 0 and at most {RiskLimits.CEILING[k]}")
        d[k] = v
    return RiskLimits(**d)
