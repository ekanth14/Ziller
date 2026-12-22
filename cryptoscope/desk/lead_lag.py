"""Lead-lag: does Bitcoin move first and the altcoins follow? (Jane Street, "Visualizing information propagation in
markets": news and price moves reach related markets with a delay.)

For each coin, on closed bars shared with BTC, the cross-correlation of log returns
    c(k) = corr(BTC return at bar t - k, coin return at bar t),   k = -max_lag .. +max_lag
k > 0 means BTC LEADS by k bars; k < 0 means the coin leads. With n bars, |c| > 1.96 / sqrt(n) is significant at
about 5 % for one lag (a Bonferroni bar over the 2 max_lag + 1 lags tested is shown too).

Returns are first clipped at median +/- 5 MAD (robust sigma): on 5m bars a handful of 3-6 % moves otherwise set the
correlation by themselves (6 Dec: raw c(-4) 0.22 for SOL fell to 0.10 once clipped).

A lead must also be ASYMMETRIC: |c(k) - c(-k)| above sqrt(2) x the Bonferroni bar. Two coins that move together on
the same bar (c(0) ~ 0.9) and share a short-term reversal show matching c(+k) and c(-k); that is the pair's common
autocorrelation, not one leading the other (on 6 Dec every coin showed c(-2) ~ c(+2) ~ -0.13 on 5m bars).

What a trader reads from it: a significant c(+1) or c(+2) on 1m / 5m bars means part of each Bitcoin move reaches
the coin a bar later - the information is not priced at once. Whether that pays after fees is a separate question
(the Lab's gate); this panel only measures the delay. Research only.
"""
from __future__ import annotations

import math
from statistics import NormalDist
from typing import Any, Callable, Dict, List, Optional, Sequence


def _returns(c: Sequence[Dict[str, float]]) -> Dict[float, float]:
    out = {}
    for a, b in zip(c, c[1:]):
        if a["close"] > 0 and b["close"] > 0:
            out[b["open_time"]] = math.log(b["close"] / a["close"])
    return out


def _clip(r: Dict[float, float], k: float = 5.0) -> Dict[float, float]:
    if len(r) < 10:
        return r
    v = sorted(r.values())
    med = v[len(v) // 2]
    mad = sorted(abs(x - med) for x in v)[len(v) // 2] * 1.4826
    if mad <= 0:
        return r
    lo, hi = med - k * mad, med + k * mad
    return {t: min(hi, max(lo, x)) for t, x in r.items()}


def _corr(x: Sequence[float], y: Sequence[float]) -> Optional[float]:
    n = len(x)
    if n < 10:
        return None
    mx, my = sum(x) / n, sum(y) / n
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    if sxx <= 0 or syy <= 0:
        return None
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / math.sqrt(sxx * syy)


def cross_corr(lead: Sequence[Dict[str, float]], follow: Sequence[Dict[str, float]], max_lag: int = 5) -> Dict[str, Any]:
    rl, rf = _clip(_returns(lead)), _clip(_returns(follow))
    times = sorted(set(rl) & set(rf))
    a = [rl[t] for t in times]
    b = [rf[t] for t in times]
    n = len(times)
    out = {}
    for k in range(-max_lag, max_lag + 1):
        if k >= 0:
            x, y = a[:n - k] if k else a, b[k:]
        else:
            x, y = a[-k:], b[:n + k]
        c = _corr(x, y)
        out[k] = None if c is None else round(c, 4)
    bar = 1.96 / math.sqrt(n) if n else None
    tests = 2 * max_lag + 1
    bonf = NormalDist().inv_cdf(1 - 0.025 / tests) / math.sqrt(n) if n else None
    lagged = {k: v for k, v in out.items() if k != 0 and v is not None}
    best = max(lagged, key=lambda k: abs(lagged[k])) if lagged else None
    sig = bool(best and bonf and abs(lagged[best]) > bonf)
    mirror = out.get(-best) if best else None
    asym = round(lagged[best] - mirror, 4) if best and mirror is not None else None
    lead = sig and asym is not None and abs(asym) > math.sqrt(2) * bonf
    return {"bars": n, "corr": out, "same_bar": out.get(0), "best_lag": best, "best_corr": lagged.get(best),
            "bar_5pct": round(bar, 4) if bar else None, "bar_bonferroni": round(bonf, 4) if bonf else None,
            "asymmetry": asym, "symmetric": bool(sig and not lead),
            "btc_leads": bool(lead and best > 0), "coin_leads": bool(lead and best < 0)}


def build(klines: Callable[[str, str, int], List[Dict[str, float]]], symbols: Sequence[str], interval: str = "5m",
          bars: int = 1000, lead: str = "BTCUSDT", max_lag: int = 5, now: Optional[float] = None,
          progress: Callable[[str], None] = lambda _t: None) -> Dict[str, Any]:
    import time
    from cryptoscope.desk.engine import INTERVALS
    if interval not in ("1m", "5m", "15m", "1h"):
        raise ValueError("Pick 1m, 5m, 15m or 1h")
    now = now or time.time()
    step = INTERVALS[interval]

    def closed(sym):
        return [x for x in klines(sym, interval, bars) if x["open_time"] + step <= now]
    progress(f"candles {lead}")
    ref = closed(lead)
    rows = []
    for sym in symbols:
        if sym == lead:
            continue
        progress(f"candles {sym}")
        try:
            r = cross_corr(ref, closed(sym), max_lag)
            rows.append({"symbol": sym, **r})
        except Exception as err:
            rows.append({"symbol": sym, "error": type(err).__name__})
    ok = [r for r in rows if "error" not in r]
    return {"status": "OK", "interval": interval, "lead": lead, "max_lag": max_lag, "coins": rows,
            "btc_leads": sum(1 for r in ok if r["btc_leads"]), "coin_leads": sum(1 for r in ok if r["coin_leads"]),
            "method": __doc__}
