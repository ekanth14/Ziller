"""Markouts: are the fleet's entries adversely selected? (Jane Street, "Toward a Broader Conception of Adverse
Selection": getting the trade you wanted often means it was a worse deal than it looked.)

For every entry fill (BUY) in the trading journal, the mid-price path after the fill, from 1-minute closes:
    markout(h) = close h minutes after the fill / fill price - 1      (in basis points; + = price went our way)
measured at h = 1, 5, 15 and 60 minutes. Averaged over all entries with a t-statistic.

How to read it:
  * a negative 1-minute markout that recovers later = we pay for urgency (entering on the spike); maker entries or
    waiting one bar should help;
  * negative and getting worse = the signal itself is late / adversely selected: the move has happened when we buy;
  * positive at every horizon = the entries are well timed and the costs are the problem, not the timing.
Research only: nothing here changes an order.
"""
from __future__ import annotations

import math
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

HORIZONS = (1, 5, 15, 60)


def entries(journal: Path, since: float = 0.0, limit: int = 400) -> List[Dict[str, Any]]:
    if not Path(journal).exists():
        return []
    with closing(sqlite3.connect(Path(journal).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
        rows = db.execute("SELECT timestamp, symbol, fill_price, fee_usd, slippage_pct FROM fills WHERE side = 'BUY' "
                          "AND timestamp >= ? ORDER BY timestamp DESC LIMIT ?", (since, limit)).fetchall()
    return [{"t": float(t), "symbol": s, "price": float(p), "fee_usd": f, "slippage_pct": sl} for t, s, p, f, sl in rows if p]


def markout(fill_t: float, price: float, minutes: Sequence[Dict[str, float]]) -> Dict[int, Optional[float]]:
    """1m bars (oldest first) covering the fill. For horizon h: the close of the bar that opens h minutes after the
    fill's own minute, i.e. a price between h and h + 1 minutes after the fill (never one from before it)."""
    out: Dict[int, Optional[float]] = {}
    base = math.floor(fill_t / 60) * 60
    by_t = {b["open_time"]: b["close"] for b in minutes}
    for h in HORIZONS:
        c = by_t.get(base + h * 60)
        out[h] = round((c / price - 1) * 1e4, 2) if c else None
    return out


def _stats(xs: List[float]) -> Dict[str, Any]:
    n = len(xs)
    if not n:
        return {"n": 0, "mean_bp": None, "t": None}
    m = sum(xs) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1)) if n > 1 else 0.0
    return {"n": n, "mean_bp": round(m, 2), "median_bp": round(sorted(xs)[n // 2], 2),
            "t": round(m / (sd / math.sqrt(n)), 2) if sd > 0 else None, "share_positive": round(sum(1 for x in xs if x > 0) / n, 3)}


def build(journal: Path, fetch_range: Callable[[str, str, float, float], List[Dict[str, float]]], since: float = 0.0,
          limit: int = 200, now: Optional[float] = None, progress: Callable[[str], None] = lambda _t: None) -> Dict[str, Any]:
    import time
    now = now or time.time()
    fills = [f for f in entries(journal, since, limit) if f["t"] + 61 * 60 <= now]   # all horizons have closed
    rows = []
    for i, f in enumerate(fills):
        if i % 10 == 0:
            progress(f"markouts {i}/{len(fills)}")
        try:
            bars = fetch_range(f["symbol"], "1m", f["t"] - 60, f["t"] + 62 * 60)
        except Exception:
            continue
        rows.append({**f, "markout": markout(f["t"], f["price"], bars)})
    summary = {h: _stats([r["markout"][h] for r in rows if r["markout"].get(h) is not None]) for h in HORIZONS}
    by_coin: Dict[str, List[float]] = {}
    for r in rows:
        if r["markout"].get(5) is not None:
            by_coin.setdefault(r["symbol"], []).append(r["markout"][5])
    coins = sorted(({"symbol": s, **_stats(v)} for s, v in by_coin.items()), key=lambda x: x["mean_bp"] or 0)
    m1, m60 = summary[1]["mean_bp"], summary[60]["mean_bp"]
    if m1 is None:
        verdict = "no entries with an hour of price history after them yet"
    elif m1 < 0 and (m60 or 0) > m1:
        verdict = "entries pay for urgency: price dips right after the fill, then recovers (try maker entries / waiting a bar)"
    elif m1 < 0:
        verdict = "entries look late: price keeps moving against the fill (the signal fires after the move)"
    else:
        verdict = "entries are not adversely selected at 1 minute"
    return {"status": "OK", "entries": len(rows), "horizons_min": list(HORIZONS), "summary": summary,
            "coins": coins[:30], "recent": rows[:25], "verdict": verdict, "method": __doc__}
