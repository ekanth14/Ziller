"""The current price of many coins in one public Binance request (0.14 s for 66 coins, 4 of the 6,000 points a minute).

Candles are fetched again only about every two minutes, so stops, targets and trade ideas worked with a price that old.
Signals still come from closed candles; this is only the price of right now. No API key, no exchange client.
"""
from __future__ import annotations

import json
import math
import threading
import time
from typing import Any, Callable, Dict, Iterable, Optional, Set, Tuple
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

ENDPOINTS = ("https://api.binance.com", "https://data-api.binance.vision")
PATH = "/api/v3/ticker/price"


def _get(path: str) -> Any:
    last: Exception = OSError("no endpoint")
    for base in ENDPOINTS:
        try:
            with urlopen(Request(base + path, headers={"User-Agent": "ZILLERS-Prices/1.0"}), timeout=4) as r:  # noqa: S310
                return json.loads(r.read())
        except HTTPError:
            raise                                       # an answer, not an outage: the other host would say the same
        except Exception as exc:
            last = exc
    raise last


class LivePrices:
    """One shared source for the price round, the 3-second exit check and the last check before a buy."""

    PAIRS_FOR_S = 600.0         # how long to remember which pairs exist after Binance refused a list
    ALONG_S = 60.0              # a request also brings every coin somebody needed this recently; it costs the same

    def __init__(self, fetch: Optional[Callable[[str], Any]] = None, clock: Callable[[], float] = time.monotonic):
        self.fetch, self.clock = fetch or _get, clock
        self.error: Optional[str] = None
        self._lock = threading.Lock()                   # one request at a time; whoever waited finds the answer ready
        self._seen: Dict[str, Tuple[float, float]] = {}                 # coin -> (price, when it was asked for)
        self._needed: Dict[str, float] = {}                             # coin -> when somebody last needed its price
        self._pairs: Optional[Set[str]] = None
        self._pairs_at = 0.0
        self._quiet_until = -math.inf

    def refresh(self, symbols: Iterable[str], max_age: float = 1.0) -> Dict[str, float]:
        """Current prices of `symbols`, at most `max_age` seconds old. A coin without one is left out, never given an old
        price."""
        wanted = set(symbols)
        with self._lock:
            now = self.clock()
            self._needed.update(dict.fromkeys(wanted, now))
            missing = {s for s in wanted if s not in self._seen or now - self._seen[s][1] > max_age}
            if missing and now >= self._quiet_until:
                try:
                    self._ask({s for s, t in self._needed.items() if now - t <= self.ALONG_S}, now)
                    self.error = None
                except Exception as exc:
                    self.error = type(exc).__name__
                    if isinstance(exc, HTTPError) and exc.code in (418, 429):
                        self._quiet_until = now + self._pause(exc)
            return {s: self._seen[s][0] for s in wanted if s in self._seen and now - self._seen[s][1] <= max_age}

    def age(self, symbol: str) -> Optional[float]:
        """Seconds since the last price of `symbol` was asked for, None without one."""
        hit = self._seen.get(symbol)
        return None if hit is None else max(0.0, self.clock() - hit[1])

    def _ask(self, symbols: Set[str], now: float) -> None:
        if self._pairs is not None and now - self._pairs_at > self.PAIRS_FOR_S:
            self._pairs = None
        coins = sorted(symbols if self._pairs is None else symbols & self._pairs)
        if not coins:
            return
        try:
            rows = self.fetch(f"{PATH}?symbols={quote(json.dumps(coins, separators=(',', ':')))}")
        except HTTPError as exc:
            if exc.code != 400:
                raise
            rows = self.fetch(PATH)                     # one unknown coin refuses the whole list: ask for every pair once
            self._pairs, self._pairs_at = {r["symbol"] for r in rows}, now
        for r in rows:
            price = float(r["price"])
            if r["symbol"] in symbols and math.isfinite(price) and price > 0:
                self._seen[r["symbol"]] = (price, now)

    @staticmethod
    def _pause(exc: HTTPError) -> float:
        try:
            return max(10.0, float(exc.headers.get("Retry-After")))
        except (AttributeError, TypeError, ValueError):
            return 60.0
