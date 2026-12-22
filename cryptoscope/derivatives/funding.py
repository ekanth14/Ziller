"""Cross-exchange funding board: where the same coin pays different funding, and whether that survives the costs.

A carry trade is long the perpetual on the venue with the lowest funding and short on the one with the highest. The
price risk cancels; what is left is funding, and it is easy to fool yourself about it. So per coin:

  net per hour       short leg's hourly funding - long leg's hourly funding (each from its own settlement interval)
  round-trip cost    four taker fills walked through the live order books for the chosen size, plus the entry basis
                     when the long leg is the dearer one (a favourable basis is shown, never counted as income)
  breakeven hours    round-trip cost / net per hour. The board is ranked by this, not by the headline APR
  held up            share of the last 3 days in which the settled spread had the same sign, and its settled average
  liquidation        price move that liquidates each leg on its own at the chosen leverage: margin is separate per
                     venue, so one leg can be liquidated while the other is in profit

Research and paper only.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from cryptoscope.derivatives import venues as V

MAINTENANCE = 0.005         # maintenance margin; larger positions and small coins need more
MIN_VOLUME = 2e6            # USD per 24 h on each leg
HISTORY_H = 72.0


def walk(levels: Sequence[Tuple[float, float]], notional: float) -> Tuple[Optional[float], float]:
    """(average price, share filled) of a market order of `notional` USD through one side of a book."""
    left, cost, qty = notional, 0.0, 0.0
    for price, coins in levels:
        take = min(left, price * coins)
        cost += take
        qty += take / price
        left -= take
        if left <= 1e-9:
            break
    return (cost / qty if qty else None), (1 - left / notional if notional > 0 else 0.0)


def liquidation_moves(leverage: float, mmr: float = MAINTENANCE) -> Dict[str, float]:
    """Price move (fraction) at which an isolated leg is liquidated: a rise for the short, a fall for the long."""
    return {"short": (1 + 1 / leverage) / (1 + mmr) - 1, "long": -(1 - (1 - 1 / leverage) / (1 - mmr))}


def best_pair(rows: Sequence[Dict[str, Any]], min_volume: float = MIN_VOLUME) -> Optional[Dict[str, Any]]:
    rows = [r for r in rows if (r["volume_usd"] or 0) >= min_volume]
    if len(rows) < 2:
        return None
    lo, hi = min(rows, key=lambda r: r["hourly"]), max(rows, key=lambda r: r["hourly"])
    net = hi["hourly"] - lo["hourly"]
    if lo["venue"] == hi["venue"] or net <= 0:
        return None
    fees = 2 * (V.TAKER[lo["venue"]] + V.TAKER[hi["venue"]])
    return {"base": lo["base"], "long": lo, "short": hi, "net_hourly": net, "apr": net * 24 * 365, "fees": fees,
            "breakeven_h": fees / net, "cost": fees, "walked": False}


def shortlist(pairs: Sequence[Dict[str, Any]], n: int) -> List[Dict[str, Any]]:
    """Two thirds by fastest payback now, the rest by the volume of the thinner leg: ranked on today's rate alone the
    list is all one-day spikes, while the spreads that last tend to be in the liquid coins."""
    fast = list(pairs[:n - n // 3])
    thin = lambda p: min(p["long"]["volume_usd"] or 0, p["short"]["volume_usd"] or 0)  # noqa: E731
    rest = sorted((p for p in pairs if not any(p is q for q in fast)), key=thin, reverse=True)
    return fast + rest[:n - len(fast)]


def cost_with_books(pair: Dict[str, Any], notional: float, long_book: Dict, short_book: Dict) -> Dict[str, Any]:
    """Round-trip cost of `notional` USD per leg as a fraction of notional, from the live books on both sides."""
    mid = lambda b: (b["bids"][0][0] + b["asks"][0][0]) / 2  # noqa: E731
    lm, sm = mid(long_book), mid(short_book)
    fills = {"long_in": walk(long_book["asks"], notional), "long_out": walk(long_book["bids"], notional),
             "short_in": walk(short_book["bids"], notional), "short_out": walk(short_book["asks"], notional)}
    filled = min(f[1] for f in fills.values())
    slip = (abs(fills["long_in"][0] / lm - 1) + abs(fills["long_out"][0] / lm - 1)
            + abs(fills["short_in"][0] / sm - 1) + abs(fills["short_out"][0] / sm - 1))
    basis = (sm - lm) / ((sm + lm) / 2)          # > 0: the short leg is dearer, which helps when prices converge
    cost = pair["fees"] + slip + max(0.0, -basis)
    return {"walked": True, "slippage": slip, "basis": basis, "cost": cost, "breakeven_h": cost / pair["net_hourly"],
            "filled": filled}


def _hourly_series(settlements: Sequence[Tuple[float, float]], interval_h: float, start: float, end: float) -> List[float]:
    """Settled funding spread over the hours it was earned in, for the whole hours from start to end."""
    n = int((end - start) // 3600)
    out: List[Optional[float]] = [None] * n
    prev = None
    for t, rate in settlements:
        h = (t - prev) / 3600 if prev is not None and 0.5 <= (t - prev) / 3600 <= 24 else interval_h
        h = max(1.0, round(h))
        for k in range(int(h)):
            i = int((t - 60 - k * 3600 - start) // 3600)
            if 0 <= i < n:
                out[i] = rate / h
        prev = t
    return out  # type: ignore[return-value]


def held_up(pair: Dict[str, Any], long_hist: Sequence[Tuple[float, float]], short_hist: Sequence[Tuple[float, float]],
            now: float, hours: float = HISTORY_H) -> Dict[str, Any]:
    start = now - hours * 3600
    a = _hourly_series(long_hist, pair["long"]["interval_h"], start, now)
    b = _hourly_series(short_hist, pair["short"]["interval_h"], start, now)
    net = [y - x for x, y in zip(a, b) if x is not None and y is not None]
    if len(net) < 12:
        return {"hours": len(net), "share_positive": None, "settled_hourly": None}
    return {"hours": len(net), "share_positive": sum(1 for x in net if x > 0) / len(net),
            "settled_hourly": sum(net) / len(net), "settled_apr": sum(net) / len(net) * 24 * 365}


def refusal(p: Dict[str, Any]) -> Optional[str]:
    """None = worth a look: pays back within 3 days at the SETTLED rate, held its direction, and the books can take the
    size. Otherwise the first reason why not."""
    h, back = p.get("history") or {}, p.get("breakeven_settled_h")
    if any("delisting" in w for w in p["warnings"]):
        return "being delisted"
    if not p["walked"] or p["filled"] < 0.999:
        return "book too thin"
    if h.get("share_positive") is None:
        return "no history"
    if h["share_positive"] < 0.7:
        return "did not hold"
    return "slow to pay back" if not back or back > 72 else None


def warnings(p: Dict[str, Any], notional: float, leverage: float, now: float,
             delisting: Callable[[str], List[Dict[str, Any]]] = lambda _s: [],
             changed: Sequence[Dict[str, Any]] = ()) -> List[str]:
    out = []
    for side in ("long", "short"):
        r = p[side]
        if r["oi_usd"] is not None and notional > 0.01 * r["oi_usd"]:
            out.append(f"{side} leg is more than 1% of {r['venue']}'s open interest")
        if (r["volume_usd"] or 0) < 1e7:
            out.append(f"thin volume on {r['venue']} (${(r['volume_usd'] or 0) / 1e6:.1f}M in 24 h)")
    if p.get("filled") is not None and p["filled"] < 0.999:
        out.append(f"the order books only hold {p['filled']:.0%} of this size")
    h = p.get("history") or {}
    if h.get("share_positive") is not None:
        if h["share_positive"] < 0.7:
            out.append(f"paid in this direction only {h['share_positive']:.0%} of the last {h['hours']} h")
        elif h["settled_hourly"] <= 0 or p["net_hourly"] > 3 * h["settled_hourly"]:
            out.append("today's spread is a spike: more than 3x its 3-day settled average")
    elif "history" in p:
        out.append("no settled history to judge the spread")
    if leverage > 3:
        out.append(f"{leverage:g}x leverage: a {liquidation_moves(leverage)['short']:.0%} rise liquidates the short leg")
    if any(c["symbol"] in (p["long"]["symbol"], p["short"]["symbol"]) for c in changed):
        out.append("Binance changed this contract's funding interval today")
    for n in delisting(p["base"] + "USDT"):
        out.append(f"{n['scope']} delisting notice" + (f" for {n['date']}" if n.get("date") else ""))
    return out


def board(notional: float = 1000.0, leverage: float = 2.0, detail: int = 12, get: V.Get = V.http,
          clock: Callable[[], float] = time.time, progress: Callable[[str], None] = lambda _t: None,
          delisting: Optional[Callable] = None, changed: Optional[Sequence[Dict[str, Any]]] = None) -> Dict[str, Any]:
    if not 10 <= notional <= 1e6 or not 1 <= leverage <= 20:
        raise ValueError("size must be 10 to 1,000,000 USD and leverage 1 to 20")
    if delisting is None:
        from cryptoscope.market_data.delistings import DELISTINGS
        delisting = DELISTINGS.notices
    if changed is None:
        from cryptoscope.market_data.funding_intervals import INTERVALS
        changed = INTERVALS.changes(clock() - 86400)
    progress("funding on five exchanges")
    rows, errors = V.fetch_all(get)
    if not rows:
        raise ValueError("no exchange answered: " + "; ".join(f"{k} {v}" for k, v in errors.items()))
    coins = V.by_coin(rows)
    pairs = sorted((p for p in (best_pair(g) for g in coins.values()) if p), key=lambda p: p["breakeven_h"])
    now = clock()

    def deepen(p: Dict[str, Any]) -> Dict[str, Any]:
        try:
            p.update(cost_with_books(p, notional, V.book(p["long"], get), V.book(p["short"], get)))
        except Exception as exc:
            p["book_error"] = type(exc).__name__
        try:
            since = now - (HISTORY_H + 24) * 3600
            p["history"] = held_up(p, V.settled(p["long"], since, get), V.settled(p["short"], since, get), now)
            s = p["history"].get("settled_hourly")
            p["breakeven_settled_h"] = p["cost"] / s if s and s > 0 else None
        except Exception as exc:
            p["history"] = {"hours": 0, "share_positive": None, "settled_hourly": None, "error": type(exc).__name__}
        return p
    picked = shortlist(pairs, detail)
    progress(f"order books and 3-day history of {len(picked)} coins")
    with ThreadPoolExecutor(max_workers=4) as pool:
        top = list(pool.map(deepen, picked))
    for p in top:
        p["warnings"] = warnings(p, notional, leverage, now, delisting, changed)
        h = p.get("history") or {}
        p["why"] = refusal(p)
        p["ok"] = p["why"] is None
    top.sort(key=lambda p: (not p["ok"], p["breakeven_h"]))
    hist = {str(h): sum(1 for r in rows if r["interval_h"] == h) for h in sorted({r["interval_h"] for r in rows})}
    return {"status": "OK", "generated_at": now, "notional": notional, "leverage": leverage, "pairs": top,
            "coins": len(coins), "contracts": len(rows), "candidates": len(pairs), "intervals": hist, "errors": errors,
            "liquidation": liquidation_moves(leverage), "taker_fees": V.TAKER, "method": __doc__}
