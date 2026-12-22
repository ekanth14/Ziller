"""One normalised row per perpetual from Binance, Bybit, OKX, Bitget and Hyperliquid (public endpoints, no keys).

  rate         funding for the running interval, as the venue shows it (an estimate until it settles)
  interval_h   that contract's own settlement interval; `hourly` = rate / interval_h is what venues are compared on
  mark         price of ONE coin: 1000PEPE and kPEPE contracts are divided back
  oi_usd       open interest in USD (None where the venue has no bulk figure: Binance gives it per symbol)
"""
from __future__ import annotations

import json
import re
import statistics
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

VENUES = ("binance", "bybit", "okx", "bitget", "hyperliquid")
# Entry-level taker fee per fill (lower tiers and maker orders are cheaper)
TAKER = {"binance": 0.0005, "bybit": 0.00055, "okx": 0.0005, "bitget": 0.0006, "hyperliquid": 0.00045}
_PREFIX = re.compile(r"^(1000000|100000|10000|1000|1M(?=[A-Z]{3}))([A-Z0-9]+)$")
Row = Dict[str, Any]
Get = Callable[..., Any]


def http(url: str, body: Optional[Dict[str, Any]] = None, timeout: float = 10.0) -> Any:
    url = urllib.parse.quote(url, safe=":/?&=%,-_.~")          # some contracts have Chinese names
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"User-Agent": "ZILLERS-Flow/1.0", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed public https hosts
        return json.loads(r.read().decode("utf-8"))


def _f(x: Any) -> Optional[float]:
    try:
        v = float(x)
        return v if v == v and abs(v) != float("inf") else None
    except (TypeError, ValueError):
        return None


def split_multiplier(name: str) -> Tuple[str, float]:
    """'1000PEPE' -> ('PEPE', 1000), 'kPEPE' -> ('PEPE', 1000), 'SHIB1000' -> ('SHIB', 1000), 'ETH' -> ('ETH', 1)."""
    if len(name) > 2 and name[0] == "k" and name[1:].isupper():
        return name[1:], 1000.0
    n = name.upper()
    m = _PREFIX.match(n)
    if m:
        return m.group(2), 1e6 if m.group(1) == "1M" else float(m.group(1))
    if n.endswith("1000") and len(n) > 6:
        return n[:-4], 1000.0
    return n, 1.0


def row(venue: str, symbol: str, name: str, rate: Any, interval_h: Any, mark: Any, next_at: Any = None,
        oi_usd: Any = None, volume_usd: Any = None) -> Optional[Row]:
    base, mult = split_multiplier(name)
    rate, interval_h, mark = _f(rate), _f(interval_h), _f(mark)
    if rate is None or not interval_h or interval_h <= 0 or not mark or mark <= 0:
        return None
    return {"venue": venue, "symbol": symbol, "base": base, "mult": mult, "rate": rate, "interval_h": interval_h,
            "hourly": rate / interval_h, "apr": rate / interval_h * 24 * 365, "mark": mark / mult,
            "next_at": (_f(next_at) or 0) / 1000 or None, "oi_usd": _f(oi_usd), "volume_usd": _f(volume_usd)}


def binance(get: Get = http) -> List[Row]:
    from cryptoscope.market_data.funding_intervals import DEFAULT_HOURS, URL, parse
    prem, info = get("https://fapi.binance.com/fapi/v1/premiumIndex"), parse(get(URL))
    vol = {t["symbol"]: t.get("quoteVolume") for t in get("https://fapi.binance.com/fapi/v1/ticker/24hr")}
    return [row("binance", p["symbol"], p["symbol"][:-4], p.get("lastFundingRate"),
                info.get(p["symbol"], DEFAULT_HOURS), p.get("markPrice"), p.get("nextFundingTime"),
                volume_usd=vol.get(p["symbol"]))
            for p in prem if p["symbol"].endswith("USDT") and _f(p.get("nextFundingTime"))]


def bybit(get: Get = http) -> List[Row]:
    rows = get("https://api.bybit.com/v5/market/tickers?category=linear")["result"]["list"]
    hours: Dict[str, float] = {}
    if rows and not rows[0].get("fundingIntervalHour"):
        cursor = ""
        for _ in range(5):
            r = get("https://api.bybit.com/v5/market/instruments-info?category=linear&limit=1000"
                    + (f"&cursor={cursor}" if cursor else ""))["result"]
            hours.update({i["symbol"]: (_f(i.get("fundingInterval")) or 480) / 60 for i in r["list"]})
            cursor = r.get("nextPageCursor") or ""
            if not cursor:
                break
    return [row("bybit", t["symbol"], t["symbol"][:-4], t.get("fundingRate"),
                t.get("fundingIntervalHour") or hours.get(t["symbol"]), t.get("markPrice"), t.get("nextFundingTime"),
                t.get("openInterestValue"), t.get("turnover24h"))
            for t in rows if t["symbol"].endswith("USDT") and t.get("fundingRate")]


