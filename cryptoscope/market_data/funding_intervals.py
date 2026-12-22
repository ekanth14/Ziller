"""How often each Binance perpetual settles funding (public endpoint, no key).

A displayed funding rate is per settlement interval, and the interval belongs to the contract: on 23 Dec 2026, 464 of
848 contracts settled every 4 hours, 379 every 8 and 5 every hour. Treating them all as 8-hour contracts understated
the yearly cost of the 4-hour ones by half. Exchanges also move a contract from 8 h to 4 h during a squeeze, so the
table is read again every 10 minutes and changes are kept.

  per hour  = rate / interval      per 8 h = rate x 8 / interval      APR = rate x 24 / interval x 365
"""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from typing import Any, Callable, Dict, List, Optional

URL = "https://fapi.binance.com/fapi/v1/fundingInfo"
DEFAULT_HOURS = 8.0         # Binance's standard interval, used for a contract the table does not list


def _get(url: str, timeout: float = 6.0) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "ZILLERS-Funding/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed public https host
        return json.loads(r.read().decode("utf-8"))


def hourly(rate: float, hours: float) -> float:
    return rate / hours


def per_8h(rate: float, hours: float) -> float:
    return rate * 8.0 / hours


def apr(rate: float, hours: float) -> float:
    return rate * 24.0 / hours * 365.0


def parse(rows: Any) -> Dict[str, float]:
    out = {}
    for r in rows if isinstance(rows, list) else []:
        try:
            h = float(r["fundingIntervalHours"])
            if h > 0:
                out[str(r["symbol"]).upper()] = h
        except (KeyError, TypeError, ValueError):
            continue
    return out


class FundingIntervals:
    def __init__(self, get: Callable[[str], Any] = _get, ttl: float = 600.0, clock: Callable[[], float] = time.time):
        self.get, self.ttl, self.clock = get, ttl, clock
        self._table: Dict[str, float] = {}
        self._at: Optional[float] = None
        self._changes: List[Dict[str, Any]] = []
        self._lock = threading.Lock()

    def table(self) -> Dict[str, float]:
        with self._lock:
            now = self.clock()
            if self._at is not None and now - self._at < self.ttl:
                return self._table
            try:
                new = parse(self.get(URL))
                if new:
                    for s, h in new.items():
                        old = self._table.get(s)
                        if old is not None and old != h:
                            self._changes.append({"symbol": s, "from": old, "to": h, "at": now})
                    self._changes = self._changes[-200:]
                    self._table = new
            except Exception:
                pass                    # keep the last known table; the next call after the ttl tries again
            self._at = now
            return self._table

    def hours(self, symbol: str) -> float:
        """Settlement interval in hours; low-priced coins are listed as 1000x contracts (PEPEUSDT -> 1000PEPEUSDT)."""
        t, s = self.table(), symbol.upper()
        return t.get(s) or t.get("1000" + s) or DEFAULT_HOURS

    def changes(self, since: float = 0.0) -> List[Dict[str, Any]]:
        self.table()
        return [c for c in self._changes if c["at"] >= since]


INTERVALS = FundingIntervals()          # one shared table for the filter, the desk and the funding board
