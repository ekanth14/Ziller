"""Smart Money Concepts (SMC) as causal, backtestable bar-by-bar state.

Until now FVGs, order blocks and BOS were only described to the AI analysts (agents/analysts/market.py,
autotrader/decision.py); nothing could be backtested or put through the verdict ladder. This module walks the
candles once and reports, for every bar i, only what a trader could know at bar i's close.

Definitions (k = swing strength, default 3)
  swing high at j   high[j] is the strict maximum of high[j-k .. j+k]; it is CONFIRMED at bar j+k, not before
  swing low at j    the same with lows
  bullish break     close[i] > the last confirmed swing high (that level not broken before). It is a
                    BOS when the structure was already bullish, a CHoCH (change of character) when it was bearish
  bearish break     close[i] < the last confirmed swing low; BOS / CHoCH the same way
  bullish FVG       a 3-bar gap: low[i] > high[i-2]; zone [high[i-2], low[i]], known at bar i's close. It stays
                    open until a later low trades through its bottom (filled)
  order block       at a bullish break, the last bearish candle (close < open) between the swing low that started
                    the leg and the breaking bar; zone [low, high]. Invalid once a close goes below its low
  premium/discount  position of the close inside the dealing range: [last swing low, highest high since the
                    bullish break] in a bull leg, else [last swing low, last swing high]; below 0.5 is discount
"""
from __future__ import annotations

from typing import Dict, List, Optional, Sequence

Candles = Sequence[Dict[str, float]]


def swings(c: Candles, k: int = 3) -> List[Dict[str, object]]:
    """Confirmed swing points in confirmation order: {'kind': 'high'|'low', 'at': j, 'confirmed': j+k, 'price'}."""
    out = []
    hi, lo = [b["high"] for b in c], [b["low"] for b in c]
    for j in range(k, len(c) - k):
        win_h, win_l = hi[j - k:j + k + 1], lo[j - k:j + k + 1]
        if hi[j] == max(win_h) and win_h.count(hi[j]) == 1:
            out.append({"kind": "high", "at": j, "confirmed": j + k, "price": hi[j]})
        if lo[j] == min(win_l) and win_l.count(lo[j]) == 1:
            out.append({"kind": "low", "at": j, "confirmed": j + k, "price": lo[j]})
    out.sort(key=lambda s: (s["confirmed"], s["at"]))
    return out


def structure(c: Candles, k: int = 3) -> List[Dict[str, object]]:
    """Per-bar SMC state, using bars 0..i only for entry i.

    Keys: trend ('bull' | 'bear' | None), event (None | 'bos_up' | 'choch_up' | 'bos_down' | 'choch_down'),
    swing_high, swing_low (last confirmed levels), range_pos (0 = swing low, 1 = swing high, None),
    fvgs (open bullish FVGs created since the last bullish break: list of (bottom, top, made_at)),
    ob (the active bullish order block (low, high, made_at) or None)."""
    sw = swings(c, k)
    si = 0
    trend: Optional[str] = None
    sh = sl = None                  # last confirmed swing high / low: (price, index)
    sh_broken = sl_broken = True
    fvgs: List[tuple] = []
    ob: Optional[tuple] = None
    leg_high: Optional[float] = None    # highest high since the last bullish break (the impulse leg's top)
    out: List[Dict[str, object]] = []
    for i, b in enumerate(c):
        while si < len(sw) and sw[si]["confirmed"] <= i:
            s = sw[si]
            if s["kind"] == "high":
                sh, sh_broken = (s["price"], s["at"]), False
            else:
                sl, sl_broken = (s["price"], s["at"]), False
            si += 1
        event = None
        close = b["close"]
        if sh is not None and not sh_broken and close > sh[0]:
            event = "bos_up" if trend == "bull" else "choch_up"
            trend, sh_broken, leg_high = "bull", True, b["high"]
            start = sl[1] if sl is not None else max(0, i - 20)
            ob = None
            for j in range(i - 1, start - 1, -1):
                if c[j]["close"] < c[j]["open"]:
                    ob = (c[j]["low"], c[j]["high"], j)
                    break
            fvgs = [f for f in fvgs if f[2] >= start]          # gaps that belong to this impulse leg
        elif sl is not None and not sl_broken and close < sl[0]:
            event = "bos_down" if trend == "bear" else "choch_down"
            trend, sl_broken, ob, fvgs, leg_high = "bear", True, None, [], None
        if trend == "bull" and leg_high is not None:
            leg_high = max(leg_high, b["high"])
        if i >= 2 and b["low"] > c[i - 2]["high"]:
            fvgs.append((c[i - 2]["high"], b["low"], i))
        fvgs = [f for f in fvgs if f[2] == i or b["low"] > f[0]]  # a low through the bottom fills the gap
        if ob is not None and close < ob[0]:
            ob = None
        rng = None                      # bull leg: [swing low, leg high]; otherwise [swing low, swing high]
        top = leg_high if trend == "bull" and leg_high is not None else (sh[0] if sh else None)
        if top is not None and sl is not None and top > sl[0]:
            rng = (close - sl[0]) / (top - sl[0])
        out.append({"trend": trend, "event": event, "swing_high": sh[0] if sh else None,
                    "swing_low": sl[0] if sl else None, "range_pos": rng, "fvgs": list(fvgs), "ob": ob})
    return out


