"""Order blocks with a life story: each zone's state now, every broken zone kept, and whether zones worked at all.

Charts that redraw show only the zones that held. Here a zone, once made, is never moved or removed:

  CANDIDATE    at a structure break (desk/smc.py): the last opposite candle before the move
  ACTIVE       the move away from it reached 1.5 x ATR within 5 bars. Otherwise REJECTED
  MITIGATED    price has traded back into it, without a close beyond it
  BREAKER      a close went through it: the zone failed and now counts for the other side
  ARCHIVED     the breaker was closed back through as well: finished, kept with its dates

Every state uses bars up to that moment only, so what was shown yesterday is still there today.

Did it work? At the first return to a zone the outcome is HELD when price moves one zone height away from it before it
crosses the zone, BROKE otherwise. By luck alone that is about one in two, so the same count is made for `placebo`
levels of the same height, placed at half an ATR from ordinary bars, and only a difference of 3 standard errors counts.
(On 160 random price series both held 42.0% of the time.)
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence

from cryptoscope.desk.smc import structure

DISPLACEMENT_ATR = 1.5
CONFIRM_BARS = 5
OUTCOME_BARS = 60


def atr(c: Sequence[Dict[str, float]], n: int = 14) -> List[float]:
    out, a = [], 0.0
    for i, b in enumerate(c):
        tr = b["high"] - b["low"] if not i else max(b["high"] - b["low"], abs(b["high"] - c[i - 1]["close"]),
                                                   abs(b["low"] - c[i - 1]["close"]))
        a = tr if not i else (a * min(i, n - 1) + tr) / min(i + 1, n)
        out.append(a)
    return out


def _outcome(c: Sequence[Dict[str, float]], bull: bool, low: float, high: float, start: int) -> Optional[Dict[str, Any]]:
    """First touch of the zone from outside at or after bar `start`, and how it ended."""
    h = high - low
    for i in range(start, len(c)):
        if (c[i]["low"] <= high) if bull else (c[i]["high"] >= low):
            for j in range(i, min(len(c), i + OUTCOME_BARS)):
                if (c[j]["low"] <= low) if bull else (c[j]["high"] >= high):
                    return {"touched": i, "ended": j, "result": "BROKE"}
                # the touch bar's own extreme may have come before the touch: not counted
                if j > i and ((c[j]["high"] >= high + h) if bull else (c[j]["low"] <= low - h)):
                    return {"touched": i, "ended": j, "result": "HELD"}
            return {"touched": i, "ended": None, "result": "OPEN"}
    return None


def zones(c: Sequence[Dict[str, float]], k: int = 3) -> List[Dict[str, Any]]:
    a, st, out = atr(c), structure(c, k), []
    waiting: List[Dict[str, Any]] = []
    for i, b in enumerate(c):
        for z in out:
            if z["state"] in ("REJECTED", "ARCHIVED") or z["made_at"] >= i:
                continue
            _advance(z, b, i)
        for z in list(waiting):
            bull = z["side"] == "bull"
            move = (b["high"] - z["high"]) if bull else (z["low"] - b["low"])
            if move >= DISPLACEMENT_ATR * z["atr"]:
                z.update(state="ACTIVE", confirmed_at=i)
                z["log"].append([i, "ACTIVE"])
                waiting.remove(z)
            elif i - z["made_at"] >= CONFIRM_BARS or z["state"] != "CANDIDATE":
                z["state"] = "REJECTED"
                z["log"].append([i, "REJECTED"])
                waiting.remove(z)
        ev = st[i]["event"]
        if ev:
            bull = ev.endswith("up")
            swing = st[i - 1]["swing_low" if bull else "swing_high"]
            for j in range(i - 1, max(-1, i - 60), -1):
                if (c[j]["close"] < c[j]["open"]) if bull else (c[j]["close"] > c[j]["open"]):
                    z = {"side": "bull" if bull else "bear", "low": c[j]["low"], "high": c[j]["high"], "origin": j,
                         "made_at": i, "atr": a[j], "event": ev, "state": "CANDIDATE", "touches": 0, "depth": 0.0,
                         "log": [[i, "CANDIDATE"]]}
                    if z["high"] > z["low"] and not any(o["origin"] == j and o["side"] == z["side"] for o in out):
                        out.append(z)
                        waiting.append(z)
                    break
                if swing is not None and ((c[j]["low"] <= swing) if bull else (c[j]["high"] >= swing)):
                    break                                      # past the swing that started the move: no zone in this leg
    for z in out:
        if "confirmed_at" in z:
            z["outcome"] = _outcome(c, z["side"] == "bull", z["low"], z["high"], z["confirmed_at"] + 1)
    return out


def _advance(z: Dict[str, Any], b: Dict[str, float], i: int) -> None:
    bull, lo, hi, state = z["side"] == "bull", z["low"], z["high"], z["state"]
    if state in ("CANDIDATE", "ACTIVE", "MITIGATED"):
        if (b["close"] < lo) if bull else (b["close"] > hi):
            state = "REJECTED" if state == "CANDIDATE" else "BREAKER"
        elif state != "CANDIDATE" and ((b["low"] <= hi) if bull else (b["high"] >= lo)):
            z["touches"] += 1
            reach = (hi - b["low"]) if bull else (b["high"] - lo)
            z["depth"] = max(z["depth"], min(1.0, reach / (hi - lo)))
            state = "MITIGATED"
    elif state == "BREAKER" and ((b["close"] > hi) if bull else (b["close"] < lo)):
        state = "ARCHIVED"
    if state != z["state"]:
        z["state"] = state
        z["log"].append([i, state])


def placebo(c: Sequence[Dict[str, float]], real: Sequence[Dict[str, Any]], every: int = 4) -> List[str]:
    """Outcomes of ordinary levels with the real zones' heights (in ATR), on both sides, by the same rules."""
    shapes = [((z["high"] - z["low"]) / z["atr"], z["side"]) for z in real if "confirmed_at" in z and z["atr"] > 0]
    if not shapes:
        return []
    a, out = atr(c), []
    for n, i in enumerate(range(20, len(c) - 2, every)):
        h, side = shapes[n % len(shapes)]
        bull, edge, size = side == "bull", c[i]["close"], h * a[i]
        lo, hi = (edge - a[i] / 2 - size, edge - a[i] / 2) if bull else (edge + a[i] / 2, edge + a[i] / 2 + size)
        o = _outcome(c, bull, lo, hi, i + 1)
        if o and o["result"] != "OPEN":
            out.append(o["result"])
    return out


