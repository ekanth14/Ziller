"""Relative rotation graph (StockCharts RRG idea, independent implementation): which coins lead or lag Bitcoin.

For each coin, relative strength RS = coin close / BTC close (closed bars only), then
  RS-Ratio     = 100 x SMA(RS, fast) / SMA(RS, slow)            (> 100: outperforming BTC on trend)
  RS-Momentum  = 100 x RS-Ratio / RS-Ratio `mom` bars earlier     (> 100: that outperformance is accelerating)
Quadrants (clockwise rotation is the usual path):
  LEADING (ratio > 100, momentum > 100) -> WEAKENING (> 100, < 100) -> LAGGING (< 100, < 100) -> IMPROVING (< 100, > 100)
Each coin carries a tail of its last `tail` points so the direction of rotation is visible.
Display / research only: it never places or sizes a trade.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Sequence

QUADRANTS = {(True, True): "LEADING", (True, False): "WEAKENING", (False, False): "LAGGING", (False, True): "IMPROVING"}


def _sma(xs: Sequence[float], n: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(xs)
    s = 0.0
    for i, x in enumerate(xs):
        s += x
        if i >= n:
            s -= xs[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def series(coin: Sequence[Dict[str, float]], bench: Sequence[Dict[str, float]], fast: int = 10, slow: int = 30,
           mom: int = 5) -> List[Dict[str, float]]:
    """RS-Ratio / RS-Momentum per bar, on the bars both series share (matched by open_time)."""
    b = {x["open_time"]: x["close"] for x in bench}
    pts = [(x["open_time"], x["close"] / b[x["open_time"]]) for x in coin if b.get(x["open_time"])]
    rs = [p[1] for p in pts]
    f, s = _sma(rs, fast), _sma(rs, slow)
    ratio = [100 * a / c if a is not None and c else None for a, c in zip(f, s)]
    out = []
    for i, (t, _r) in enumerate(pts):
        if ratio[i] is None or i < mom or ratio[i - mom] is None:
            continue
        m = 100 * ratio[i] / ratio[i - mom]
        out.append({"t": t, "ratio": round(ratio[i], 3), "momentum": round(m, 3)})
    return out


def quadrant(ratio: float, momentum: float) -> str:
    return QUADRANTS[(ratio >= 100, momentum >= 100)]


def build(klines: Callable[[str, str, int], List[Dict[str, float]]], symbols: Sequence[str], interval: str = "1d",
          bench: str = "BTCUSDT", tail: int = 8, now: Optional[float] = None,
          progress: Callable[[str], None] = lambda _t: None) -> Dict[str, Any]:
    import time
    from cryptoscope.desk.engine import INTERVALS
    if interval not in ("4h", "1d", "1w"):
        raise ValueError("Pick 4h, 1d or 1w")
    now = now or time.time()
    step = INTERVALS[interval]

    def closed(sym):
        return [x for x in klines(sym, interval, 200) if x["open_time"] + step <= now]
    progress(f"candles {bench}")
    ref = closed(bench)
    coins = []
    for sym in symbols:
        if sym == bench:
            continue
        progress(f"candles {sym}")
        try:
            pts = series(closed(sym), ref)
        except Exception as err:
            coins.append({"symbol": sym, "error": type(err).__name__})
            continue
        if not pts:
            coins.append({"symbol": sym, "error": "not enough shared bars"})
            continue
        last = pts[-1]
        coins.append({"symbol": sym, "ratio": last["ratio"], "momentum": last["momentum"],
                      "quadrant": quadrant(last["ratio"], last["momentum"]), "tail": pts[-tail:]})
    ok = [c for c in coins if "quadrant" in c]
    counts = {q: sum(1 for c in ok if c["quadrant"] == q) for q in ("LEADING", "WEAKENING", "LAGGING", "IMPROVING")}
    return {"status": "OK", "interval": interval, "benchmark": bench, "coins": coins, "quadrants": counts, "method": __doc__}
