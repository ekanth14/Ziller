"""Large resting orders in the live spot book, and what became of each one: traded, refilled or pulled.

A wall is an order-book level much larger than its neighbours. What counts is how it ends:
  FILLED     its size went into trades at that price
  REFILLED   more was traded there than it ever showed, and it is still standing: hidden size (an iceberg)
  MOVED      it was withdrawn before the price got there. Routine: market makers re-quote all day
  PULLED     the price came to it (it became the best price on its side) and it was withdrawn untraded: it was not there
             to trade, which is what spoofing looks like
One pulled wall proves nothing. Only walls the price actually reached are judged: how many traded, how many were pulled.
"""
from __future__ import annotations

import asyncio
import json
import statistics
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from cryptoscope.derivatives.venues import http

FACTOR = 8.0                # times the median level within RANGE of the mid price
MIN_USD = 25_000.0
RANGE = 0.01
GONE = 0.3                  # a level below 30% of its largest size has ended
AWAY = 0.0002               # a wall first seen closer than 0.02% was already at the price: nobody "came to" it
MIN_LIFE = 1.0              # seconds a level must stand before it counts


class WallTracker:
    """Feed it book updates and trades in time order; it needs no network and no clock."""

    def __init__(self, factor: float = FACTOR, min_usd: float = MIN_USD):
        self.factor, self.min_usd = factor, min_usd
        self.bids: Dict[float, float] = {}
        self.asks: Dict[float, float] = {}
        self.live: Dict[Tuple[str, float], Dict[str, Any]] = {}
        self.done: List[Dict[str, Any]] = []
        self.traded_usd = 0.0

    def mid(self) -> Optional[float]:
        return (max(self.bids) + min(self.asks)) / 2 if self.bids and self.asks else None

    def trade(self, _ts: float, price: float, qty: float, sell: bool) -> None:
        """`sell`: the aggressor sold, so the trade consumed a bid."""
        self.traded_usd += price * qty
        w = self.live.get(("bid" if sell else "ask", price))
        if w:
            w["traded"] += qty
            w["reached"] = True

    def update(self, ts: float, bids: Sequence[Tuple[float, float]], asks: Sequence[Tuple[float, float]]) -> None:
        for side, changes in ((self.bids, bids), (self.asks, asks)):
            for p, q in changes:
                if q > 0:
                    side[p] = q
                else:
                    side.pop(p, None)
        mid = self.mid()
        if mid is None:
            return
        best = {"bid": max(self.bids), "ask": min(self.asks)}
        for (side, p), w in list(self.live.items()):
            w["reached"] = w["reached"] or p == best[side]
            q = (self.bids if side == "bid" else self.asks).get(p, 0.0)
            w["peak"] = max(w["peak"], q)
            w["size"] = q
            if q < GONE * w["peak"]:
                del self.live[(side, p)]
                gone = w["peak"] - q
                came = w["reached"] and w["start_distance"] >= AWAY
                w.update(ended=ts, end_distance=abs(p / mid - 1),
                         result="FILLED" if w["traded"] >= 0.5 * gone else "PULLED" if came else "MOVED")
                if ts - w["seen"] >= MIN_LIFE:
                    self.done.append(w)
        for side, book in (("bid", self.bids), ("ask", self.asks)):
            near = [(p, q) for p, q in book.items() if abs(p / mid - 1) <= RANGE]
            if len(near) < 10:
                continue
            limit = max(self.min_usd, self.factor * statistics.median(p * q for p, q in near))
            for p, q in near:
                if p * q >= limit and (side, p) not in self.live:
                    self.live[(side, p)] = {"side": side, "price": p, "peak": q, "size": q, "seen": ts, "traded": 0.0, "reached": False,
                                            "start_distance": abs(p / mid - 1)}

    def report(self, now: float) -> Dict[str, Any]:
        mid = self.mid()
        view = lambda w: {**w, "usd": w["peak"] * w["price"], "seconds": w.get("ended", now) - w["seen"],  # noqa: E731
                          "traded_share": w["traded"] / w["peak"] if w["peak"] else 0.0}
        standing = [view(w) for w in self.live.values() if now - w["seen"] >= MIN_LIFE]
        for w in standing:
            w["result"] = "REFILLED" if w["traded"] > w["peak"] else "STANDING"
            w["distance"] = w["price"] / mid - 1 if mid else None
        ended = [view(w) for w in self.done]
        sides = {}
        for side in ("bid", "ask"):
            e = [w for w in ended if w["side"] == side]
            pulled = [w for w in e if w["result"] == "PULLED"]
            filled = [w for w in e if w["result"] == "FILLED"]
            tested = len(pulled) + len(filled)
            sides[side] = {"ended": len(e), "moved": len(e) - tested, "tested": tested, "pulled": len(pulled),
                           "filled": len(filled), "pulled_share": len(pulled) / tested if tested else None,
                           "pulled_usd": sum(w["usd"] for w in pulled), "filled_usd": sum(w["usd"] for w in filled),
                           "standing_usd": sum(w["size"] * w["price"] for w in standing if w["side"] == side)}
        return {"mid": mid, "sides": sides, "traded_usd": self.traded_usd, "reading": reading(sides),
                "standing": sorted(standing, key=lambda w: -w["usd"])[:12],
                "ended": sorted(ended, key=lambda w: -w["usd"])[:20]}


