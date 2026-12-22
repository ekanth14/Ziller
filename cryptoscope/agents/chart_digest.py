"""Chart digest: what a trader reads off a chart, as structured facts an AI agent can use
(idea from "tradingview-indicator-for-ai-agents"; independent code, no TradingView dependency).

An LLM is bad at reading raw candles and good at reasoning over a few labelled facts. The digest turns the last
closed candles into: trend (EMA 20/50/200 and the EMA50 slope), momentum (RSI 14), volatility (ATR 14 % of price,
Bollinger %B), participation (volume z-score), regime (Kaufman efficiency ratio over 20 bars), Smart Money Concepts
state (structure, last BOS / CHoCH, dealing-range position, open fair value gaps, active order block), liquidity
(nearest equal-low / equal-high pools, last sweep), the previous day's high / low, and optionally an order-flow
footprint summary. Every number uses closed bars only.

The digest is context for the debate, which can only veto; it never creates or sizes a trade.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence

Candles = Sequence[Dict[str, float]]


def _ema(xs: Sequence[float], n: int) -> List[float]:
    k, out = 2.0 / (n + 1), []
    for i, x in enumerate(xs):
        out.append(x if i == 0 else out[-1] + k * (x - out[-1]))
    return out


def _rsi(cl: Sequence[float], n: int = 14) -> Optional[float]:
    if len(cl) <= n:
        return None
    gains = losses = 0.0
    for a, b in zip(cl[:n], cl[1:n + 1]):
        d = b - a
        gains, losses = gains + max(d, 0), losses + max(-d, 0)
    ag, al = gains / n, losses / n
    for a, b in zip(cl[n:], cl[n + 1:]):
        d = b - a
        ag, al = (ag * (n - 1) + max(d, 0)) / n, (al * (n - 1) + max(-d, 0)) / n
    return 100.0 if al == 0 else 100 - 100 / (1 + ag / al)


def _atr_pct(c: Candles, n: int = 14) -> Optional[float]:
    if len(c) <= n:
        return None
    trs = [max(b["high"] - b["low"], abs(b["high"] - a["close"]), abs(b["low"] - a["close"])) for a, b in zip(c, c[1:])]
    atr = sum(trs[:n]) / n
    for tr in trs[n:]:
        atr = (atr * (n - 1) + tr) / n
    return atr / c[-1]["close"]


def _er(cl: Sequence[float], n: int = 20) -> Optional[float]:
    if len(cl) <= n:
        return None
    path = sum(abs(b - a) for a, b in zip(cl[-n - 1:-1], cl[-n:]))
    return abs(cl[-1] - cl[-n - 1]) / path if path > 0 else 0.0


def digest(c: Candles, symbol: str = "", interval: str = "", footprint: Optional[Dict[str, Any]] = None,
           k: int = 3) -> Dict[str, Any]:
    """Structured facts from closed candles (oldest first). Needs ~60 bars; more gives EMA200 and better SMC."""
    if len(c) < 30:
        return {"status": "TOO_SHORT", "bars": len(c)}
    from cryptoscope.desk.smc import liquidity, previous_period_levels, structure
    cl = [b["close"] for b in c]
    last = cl[-1]
    e20, e50 = _ema(cl, 20), _ema(cl, 50)
    e200 = _ema(cl, 200) if len(cl) >= 200 else None
    slope50 = (e50[-1] / e50[-6] - 1) if len(e50) > 6 else None
    if e200 is not None:
        stack = "bull" if last > e20[-1] > e50[-1] > e200[-1] else "bear" if last < e20[-1] < e50[-1] < e200[-1] else "mixed"
    else:
        stack = "bull" if last > e20[-1] > e50[-1] else "bear" if last < e20[-1] < e50[-1] else "mixed"
    rsi = _rsi(cl)
    atr = _atr_pct(c)
    w = cl[-20:]
    mu = sum(w) / len(w)
    sd = math.sqrt(sum((x - mu) ** 2 for x in w) / len(w))
    pct_b = (last - (mu - 2 * sd)) / (4 * sd) if sd > 0 else None
    vols = [b.get("volume", 0.0) or 0.0 for b in c[-21:-1]]
    vmu = sum(vols) / len(vols) if vols else 0.0
    vsd = math.sqrt(sum((v - vmu) ** 2 for v in vols) / len(vols)) if vols else 0.0
    vz = ((c[-1].get("volume", 0.0) or 0.0) - vmu) / vsd if vsd > 0 else None
    er = _er(cl)
    regime = None
    if er is not None:
        rising = slope50 is not None and slope50 > 0
        regime = "trend" if er > 0.35 and last > e50[-1] and rising else "range" if er < 0.20 else "mixed"

    st = structure(c, k)
    s = st[-1]
    since_event, last_event = None, None
    for j in range(len(st) - 1, -1, -1):
        if st[j]["event"]:
            last_event, since_event = st[j]["event"], len(st) - 1 - j
            break
    fvgs = [f for f in s["fvgs"] if f[1] < last]
    lq = liquidity(c, k)
    below = [p for p in lq[-1]["sell_pools"] if p < last]
    above = [p for p in lq[-1]["buy_pools"] if p > last]
    sweep, since_sweep = None, None
    for j in range(len(lq) - 1, max(-1, len(lq) - 51), -1):
        if lq[j]["sweep"]:
            sweep, since_sweep = lq[j]["sweep"], len(lq) - 1 - j
            break
    pd = previous_period_levels(c)[-1] if c[-1].get("open_time") else {}

    def rel(x):
        return None if x is None else round(x / last - 1, 5)

    out: Dict[str, Any] = {
        "status": "OK", "symbol": symbol, "interval": interval, "bars": len(c), "close": last,
        "change_1": round(cl[-1] / cl[-2] - 1, 5), "change_24": round(cl[-1] / cl[-25] - 1, 5) if len(cl) > 25 else None,
        "trend": {"ema_stack": stack, "above_ema200": (last > e200[-1]) if e200 else None,
                  "ema50_slope_5": round(slope50, 5) if slope50 is not None else None, "regime": regime,
                  "efficiency_ratio_20": round(er, 3) if er is not None else None},
        "momentum": {"rsi14": round(rsi, 1) if rsi is not None else None},
        "volatility": {"atr14_pct": round(atr, 5) if atr is not None else None,
                       "bollinger_pct_b": round(pct_b, 3) if pct_b is not None else None},
        "volume": {"zscore_20": round(vz, 2) if vz is not None else None},
        "smc": {"trend": s["trend"], "last_event": last_event, "bars_since_event": since_event,
                "range_pos": round(s["range_pos"], 3) if s["range_pos"] is not None else None,
                "zone": None if s["range_pos"] is None else ("discount" if s["range_pos"] < 0.5 else "premium"),
                "open_fvgs_below": len(fvgs), "nearest_fvg_top_rel": rel(max(f[1] for f in fvgs)) if fvgs else None,
                "order_block_rel": [rel(s["ob"][0]), rel(s["ob"][1])] if s["ob"] else None},
        "liquidity": {"sell_side_below_rel": rel(max(below)) if below else None,
                      "buy_side_above_rel": rel(min(above)) if above else None,
                      "last_sweep": sweep, "bars_since_sweep": since_sweep},
        "levels": {"prev_day_high_rel": rel(pd.get("prev_high")), "prev_day_low_rel": rel(pd.get("prev_low"))},
    }
    from cryptoscope.desk.candle_patterns import PATTERNS, detect
    out["candles"] = [PATTERNS[k][0] for k in detect(c, len(c) - 1)]   # TA-Lib-style patterns on the last closed bar
    if footprint:
        out["order_flow"] = {k2: footprint.get(k2) for k2 in ("buy_share", "recent_cvd_divergence", "stacked_buy_bars",
                                                              "stacked_sell_bars", "absorption_bars")}
    out["facts"] = facts(out)
    return out


def facts(d: Dict[str, Any]) -> List[str]:
    """Plain sentences, strongest first; what the debate prompt shows."""
    f: List[str] = []
    t, m, v, smc, lq = d["trend"], d["momentum"], d["volatility"], d["smc"], d["liquidity"]
    f.append(f"EMA stack {t['ema_stack']}" + ("" if t["above_ema200"] is None else
                                               f", price {'above' if t['above_ema200'] else 'below'} EMA200")
             + (f", regime {t['regime']} (ER {t['efficiency_ratio_20']})" if t["regime"] else ""))
    if m["rsi14"] is not None:
        tag = " overbought" if m["rsi14"] >= 70 else " oversold" if m["rsi14"] <= 30 else ""
        f.append(f"RSI14 {m['rsi14']}{tag}")
    if v["atr14_pct"] is not None:
        f.append(f"ATR14 {v['atr14_pct'] * 100:.2f}% of price")
    if smc["trend"]:
        ev = f", last {smc['last_event']} {smc['bars_since_event']} bars ago" if smc["last_event"] else ""
        zone = f", in {smc['zone']} ({smc['range_pos']})" if smc["zone"] else ""
        f.append(f"SMC structure {smc['trend']}{ev}{zone}")
    if lq["last_sweep"]:
        f.append(f"{lq['last_sweep'].replace('_', '-')} liquidity swept {lq['bars_since_sweep']} bars ago")
    if lq["sell_side_below_rel"] is not None:
        f.append(f"equal lows {abs(lq['sell_side_below_rel']) * 100:.2f}% below")
    if lq["buy_side_above_rel"] is not None:
        f.append(f"equal highs {lq['buy_side_above_rel'] * 100:+.2f}% above")
    lv = d["levels"]
    if lv["prev_day_high_rel"] is not None:
        f.append(f"prev-day high {lv['prev_day_high_rel'] * 100:+.2f}%, low {lv['prev_day_low_rel'] * 100:+.2f}%")
    if d.get("candles"):
        f.append("last bar: " + ", ".join(d["candles"]).lower())
    of = d.get("order_flow")
    if of and of.get("recent_cvd_divergence"):
        f.append(f"order flow: {of['recent_cvd_divergence']} CVD divergence")
    if d["volume"]["zscore_20"] is not None and abs(d["volume"]["zscore_20"]) >= 2:
        f.append(f"volume z-score {d['volume']['zscore_20']}")
    return f


def to_text(d: Dict[str, Any], limit: int = 700) -> str:
    if d.get("status") != "OK":
        return ""
    head = f"{d['symbol']} {d['interval']} close {d['close']}: "
    return (head + "; ".join(d["facts"]))[:limit]


def live(symbol: str, interval: str = "15m", bars: int = 300, fetch=None) -> Dict[str, Any]:
    """Digest from Binance public klines; the still-open last candle is dropped."""
    import time as _t
    from cryptoscope.desk.engine import INTERVALS
    if fetch is None:
        from cryptoscope.desk.feed import fetch_klines as fetch
    if interval not in INTERVALS:
        raise ValueError("Unsupported interval")
    c = [b for b in fetch(symbol, interval, bars) if b["open_time"] + INTERVALS[interval] <= _t.time()]
    return digest(c, symbol, interval)
