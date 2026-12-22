"""Arbitrage scanner: cross-exchange spreads (ccxt) and triangular loops on Binance (Jane Street ETC bot idea).

Research only. It never places an order and needs no keys: ccxt is used with public endpoints only.

Cross-exchange   for each coin, buy on the venue with the lowest ask and sell on the venue with the highest bid.
                 net = bid_hi / ask_lo - 1 - taker_fee(buy venue) - taker_fee(sell venue). Not counted, and each
                 one is enough to erase a few basis points: withdrawal fees and transfer time (a real desk keeps
                 inventory on both venues instead), USD vs USDT basis when the quotes differ, and depth beyond the
                 top of the book.
Triangular       USDT -> X -> Y -> USDT on Binance's book tickers, buying at the ask and selling at the bid, with a
                 taker fee on each of the three legs. Capacity is the smallest top-of-book size along the loop.

Every scan's best numbers are appended to work/runtime/arb_observations.jsonl, so "is there ever an edge here?" is
answered from data collected over days, not from one lucky snapshot.
"""
from __future__ import annotations

import json
import statistics
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
LOG = ROOT / "work" / "runtime" / "arb_observations.jsonl"
VENUES = ("binance", "okx", "bybit", "kraken", "coinbase", "kucoin")
BASES = ("BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "LINK", "AVAX", "LTC", "DOT", "TRX")
QUOTES = ("USDT", "USDC", "USD")          # first one a venue lists wins
DEFAULT_TAKER = 0.001
BINANCE_TAKER = 0.001
_EX: Dict[str, Any] = {}                  # ccxt instances with loaded markets (load_markets is the slow part)
_INFO: Dict[str, Any] = {}
_LOCK = threading.Lock()


def _ccxt_exchange(name: str) -> Any:
    with _LOCK:
        ex = _EX.get(name)
        if ex is None:
            import ccxt
            ex = getattr(ccxt, name)({"enableRateLimit": True, "timeout": 10000})
            ex.load_markets()
            _EX[name] = ex
        return ex


def venue_quotes(venues: Sequence[str] = VENUES, bases: Sequence[str] = BASES,
                 make: Callable[[str], Any] = _ccxt_exchange,
                 progress: Callable[[str], None] = lambda _t: None) -> Tuple[Dict[str, Dict[str, Dict[str, Any]]], Dict[str, str]]:
    """{venue: {base: {bid, ask, quote, taker, bid_size, ask_size}}} plus {venue: error} for venues that failed."""
    out: Dict[str, Dict[str, Dict[str, Any]]] = {}
    errors: Dict[str, str] = {}
    for v in venues:
        progress(f"quotes from {v}")
        try:
            ex = make(v)
            pick: Dict[str, str] = {}
            for b in bases:
                for q in QUOTES:
                    s = f"{b}/{q}"
                    m = ex.markets.get(s)
                    if m and m.get("spot", True) and m.get("active", True) is not False:
                        pick[b] = s
                        break
            if not pick:
                continue
            syms = list(pick.values())
            if ex.has.get("fetchTickers"):
                tick = ex.fetch_tickers(syms)
            else:
                tick = {s: ex.fetch_ticker(s) for s in syms}
            rows = {}
            for b, s in pick.items():
                t = tick.get(s) or {}
                bid, ask = t.get("bid"), t.get("ask")
                if not bid or not ask or bid <= 0 or ask < bid:
                    continue
                rows[b] = {"bid": float(bid), "ask": float(ask), "quote": s.split("/")[1],
                           "taker": float(ex.markets[s].get("taker") or DEFAULT_TAKER),
                           "bid_size": t.get("bidVolume"), "ask_size": t.get("askVolume")}
            out[v] = rows
        except Exception as err:                     # one venue down never stops the scan
            errors[v] = type(err).__name__ + ": " + str(err)[:120]
    return out, errors


def cross_exchange(quotes: Dict[str, Dict[str, Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Best buy-low / sell-high pair per coin, net of both taker fees, best first."""
    coins = sorted({b for rows in quotes.values() for b in rows})
    out = []
    for b in coins:
        have = [(v, rows[b]) for v, rows in quotes.items() if b in rows]
        if len(have) < 2:
            continue
        best = None
        for bv, buy in have:
            for sv, sell in have:
                if bv == sv:
                    continue
                gross = sell["bid"] / buy["ask"] - 1
                net = gross - buy["taker"] - sell["taker"]
                if best is None or net > best["net_bps"] / 1e4:
                    best = {"coin": b, "buy_on": bv, "buy_ask": buy["ask"], "sell_on": sv, "sell_bid": sell["bid"],
                            "gross_bps": round(gross * 1e4, 2), "fees_bps": round((buy["taker"] + sell["taker"]) * 1e4, 2),
                            "net_bps": round(net * 1e4, 2),
                            "quote_mismatch": buy["quote"] != sell["quote"],
                            "quotes": f"{buy['quote']}/{sell['quote']}"}
        mids = [(r["bid"] + r["ask"]) / 2 for _v, r in have]
        best["venues"] = len(have)
        best["mid_dispersion_bps"] = round((max(mids) / min(mids) - 1) * 1e4, 2)
        out.append(best)
    out.sort(key=lambda r: -r["net_bps"])
    return out


def _get_json(url: str, timeout: float = 10.0) -> Any:
    req = Request(url, headers={"User-Agent": "ZILLERS-Arb/1.0"})
    with urlopen(req, timeout=timeout) as resp:          # noqa: S310 - fixed https hosts
        return json.loads(resp.read().decode("utf-8"))


def binance_book(get: Callable[[str], Any] = _get_json) -> Tuple[Dict[str, Tuple[str, str]], Dict[str, Dict[str, float]]]:
    """({symbol: (base, quote)} for TRADING spot pairs, {symbol: bid/ask/sizes}) from Binance's public REST."""
    base = "https://data-api.binance.vision"
    info = _INFO.get("binance")
    if info is None or time.time() - info[0] > 86400:
        raw = get(base + "/api/v3/exchangeInfo?permissions=SPOT")
        pairs = {s["symbol"]: (s["baseAsset"], s["quoteAsset"]) for s in raw.get("symbols", [])
                 if s.get("status") == "TRADING"}
        info = _INFO["binance"] = (time.time(), pairs)
    pairs = info[1]
    book = {}
    for r in get(base + "/api/v3/ticker/bookTicker"):
        s = r.get("symbol")
        if s in pairs:
            bid, ask = float(r["bidPrice"]), float(r["askPrice"])
            if bid > 0 and ask >= bid:
                book[s] = {"bid": bid, "ask": ask, "bid_qty": float(r["bidQty"]), "ask_qty": float(r["askQty"])}
    return pairs, book


def triangular(pairs: Dict[str, Tuple[str, str]], book: Dict[str, Dict[str, float]], start: str = "USDT",
               fee: float = BINANCE_TAKER, top: int = 15) -> Dict[str, Any]:
    """Every USDT -> X -> Y -> USDT loop with a direct X/Y market; net return after three taker fees."""
    by: Dict[Tuple[str, str], str] = {(b, q): s for s, (b, q) in pairs.items() if s in book}
    usdt = {b for (b, q) in by if q == start}

    def leg(have: str, want: str) -> Optional[Tuple[float, float, str]]:
        """Units of `want` per unit of `have`, the leg's capacity in units of `have`, and the market used."""
        s = by.get((have, want))
        if s:                                   # sell base `have` for quote `want` at the bid
            t = book[s]
            return t["bid"], t["bid_qty"], s
        s = by.get((want, have))
        if s:                                   # buy base `want` with quote `have` at the ask
            t = book[s]
            return 1.0 / t["ask"], t["ask_qty"] * t["ask"], s
        return None

    loops = []
    for x in usdt:
        a = leg(start, x)
        if a is None:
            continue
        for y in usdt:
            if y == x:
                continue
            b = leg(x, y)
            if b is None:
                continue
            c = leg(y, start)
            if c is None:
                continue
            gross = a[0] * b[0] * c[0] - 1
            net = (1 + gross) * (1 - fee) ** 3 - 1
            cap_usdt = min(a[1], b[1] / a[0], c[1] / (a[0] * b[0]))   # every leg's size expressed in USDT in
            loops.append({"path": f"{start}>{x}>{y}>{start}", "markets": [a[2], b[2], c[2]],
                          "gross_bps": round(gross * 1e4, 2), "net_bps": round(net * 1e4, 2),
                          "capacity_usdt": round(cap_usdt, 2)})
    loops.sort(key=lambda r: -r["net_bps"])
    nets = [r["net_bps"] for r in loops]
    return {"loops_checked": len(loops), "positive": sum(1 for v in nets if v > 0),
            "best": loops[:top], "median_net_bps": round(statistics.median(nets), 2) if nets else None,
            "fee_per_leg_bps": round(fee * 1e4, 2)}


def _log(entry: Dict[str, Any], path: Path = LOG, keep: int = 5000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    lines.append(json.dumps(entry))
    path.write_text("\n".join(lines[-keep:]) + "\n", encoding="utf-8")


def history(path: Path = LOG) -> Dict[str, Any]:
    """How often a scan found a net-positive opportunity, over every scan logged."""
    rows: List[Dict[str, Any]] = []
    if path.is_file():
        for ln in path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(ln))
            except ValueError:
                continue
    if not rows:
        return {"scans": 0}

    def share(key):
        vals = [r[key] for r in rows if r.get(key) is not None]
        return (round(sum(1 for v in vals if v > 0) / len(vals), 4) if vals else None,
                max(vals) if vals else None, round(statistics.median(vals), 2) if vals else None)
    xs, xmax, xmed = share("best_cross_net_bps")
    ts, tmax, tmed = share("best_tri_net_bps")
    return {"scans": len(rows), "since": rows[0]["t"], "cross_positive_share": xs, "cross_best_bps": xmax,
            "cross_median_best_bps": xmed, "tri_positive_share": ts, "tri_best_bps": tmax, "tri_median_best_bps": tmed}


def scan(venues: Sequence[str] = VENUES, bases: Sequence[str] = BASES, make: Callable[[str], Any] = _ccxt_exchange,
         get: Callable[[str], Any] = _get_json, log_path: Optional[Path] = LOG,
         progress: Callable[[str], None] = lambda _t: None) -> Dict[str, Any]:
    t0 = time.time()
    quotes, errors = venue_quotes(venues, bases, make, progress)
    cross = cross_exchange(quotes)
    progress("Binance triangular loops")
    try:
        pairs, book = binance_book(get)
        tri = triangular(pairs, book)
    except Exception as err:
        tri = {"error": type(err).__name__ + ": " + str(err)[:120], "loops_checked": 0, "best": []}
    clean = [r for r in cross if not r["quote_mismatch"]]
    entry = {"t": round(t0), "best_cross_net_bps": clean[0]["net_bps"] if clean else None,
             "best_cross": f"{clean[0]['coin']} {clean[0]['buy_on']}->{clean[0]['sell_on']}" if clean else None,
             "best_tri_net_bps": tri["best"][0]["net_bps"] if tri.get("best") else None,
             "venues_ok": sorted(quotes)}
    if log_path is not None:
        _log(entry, log_path)
    return {"status": "OK", "scanned_at": t0, "took_s": round(time.time() - t0, 1), "venues_ok": sorted(quotes),
            "venue_errors": errors, "cross": cross, "triangular": tri,
            "history": history(log_path) if log_path is not None else {}, "method": __doc__}


def coin_list(text: Optional[str]) -> List[str]:
    if not text:
        return list(BASES)
    out = [t.strip().upper() for t in text.split(",") if t.strip()]
    if not out or len(out) > 20 or any(not t.isalnum() or len(t) > 10 for t in out):
        raise ValueError("Give 1-20 coin tickers, comma-separated")
    return out


def venue_list(text: Optional[str]) -> List[str]:
    if not text:
        return list(VENUES)
    out = [t.strip().lower() for t in text.split(",") if t.strip()]
    allowed = set(VENUES) | {"gateio", "bitget", "mexc", "htx", "bitstamp", "gemini"}
    if not out or any(v not in allowed for v in out):
        raise ValueError("Unknown venue; pick from " + ", ".join(sorted(allowed)))
    return out


def iter_scans(n: int, every_s: float, **kw: Any) -> Iterable[Dict[str, Any]]:  # pragma: no cover - CLI helper
    for _ in range(n):
        yield scan(**kw)
        time.sleep(every_s)


if __name__ == "__main__":   # python -m cryptoscope.desk.arb_scanner [scans] [seconds between]
    import sys
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    gap = float(sys.argv[2]) if len(sys.argv) > 2 else 60
    for r in iter_scans(n, gap):
        x = r["cross"][0] if r["cross"] else {}
        print(f"cross best {x.get('coin')} {x.get('net_bps')} bp · triangular best "
              f"{(r['triangular'].get('best') or [{}])[0].get('net_bps')} bp · venues {','.join(r['venues_ok'])}")
