"""One gateway for every CoinGecko call in the process, plus one shared top-500 market snapshot.

CoinGecko's free tier answers HTTP 429 after a handful of calls a minute *per IP*, so separate callers
(the Markets directory, the scanner's size rank, the fundamental analyst, the System page's latency
probe) used to push each other over the limit. Every call now goes through `gecko_get`, which:
  * spaces calls at least ZILLERS_COINGECKO_MIN_GAP_S apart (default 2.5 s);
  * after a 429, refuses to call again until its Retry-After has passed (max 5 min), so nobody
    keeps hammering a limited IP;
  * sends COINGECKO_API_KEY as a demo key when that environment variable is set.

`top_markets()` is the shared snapshot of /coins/markets for the largest 500 coins (id, symbol, market
cap, fully diluted valuation, 24 h volume, rank). It is refreshed at most hourly, kept on disk in
work/runtime/coingecko_markets.json so a restart does not refetch, and a failed refresh keeps the last
good snapshot. The scanner's size rank and the fundamental analyst both read it, so a coin in the top
500 needs no call of its own.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

BASE = "https://api.coingecko.com/api/v3"
SNAPSHOT_FILE = Path(__file__).resolve().parents[2] / "work" / "runtime" / "coingecko_markets.json"
_lock = threading.Lock()
_state = {"next": 0.0, "backoff_until": 0.0}


def backoff_remaining() -> float:
    """Seconds left in a 429 back-off (0 when calls are allowed)."""
    with _lock:
        return max(0.0, _state["backoff_until"] - time.time())


def gecko_get(url: str, timeout: float = 8.0, headers: Optional[Dict[str, str]] = None,
              opener: Optional[Callable[..., Any]] = None) -> bytes:
    """GET a CoinGecko URL through the shared spacing and 429 back-off. Raises RuntimeError while backing off.
    `opener` defaults to urllib.request.urlopen (callers may pass their own, e.g. for tests)."""
    gap = float(os.environ.get("ZILLERS_COINGECKO_MIN_GAP_S", "2.5"))
    with _lock:
        now = time.time()
        if now < _state["backoff_until"]:
            raise RuntimeError(f"CoinGecko rate limited for {_state['backoff_until'] - now:.0f}s more")
        wait = max(0.0, _state["next"] - now)
        _state["next"] = now + wait + gap
    if wait:
        time.sleep(wait)
    h = {"User-Agent": "ZILLERS-Terminal/1.0", "Accept": "application/json", **(headers or {})}
    key = os.environ.get("COINGECKO_API_KEY", "").strip()
    if key and "x-cg-demo-api-key" not in h:
        h["x-cg-demo-api-key"] = key
    try:
        with (opener or urllib.request.urlopen)(urllib.request.Request(url, headers=h), timeout=timeout) as r:  # noqa: S310
            return r.read(4_000_000)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            try:
                retry = float(exc.headers.get("Retry-After") or 60)
            except (TypeError, ValueError):
                retry = 60.0
            with _lock:
                _state["backoff_until"] = max(_state["backoff_until"], time.time() + min(max(retry, 5.0), 300.0))
        raise


class MarketSnapshot:
    """Top coins by market cap, refreshed at most every `ttl` seconds, persisted to `path`."""

    def __init__(self, get: Callable[[str], bytes] = gecko_get, path: Optional[Path] = SNAPSHOT_FILE,
                 pages: int = 2, ttl: float = 3600.0, retry_s: float = 300.0):
        self.get, self.path, self.pages, self.ttl, self.retry_s = get, path, pages, ttl, retry_s
        self._lock = threading.Lock()
        self._rows: List[Dict[str, Any]] = []
        self._at = 0.0          # when the rows were fetched
        self._tried = 0.0       # last refresh attempt (success or not)
        self._loaded = False

    def _load(self) -> None:
        self._loaded = True
        if not self.path:
            return
        try:
            doc = json.loads(Path(self.path).read_text(encoding="utf-8"))
            if isinstance(doc.get("rows"), list):
                self._rows, self._at = doc["rows"], float(doc.get("fetched_at", 0))
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def rows(self) -> List[Dict[str, Any]]:
        with self._lock:
            if not self._loaded:
                self._load()
            now = time.time()
            if (self._rows and now - self._at < self.ttl) or now - self._tried < self.retry_s:
                return list(self._rows)
            self._tried = now
        fresh: List[Dict[str, Any]] = []
        try:
            for page in range(1, self.pages + 1):
                data = json.loads(self.get(f"{BASE}/coins/markets?vs_currency=usd&order=market_cap_desc"
                                           f"&per_page=250&page={page}"))
                fresh += [{k: row.get(k) for k in ("id", "symbol", "name", "market_cap", "fully_diluted_valuation",
                                                   "total_volume", "market_cap_rank")} for row in data]
        except Exception:  # noqa: BLE001 - keep the last good snapshot
            pass
        with self._lock:
            if len(fresh) >= 250 or (fresh and not self._rows):
                self._rows, self._at = fresh, time.time()
                if self.path:
                    try:
                        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
                        tmp = Path(str(self.path) + ".tmp")
                        tmp.write_text(json.dumps({"fetched_at": self._at, "rows": fresh}), encoding="utf-8")
                        os.replace(tmp, self.path)
                    except OSError:
                        pass
            return list(self._rows)

    def by_symbol(self, base: str) -> Optional[Dict[str, Any]]:
        """The largest coin whose ticker is `base` (CoinGecko tickers are not unique), or None."""
        base = base.upper()
        hits = [r for r in self.rows() if str(r.get("symbol") or "").upper() == base and r.get("market_cap")]
        return max(hits, key=lambda r: r["market_cap"]) if hits else None

    def caps(self) -> Dict[str, float]:
        out: Dict[str, float] = {}
        for r in sorted(self.rows(), key=lambda r: -(r.get("market_cap") or 0)):
            sym = str(r.get("symbol") or "").upper()
            if sym and r.get("market_cap") and sym not in out:
                out[sym] = float(r["market_cap"])
        return out


_snapshot: Optional[MarketSnapshot] = None


def snapshot() -> MarketSnapshot:
    """The process-wide snapshot (lazy)."""
    global _snapshot
    with _lock:
        if _snapshot is None:
            _snapshot = MarketSnapshot()
        return _snapshot