def okx(get: Get = http) -> List[Row]:
    fund = get("https://www.okx.com/api/v5/public/funding-rate?instId=ANY")["data"]
    tick = {t["instId"]: t for t in get("https://www.okx.com/api/v5/market/tickers?instType=SWAP")["data"]}
    oi = {o["instId"]: o.get("oiUsd") for o in get("https://www.okx.com/api/v5/public/open-interest?instType=SWAP")["data"]}
    out = []
    for f in fund:
        i = f["instId"]
        if not i.endswith("-USDT-SWAP") or i not in tick:
            continue
        # fundingTime is the settlement the shown rate belongs to; the distance to the next one is the interval
        at, nxt = _f(f.get("fundingTime")), _f(f.get("nextFundingTime"))
        last = _f(tick[i].get("last"))
        out.append(row("okx", i, i.split("-")[0], f.get("fundingRate"), (nxt - at) / 3.6e6 if at and nxt else None, last,
                       at, oi.get(i), (_f(tick[i].get("volCcy24h")) or 0) * (last or 0)))
    return out


def bitget(get: Get = http) -> List[Row]:
    fund = {f["symbol"]: f for f in
            get("https://api.bitget.com/api/v2/mix/market/current-fund-rate?productType=USDT-FUTURES")["data"]}
    out = []
    for t in get("https://api.bitget.com/api/v2/mix/market/tickers?productType=USDT-FUTURES")["data"]:
        f = fund.get(t["symbol"])
        if f and t["symbol"].endswith("USDT"):
            mark = _f(t.get("markPrice")) or _f(t.get("lastPr"))
            out.append(row("bitget", t["symbol"], t["symbol"][:-4], f.get("fundingRate"), f.get("fundingRateInterval"),
                           mark, f.get("nextUpdate"), (_f(t.get("holdingAmount")) or 0) * (mark or 0), t.get("usdtVolume")))
    return out


