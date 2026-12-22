"""Daily trading plan per coin (idea from day-trader-skill: a written plan before the session; independent code).

For each coin the fleet trades, from closed candles only:
  levels       previous UTC day high / low / close, the last 7 days' high / low, today's open, today's opening range
               (first hour, 00:00-01:00 UTC), today's session VWAP; each with its distance from the price
  volatility   daily ATR(14) as % of price, and how today's range so far compares with it
  bias         from the 1h chart digest: EMA stack, SMC structure, regime -> LONG BIAS / NEUTRAL / STAND ASIDE
  conditions   reasons to stand aside or trade smaller: a protection lock on the coin, the bear regime (budgets
               halved), volatility over 2x its 30-day median, price already more than 1 ATR from today's open
               (chasing), price within 0.25 ATR under the previous day's high (into resistance)

The plan only describes. The fleet's own rules (Risk Guard, protections, controllers) still decide every trade.
"""
from __future__ import annotations

import json
import statistics
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

DAY = 86400


def _atr(c: Sequence[Dict[str, float]], n: int = 14) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(c)
    if len(c) <= n:
        return out
    trs = [c[0]["high"] - c[0]["low"]] + [max(b["high"] - b["low"], abs(b["high"] - a["close"]), abs(b["low"] - a["close"]))
                                         for a, b in zip(c, c[1:])]
    atr = sum(trs[1:n + 1]) / n
    out[n] = atr
    for i in range(n + 1, len(c)):
        atr = (atr * (n - 1) + trs[i]) / n
        out[i] = atr
    return out


def coin_plan(symbol: str, daily: Sequence[Dict[str, float]], intraday: Sequence[Dict[str, float]],
              digest: Optional[Dict[str, Any]] = None, locked: bool = False, lock_reasons: Sequence[str] = (),
              regime: Optional[str] = None, now: Optional[float] = None) -> Dict[str, Any]:
    now = now or time.time()
    today = int(now // DAY) * DAY
    done = [b for b in daily if b["open_time"] + DAY <= today + 1e-6]       # completed UTC days only
    if len(done) < 16 or not intraday:
        return {"symbol": symbol, "status": "NO_DATA"}
    prev = done[-1]
    wk = done[-7:]
    atrs = [a for a in _atr(done) if a is not None]
    atr = atrs[-1]
    atr_med = statistics.median(atrs[-30:]) if atrs else None
    td = [b for b in intraday if b["open_time"] >= today]
    price = intraday[-1]["close"]
    t_open = td[0]["open"] if td else price
    orange = [b for b in td if b["open_time"] < today + 3600]
    or_hi = max(b["high"] for b in orange) if orange else None
    or_lo = min(b["low"] for b in orange) if orange else None
    pv = sum((b["high"] + b["low"] + b["close"]) / 3 * (b.get("volume") or 0) for b in td)
    vv = sum((b.get("volume") or 0) for b in td)
    vwap = pv / vv if vv > 0 else None
    day_range = (max(b["high"] for b in td) - min(b["low"] for b in td)) if td else 0.0

    def lvl(name, v):
        return None if v is None else {"name": name, "price": v, "dist": round(v / price - 1, 5)}
    levels = [x for x in (lvl("prev day high", prev["high"]), lvl("prev day low", prev["low"]),
                          lvl("prev day close", prev["close"]), lvl("7-day high", max(b["high"] for b in wk)),
                          lvl("7-day low", min(b["low"] for b in wk)), lvl("today open", t_open),
                          lvl("opening range high", or_hi), lvl("opening range low", or_lo),
                          lvl("session VWAP", vwap)) if x is not None]
    levels.sort(key=lambda x: -x["price"])

    bias, why = "NEUTRAL", []
    if digest and digest.get("status") == "OK":
        stack, smc = digest["trend"]["ema_stack"], digest["smc"]["trend"]
        if stack == "bull" and smc == "bull":
            bias = "LONG BIAS"
        elif stack == "bear" or smc == "bear":
            bias = "STAND ASIDE"
        why.append(f"1h EMA stack {stack}, SMC {smc}, regime {digest['trend']['regime']}")
    conds: List[str] = []
    if locked:
        conds.append("protection lock: " + "; ".join(lock_reasons)[:160])
    if regime == "bear":
        conds.append("bear regime: strategy budgets are halved")
    if atr_med and atr > 2 * atr_med:
        conds.append(f"volatility {atr / atr_med:.1f}x its 30-day median: trade smaller")
    if atr and abs(price - t_open) > atr:
        conds.append("price more than 1 ATR from today's open: do not chase")
    if atr and 0 <= prev["high"] - price <= 0.25 * atr:
        conds.append("just under the previous day's high: into resistance")
    if locked or bias == "STAND ASIDE":
        verdict = "STAND ASIDE"
    elif conds:
        verdict = "CAUTION"
    else:
        verdict = bias
    return {"symbol": symbol, "status": "OK", "price": price, "verdict": verdict, "bias": bias, "why": why,
            "conditions": conds, "levels": levels, "atr_pct": round(atr / price, 5),
            "atr_vs_median": round(atr / atr_med, 2) if atr_med else None,
            "range_used": round(day_range / atr, 2) if atr else None}


def build(symbols: Sequence[str], klines: Callable[[str, str, int], List[Dict[str, float]]],
          runtime: Optional[Path] = None, digest_fn: Optional[Callable[..., Dict[str, Any]]] = None,
          now: Optional[float] = None, progress: Callable[[str], None] = lambda _t: None) -> Dict[str, Any]:
    from cryptoscope.agents.chart_digest import digest as make_digest
    now = now or time.time()
    locks: Dict[str, List[str]] = {}
    regime = None
    if runtime is not None:
        try:
            from cryptoscope.execution.protections import read_status
            st = read_status(str(runtime / "protections.json"))
            for lk in st.get("locks", []):
                locks.setdefault(lk.get("pair", "*"), []).append(lk.get("reason", ""))
        except Exception:
            pass
        try:
            regime = json.loads((runtime / "regime.json").read_text(encoding="utf-8")).get("regime")
        except (OSError, ValueError):
            regime = None
    out = []
    for sym in symbols[:20]:
        progress(f"plan {sym}")
        try:
            daily = klines(sym, "1d", 60)
            intra = [b for b in klines(sym, "15m", 200) if b["open_time"] + 900 <= now]
            hourly = [b for b in klines(sym, "1h", 300) if b["open_time"] + 3600 <= now]
            dg = (digest_fn or make_digest)(hourly, sym, "1h")
            lk = locks.get(sym, []) + locks.get("*", [])
            out.append(coin_plan(sym, daily, intra, dg, bool(lk), lk, regime, now))
        except Exception as err:
            out.append({"symbol": sym, "status": "ERROR", "error": type(err).__name__})
    order = {"LONG BIAS": 0, "NEUTRAL": 1, "CAUTION": 2, "STAND ASIDE": 3}
    out.sort(key=lambda p: (order.get(p.get("verdict"), 9), p["symbol"]))
    return {"status": "OK", "at": now, "date_utc": time.strftime("%Y-%m-%d", time.gmtime(now)), "regime": regime,
            "coins": out, "method": __doc__}
