"""Candlestick pattern recognition with an out-of-sample edge test (idea from TA-Lib's CDL* functions;
independent implementation, no TA-Lib C library needed).

17 classic patterns, each judged against the bar sizes around it (average body / range of the previous 10 bars),
so "long" and "small" mean the same thing on a quiet 1-minute chart and a volatile daily one:

  indecision  doji
  bullish     hammer, inverted hammer, bullish engulfing, bullish harami, piercing line, morning star,
              three white soldiers, bullish marubozu
  bearish     hanging man, shooting star, bearish engulfing, bearish harami, dark cloud cover, evening star,
              three black crows, bearish marubozu

Crypto trades 24/7, so the gap that textbook piercing / dark-cloud / star patterns need almost never happens:
here the open only has to be at or beyond the previous close.

edge(): does a pattern predict anything on THIS coin? For every occurrence it enters at the next bar's open and
exits `horizon` bars later, signed by the pattern's direction and net of a round-trip fee, and compares that with
the same trade taken on every bar (the base rate). A pattern counts as an edge only with >= 30 occurrences and a
one-sided p-value below 0.05 / (number of patterns tested) (Bonferroni). Windows overlap, so the p-value is
optimistic; treat a pass as a research lead, never as a trade signal. Nothing here places or sizes an order.
"""
from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional, Sequence

Candles = Sequence[Dict[str, float]]

PATTERNS: Dict[str, tuple] = {   # key -> (label, direction: +1 bullish, -1 bearish, 0 indecision)
    "doji": ("Doji", 0),
    "hammer": ("Hammer", 1),
    "inverted_hammer": ("Inverted hammer", 1),
    "bull_engulfing": ("Bullish engulfing", 1),
    "bull_harami": ("Bullish harami", 1),
    "piercing": ("Piercing line", 1),
    "morning_star": ("Morning star", 1),
    "three_white_soldiers": ("Three white soldiers", 1),
    "bull_marubozu": ("Bullish marubozu", 1),
    "hanging_man": ("Hanging man", -1),
    "shooting_star": ("Shooting star", -1),
    "bear_engulfing": ("Bearish engulfing", -1),
    "bear_harami": ("Bearish harami", -1),
    "dark_cloud": ("Dark cloud cover", -1),
    "evening_star": ("Evening star", -1),
    "three_black_crows": ("Three black crows", -1),
    "bear_marubozu": ("Bearish marubozu", -1),
}
LOOKBACK = 10      # bars used for the "average body / range" yardstick
TREND = 5          # prior trend: close 1 bar ago vs close 6 bars ago


def _parts(b: Dict[str, float]):
    o, h, l, c = float(b["open"]), float(b["high"]), float(b["low"]), float(b["close"])
    return o, h, l, c, abs(c - o), h - l, h - max(o, c), min(o, c) - l


def detect(c: Candles, t: int) -> List[str]:
    """Pattern keys that complete on bar t (uses bars t-LOOKBACK-2 .. t only)."""
    if t < LOOKBACK + 2 or t >= len(c):
        return []
    o, h, l, cl, body, rng, up, lo = _parts(c[t])
    if rng <= 0:
        return []
    prev = [_parts(c[i]) for i in range(t - LOOKBACK, t)]
    avg_body = sum(p[4] for p in prev) / LOOKBACK or 1e-12
    avg_rng = sum(p[5] for p in prev) / LOOKBACK or 1e-12
    o1, h1, l1, c1, body1, rng1, up1, lo1 = _parts(c[t - 1])
    o2, h2, l2, c2, body2, rng2, up2, lo2 = _parts(c[t - 2])
    down = float(c[t - 1]["close"]) < float(c[t - 1 - TREND]["close"])
    upt = float(c[t - 1]["close"]) > float(c[t - 1 - TREND]["close"])
    bull, bear = cl > o, cl < o
    out: List[str] = []

    if body <= 0.1 * rng and rng >= 0.3 * avg_rng:
        out.append("doji")
    small = 0.05 * rng < body <= 0.35 * rng
    if small and lo >= 2 * body and up <= 0.1 * rng:
        out.append("hammer" if down else "hanging_man" if upt else "")
    if small and up >= 2 * body and lo <= 0.1 * rng:
        out.append("inverted_hammer" if down else "shooting_star" if upt else "")
    if bull and c1 < o1 and o <= c1 and cl >= o1 and body > body1:
        out.append("bull_engulfing")
    if bear and c1 > o1 and o >= c1 and cl <= o1 and body > body1:
        out.append("bear_engulfing")
    if bull and c1 < o1 and body1 > avg_body and o >= c1 and cl <= o1 and body < 0.6 * body1:
        out.append("bull_harami")
    if bear and c1 > o1 and body1 > avg_body and o <= c1 and cl >= o1 and body < 0.6 * body1:
        out.append("bear_harami")
    mid1 = (o1 + c1) / 2
    if bull and c1 < o1 and body1 > avg_body and o <= c1 and mid1 < cl < o1:
        out.append("piercing")
    if bear and c1 > o1 and body1 > avg_body and o >= c1 and o1 < cl < mid1:
        out.append("dark_cloud")
    mid2 = (o2 + c2) / 2
    if c2 < o2 and body2 > avg_body and body1 < 0.3 * body2 and bull and cl > mid2 and body > 0.5 * avg_body:
        out.append("morning_star")
    if c2 > o2 and body2 > avg_body and body1 < 0.3 * body2 and bear and cl < mid2 and body > 0.5 * avg_body:
        out.append("evening_star")
    three = [_parts(c[i]) for i in (t - 2, t - 1, t)]
    if all(p[3] > p[0] and p[4] > 0.5 * avg_body and p[6] < 0.5 * p[4] for p in three) \
            and three[0][3] < three[1][3] < three[2][3] \
            and min(three[0][0], three[0][3]) <= three[1][0] <= max(three[0][0], three[0][3]) \
            and min(three[1][0], three[1][3]) <= three[2][0] <= max(three[1][0], three[1][3]):
        out.append("three_white_soldiers")
    if all(p[3] < p[0] and p[4] > 0.5 * avg_body and p[7] < 0.5 * p[4] for p in three) \
            and three[0][3] > three[1][3] > three[2][3] \
            and min(three[0][0], three[0][3]) <= three[1][0] <= max(three[0][0], three[0][3]) \
            and min(three[1][0], three[1][3]) <= three[2][0] <= max(three[1][0], three[1][3]):
        out.append("three_black_crows")
    if body >= 0.9 * rng and body > 1.3 * avg_body:
        out.append("bull_marubozu" if bull else "bear_marubozu")
    return [k for k in out if k]