def hyperliquid(get: Get = http, clock: Callable[[], float] = time.time) -> List[Row]:
    meta, ctx = get("https://api.hyperliquid.xyz/info", {"type": "metaAndAssetCtxs"})
    nxt = (int(clock() // 3600) + 1) * 3600 * 1000
    out = []
    for u, c in zip(meta["universe"], ctx):
        if u.get("isDelisted"):
            continue
        mark = _f(c.get("markPx"))
        out.append(row("hyperliquid", u["name"], u["name"], c.get("funding"), 1, mark, nxt,
                       (_f(c.get("openInterest")) or 0) * (mark or 0), c.get("dayNtlVlm")))
    return out


FETCH = {"binance": binance, "bybit": bybit, "okx": okx, "bitget": bitget, "hyperliquid": hyperliquid}


def fetch_all(get: Get = http, venues: Sequence[str] = VENUES) -> Tuple[List[Row], Dict[str, str]]:
    """Rows of every venue that answered, and {venue: error} for the ones that did not."""
    rows: List[Row] = []
    errors: Dict[str, str] = {}

    def one(v: str):
        try:
            return v, [r for r in FETCH[v](get) if r], None
        except Exception as exc:
            return v, [], f"{type(exc).__name__}: {str(exc)[:80]}"
    with ThreadPoolExecutor(max_workers=len(venues)) as pool:
        for v, got, err in pool.map(one, venues):
            rows += got
            if err:
                errors[v] = err
    return rows, errors


def by_coin(rows: Sequence[Row], tolerance: float = 0.03) -> Dict[str, List[Row]]:
    """Rows grouped by coin. Venues reuse tickers for different coins, so a row whose price is more than `tolerance`
    away from the group's median is dropped (with two venues that disagree, the coin is dropped)."""
    groups: Dict[str, List[Row]] = {}
    for r in rows:
        groups.setdefault(r["base"], []).append(r)
    out = {}
    for base, g in groups.items():
        mid = statistics.median(r["mark"] for r in g)
        g = [r for r in g if abs(r["mark"] / mid - 1) <= tolerance]
        if g:
            out[base] = sorted(g, key=lambda r: VENUES.index(r["venue"]))
    return out


class Snapshot:
    """One shared download of all venues (about 4 MB), at most `ttl` seconds old, for the board, the paper carry trades
    and the open-interest split."""

    def __init__(self, fetch: Callable[[], Tuple[List[Row], Dict[str, str]]] = fetch_all, ttl: float = 45.0,
                 clock: Callable[[], float] = time.time):
        self.fetch, self.ttl, self.clock = fetch, ttl, clock
        self._lock = threading.Lock()
        self._at: Optional[float] = None
        self._value: Tuple[Dict[str, List[Row]], Dict[str, str]] = ({}, {})

    def get(self) -> Tuple[Dict[str, List[Row]], Dict[str, str]]:
        with self._lock:                         # a second caller waits for the first download instead of starting one
            if self._at is None or self.clock() - self._at >= self.ttl:
                rows, errors = self.fetch()
                self._value, self._at = (by_coin(rows), errors), self.clock()
            return self._value

    def coin(self, base: str) -> List[Row]:
        return self.get()[0].get(base, [])


SNAPSHOT = Snapshot()


# ---------------------------------------------------------------- order books and settled funding, per venue
def book(r: Row, get: Get = http) -> Dict[str, List[Tuple[float, float]]]:
    """{'bids': [(price, coins)], 'asks': [...]} best first, in prices and quantities of ONE coin."""
    v, s, m = r["venue"], r["symbol"], r["mult"]
    if v == "binance":
        d = get(f"https://fapi.binance.com/fapi/v1/depth?symbol={s}&limit=100")
        bids, asks, size = d["bids"], d["asks"], 1.0
    elif v == "bybit":
        d = get(f"https://api.bybit.com/v5/market/orderbook?category=linear&symbol={s}&limit=200")["result"]
        bids, asks, size = d["b"], d["a"], 1.0
    elif v == "okx":
        i = get(f"https://www.okx.com/api/v5/public/instruments?instType=SWAP&instId={s}")["data"][0]
        d = get(f"https://www.okx.com/api/v5/market/books?instId={s}&sz=200")["data"][0]
        bids, asks, size = d["bids"], d["asks"], float(i["ctVal"]) * float(i.get("ctMult") or 1)
    elif v == "bitget":
        d = get(f"https://api.bitget.com/api/v2/mix/market/merge-depth?symbol={s}&productType=USDT-FUTURES&limit=100")["data"]
        bids, asks, size = d["bids"], d["asks"], 1.0
    elif v == "hyperliquid":
        lv = get("https://api.hyperliquid.xyz/info", {"type": "l2Book", "coin": s})["levels"]
        bids, asks, size = [(x["px"], x["sz"]) for x in lv[0]], [(x["px"], x["sz"]) for x in lv[1]], 1.0
    else:
        raise ValueError("unknown venue")
    side = lambda lv: [(float(x[0]) / m, float(x[1]) * size * m) for x in lv]  # noqa: E731
    return {"bids": side(bids), "asks": side(asks)}


def settled(r: Row, since: float, get: Get = http) -> List[Tuple[float, float]]:
    """Settled funding [(unix seconds, rate)] after `since`, oldest first."""
    v, s, ms = r["venue"], r["symbol"], int(since * 1000)
    if v == "binance":
        rows = [(x["fundingTime"], x["fundingRate"]) for x in
                get(f"https://fapi.binance.com/fapi/v1/fundingRate?symbol={s}&startTime={ms}&limit=200")]
    elif v == "bybit":
        rows = [(x["fundingRateTimestamp"], x["fundingRate"]) for x in get(
            f"https://api.bybit.com/v5/market/funding/history?category=linear&symbol={s}&limit=200")["result"]["list"]]
    elif v == "okx":
        rows = [(x["fundingTime"], x.get("realizedRate") or x["fundingRate"]) for x in get(
            f"https://www.okx.com/api/v5/public/funding-rate-history?instId={s}&limit=100")["data"]]
    elif v == "bitget":
        rows = [(x["fundingTime"], x["fundingRate"]) for x in get(
            f"https://api.bitget.com/api/v2/mix/market/history-fund-rate?symbol={s}&productType=USDT-FUTURES&pageSize=100")["data"]]
    elif v == "hyperliquid":
        rows = [(x["time"], x["fundingRate"]) for x in
                get("https://api.hyperliquid.xyz/info", {"type": "fundingHistory", "coin": s, "startTime": ms})]
    else:
        raise ValueError("unknown venue")
    return sorted((float(t) / 1000, float(x)) for t, x in rows if float(t) / 1000 > since)
