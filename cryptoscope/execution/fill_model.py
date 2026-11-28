"""Paper-trading fill realism, after QuantConnect LEAN's fill and slippage models (ideas, not code).

LEAN behaviours mirrored here:
- Market buy fills at the ASK, market sell at the BID, plus slippage (EquityFillModel / ConstantSlippageModel).
- Stop-market sell: fills at the stop, but if price has already gapped THROUGH the stop, at the (worse)
  current price - the old paper engine always booked the stop price, which flattered losses.
- Limit (take-profit) sell: fills at the limit, or at the better current price if it gapped above.
- SpreadExecutionModel: skip a market entry when (ask - bid) / mid is wider than a threshold.
- TrailingStopRiskManagementModel: ratchet a long's stop to (peak price) * (1 - pct) - opt-in here.
- Insight period: a trade that has not hit target or stop by its horizon is closed at market (time stop).

Book prices come from Binance's public bookTicker (cached 1 s); if unavailable, a constant half-spread is used.

Limit (maker) entries (idea from Hummingbot's market-making executors; independent implementation):
- With entry mode "maker" a paper entry rests a limit order at the best bid instead of paying the ask.
- It counts as filled only when the market trades THROUGH it (the best bid drops below the limit price): a resting
  order sits at the back of the queue, so merely touching the price is not enough. Not filled within the wait
  (default 60 s): the entry is skipped, as a real unfilled order would be.
- Fees: Binance VIP0 charges 0.10 % per side (maker and taker alike); paying fees in BNB takes 25 % off (0.075 %).

Order-book depth (idea from nautilus_trader's L2 order matching; independent implementation):
- A paper market buy walks the live ask side of Binance's depth (top 100 levels) for its full quantity and
  fills at the volume-weighted price, so a large order pays for the levels it eats instead of the best ask.
- Quantity beyond the visible book is priced at the last visible level plus the constant slippage.
- Entries whose fill would sit more than ZILLERS_MAX_ENTRY_IMPACT (default 0.5 %) above the mid are skipped:
  the book is too thin for that size.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.request
from typing import Any, Dict, List, Optional, Sequence, Tuple

DEFAULT_SLIPPAGE = 0.0005        # 5 bp per market fill when no live book is available (LEAN ConstantSlippageModel)
BAR_SECONDS = 900                # fleet bars are 15 m; horizon_bars * 900 s = time limit


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except ValueError:
        return default


class BookSource:
    """Best bid / ask from Binance's public bookTicker, cached per symbol for `ttl` seconds."""

    def __init__(self, fetch=None, ttl: float = 1.0):
        self.fetch = fetch or self._fetch
        self.ttl = ttl
        self._cache: Dict[str, Tuple[float, Optional[Tuple[float, float]]]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _fetch(symbol: str) -> Optional[Tuple[float, float]]:
        for base in ("https://api.binance.com", "https://data-api.binance.vision"):
            try:
                req = urllib.request.Request(f"{base}/api/v3/ticker/bookTicker?symbol={symbol}",
                                             headers={"User-Agent": "ZILLERS-Fills/1.0"})
                with urllib.request.urlopen(req, timeout=4) as r:  # noqa: S310 - fixed public hosts
                    d = json.loads(r.read().decode("utf-8"))
                bid, ask = float(d["bidPrice"]), float(d["askPrice"])
                if 0 < bid <= ask:
                    return bid, ask
            except Exception:
                continue
        return None

    def quote(self, symbol: str) -> Optional[Tuple[float, float]]:
        with self._lock:
            hit = self._cache.get(symbol)
            if hit and time.time() - hit[0] < self.ttl:
                return hit[1]
        q = self.fetch(symbol)
        with self._lock:
            self._cache[symbol] = (time.time(), q)
        return q


Level = Tuple[float, float]                         # (price, quantity)


class DepthSource:
    """Top-of-book depth (bids, asks) from Binance's public /api/v3/depth, cached per symbol for `ttl` seconds."""

    def __init__(self, fetch=None, ttl: float = 1.0, limit: int = 100):
        self.fetch = fetch or self._fetch
        self.ttl, self.limit = ttl, limit
        self._cache: Dict[str, Tuple[float, Optional[Dict[str, List[Level]]]]] = {}
        self._lock = threading.Lock()

    def _fetch(self, symbol: str) -> Optional[Dict[str, List[Level]]]:
        for base in ("https://api.binance.com", "https://data-api.binance.vision"):
            try:
                req = urllib.request.Request(f"{base}/api/v3/depth?symbol={symbol}&limit={self.limit}",
                                             headers={"User-Agent": "ZILLERS-Fills/1.0"})
                with urllib.request.urlopen(req, timeout=4) as r:  # noqa: S310 - fixed public hosts
                    d = json.loads(r.read().decode("utf-8"))
                book = {side: [(float(p), float(q)) for p, q in d[side] if float(q) > 0] for side in ("bids", "asks")}
                if book["bids"] and book["asks"] and book["bids"][0][0] <= book["asks"][0][0]:
                    return book
            except Exception:
                continue
        return None

    def book(self, symbol: str) -> Optional[Dict[str, List[Level]]]:
        with self._lock:
            hit = self._cache.get(symbol)
            if hit and time.time() - hit[0] < self.ttl:
                return hit[1]
        b = self.fetch(symbol)
        with self._lock:
            self._cache[symbol] = (time.time(), b)
        return b

    def quote(self, symbol: str) -> Optional[Tuple[float, float]]:
        b = self.book(symbol)
        return (b["bids"][0][0], b["asks"][0][0]) if b else None


def walk_book(levels: Sequence[Level], qty: float, slippage: float = DEFAULT_SLIPPAGE,
              side: str = "BUY") -> Dict[str, float]:
    """Fill `qty` against price levels best-first: volume-weighted price, levels used and the share the visible
    book could not absorb (priced at the last level -/+ slippage)."""
    if qty <= 0 or not levels:
        raise ValueError("need a positive quantity and at least one price level")
    left, cost, used = qty, 0.0, 0
    for price, size in levels:
        take = min(left, size)
        cost += take * price
        left -= take
        used += 1
        if left <= 1e-15:
            break
    beyond = max(0.0, left)
    if beyond:
        last = levels[-1][0]
        cost += beyond * (last * (1 + slippage) if side == "BUY" else last * (1 - slippage))
    return {"price": cost / qty, "levels": used, "beyond_book": beyond / qty, "worst": levels[used - 1][0]}


def depth_fill(side: str, qty: float, book: Optional[Dict[str, List[Level]]], ref_price: float,
               slippage: float = DEFAULT_SLIPPAGE) -> Dict[str, Optional[float]]:
    """Market fill for `qty` from L2 depth (buys walk the asks, sells the bids). Without a book, fall back to
    the constant slippage. `impact` is the fill's distance from the mid price."""
    if not book:
        return {"price": market_fill(side, ref_price, None, slippage), "impact": None, "levels": 0, "beyond_book": None}
    w = walk_book(book["asks"] if side == "BUY" else book["bids"], qty, slippage, side)
    mid = (book["bids"][0][0] + book["asks"][0][0]) / 2
    impact = w["price"] / mid - 1 if side == "BUY" else 1 - w["price"] / mid
    return {"price": w["price"], "impact": impact, "levels": w["levels"], "beyond_book": w["beyond_book"]}


def market_fill(side: str, ref_price: float, quote: Optional[Tuple[float, float]],
                slippage: float = DEFAULT_SLIPPAGE) -> float:
    """Buy at the ask, sell at the bid; without a book, the reference price +/- a constant slippage."""
    if quote:
        bid, ask = quote
        return ask if side == "BUY" else bid
    return ref_price * (1 + slippage) if side == "BUY" else ref_price * (1 - slippage)


def spread_ok(quote: Optional[Tuple[float, float]], max_spread: float) -> Tuple[bool, Optional[float]]:
    """LEAN SpreadExecutionModel: accept a market entry only if (ask - bid) / mid <= max_spread."""
    if not quote:
        return True, None                                   # no book: no opinion (fail open)
    bid, ask = quote
    spread = (ask - bid) / ((ask + bid) / 2)
    return spread <= max_spread, spread


def long_exit(price: float, stop: float, target: float, expires_at: Optional[float], now: float,
              slippage: float = DEFAULT_SLIPPAGE) -> Optional[Tuple[str, float]]:
    """Exit decision and fill price for a long. Gaps fill at the market, never at a better stop price."""
    if price <= stop:
        return "STOP_LOSS", min(stop, price * (1 - slippage)) if price < stop else stop
    if price >= target:
        return "TAKE_PROFIT", max(target, price) if price > target else target
    if expires_at is not None and now >= expires_at:
        return "TIME_STOP", price * (1 - slippage)
    return None


def trail_stop(stop: float, peak: float, pct: Optional[float]) -> float:
    """Ratchet a long's stop up to peak * (1 - pct); never moves down. pct None/0 disables."""
    return max(stop, peak * (1 - pct)) if pct else stop


def maker_filled(limit: float, quote: Optional[Tuple[float, float]]) -> bool:
    """A resting buy at `limit` is filled once the best bid trades below it (conservative queue assumption)."""
    return bool(quote) and quote[0] < limit


def wait_for_maker(get_quote, limit: float, wait_s: float, poll_s: float = 2.0, sleep=time.sleep, clock=time.time) -> bool:
    """Poll the book until the resting limit buy fills or `wait_s` passes."""
    deadline = clock() + wait_s
    poll_s = min(poll_s, max(0.01, wait_s / 10))
    while clock() < deadline:
        try:
            if maker_filled(limit, get_quote()):
                return True
        except Exception:
            pass
        sleep(poll_s)
    return False


def trading_costs() -> Dict[str, Any]:
    """Fee per side and entry mode: environment first, then work/runtime/paper_capital.json, then defaults."""
    try:
        from cryptoscope.execution import paper_capital as _pc
        d = _pc.load(_pc.FILE) or {}
    except Exception:
        d = {}
    bnb = os.environ.get("ZILLERS_BNB_FEES")
    bnb = (bnb == "1") if bnb is not None else bool(d.get("bnb_fee_discount", False))
    mode = os.environ.get("ZILLERS_ENTRY_MODE") or d.get("entry_mode") or "taker"
    return {"fee": 0.00075 if bnb else 0.001, "bnb_fee_discount": bnb,
            "entry_mode": mode if mode in ("maker", "taker") else "taker",
            "maker_wait_s": _env_float("ZILLERS_MAKER_WAIT_S", float(d.get("maker_wait_s", 60.0)))}


def settings() -> Dict[str, Optional[float]]:
    trail = _env_float("ZILLERS_TRAILING_STOP_PCT", 0.0)
    return {**trading_costs(), "max_entry_spread": _env_float("ZILLERS_MAX_ENTRY_SPREAD", 0.003),
            "max_entry_impact": _env_float("ZILLERS_MAX_ENTRY_IMPACT", 0.005),
            "trailing_pct": trail if trail > 0 else None,
            "slippage": _env_float("ZILLERS_PAPER_SLIPPAGE", DEFAULT_SLIPPAGE)}