def scan(c: Candles) -> List[List[str]]:
    """detect() for every bar (index-aligned with c)."""
    return [detect(c, t) for t in range(len(c))]


def _phi_sf(z: float) -> float:
    return 0.5 * math.erfc(z / math.sqrt(2))


def edge(c: Candles, horizon: int = 5, fee_bps: float = 10.0, min_n: int = 30,
         alpha: float = 0.05) -> Dict[str, Any]:
    """Per-pattern forward result vs the base rate (see module doc). Uses only closed bars passed in."""
    n = len(c)
    horizon = max(1, int(horizon))
    if n < LOOKBACK + horizon + 30:
        return {"status": "TOO_SHORT", "bars": n}
    fee = 2 * fee_bps / 10000
    fwd: List[Optional[float]] = [None] * n            # enter at t+1 open, exit at t+horizon close
    for t in range(n - horizon):
        entry = float(c[t + 1]["open"])
        fwd[t] = float(c[t + horizon]["close"]) / entry - 1 if entry > 0 else None
    base = [x for x in fwd if x is not None]
    base_mean = sum(base) / len(base)
    base_abs = sum(abs(x) for x in base) / len(base)
    hits = scan(c)
    tested = [k for k in PATTERNS if PATTERNS[k][1] != 0]
    bar = alpha / len(tested)
    rows = []
    for key, (label, d) in PATTERNS.items():
        rs = [fwd[t] for t in range(n) if key in hits[t] and fwd[t] is not None]
        row: Dict[str, Any] = {"key": key, "label": label, "direction": d, "n": len(rs)}
        if d == 0:                                       # doji: does a bigger move follow (either way)?
            row.update(mean_abs_move=sum(abs(x) for x in rs) / len(rs) if rs else None, base_abs_move=base_abs,
                       verdict="indecision: compares move size only")
            rows.append(row)
            continue
        signed = [d * x - fee for x in rs]
        base_signed = d * base_mean - fee
        if rs:
            mean = sum(signed) / len(signed)
            sd = math.sqrt(sum((x - mean) ** 2 for x in signed) / (len(signed) - 1)) if len(signed) > 1 else 0.0
            z = (mean - base_signed) / (sd / math.sqrt(len(signed))) if sd > 0 else None
            p = _phi_sf(z) if z is not None else None
            row.update(mean_bps=mean * 1e4, base_bps=base_signed * 1e4, excess_bps=(mean - base_signed) * 1e4,
                       hit_rate=sum(1 for x in signed if x > 0) / len(signed), p_value=p)
        else:
            row.update(mean_bps=None, base_bps=base_signed * 1e4, excess_bps=None, hit_rate=None, p_value=None)
        ok = len(rs) >= min_n and row["p_value"] is not None and row["p_value"] < bar and row["mean_bps"] > 0
        row["verdict"] = ("EDGE (research lead)" if ok else "too few" if len(rs) < min_n
                          else "no edge after fees" if (row["mean_bps"] or 0) <= 0 else "not significant")
        rows.append(row)
    recent = [{"open_time": c[t].get("open_time"), "patterns": [{"key": k, "label": PATTERNS[k][0],
                                                                 "direction": PATTERNS[k][1]} for k in hits[t]]}
              for t in range(max(0, n - 12), n) if hits[t]]
    return {"status": "OK", "bars": n, "horizon": horizon, "fee_bps": fee_bps, "min_n": min_n,
            "bonferroni_p": bar, "tested": len(tested), "rows": rows, "recent": recent[::-1],
            "last_bar": [PATTERNS[k][0] for k in hits[-1]],
            "edges": [r["key"] for r in rows if str(r.get("verdict", "")).startswith("EDGE")]}


def live(symbol: str, interval: str, klines: Callable[[str, str, int], Candles], bars: int = 1000,
         horizon: int = 5, fee_bps: float = 10.0) -> Dict[str, Any]:
    """edge() on the latest closed bars of `symbol` (the still-forming bar is dropped)."""
    c = list(klines(symbol, interval, bars + 1))[:-1]
    out = edge(c, horizon=horizon, fee_bps=fee_bps)
    out.update(symbol=symbol, interval=interval)
    return out
