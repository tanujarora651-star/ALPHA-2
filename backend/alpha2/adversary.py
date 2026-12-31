"""Adversarial review. Looks only for reasons a trade should not happen."""
from __future__ import annotations
import math


def review(plan: dict, row, htf_row, ctx: dict) -> dict:
    """Returns verdict APPROVE, WAIT or REJECT plus every objection with its measurement."""
    fatal, caution = [], []
    s, R = plan["side"], abs(plan["entry"] - plan["stop"])
    slip = (plan["entry"] - plan["signal_price"]) * s / R
    if slip > 0.5:
        fatal.append(f"Entry is late: price already moved {slip:.2f}R since the signal")
    elif slip > 0.25:
        caution.append(f"Price moved {slip:.2f}R since the signal")
    if R < 1.0 * row.atr:
        fatal.append(f"Stop is {R / row.atr:.1f} ATR away, inside ordinary noise")
    ev = plan["ev"]
    if ev["cost_r"] > 0.25:
        fatal.append(f"Costs would take {ev['cost_r']:.2f}R per trade")
    if ev["mean_r"] <= 0:
        fatal.append(f"Expected value after costs is {ev['mean_r']:+.3f}R")
    elif ev["lower_r"] <= 0:
        msg = f"Expected value is not distinguishable from zero: {ev['mean_r']:+.3f}R, 90% range {ev['lower_r']:+.2f} to {ev['upper_r']:+.2f}"
        (caution if ctx["book"] == "challenger" else fatal).append(msg)
    if plan["status"] != "VALIDATED" and ctx["book"] != "challenger":
        fatal.append(f"Strategy is {plan['status'].lower()}, not validated")
    if ctx.get("event"):
        fatal.append(f"Scheduled event close by: {ctx['event']}")
    if ctx.get("ood"):
        fatal.append(f"Conditions are outside the training range: {', '.join(ctx['ood'])}")
    if ctx.get("regime") == "abnormal":
        fatal.append("Market regime is abnormal")
    br = plan.get("regime_stats")
    if br and br["n"] >= 30 and br["mean_r"] < -0.05:
        caution.append(f"This strategy averaged {br['mean_r']:+.2f}R in {ctx['regime']} ({br['n']} trades)")
    if plan["style"] == "trend":
        if htf_row is not None and htf_row.structure == -s and (htf_row.ema50 - htf_row.ema200) * s < 0:
            caution.append(f"The {ctx['htf']} trend points the other way")
        if math.isfinite(row.delta_z) and row.delta_z * s < -1:
            caution.append(f"Order flow opposes the move (delta z {row.delta_z:+.1f})")
    if math.isfinite(row.crowd_z) and row.crowd_z * s > 2:
        caution.append(f"Accounts are already crowded this way (z {row.crowd_z:+.1f})")
    if math.isfinite(row.funding) and row.funding * s > 0.0005:
        caution.append(f"Funding of {row.funding:.3%} per interval is paid by this side")
    pool = (row.hh50 - plan["entry"]) if s > 0 else (plan["entry"] - row.ll50)
    if 0 < pool < 0.5 * R:
        caution.append(f"A 50-bar extreme sits {pool / R:.1f}R ahead")
    if ctx.get("same_side", 0) >= 1:
        caution.append(f"{ctx['same_side']} correlated position(s) already open this way")
    v = "REJECT" if fatal else "WAIT" if len(caution) >= 3 else "APPROVE"
    return {"verdict": v, "fatal": fatal, "caution": caution, "checks": 13}
