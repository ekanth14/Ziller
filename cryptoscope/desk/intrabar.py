"""Minute-level check of a Lab strategy's bracket trades (idea from Jesse's candle-accurate backtests; independent
implementation).

The promotion gate replays every entry as the bot's bracket (target / stop / time limit) on the Lab's bars. When one
bar touches BOTH the stop and the target, bar data cannot tell which came first, so the gate assumes the stop
(the conservative choice). This check downloads the 1-minute Binance candles of exactly those bars and replays them
minute by minute: if the target was reached first, the trade is re-scored as a win. A minute that touches both is
still a stop. A gap through the stop at a bar's open is never ambiguous and is left alone.

Reports how many trades were ambiguous, how many really hit the target first, and the expectancy before / after.
It never changes the gate; it shows how much the conservative assumption costs this strategy.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Optional

MAX_FETCH = 60


def first_touch(minutes, stop_px: float, target_px: float) -> Optional[str]:
    """'STOP', 'TARGET' or None (neither touched) walking 1m candles in order; both in one minute = STOP."""
    for m in minutes:
        if m["low"] <= stop_px:
            return "STOP"
        if m["high"] >= target_px:
            return "TARGET"
    return None


def run_intrabar(c, symbol: str, key: str, interval: str, fee_bps: float = 10.0,
                 fetch: Optional[Callable] = None, progress: Callable[[str], None] = lambda _t: None) -> Dict[str, Any]:
    from core.quant.validation import LOWER, triple_barrier_labels
    from cryptoscope.desk.engine import INTERVALS
    from cryptoscope.desk.strategy_lab import GATE, all_strategies, atr, bracket
    from cryptoscope.learning.features import klines
    fetch = fetch or klines
    strategies = all_strategies()
    if key not in strategies:
        raise ValueError("Unknown strategy")
    if interval not in INTERVALS or interval == "1m":
        raise ValueError("Unsupported interval")
    n, iv = len(c), INTERVALS[interval]
    fee = max(float(fee_bps), GATE["min_fee_bps"]) / 10000
    o, h, lo, cl = ([b[k] for b in c] for k in ("open", "high", "low", "close"))
    a = atr(c, 14)
    stops, targets, has = [0.0] * n, [0.0] * n, [False] * n
    for i in range(n):
        if a[i] is not None and cl[i] > 0:
            stops[i], targets[i], _ = bracket(GATE["profile"], a[i] / cl[i])
            has[i] = True
    hbars = max(1, round(bracket(GATE["profile"], 0.01)[2] * 900 / iv))
    pos = list(strategies[key][2](c))
    sig = [1 if t > 0 and pos[t] == 1 and pos[t - 1] == 0 and has[t] else 0 for t in range(n)]
    trades = triple_barrier_labels(o, h, lo, cl, sig, stops, targets, hbars, fee=fee)
    ambiguous = []
    for tr in trades:
        x, entry = tr["exit"], tr["entry_price"]
        stop_px = entry * (1 - stops[tr["signal"]])
        target_px = entry * (1 + targets[tr["signal"]])
        gap = x > tr["entry"] and o[x] <= stop_px
        if tr["barrier"] == LOWER and h[x] >= target_px and not gap:
            ambiguous.append((tr, stop_px, target_px))
    rows, flipped = [], 0
    for k, (tr, stop_px, target_px) in enumerate(ambiguous[:MAX_FETCH], 1):
        progress(f"1-minute replay {k}/{min(len(ambiguous), MAX_FETCH)}")
        x = tr["exit"]
        start = c[x]["open_time"]
        try:
            minutes = fetch(symbol, "1m", start, start + iv)
        except Exception as exc:
            rows.append({"bar": start, "result": "UNAVAILABLE", "error": type(exc).__name__})
            continue
        if x == tr["entry"]:                                   # entry bar: the trade starts at its open
            minutes = [m for m in minutes if m["open_time"] >= start]
        touch = first_touch(minutes, stop_px, target_px)
        new_ret = (target_px / tr["entry_price"]) * (1 - fee) ** 2 - 1 if touch == "TARGET" else tr["ret"]
        flipped += touch == "TARGET"
        tr["corrected_ret"] = new_ret
        rows.append({"bar": start, "result": touch or "NEITHER", "ret_before": tr["ret"], "ret_after": new_ret,
                     "minutes": len(minutes)})
    before = [t["ret"] for t in trades]
    after = [t.get("corrected_ret", t["ret"]) for t in trades]
    mean = lambda xs: sum(xs) / len(xs) if xs else None  # noqa: E731
    return {"status": "OK", "symbol": symbol, "interval": interval, "strategy": key, "label": strategies[key][0],
            "trades": len(trades), "ambiguous": len(ambiguous), "checked": len(rows), "target_first": flipped,
            "expectancy_before": mean(before), "expectancy_after": mean(after),
            "win_rate_before": mean([1.0 if r > 0 else 0.0 for r in before]),
            "win_rate_after": mean([1.0 if r > 0 else 0.0 for r in after]),
            "rows": rows[-40:], "method": __doc__.strip()}
