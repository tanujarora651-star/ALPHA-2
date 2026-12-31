"""One position's exit rules. The backtest and the paper exchange both use this code."""
from __future__ import annotations
from dataclasses import dataclass, field
from .config import Exit


@dataclass
class Position:
    side: int
    entry: float
    risk: float                 # price distance entry -> initial stop
    atr: float
    exit: Exit
    stop: float = 0.0
    tps: tuple = ()
    hit: int = 0                # how many targets have filled
    remaining: float = 1.0
    best: float = 0.0

    def __post_init__(self):
        if self.stop == 0.0:
            self.stop = self.entry - self.side * self.risk
        self.tps = tuple(self.entry + self.side * r * self.risk for r in self.exit.tps_r)
        self.best = self.best or self.entry

    def step(self, o: float, h: float, l: float) -> list[tuple[str, float, float]]:
        """Fills (reason, price, fraction) in one bar. If stop and target are both
        inside the bar the stop is assumed to come first."""
        s = self.side
        adverse, favour = (l, h) if s > 0 else (h, l)
        if (adverse - self.stop) * s <= 0:
            px = o if (o - self.stop) * s < 0 else self.stop      # gap through the stop fills at the open
            q, self.remaining = self.remaining, 0.0
            return [("stop" if self.hit == 0 else "trail_stop", px, q)]
        fills = []
        while self.hit < len(self.tps) and (favour - self.tps[self.hit]) * s >= 0:
            q = self.remaining if self.hit == len(self.tps) - 1 else self.exit.fracs[self.hit]
            fills.append((f"tp{self.hit + 1}", self.tps[self.hit], q))
            self.remaining -= q
            self.hit += 1
        if (favour - self.best) * s > 0:
            self.best = favour
        return fills

    def desired_stop(self) -> float:
        """Stop for the NEXT bar. Only ever moves in the position's favour."""
        s, new = self.side, self.stop
        if self.hit >= 1:
            if self.exit.breakeven_after_tp1 and (self.entry - new) * s > 0:
                new = self.entry
            if self.exit.trail_atr:
                t = self.best - s * self.exit.trail_atr * self.atr
                if (t - new) * s > 0:
                    new = t
        return new
