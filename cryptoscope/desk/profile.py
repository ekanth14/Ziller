"""Where the market agreed on price: volume profile and TPO (time at price) per UTC day, and over all days shown.

  POC          the price with the most volume (or time)
  value area   the range around it that holds 70%; VAH / VAL are its edges
  TPO          one mark per price step for every 30 minutes that traded there
  single print a price step touched in only one half hour, inside the day's range: price ran through without trade
  poor high    the day's extreme was touched in two or more half hours: no clear rejection, often revisited
  naked POC    an earlier day's POC that price has not traded at since
A candle's volume is spread evenly over its range, so steps are approximate; use the footprint panel for exact trades.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence

from cryptoscope.desk.footprint import nice

DAY, HALF = 86400, 1800


def _area(v: Sequence[float], share: float = 0.7) -> tuple:
    """(POC, low edge, high edge) as indexes. Equal maxima are common in TPO counts: the one nearest the middle wins."""
    top, mid = max(v), (len(v) - 1) / 2
    poc = min((i for i, x in enumerate(v) if x >= top * (1 - 1e-9)), key=lambda i: abs(i - mid))
    lo = hi = poc
    acc, total = v[poc], sum(v)
    while acc < share * total and (lo > 0 or hi < len(v) - 1):
        down, up = v[lo - 1] if lo > 0 else -1, v[hi + 1] if hi < len(v) - 1 else -1
        if up > down or (up == down and hi - poc <= poc - lo):
            hi += 1
            acc += up
        else:
            lo -= 1
            acc += down
    return poc, lo, hi


def profile(c: Sequence[Dict[str, float]], step: float) -> Optional[Dict[str, Any]]:
    if not c:
        return None
    lo, hi = min(b["low"] for b in c), max(b["high"] for b in c)
    first, n = math.floor(lo / step), math.floor(hi / step) - math.floor(lo / step) + 1
    vol, tpo = [0.0] * n, [set() for _ in range(n)]
    for b in c:
        i, j = math.floor(b["low"] / step) - first, math.floor(b["high"] / step) - first
        for x in range(i, j + 1):
            vol[x] += b["volume"] / (j - i + 1)
            tpo[x].add(int(b["open_time"] // HALF))
    price = lambda x: (first + x + 0.5) * step  # noqa: E731
    marks = [len(s) for s in tpo]
    poc, val, vah = (price(x) for x in _area(vol))
    tpoc, tval, tvah = (price(x) for x in _area(marks))
    singles, run = [], []
    for x in range(1, n - 1):
        if marks[x] == 1:
            run.append(x)
        elif run:
            singles.append(run)
            run = []
    if run:
        singles.append(run)
    return {"low": lo, "high": hi, "poc": poc, "val": val, "vah": vah,
            "tpo_poc": tpoc, "tpo_val": tval, "tpo_vah": tvah,
            "levels": [[price(x), vol[x], marks[x]] for x in range(n)],
            "singles": [[price(r[0]), price(r[-1])] for r in singles if len(r) >= 2],
            "poor_high": marks[-1] >= 2, "poor_low": marks[0] >= 2}


def build(c: Sequence[Dict[str, float]], rows: int = 60) -> Dict[str, Any]:
    """`c`: 5-minute candles, oldest first."""
    if len(c) < 24:
        raise ValueError("needs at least two hours of 5-minute candles")
    lo, hi = min(b["low"] for b in c), max(b["high"] for b in c)
    step = nice((hi - lo) / rows)
    days: Dict[int, List[Dict[str, float]]] = {}
    for b in c:
        days.setdefault(int(b["open_time"] // DAY), []).append(b)
    out, last = [], max(days)
    for d in sorted(days):
        if len(days[d]) < 12:
            continue
        p = profile(days[d], step)
        later = [b for x in days if x > d for b in days[x]]
        whole = days[d][0]["open_time"] % DAY < 300
        ib = days[d][:12]
        p.update(day=d * DAY, complete=whole and d != last, today=d == last,
                 naked_poc=bool(later) and not any(b["low"] <= p["poc"] <= b["high"] for b in later),
                 opening_range=[min(b["low"] for b in ib), max(b["high"] for b in ib)] if whole else None)
        out.append(p)
    total, px = profile(c, step), c[-1]["close"]
    where = "above" if px > total["vah"] else "below" if px < total["val"] else "inside"
    return {"price": px, "step": step, "days": out, "range": total, "where": where, "method": __doc__,
            "naked": [{"day": p["day"], "price": p["poc"], "distance": p["poc"] / px - 1} for p in out if p["naked_poc"]]}
