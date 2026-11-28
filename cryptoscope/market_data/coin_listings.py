"""Top coin listings for the Markets page: CoinPaprika/CoinLore metadata, Binance prices and active pairs.

Names, ranks, market caps and logos come from the shared market snapshot (market_data/coin_markets.py, free keyless
APIs, refreshed at most every 15 minutes). Prices, 24 h change and high/low come from Binance's public 24 h tickers,
so they are live even when the metadata is minutes old. Only Binance Spot USDT pairs with status TRADING are listed.
This display list is not the broader point-in-time trading universe of Phase 5.
"""
import json
import logging
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Set
from urllib.request import Request, urlopen

from cryptoscope.market_data import coin_markets

logger = logging.getLogger("cryptoscope.coin_listings")


class CoinListingsService:
    CACHE_TTL_SECONDS = 90.0

    def __init__(self, snapshot: Optional[Callable[[], Any]] = None):
        self._snapshot = snapshot or coin_markets.snapshot
        self.cached_listings: List[Dict[str, Any]] = []
        self.last_fetch: float = 0.0
        self.last_error: Optional[str] = None
        self.source: Optional[str] = None
        self._binance_pairs: Set[str] = set()
        self._binance_pairs_fetched: float = 0.0
        self._lock = threading.Lock()

    def connection_status(self):
        """Report the last actual metadata fetch, including fallback provenance."""
        with self._lock:
            age = time.time() - self.last_fetch if self.last_fetch else None
            with_meta = bool(self.cached_listings) and any(
                item.get('source') in coin_markets.SOURCE_NAMES for item in self.cached_listings)
            return {
                'state': ('connected' if age is not None and age <= self.CACHE_TTL_SECONDS
                          else 'reconnecting') if with_meta else 'offline',
                'endpoint': 'api.coinpaprika.com (api.coinlore.net fallback)',
                'source': coin_markets.SOURCE_NAMES.get(self.source or "", self.source),
                'last_heartbeat_age': round(age, 1) if age is not None and with_meta else None,
                'consecutive_errors': int(bool(self.last_error)),
                'error': 'Metadata fetch unavailable' if self.last_error else None,
            }

    def _get_binance_usdt_pairs(self) -> Set[str]:
        """Fetch or return cached active Binance spot USDT trading pairs."""
        now = time.time()
        if self._binance_pairs_fetched and now - self._binance_pairs_fetched < 3600.0:
            return self._binance_pairs
        try:
            req = Request("https://api.binance.com/api/v3/exchangeInfo?permissions=SPOT",
                          headers={"User-Agent": "ZILLERS-Terminal/4.2"})
            with urlopen(req, timeout=5.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            pairs = {s["symbol"] for s in data.get("symbols", [])
                     if s.get("symbol", "").endswith("USDT") and s.get("status") == "TRADING"}
            if pairs:
                self._binance_pairs, self._binance_pairs_fetched = pairs, now
                logger.info("Binance active USDT spot pairs refreshed (%d pairs)", len(pairs))
                return pairs
        except Exception as e:
            logger.debug("Binance exchangeInfo check used fallback: %s", e)
        return set()  # Unknown or expired active-universe state fails closed.

    def _binance_tickers(self) -> Dict[str, Dict[str, Any]]:
        try:
            req = Request("https://api.binance.com/api/v3/ticker/24hr", headers={"User-Agent": "ZILLERS-Terminal/4.2"})
            with urlopen(req, timeout=6.0) as resp:
                return {t.get("symbol", ""): t for t in json.loads(resp.read().decode("utf-8"))}
        except Exception as e:
            logger.debug("Binance 24h tickers unavailable: %s", e)
            return {}

    def get_top_listings(self, per_page: int = 50, page: int = 1) -> Dict[str, Any]:
        """Return cached top crypto assets filtered to actively traded exchange pairs."""
        with self._lock:
            if not self.cached_listings or (time.time() - self.last_fetch > self.CACHE_TTL_SECONDS):
                self._fetch_markets_locked(limit=150)
            now = time.time()
            age = max(0.0, now - self.last_fetch) if self.last_fetch > 0 else None
            is_stale = (age > self.CACHE_TTL_SECONDS) if age is not None else True
            start = (page - 1) * per_page
            items = [dict(it, snapshot_age_seconds=round(age, 1) if age else None)
                     for it in self.cached_listings[start:start + per_page]]
            name = coin_markets.SOURCE_NAMES.get(self.source or "")
            return {
                "items": items,
                "total": len(self.cached_listings),
                "page": page,
                "per_page": per_page,
                "age_seconds": round(age, 1) if age else None,
                "stale": is_stale,
                "attribution": (f"{name} metadata / Binance prices and active Spot markets" if name
                                else "Binance active Spot markets (coin metadata unavailable)"),
                "filter_policy": "USDT Spot pairs with exchange status TRADING; no static asset blacklist",
                "error": self.last_error if is_stale else None,
            }

    def _fetch_markets_locked(self, limit: int = 150):
        binance_pairs = self._get_binance_usdt_pairs()
        if not binance_pairs:
            self.last_error = 'Active exchange universe unavailable'
            return
        tickers = self._binance_tickers()
        try:
            snap = self._snapshot()
            rows = sorted((r for r in snap.rows() if r.get("market_cap")),
                          key=lambda r: r.get("market_cap_rank") or 10 ** 9)
        except Exception as e:  # noqa: BLE001
            rows, snap = [], None
            self.last_error = f"coin metadata: {e}"
        parsed, seen = [], set()
        for row in rows:
            base = str(row.get("symbol") or "").upper()
            sym = base + "USDT"
            if sym not in binance_pairs or sym in seen:     # largest coin wins a shared ticker
                continue
            seen.add(sym)
            t = tickers.get(sym) or {}
            price = float(t["lastPrice"]) if t.get("lastPrice") else float(row.get("current_price") or 0.0)
            chg = float(t["priceChangePercent"]) if t.get("priceChangePercent") else float(
                row.get("price_change_percentage_24h") or 0.0)
            parsed.append({
                "id": row.get("id"), "symbol": sym, "base_symbol": base, "name": row.get("name"),
                "image": row.get("image"),
                "current_price": price, "price_usd": price, "price": price,
                "change_24h_pct": chg, "price_change_percentage_24h": chg,
                "market_cap": float(row.get("market_cap") or 0.0),
                "market_cap_rank": int(row.get("market_cap_rank") or 9999),
                "total_volume": float(row.get("total_volume") or 0.0),
                "high_24h": float(t.get("highPrice") or 0.0), "low_24h": float(t.get("lowPrice") or 0.0),
                "price_change_percentage_1h": row.get("price_change_percentage_1h"),
                "price_change_percentage_7d": row.get("price_change_percentage_7d"),
                "price_change_percentage_30d": row.get("price_change_percentage_30d"),
                "sparkline_7d": [],
                "circulating_supply": float(row.get("circulating_supply") or 0.0),
                "source": row.get("source"), "is_listed": True,
            })
            if len(parsed) >= limit:
                break
        if parsed:
            self.cached_listings, self.last_fetch, self.last_error = parsed, time.time(), None
            self.source = parsed[0]["source"]
            logger.info("Coin listings refreshed from %s (%d active exchange assets)", self.source, len(parsed))
            return
        if snap is not None and getattr(snap, "last_error", None):
            self.last_error = f"coin metadata: {snap.last_error}"
        # Fallback: list straight from Binance 24h tickers (no names, ranks or market caps).
        parsed_bin = []
        for sym, t in tickers.items():
            if sym not in binance_pairs:
                continue
            base, price, chg = sym.removesuffix("USDT"), float(t.get("lastPrice") or 0.0), float(t.get("priceChangePercent") or 0.0)
            parsed_bin.append({
                "id": base.lower(), "symbol": sym, "base_symbol": base, "name": base, "image": None,
                "current_price": price, "price_usd": price, "price": price,
                "change_24h_pct": chg, "price_change_percentage_24h": chg,
                "market_cap": None, "market_cap_rank": None, "total_volume": float(t.get("quoteVolume") or 0.0),
                "high_24h": float(t.get("highPrice") or 0.0), "low_24h": float(t.get("lowPrice") or 0.0),
                "price_change_percentage_1h": None, "price_change_percentage_7d": None,
                "price_change_percentage_30d": None, "sparkline_7d": [], "circulating_supply": None,
                "source": "binance_24hr", "is_listed": True,
            })
        if parsed_bin:
            parsed_bin.sort(key=lambda r: -r["total_volume"])
            self.cached_listings, self.last_fetch, self.source = parsed_bin, time.time(), "binance_24hr"
            logger.info("Binance fallback listings populated (%d assets)", len(parsed_bin))
