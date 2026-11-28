"""Extra analyst roles for the debate (idea from TradingAgents' analyst team; independent implementation).

  News analyst         reads public crypto-news RSS headlines (Cointelegraph, CoinDesk, Decrypt) from the last
                       24 hours that mention the coin, scores them with a finance word list, and flags serious
                       events (hack, exploit, delisting, regulator charges, insolvency) or clearly negative coverage.
  Fundamental analyst  reads CoinGecko's public market data: market cap, fully diluted valuation (FDV) and 24 h
                       volume, and flags very small caps and heavy future dilution (FDV far above market cap).

Both are deterministic (no LLM call, so no extra latency or hallucination), cached, and VETO-ONLY: DebateBot lets
them turn an APPROVE into a REJECT with the reason, never the other way round. If a source is unreachable the
analyst gives no opinion and the debate stands as it was. ZILLERS_ANALYSTS=0 switches them off.
"""
from __future__ import annotations

import json
import re
import os
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Dict, List, Optional

FEEDS = ("https://cointelegraph.com/rss", "https://www.coindesk.com/arc/outboundfeeds/rss/", "https://decrypt.co/feed")
NAMES = {"BTC": ["bitcoin"], "ETH": ["ethereum", "ether"], "SOL": ["solana"], "XRP": ["ripple", "xrp"], "BNB": ["bnb", "binance coin"],
         "DOGE": ["dogecoin"], "ADA": ["cardano"], "NEAR": ["near protocol"], "UNI": ["uniswap"], "LINK": ["chainlink"],
         "HYPE": ["hyperliquid"], "ENA": ["ethena"], "ZEC": ["zcash"], "AVAX": ["avalanche"], "DOT": ["polkadot"],
         "TRX": ["tron"], "SUI": ["sui"], "TAO": ["bittensor"], "INJ": ["injective"], "LTC": ["litecoin"], "PEPE": ["pepe"],
         "XAUT": ["tether gold"], "AAVE": ["aave"], "APT": ["aptos"], "ARB": ["arbitrum"], "OP": ["optimism"]}
SEVERE = ("hack", "hacked", "exploit", "exploited", "drained", "delist", "delisting", "bankrupt", "insolvent", "insolvency",
          "sec sues", "sec charges", "charged", "indicted", "fraud", "rug pull", "halts withdrawals", "suspends withdrawals")
NEGATIVE = ("crash", "plunge", "plunges", "slump", "tumble", "tumbles", "sell-off", "selloff", "dump", "falls", "drops",
            "lawsuit", "investigation", "probe", "ban", "banned", "outage", "liquidation", "liquidations", "breach", "scam",
            "warning", "downgrade", "bearish", "losses")
POSITIVE = ("surge", "surges", "rally", "rallies", "soar", "soars", "jumps", "record high", "all-time high", "approval",
            "approved", "partnership", "adoption", "upgrade", "launches", "listing", "bullish", "gains", "inflows")