def reading(sides: Dict[str, Dict[str, Any]]) -> str:
    out = []
    for side, name, fake in (("bid", "buy", "support"), ("ask", "sell", "resistance")):
        s = sides[side]
        if s["tested"] >= 5 and s["pulled_share"] >= 0.8:
            out.append(f"{s['pulled']} of {s['tested']} large {name} orders the price reached were withdrawn instead of "
                       f"traded: do not trust the visible {fake}.")
    if out:
        return " ".join(out)
    n = sides["bid"]["tested"] + sides["ask"]["tested"]
    return "No sign of fake walls." if n >= 5 else f"The price reached only {n} large order{'' if n == 1 else 's'} in this time: too few to judge."


async def _collect(symbol: str, seconds: float, get: Callable, progress: Callable[[str], None]) -> Tuple[WallTracker, int]:
    import websockets
    s, tracker, held = symbol.lower(), WallTracker(), []
    last_id: Optional[int] = None
    url = f"wss://stream.binance.com:9443/stream?streams={s}@depth@100ms/{s}@aggTrade"
    async with websockets.connect(url, ping_interval=20, ping_timeout=10, open_timeout=10, close_timeout=1) as ws:
        snap = asyncio.get_running_loop().run_in_executor(
            None, lambda: get(f"https://api.binance.com/api/v3/depth?symbol={symbol}&limit=1000"))
        start, n = time.monotonic(), 0

        def apply(m: Dict[str, Any]) -> None:
            nonlocal last_id
            d, ts = m["data"], m["data"]["E"] / 1000
            if d["e"] == "aggTrade":
                tracker.trade(ts, float(d["p"]), float(d["q"]), bool(d["m"]))
            elif d["u"] > last_id:                      # changes older than the snapshot are already in it
                tracker.update(ts, [(float(p), float(q)) for p, q in d["b"]], [(float(p), float(q)) for p, q in d["a"]])
        while time.monotonic() - start < seconds:
            try:
                m = json.loads(await asyncio.wait_for(ws.recv(), 5))
            except asyncio.TimeoutError:
                continue
            n += 1
            if last_id is None:
                held.append(m)
                if snap.done():
                    b = snap.result()
                    last_id = b["lastUpdateId"]
                    tracker.update(m["data"]["E"] / 1000, [(float(p), float(q)) for p, q in b["bids"]],
                                   [(float(p), float(q)) for p, q in b["asks"]])
                    for h in held:
                        apply(h)
                continue
            apply(m)
            if n % 50 == 0:
                progress(f"watching the order book, {time.monotonic() - start:.0f} of {seconds:.0f} s")
        return tracker, n


def watch(symbol: str, seconds: float = 60, get: Callable = http, progress: Callable[[str], None] = lambda _t: None) -> Dict[str, Any]:
    if not 10 <= seconds <= 120:
        raise ValueError("watch for 10 to 120 seconds")
    tracker, n = asyncio.run(_collect(symbol, seconds, get, progress))
    if tracker.mid() is None:
        raise ValueError(f"no live order book for {symbol}")
    return {"status": "OK", "symbol": symbol, "seconds": seconds, "messages": n, "generated_at": time.time(),
            **tracker.report(time.time()), "method": __doc__}
