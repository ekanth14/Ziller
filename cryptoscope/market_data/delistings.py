"""Official Binance delisting notices (public announcement list, no key).

A spot delisting is the one piece of news that makes a long-only spot trade plainly wrong: the pair stops trading on a
fixed date and the price usually falls at once. RiskBot therefore vetoes new entries in such a coin
(quant/market_filters.py, DelistingFilter). Margin, futures, Alpha and single-pair notices are kept as information only.
Titles are read with fixed rules, no model. When the list cannot be read there is no opinion.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from cryptoscope.market_data.funding_intervals import _get

URL = ("https://www.binance.com/bapi/composite/v1/public/cms/article/list/query"
       "?type=1&catalogId=161&pageNo=1&pageSize=50")
MAX_AGE_S = 60 * 86400
_DATE = re.compile(r"(20\d\d-\d\d-\d\d)")
_COIN = re.compile(r"^[A-Z0-9]{1,15}$")


def classify(title: str) -> Optional[Dict[str, Any]]:
    """{scope: spot | margin | futures | alpha | pairs, coins, date} of a delisting title, None for any other title."""
    t = " ".join(str(title).split())
    date = _DATE.search(t)
    base = {"title": t[:200], "date": date.group(1) if date else None}
    low = t.lower()
    if "removal of spot trading pairs" in low:
        return {**base, "scope": "pairs", "coins": []}
    m = re.search(r"will (?:delist|remove)\s+(.*)$", t, re.I)
    if not m:
        return None
    scope = next((s for s in ("margin", "futures", "alpha", "options", "earn", "loan") if s in low[:m.start()]), "spot")
    if scope == "spot" and not low.startswith("binance will delist"):
        scope = "other"
    body = re.split(r"\s+on\s+20\d\d|\s+\(20\d\d", m.group(1))[0]
    words = [w.strip(" .") for w in re.split(r",|\band\b|&", body)]
    return {**base, "scope": scope, "coins": [w for w in words if _COIN.match(w)]}


class Delistings:
    def __init__(self, get: Callable[[str], Any] = _get, ttl: float = 900.0, clock: Callable[[], float] = time.time):
        self.get, self.ttl, self.clock = get, ttl, clock
        self._rows: List[Dict[str, Any]] = []
        self._at: Optional[float] = None
        self.error: Optional[str] = None
        self._lock = threading.Lock()

    def all(self) -> List[Dict[str, Any]]:
        with self._lock:
            now = self.clock()
            if self._at is None or now - self._at >= self.ttl:
                self._at = now
                try:
                    rows = []
                    for cat in (self.get(URL).get("data") or {}).get("catalogs") or []:
                        for a in cat.get("articles") or []:
                            c = classify(a.get("title") or "")
                            if c:
                                rows.append({**c, "published": float(a.get("releaseDate") or 0) / 1000})
                    self._rows, self.error = rows, None
                except Exception as exc:
                    self.error = type(exc).__name__
            return [r for r in self._rows if now - r["published"] < MAX_AGE_S]

    def notices(self, symbol: str) -> List[Dict[str, Any]]:
        s = symbol.upper()
        base = s[:-4] if s.endswith(("USDT", "USDC")) else s
        return [r for r in self.all() if base in r["coins"]]


DELISTINGS = Delistings()