def _get(url: str, timeout: float = 6.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "ZILLERS-Analysts/1.0", "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed public hosts
        return r.read(2_000_000)


def _gecko_get(url: str, timeout: float = 6.0) -> bytes:
    """Every CoinGecko call in the process shares one rate limit and 429 back-off
    (cryptoscope/market_data/coingecko_gate.py); callers fall back to their last good answer."""
    from cryptoscope.market_data.coingecko_gate import gecko_get
    return gecko_get(url, timeout=timeout)


def _snapshot_row(base: str) -> Optional[Dict[str, Any]]:
    """The coin's row in the shared top-500 CoinGecko snapshot (no extra call for large coins)."""
    from cryptoscope.market_data.coingecko_gate import snapshot
    return snapshot().by_symbol(base)


class _Cache:
    def __init__(self):
        self._d: Dict[str, tuple] = {}
        self._lock = threading.Lock()

    def get(self, key, ttl, make, stale_ok: float = 0.0):
        """Cached make(); when make() fails, a value up to `stale_ok` seconds old is served instead of the error."""
        with self._lock:
            hit = self._d.get(key)
            if hit and time.time() - hit[0] < ttl:
                return hit[1]
        try:
            val = make()
        except Exception:
            if hit and time.time() - hit[0] < ttl + stale_ok:
                return hit[1]
            raise
        with self._lock:
            self._d[key] = (time.time(), val)
        return val


def _words(text: str, words) -> List[str]:
    t = text.lower()
    return [w for w in words if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", t)]


class NewsAnalyst:
    def __init__(self, get: Callable[[str], bytes] = _get, feeds=FEEDS, ttl: float = 600.0, window_h: float = 24.0):
        self.get, self.feeds, self.ttl, self.window_h = get, feeds, ttl, window_h
        self._cache = _Cache()

    def headlines(self) -> List[Dict[str, Any]]:
        def load():
            out = []
            for url in self.feeds:
                try:
                    root = ET.fromstring(self.get(url))
                except Exception:
                    continue
                for item in root.iter("item"):
                    title = (item.findtext("title") or "").strip()
                    try:
                        ts = parsedate_to_datetime(item.findtext("pubDate") or "").timestamp()
                    except Exception:
                        ts = None
                    if title:
                        out.append({"title": title, "time": ts, "source": urllib.parse.urlsplit(url).hostname})
            return out
        return self._cache.get("feeds", self.ttl, load)

    def assess(self, symbol: str, now: Optional[float] = None) -> Dict[str, Any]:
        now = time.time() if now is None else now
        base = symbol.upper().removesuffix("USDT").removesuffix("B") if symbol.upper().endswith("BUSDT") else symbol.upper().removesuffix("USDT")
        terms = [base.lower()] + NAMES.get(base, [])
        news = self.headlines()
        if not news:
            return {"role": "news", "opinion": None, "detail": "no news feed reachable"}
        hits = [h for h in news if (h["time"] is None or now - h["time"] <= self.window_h * 3600)
                and any(re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])", h["title"].lower()) for t in terms)]
        severe = [h for h in hits if _words(h["title"], SEVERE)]
        score = sum(len(_words(h["title"], POSITIVE)) - len(_words(h["title"], NEGATIVE)) - 2 * len(_words(h["title"], SEVERE)) for h in hits)
        veto = None
        if severe:
            veto = f"NEWS_RISK: {len(severe)} serious headline(s), e.g. \"{severe[0]['title'][:90]}\""
        elif len(hits) >= 2 and score <= -3:
            veto = f"NEWS_NEGATIVE: {len(hits)} headlines in {self.window_h:.0f} h, sentiment score {score}"
        return {"role": "news", "opinion": "veto" if veto else "no objection", "veto": veto, "headlines": len(hits),
                "score": score, "examples": [h["title"][:120] for h in hits[:3]]}


class FundamentalAnalyst:
    BASE = "https://api.coingecko.com/api/v3"

    def __init__(self, get: Callable[[str], bytes] = _gecko_get, ttl: float = 6 * 3600, min_cap: float = 100e6,
                 max_fdv_ratio: float = 4.0, cache_file: Optional[str] = None,
                 snapshot_row: Optional[Callable[[str], Optional[Dict[str, Any]]]] = None):
        self.get, self.ttl, self.min_cap, self.max_fdv_ratio = get, ttl, min_cap, max_fdv_ratio
        # Large coins are answered from the shared top-500 snapshot; only smaller ones need their own calls.
        self.snapshot_row = snapshot_row if snapshot_row is not None else (_snapshot_row if get is _gecko_get else None)
        self._cache = _Cache()
        # Persisted across restarts so a CoinGecko 429 right after start-up (when the self-test runs) still has an answer.
        # Only the default (live) fetcher persists; tests that inject `get` stay in memory.
        if cache_file is None and get is _gecko_get:
            from pathlib import Path
            cache_file = os.environ.get("ZILLERS_COINGECKO_CACHE") or str(
                Path(__file__).resolve().parents[2] / "work" / "runtime" / "coingecko_cache.json")
        self._cache_file = cache_file
        if cache_file:
            try:
                for k, (ts, val) in json.loads(open(cache_file, encoding="utf-8").read()).items():
                    self._cache._d[tuple(k.split("|", 1))] = (float(ts), val)
            except (OSError, ValueError, TypeError):
                pass

    def _save(self) -> None:
        if not self._cache_file:
            return
        try:
            with self._cache._lock:
                data = {f"{k[0]}|{k[1]}": [ts, val] for k, (ts, val) in self._cache._d.items()}
            tmp = self._cache_file + ".tmp"
            os.makedirs(os.path.dirname(self._cache_file) or ".", exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self._cache_file)
        except OSError:
            pass

    def _coin_id(self, base: str) -> Optional[str]:
        def load():
            data = json.loads(self.get(f"{self.BASE}/search?query={urllib.parse.quote(base)}"))
            exact = [c for c in data.get("coins", []) if str(c.get("symbol", "")).upper() == base]
            exact.sort(key=lambda c: c.get("market_cap_rank") or 10 ** 9)
            return exact[0]["id"] if exact else None
        return self._cache.get(("id", base), 24 * 3600, load, stale_ok=30 * 86400)

    def assess(self, symbol: str) -> Dict[str, Any]:
        base = symbol.upper().removesuffix("USDT")
        m = None
        if self.snapshot_row is not None:
            try:
                m = self.snapshot_row(base)
            except Exception:  # noqa: BLE001 - fall through to the per-coin lookup
                m = None
        if m:
            cid = m.get("id")
        else:
            try:
                cid = self._coin_id(base)
                if not cid:
                    return {"role": "fundamental", "opinion": None, "detail": f"{base} not found on CoinGecko"}
                m = self._cache.get(("m", cid), self.ttl, lambda: json.loads(self.get(
                    f"{self.BASE}/coins/markets?vs_currency=usd&ids={urllib.parse.quote(cid)}"))[0], stale_ok=7 * 86400)
            except Exception as exc:
                why = "CoinGecko rate limit" if "429" in str(exc) or "rate limited" in str(exc) else type(exc).__name__
                return {"role": "fundamental", "opinion": None, "detail": f"market data unavailable ({why})"}
            self._save()
        cap, fdv, vol = m.get("market_cap") or 0, m.get("fully_diluted_valuation"), m.get("total_volume") or 0
        veto = None
        if cap and cap < self.min_cap:
            veto = f"SMALL_CAP: market cap ${cap / 1e6:,.0f}M below ${self.min_cap / 1e6:,.0f}M"
        elif cap and fdv and fdv / cap > self.max_fdv_ratio:
            veto = f"DILUTION_RISK: fully diluted value is {fdv / cap:.1f}x the market cap (future unlocks)"
        return {"role": "fundamental", "opinion": "veto" if veto else "no objection", "veto": veto, "coin": cid,
                "market_cap": cap, "fdv_ratio": (fdv / cap) if cap and fdv else None,
                "volume_to_cap": (vol / cap) if cap else None, "rank": m.get("market_cap_rank")}


class DerivativesAnalyst:
    """Positioning on Binance USD-M perpetuals (public data). Funding is already a RiskBot filter
    (quant/market_filters.py), so this one looks at what funding misses:
      LEVERAGED_PUMP   open interest up > 25 % in 24 h while price is up > 5 % (new leverage chasing the move;
                       such moves tend to unwind in liquidation cascades)
      CROWDED_LONGS    more than 3 accounts long for every account short (global long/short account ratio)"""
    BASE = "https://fapi.binance.com"

    def __init__(self, get: Callable[[str], bytes] = _get, ttl: float = 600.0, oi_jump: float = 0.25,
                 price_jump: float = 0.05, max_ls: float = 3.0):
        self.get, self.ttl, self.oi_jump, self.price_jump, self.max_ls = get, ttl, oi_jump, price_jump, max_ls
        self._cache = _Cache()

    def assess(self, symbol: str) -> Dict[str, Any]:
        sym = symbol.upper()

        def load():
            oi = json.loads(self.get(f"{self.BASE}/futures/data/openInterestHist?symbol={sym}&period=1h&limit=25"))
            ls = json.loads(self.get(f"{self.BASE}/futures/data/globalLongShortAccountRatio?symbol={sym}&period=1h&limit=1"))
            px = json.loads(self.get(f"{self.BASE}/fapi/v1/klines?symbol={sym}&interval=1h&limit=25"))
            return oi, ls, px
        try:
            oi, ls, px = self._cache.get(("d", sym), self.ttl, load)
            if not isinstance(oi, list) or len(oi) < 2 or not isinstance(px, list) or len(px) < 2:
                return {"role": "derivatives", "opinion": None, "detail": "no perpetual market for this coin"}
        except Exception as exc:
            return {"role": "derivatives", "opinion": None, "detail": f"futures data unavailable ({type(exc).__name__})"}
        oi_chg = float(oi[-1]["sumOpenInterest"]) / float(oi[0]["sumOpenInterest"]) - 1 if float(oi[0]["sumOpenInterest"]) else 0.0
        px_chg = float(px[-1][4]) / float(px[0][1]) - 1 if float(px[0][1]) else 0.0
        ratio = float(ls[-1]["longShortRatio"]) if isinstance(ls, list) and ls else None
        veto = None
        if oi_chg > self.oi_jump and px_chg > self.price_jump:
            veto = f"LEVERAGED_PUMP: open interest {oi_chg:+.0%} and price {px_chg:+.0%} in 24 h"
        elif ratio is not None and ratio > self.max_ls:
            veto = f"CROWDED_LONGS: {ratio:.1f} accounts long per account short"
        return {"role": "derivatives", "opinion": "veto" if veto else "no objection", "veto": veto,
                "oi_change_24h": oi_chg, "price_change_24h": px_chg, "long_short_ratio": ratio}


class AnalystTeam:
    def __init__(self, news: Optional[NewsAnalyst] = None, fundamental: Optional[FundamentalAnalyst] = None,
                 derivatives: Optional[DerivativesAnalyst] = None):
        self.news = news or NewsAnalyst()
        self.fundamental = fundamental or FundamentalAnalyst()
        self.derivatives = derivatives or DerivativesAnalyst()

    def assess(self, symbol: str) -> Dict[str, Any]:
        reports = []
        for a in (self.news, self.fundamental, self.derivatives):
            try:
                reports.append(a.assess(symbol))
            except Exception as exc:                      # an analyst failing never blocks or approves anything
                reports.append({"role": type(a).__name__, "opinion": None, "detail": type(exc).__name__})
        vetoes = [r["veto"] for r in reports if r.get("veto")]
        return {"vetoes": vetoes, "reports": reports}
