"""What would each trade decision have earned? Every TradeIntent - approved or vetoed - is replayed on the
1-minute Binance candles that followed it, with its own stop, target and time limit, net of fees.

Rules (conservative, like the paper fills):
- entry at the open of the first 1m candle that starts at or after the decision;
- the stop and target are the intent's absolute price levels;
- a candle that touches both the stop and the target counts as a stop (worst case);
- a gap through the stop fills at the candle's open (worse than the stop);
- no exit within the time limit: out at the close of the last candle inside it;
- fees: FEE per side (Binance taker 0.1 %).
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Sequence

FEE = 0.001

Candles = Sequence[Dict[str, float]]


def replay(c1m: Candles, t: float, stop: float, target: float, horizon_s: float, fee: float = FEE) -> Optional[Dict[str, Any]]:
    """Long trade from time t. None when the candles do not yet cover the whole time limit."""
    path = [b for b in c1m if t <= b["open_time"] < t + horizon_s]
    if not path or path[-1]["open_time"] + 60 < t + horizon_s - 60:
        return None
    entry = path[0]["open"]
    if entry <= stop:                        # opened below the stop: out immediately at the open
        return {"ret": (entry * (1 - fee)) / (entry * (1 + fee)) - 1, "reason": "STOP_LOSS", "minutes": 0, "entry": entry, "exit": entry}
    for i, b in enumerate(path):
        hit_stop, hit_target = b["low"] <= stop, b["high"] >= target
        if hit_stop:
            px = min(stop, b["open"]) if i > 0 else stop
            return _done(entry, px, "STOP_LOSS", i, fee)
        if hit_target:
            px = max(target, b["open"]) if i > 0 and b["open"] > target else target
            return _done(entry, px, "TAKE_PROFIT", i, fee)
    return _done(entry, path[-1]["close"], "TIME_STOP", len(path) - 1, fee)


def replay_scale_out(c1m: Candles, t: float, stop: float, target: float, horizon_s: float,
                     fee: float = FEE) -> Optional[Dict[str, Any]]:
    """The same trade with a scale-out: half is sold at half-way to the target, then the stop moves to break-even
    after fees and the other half runs to the target / stop / time limit. Same worst-case rules as replay()."""
    path = [b for b in c1m if t <= b["open_time"] < t + horizon_s]
    if not path or path[-1]["open_time"] + 60 < t + horizon_s - 60:
        return None
    entry = path[0]["open"]
    if entry <= stop:
        return replay(c1m, t, stop, target, horizon_s, fee)
    first, half_px, cur_stop = entry + 0.5 * (target - entry), None, stop
    for i, b in enumerate(path):
        if b["low"] <= cur_stop:
            px = min(cur_stop, b["open"]) if i > 0 else cur_stop
            return _combine(entry, half_px, px, "STOP_LOSS" if half_px is None else "BREAKEVEN", i, fee)
        if b["high"] >= target:
            px = max(target, b["open"]) if i > 0 and b["open"] > target else target
            return _combine(entry, half_px if half_px is not None else first, px, "TAKE_PROFIT", i, fee)
        if half_px is None and b["high"] >= first:
            half_px, cur_stop = first, max(stop, entry * (1 + fee) / (1 - fee))
    return _combine(entry, half_px, path[-1]["close"], "TIME_STOP", len(path) - 1, fee)


def _combine(entry, half_px, exit_, reason, minutes, fee):
    if half_px is None:
        return _done(entry, exit_, reason, minutes, fee)
    r1 = (half_px * (1 - fee)) / (entry * (1 + fee)) - 1
    r2 = (exit_ * (1 - fee)) / (entry * (1 + fee)) - 1
    return {"ret": (r1 + r2) / 2, "reason": reason + "_AFTER_SCALE_OUT", "minutes": minutes, "entry": entry, "exit": exit_}


def _done(entry, exit_, reason, minutes, fee):
    return {"ret": (exit_ * (1 - fee)) / (entry * (1 + fee)) - 1, "reason": reason, "minutes": minutes,
            "entry": entry, "exit": exit_}
