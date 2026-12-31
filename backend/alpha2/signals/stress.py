"""What-if calculator for high leverage. Pure arithmetic on past prices: it changes no limit and places no order."""
from __future__ import annotations
import numpy as np
from ..config import Costs

MMR = 0.005            # maintenance margin rate used by the rest of the app; real tiers vary by size and market


def outcomes(o, h, l, c, stop, target, liq, hold, n=6000, seed=11):
    """Price result of n random entries, long or short: stop, target, liquidation or time, whichever comes first."""
    r = np.random.default_rng(seed)
    i, s = r.integers(0, len(o) - hold - 1, n), r.choice([-1, 1], n)
    ix = i[:, None] + np.arange(hold)
    e = o[i][:, None]
    worst = np.where(s[:, None] > 0, l[ix] / e - 1, 1 - h[ix] / e)
    best = np.where(s[:, None] > 0, h[ix] / e - 1, 1 - l[ix] / e)
    first = lambda m: np.where(m.any(1), m.argmax(1), hold)
    cut = min(stop, liq)
    a, b = first(worst <= -cut), first(best > target)
    end = s * (c[i + hold - 1] / o[i] - 1)
    dead = (a <= b) & (a < hold) & (liq <= stop)
    return np.where((a <= b) & (a < hold), -cut, np.where(b < hold, target, end)), dead


def calculate(bars, equity, leverage, stop_pct, reward, trades, share=1.0, costs=Costs(), days=8000, seed=11):
    o, h, l, c = (np.asarray(x, float) for x in bars)
    stop, side_cost = stop_pct / 100, costs.taker + costs.slippage
    liq = 1 / leverage - MMR
    if liq <= 0:
        raise ValueError("At this leverage the position is liquidated as soon as it opens")
    hold = int(min(480, 1440 // trades))
    mv, dead = outcomes(o, h, l, c, stop, stop * reward, liq, hold, seed=seed)
    trade = np.where(dead, -1.0, np.maximum(-1.0, (mv - 2 * side_cost) * leverage)) * share      # change in the account; isolated margin, so at most the margin is lost
    pick = np.random.default_rng(seed + 1).integers(0, len(trade), (days, trades))
    path = np.cumprod(1 + trade[pick], axis=1)
    end, low = path[:, -1], path.min(axis=1)
    hit = float((path.max(axis=1) >= 2).mean())
    lose = (min(stop, liq) + 2 * side_cost) if stop < liq else 1 / leverage
    return {"notional": equity * share * leverage, "margin": equity * share, "liquidation_pct": 100 * liq, "stop_works": stop < liq, "cost_usd": equity * share * leverage * 2 * side_cost, "cost_pct_of_margin": 100 * 2 * side_cost * leverage,
            "loss_at_stop_usd": min(equity * share, equity * share * leverage * lose), "gain_at_target_usd": equity * share * leverage * (stop * reward - 2 * side_cost),
            "win_rate_needed": min(1.0, (min(stop, liq) + 2 * side_cost) / (min(stop, liq) + stop * reward)), "win_rate_random": float((mv >= stop * reward).mean()),
            "move_needed_pct": 100 * (1 / (leverage * share) + trades * 2 * side_cost), "chance_double": hit, "chance_double_week": hit ** 7, "chance_liquidated": float(dead[pick].any(axis=1).mean()),
            "chance_lose_half": float((low <= .5).mean()), "chance_lose_90": float((low <= .1).mean()), "median_end": equity * float(np.median(end)), "p10_end": equity * float(np.quantile(end, .1)), "p90_end": equity * float(np.quantile(end, .9)),
            "hold_min": hold, "days_of_prices": round(len(o) / 1440), "allowed": leverage <= 3.0}