def scorecard(c: Sequence[Dict[str, float]], real: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    done = [z["outcome"]["result"] for z in real if z.get("outcome") and z["outcome"]["result"] != "OPEN"]
    base = placebo(c, real)
    n, m = len(done), len(base)
    if n < 10 or m < 20:
        return {"zones": n, "held": None, "placebo": None, "verdict": f"only {n} finished zones: too few to judge"}
    p, q = done.count("HELD") / n, base.count("HELD") / m
    both = (p * n + q * m) / (n + m)              # pooled: with few zones, p itself understates the error
    z = (p - q) / math.sqrt(max(1e-9, both * (1 - both) * (1 / n + 1 / m)))
    verdict = ("these zones held more often than ordinary levels" if z >= 3 else
               "these zones held LESS often than ordinary levels" if z <= -3 else
               "no better than ordinary levels: a drawing aid here, not an edge")
    return {"zones": n, "held": p, "placebo": q, "placebo_n": m, "z": z, "verdict": verdict}


def report(c: Sequence[Dict[str, float]], k: int = 3) -> Dict[str, Any]:
    if len(c) < 100:
        raise ValueError("needs at least 100 candles")
    zs, last = zones(c, k), c[-1]["close"]
    t = lambda i: c[i]["open_time"] if i is not None else None  # noqa: E731
    view = []
    for z in zs:
        o = z.get("outcome")
        view.append({**{x: z[x] for x in ("side", "low", "high", "state", "touches", "depth", "event")},
                     "from": t(z["origin"]), "made": t(z["made_at"]), "log": [[t(i), s] for i, s in z["log"]],
                     "distance": (z["high"] if z["side"] == "bull" else z["low"]) / last - 1,
                     "outcome": o["result"] if o else None})
    count = {s: sum(1 for z in zs if z["state"] == s)
             for s in ("CANDIDATE", "ACTIVE", "MITIGATED", "BREAKER", "ARCHIVED", "REJECTED")}
    live = [z for z in view if z["state"] in ("CANDIDATE", "ACTIVE", "MITIGATED", "BREAKER")]
    return {"price": last, "counts": count, "live": sorted(live, key=lambda z: abs(z["distance"]))[:12],
            "archive": [z for z in view if z["state"] in ("ARCHIVED", "REJECTED", "BREAKER")][::-1][:40],
            "score": scorecard(c, zs), "method": __doc__}