def liquidity(c: Candles, k: int = 3, tol: float = 0.0015, min_touches: int = 2) -> List[Dict[str, object]]:
    """Liquidity pools and sweeps (smart-money-concepts `liquidity()` idea, causal version).

    A pool is a cluster of >= min_touches CONFIRMED swing lows (sell-side liquidity: stops sit under equal lows) or
    swing highs (buy-side: stops above equal highs) whose prices lie within `tol` (fraction) of the cluster's first
    swing. It exists from the bar its last touch is confirmed. A sweep is a bar whose wick trades through the pool but
    whose close comes back to the pool's side (low < pool and close > pool for sell-side); the pool is then spent.

    Per bar i (bars 0..i only): {'sweep': None | 'sell_side' | 'buy_side', 'swept': level or None,
    'sweep_low' / 'sweep_high': the sweeping bar's extreme, 'sell_pools': [levels], 'buy_pools': [levels]}."""
    sw = swings(c, k)
    si = 0
    lows: List[tuple] = []          # (price, at) confirmed swing lows seen so far
    highs: List[tuple] = []
    sell: Dict[float, int] = {}     # pool level -> bar it became active
    buy: Dict[float, int] = {}
    out: List[Dict[str, object]] = []

    def cluster(points, price):
        return [p for p in points if abs(p[0] - price) <= tol * price]

    for i, b in enumerate(c):
        while si < len(sw) and sw[si]["confirmed"] <= i:
            s = sw[si]
            pts = lows if s["kind"] == "low" else highs
            pool = sell if s["kind"] == "low" else buy
            near = cluster(pts, s["price"])
            pts.append((s["price"], s["at"]))
            if len(near) + 1 >= min_touches:
                lvl = min(p[0] for p in near + [(s["price"], s["at"])]) if s["kind"] == "low" else \
                    max(p[0] for p in near + [(s["price"], s["at"])])
                for old in [x for x in pool if abs(x - lvl) <= tol * lvl]:
                    del pool[old]       # merge into one level per cluster
                pool[lvl] = i
            si += 1
        event = swept = None
        for lvl in sorted(sell, reverse=True):
            if sell[lvl] < i and b["low"] < lvl:
                del sell[lvl]
                if b["close"] > lvl and event is None:
                    event, swept = "sell_side", lvl
        for lvl in sorted(buy):
            if buy[lvl] < i and b["high"] > lvl:
                del buy[lvl]
                if b["close"] < lvl and event is None:
                    event, swept = "buy_side", lvl
        out.append({"sweep": event, "swept": swept, "sweep_low": b["low"], "sweep_high": b["high"],
                    "sell_pools": sorted(sell), "buy_pools": sorted(buy)})
    return out


def previous_period_levels(c: Candles, period_s: int = 86400) -> List[Dict[str, Optional[float]]]:
    """Previous completed period's high / low / close (PDH / PDL / PDC for period_s = 1 day), aligned to UTC period
    boundaries by open_time. Bar i only sees periods that ended before bar i's period began."""
    out: List[Dict[str, Optional[float]]] = []
    cur = None
    hi = lo = cl = None
    prev = {"prev_high": None, "prev_low": None, "prev_close": None}
    for b in c:
        p = int(b.get("open_time", 0) // period_s)
        if cur is None:
            cur, hi, lo, cl = p, b["high"], b["low"], b["close"]
        elif p != cur:
            prev = {"prev_high": hi, "prev_low": lo, "prev_close": cl}
            cur, hi, lo, cl = p, b["high"], b["low"], b["close"]
        else:
            hi, lo, cl = max(hi, b["high"]), min(lo, b["low"]), b["close"]
        out.append(dict(prev))
    return out


# UTC kill zones as used by SMC traders (smart-money-concepts `sessions()`): hour ranges [start, end)
SESSIONS = {"asia": (0, 8), "london": (7, 16), "new_york": (13, 22)}


def session_of(open_time: float) -> List[str]:
    """Names of the UTC sessions a bar's open falls in (London and New York overlap 13:00-16:00)."""
    h = int(open_time // 3600) % 24
    return [name for name, (a, z) in SESSIONS.items() if a <= h < z]


def anchored_vwap(c: Candles, k: int = 3) -> List[Optional[float]]:
    """VWAP anchored at the most recent CONFIRMED swing low (typical price x volume from that bar on). The
    anchor moves only when a new swing low is confirmed, so bar i never uses bars after i."""
    lows = [s for s in swings(c, k) if s["kind"] == "low"]
    cpv, cv = [0.0], [0.0]                       # cumulative sums, so each bar is O(1)
    for b in c:
        v = b.get("volume", 0.0) or 0.0
        cpv.append(cpv[-1] + (b["high"] + b["low"] + b["close"]) / 3 * v)
        cv.append(cv[-1] + v)
    out: List[Optional[float]] = [None] * len(c)
    li, anchor = 0, None
    for i in range(len(c)):
        while li < len(lows) and lows[li]["confirmed"] <= i:
            anchor = lows[li]["at"]
            li += 1
        if anchor is None:
            continue
        vol = cv[i + 1] - cv[anchor]
        out[i] = (cpv[i + 1] - cpv[anchor]) / vol if vol > 0 else None
    return out
