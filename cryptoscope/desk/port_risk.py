"""Portfolio risk of the fleet's open positions (Bloomberg PORT / Riskfolio-Lib idea, independent implementation).

From the open positions' USD values and 30 days of closed 1h bars:
  volatility        annualised and daily portfolio volatility from the sample covariance of 1h log returns
  VaR / CVaR 95 %   1-day historical simulation: today's weights applied to every past day's returns (24 x 1h summed);
                    CVaR is the mean of the worst 5 % of those days (the "expected shortfall")
  risk contribution each position's share of portfolio variance, w_i (S w)_i / w' S w (sums to 100 %); a coin
                    whose risk share is far above its money share is where the book's risk really sits
  diversification   sum of the stand-alone volatilities / portfolio volatility (1 = no diversification)
  correlation       average pairwise correlation and the most correlated pair
  stop loss         what the book loses if every position hits its stop at once (the RiskBot "heat" cap's view)
Long-only spot, so weights are the positions' USD values / NAV. Report only.
"""
from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional, Sequence

import numpy as np


def _log_returns(c: Sequence[Dict[str, float]]) -> Dict[float, float]:
    return {b["open_time"]: math.log(b["close"] / a["close"]) for a, b in zip(c, c[1:]) if a["close"] > 0 and b["close"] > 0}


def analyse(positions: Dict[str, Dict[str, float]], candles: Dict[str, Sequence[Dict[str, float]]], nav: float,
            bars_per_day: int = 24) -> Dict[str, Any]:
    """positions: {symbol: {usd, stop (price, optional), price (optional)}}; candles: {symbol: 1h bars}."""
    syms = [s for s in positions if s in candles and positions[s].get("usd", 0) > 0]
    if not syms:
        return {"status": "NO_POSITIONS", "positions": 0}
    rets = {s: _log_returns(candles[s]) for s in syms}
    times = sorted(set.intersection(*(set(r) for r in rets.values())))
    if len(times) < 48:
        return {"status": "TOO_SHORT", "bars": len(times)}
    R = np.array([[rets[s][t] for s in syms] for t in times])          # bars x coins
    usd = np.array([float(positions[s]["usd"]) for s in syms])
    w = usd / nav
    S = np.cov(R, rowvar=False) if len(syms) > 1 else np.array([[np.var(R[:, 0], ddof=1)]])
    var_p = float(w @ S @ w)
    vol_bar = math.sqrt(max(var_p, 0.0))
    contrib = (w * (S @ w)) / var_p if var_p > 0 else np.zeros_like(w)
    stand = np.sqrt(np.diag(S))
    div = float((w * stand).sum() / vol_bar) if vol_bar > 0 else None
    days = len(times) // bars_per_day
    day_pnl = sorted(float(R[i * bars_per_day:(i + 1) * bars_per_day].sum(axis=0) @ usd) for i in range(days))
    k = max(1, int(math.ceil(0.05 * days)))
    corr = np.corrcoef(R, rowvar=False) if len(syms) > 1 else np.array([[1.0]])
    pairs = [(syms[i], syms[j], float(corr[i, j])) for i in range(len(syms)) for j in range(i + 1, len(syms))]
    top = max(pairs, key=lambda p: p[2]) if pairs else None
    stop_loss = 0.0
    for s in syms:
        p = positions[s]
        if p.get("stop") and p.get("price"):
            stop_loss += float(p["usd"]) * max(0.0, 1 - float(p["stop"]) / float(p["price"]))
    rows = sorted(({"symbol": s, "usd": round(float(usd[i]), 2), "weight": round(float(w[i]), 4),
                    "risk_share": round(float(contrib[i]), 4), "vol_annual": round(float(stand[i]) * math.sqrt(24 * 365), 4)}
                   for i, s in enumerate(syms)), key=lambda r: -r["risk_share"])
    return {"status": "OK", "positions": len(syms), "bars": len(times), "days": days,
            "invested": round(float(usd.sum()), 2), "invested_share": round(float(w.sum()), 4),
            "vol_daily": round(vol_bar * math.sqrt(bars_per_day), 5),
            "vol_annual": round(vol_bar * math.sqrt(bars_per_day * 365), 4),
            "var95_1d_usd": round(-day_pnl[k - 1], 2) if days >= 20 else None,
            "cvar95_1d_usd": round(-sum(day_pnl[:k]) / k, 2) if days >= 20 else None,
            "diversification_ratio": round(div, 3) if div else None,
            "avg_correlation": round(sum(p[2] for p in pairs) / len(pairs), 3) if pairs else None,
            "most_correlated": {"a": top[0], "b": top[1], "corr": round(top[2], 3)} if top else None,
            "all_stops_loss_usd": round(stop_loss, 2), "all_stops_loss_share": round(stop_loss / nav, 5) if nav else None,
            "rows": rows}


def build(open_positions: Dict[str, Dict[str, float]], nav: float,
          klines: Callable[[str, str, int], List[Dict[str, float]]], now: Optional[float] = None,
          progress: Callable[[str], None] = lambda _t: None) -> Dict[str, Any]:
    import time
    now = now or time.time()
    candles = {}
    for s in open_positions:
        progress(f"candles {s}")
        try:
            candles[s] = [b for b in klines(s, "1h", 720) if b["open_time"] + 3600 <= now]
        except Exception:
            continue
    out = analyse(open_positions, candles, nav)
    out.update(nav=round(nav, 2), method=__doc__)
    return out
