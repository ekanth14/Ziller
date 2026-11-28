"""Coin market data (market cap, rank, supply, 24 h volume, logo) from free, keyless public APIs.

Replaces CoinGecko, whose free tier answered HTTP 429 after a handful of calls a minute per IP.

Sources, tried in order:
  * CoinPaprika  GET https://api.coinpaprika.com/v1/tickers?quotes=USD - the top 2,000 coins in ONE call, no key,
                 20,000 calls a month (an hourly-ish refresh uses ~3,000).
  * CoinLore     GET https://api.coinlore.net/api/tickers/?start=N&limit=100 - no key, 100 coins a page;
                 used only when CoinPaprika is down or limited.

Every call goes through `market_get`, which spaces calls (ZILLERS_COIN_MARKETS_MIN_GAP_S, default 1 s) and, after an
HTTP 429, stops calling that host until its Retry-After has passed (max 5 min).

`snapshot()` is the process-wide market snapshot: rows normalised to one schema (below), refreshed at most every
15 minutes, kept on disk in work/runtime/coin_markets.json so a restart does not refetch, and a failed refresh keeps
the last good copy. The scanner's size rank, the fundamental analyst and the Markets directory all read it.

Row schema: id, symbol (upper case), name, market_cap_rank, market_cap, fully_diluted_valuation, total_volume,
current_price, price_change_percentage_1h / _24h / _7d / _30d, circulating_supply, image, source.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

PAPRIKA_TICKERS = "https://api.coinpaprika.com/v1/tickers?quotes=USD"
PAPRIKA_LOGO = "https://static.coinpaprika.com/coin/{id}/logo.png"
COINLORE_TICKERS = "https://api.coinlore.net/api/tickers/?start={start}&limit=100"
PING_URL = "https://api.coinpaprika.com/v1/global"
SNAPSHOT_FILE = Path(__file__).resolve().parents[2] / "work" / "runtime" / "coin_markets.json"
SOURCE_NAMES = {"coinpaprika": "CoinPaprika", "coinlore": "CoinLore"}

_lock = threading.Lock()
_state: Dict[str, Dict[str, float]] = {}      # host -> {"next": t, "backoff_until": t}


def _host(url: str) -> str:
    return urllib.parse.urlsplit(url).hostname or ""


def backoff_remaining(host: str = "api.coinpaprika.com") -> float:
    """Seconds left in a 429 back-off for `host` (0 when calls are allowed)."""
    with _lock:
        return max(0.0, _state.get(host, {}).get("backoff_until", 0.0) - time.time())


def market_get(url: str, timeout: float = 15.0, opener: Optional[Callable[..., Any]] = None) -> bytes:
    """GET through the per-host spacing and 429 back-off. Raises RuntimeError while that host is backing off."""
    gap = float(os.environ.get("ZILLERS_COIN_MARKETS_MIN_GAP_S", "1.0"))
    host = _host(url)
    with _lock:
        st = _state.setdefault(host, {"next": 0.0, "backoff_until": 0.0})
        now = time.time()
        if now < st["backoff_until"]:
            raise RuntimeError(f"{host} rate limited for {st['backoff_until'] - now:.0f}s more")
        wait = max(0.0, st["next"] - now)
        st["next"] = now + wait + gap
    if wait:
        time.sleep(wait)
    req = urllib.request.Request(url, headers={"User-Agent": "ZILLERS-Terminal/1.0", "Accept": "application/json"})
    try:
        with (opener or urllib.request.urlopen)(req, timeout=timeout) as r:  # noqa: S310 - fixed public hosts
            return r.read(8_000_000)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            try:
                retry = float(exc.headers.get("Retry-After") or 60)
            except (TypeError, ValueError):
                retry = 60.0
            with _lock:
                st = _state.setdefault(host, {"next": 0.0, "backoff_until": 0.0})
                st["backoff_until"] = max(st["backoff_until"], time.time() + min(max(retry, 5.0), 300.0))
        raise


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None          # NaN -> None


def normalise_paprika(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        q = (r.get("quotes") or {}).get("USD") or {}
        price, cap = _num(q.get("price")), _num(q.get("market_cap"))
        supply = _num(r.get("max_supply")) or _num(r.get("total_supply"))
        out.append({
            "id": r.get("id"), "symbol": str(r.get("symbol") or "").upper(), "name": r.get("name"),
            "market_cap_rank": int(r["rank"]) if r.get("rank") else None, "market_cap": cap,
            # fully diluted = price x max supply (total supply when there is no cap), as CoinGecko defines it
            "fully_diluted_valuation": price * supply if price and supply else None,
            "total_volume": _num(q.get("volume_24h")), "current_price": price,
            "price_change_percentage_1h": _num(q.get("percent_change_1h")),
            "price_change_percentage_24h": _num(q.get("percent_change_24h")),
            "price_change_percentage_7d": _num(q.get("percent_change_7d")),
            "price_change_percentage_30d": _num(q.get("percent_change_30d")),
            "circulating_supply": cap / price if cap and price else None,
            "image": PAPRIKA_LOGO.format(id=r["id"]) if r.get("id") else None,
            "source": "coinpaprika",
        })
    return out


def normalise_coinlore(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        price, cap = _num(r.get("price_usd")), _num(r.get("market_cap_usd"))
        supply = _num(r.get("msupply")) or _num(r.get("tsupply"))
        out.append({
            "id": r.get("nameid") or r.get("id"), "symbol": str(r.get("symbol") or "").upper(), "name": r.get("name"),
            "market_cap_rank": int(r["rank"]) if r.get("rank") else None, "market_cap": cap,
            "fully_diluted_valuation": price * supply if price and supply else None,
            "total_volume": _num(r.get("volume24")), "current_price": price,
            "price_change_percentage_1h": _num(r.get("percent_change_1h")),
            "price_change_percentage_24h": _num(r.get("percent_change_24h")),
            "price_change_percentage_7d": _num(r.get("percent_change_7d")),
            "price_change_percentage_30d": None,
            "circulating_supply": _num(r.get("csupply")),
            "image": None, "source": "coinlore",
        })
    return out


def fetch_paprika(get: Callable[[str], bytes]) -> List[Dict[str, Any]]:
    data = json.loads(get(PAPRIKA_TICKERS))
    if not isinstance(data, list):
        raise ValueError("unexpected CoinPaprika response")
    return normalise_paprika(data)


def fetch_coinlore(get: Callable[[str], bytes], pages: int = 5) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for p in range(pages):
        data = json.loads(get(COINLORE_TICKERS.format(start=p * 100))).get("data") or []
        rows += data
        if len(data) < 100:
            break
    return normalise_coinlore(rows)


class MarketSnapshot:
    """Top coins by market cap from the first source that answers, refreshed at most every `ttl` seconds."""

    MIN_ROWS = 250        # a refresh with fewer rows than this is treated as broken and the last good copy kept

    def __init__(self, get: Callable[[str], bytes] = market_get, path: Optional[Path] = SNAPSHOT_FILE,
                 ttl: float = 900.0, retry_s: float = 300.0, sources=None):
        self.get, self.path, self.ttl, self.retry_s = get, path, ttl, retry_s
        self.sources = sources or (("coinpaprika", fetch_paprika), ("coinlore", fetch_coinlore))
        self._lock = threading.Lock()
        self._rows: List[Dict[str, Any]] = []
        self._at = 0.0          # when the rows were fetched
        self._tried = 0.0       # last refresh attempt (success or not)
        self._loaded = False
        self.source: Optional[str] = None
        self.last_error: Optional[str] = None

    def _load(self) -> None:
        self._loaded = True
        if not self.path:
            return
        try:
            doc = json.loads(Path(self.path).read_text(encoding="utf-8"))
            if isinstance(doc.get("rows"), list):
                self._rows, self._at, self.source = doc["rows"], float(doc.get("fetched_at", 0)), doc.get("source")
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def age(self) -> Optional[float]:
        with self._lock:
            return time.time() - self._at if self._at else None

    def rows(self) -> List[Dict[str, Any]]:
        with self._lock:
            if not self._loaded:
                self._load()
            now = time.time()
            if (self._rows and now - self._at < self.ttl) or now - self._tried < self.retry_s:
                return list(self._rows)
            self._tried = now
        fresh, source, errors = [], None, []
        for name, fetch in self.sources:
            try:
                fresh = [r for r in fetch(self.get) if r.get("symbol")]
            except Exception as exc:  # noqa: BLE001 - try the next source, keep the last good snapshot
                errors.append(f"{SOURCE_NAMES.get(name, name)}: {type(exc).__name__}: {exc}"[:160])
                fresh = []
            if len(fresh) >= self.MIN_ROWS:
                source = name
                break
            if fresh:
                errors.append(f"{SOURCE_NAMES.get(name, name)}: only {len(fresh)} coins")
        with self._lock:
            if source:
                self._rows, self._at, self.source, self.last_error = fresh, time.time(), source, None
                if self.path:
                    try:
                        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
                        tmp = Path(str(self.path) + ".tmp")
                        tmp.write_text(json.dumps({"fetched_at": self._at, "source": source, "rows": fresh}),
                                       encoding="utf-8")
                        os.replace(tmp, self.path)
                    except OSError:
                        pass
            else:
                self.last_error = "; ".join(errors) or "no source answered"
            return list(self._rows)

    def by_symbol(self, base: str) -> Optional[Dict[str, Any]]:
        """The largest coin whose ticker is `base` (tickers are not unique across coins), or None."""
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

    def status(self) -> Dict[str, Any]:
        age = self.age()
        return {"source": SOURCE_NAMES.get(self.source or "", self.source), "coins": len(self._rows),
                "age_s": round(age, 1) if age is not None else None, "error": self.last_error}


_snapshot: Optional[MarketSnapshot] = None


def snapshot() -> MarketSnapshot:
    """The process-wide snapshot (lazy)."""
    global _snapshot
    with _lock:
        if _snapshot is None:
            _snapshot = MarketSnapshot()
        return _snapshot
