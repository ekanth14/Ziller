"""Order-flow footprint bars from Binance aggregated trades (flowsurface idea, independent Python code).

A footprint bar splits each candle's volume by price level and by aggressor: trades where the buyer was the taker
lift the ask (buy volume), trades where the seller was the taker hit the bid (sell volume). From that:

  delta            buy volume - sell volume of the bar; cumulative delta (CVD) is its running sum
  POC              point of control: the price level with the most volume in the bar
  value area       the smallest band of levels around the POC holding 70 % of the bar's volume (VAL .. VAH)
  imbalance        diagonal comparison as footprint tools draw it: ask volume at level p against bid volume at the
                   level below (p - step). Buy imbalance when ask(p) >= ratio x bid(p - step); sell imbalance when
                   bid(p) >= ratio x ask(p + step). Three or more in a row are "stacked" imbalances
  absorption hint  a bar with |delta| in the top decile of the sample whose close moved against the delta

Research and display only; nothing here places or sizes an order. Binance's isBuyerMaker flag: True means the buyer
was the maker, so the SELLER was the aggressor.
"""
from __future__ import annotations

import json
import math
import time
from typing import Any, Callable, Dict, List, Optional, Sequence
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ENDPOINTS = ("https://api.binance.com", "https://data-api.binance.vision")
MAX_CALLS = 60          # 60 x 1000 trades; a very busy coin over a long window is cut at the oldest end


def _get(path: str, params: Dict[str, Any], timeout: float = 8.0) -> Any:
    last: Optional[Exception] = None
    for base in ENDPOINTS:
        try:
            req = Request(f"{base}{path}?{urlencode(params)}", headers={"User-Agent": "ZILLERS-Footprint/1.0"})
            with urlopen(req, timeout=timeout) as resp:   # noqa: S310 - fixed https hosts
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:                          # try the fallback host
            last = exc
    raise RuntimeError(f"Binance trades unavailable: {type(last).__name__}")


def fetch_trades(symbol: str, minutes: float, get: Callable = _get, now: Optional[float] = None,
                 progress: Callable[[str], None] = lambda _t: None) -> List[Dict[str, Any]]:
    """Aggregated trades for the last `minutes`, oldest first: {t (s), price, qty, buy (taker was the buyer)}.

    Pages BACKWARDS from the newest trade (fromId = oldest id seen - 1000), so when the call budget runs out on a
    busy coin it is the oldest minutes that are missing, never the latest."""
    start = (now or time.time()) - minutes * 60
    seen: Dict[int, Dict[str, Any]] = {}
    params: Dict[str, Any] = {"symbol": symbol, "limit": 1000}
    for _call in range(MAX_CALLS):
        rows = get("/api/v3/aggTrades", params)
        if not rows:
            break
        for r in rows:
            seen[int(r["a"])] = {"t": int(r["T"]) / 1000.0, "price": float(r["p"]), "qty": float(r["q"]),
                                 "buy": not bool(r["m"]), "id": int(r["a"])}
        first = min(int(r["a"]) for r in rows)
        oldest_t = min(int(r["T"]) for r in rows) / 1000.0
        progress(f"{len(seen)} trades")
        if oldest_t <= start or first <= 0:
            break
        params = {"symbol": symbol, "fromId": max(0, first - 1000), "limit": 1000}
    return sorted((x for x in seen.values() if x["t"] >= start), key=lambda x: x["id"])


def nice_step(price: float, levels_per_pct: float = 20.0) -> float:
    """A round tick bucket: about `levels_per_pct` price levels per 1 % move (1, 2, 2.5 or 5 x a power of ten)."""
    return nice(price / 100.0 / levels_per_pct)


def auto_step(trades: Sequence[Dict[str, Any]], bar_seconds: int, levels: int = 10) -> float:
    """About `levels` price rows in a typical bar: the median bar range / levels, rounded to a nice number."""
    rng: Dict[int, List[float]] = {}
    for tr in trades:
        r = rng.setdefault(int(tr["t"] // bar_seconds), [tr["price"], tr["price"]])
        r[0], r[1] = min(r[0], tr["price"]), max(r[1], tr["price"])
    spans = sorted(hi - lo for lo, hi in rng.values())
    med = spans[len(spans) // 2] if spans else 0.0
    price = trades[-1]["price"]
    return nice(max(med / levels, price * 1e-6)) if med > 0 else nice_step(price)


def nice(raw: float) -> float:
    if raw <= 0:
        return 1.0
    p = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * p:
            return m * p
    return 10 * p


def _value_area(levels: List[Dict[str, float]], share: float = 0.7):
    """VAL / VAH grown out from the POC, taking the heavier neighbouring level each step (the usual TPO rule)."""
    if not levels:
        return None, None
    vols = [lv["buy"] + lv["sell"] for lv in levels]
    total = sum(vols)
    poc = max(range(len(levels)), key=lambda i: vols[i])
    lo = hi = poc
    acc = vols[poc]
    while acc < share * total and (lo > 0 or hi < len(levels) - 1):
        down = vols[lo - 1] if lo > 0 else -1
        up = vols[hi + 1] if hi < len(levels) - 1 else -1
        if up >= down:
            hi += 1
            acc += up
        else:
            lo -= 1
            acc += down
    return levels[lo]["price"], levels[hi]["price"]


def build(trades: Sequence[Dict[str, Any]], bar_seconds: int = 60, step: Optional[float] = None,
          ratio: float = 3.0, min_stack: int = 3) -> Dict[str, Any]:
    """Footprint bars from trades (oldest first). Pure: no network, so it is tested offline."""
    if not trades:
        return {"status": "EMPTY", "bars": [], "step": step}
    step = step or auto_step(trades, bar_seconds)
    bars: Dict[int, Dict[str, Any]] = {}
    for tr in trades:
        k = int(tr["t"] // bar_seconds)
        b = bars.get(k)
        if b is None:
            b = bars[k] = {"t": k * bar_seconds, "open": tr["price"], "high": tr["price"], "low": tr["price"],
                           "close": tr["price"], "levels": {}, "trades": 0}
        b["high"], b["low"], b["close"] = max(b["high"], tr["price"]), min(b["low"], tr["price"]), tr["price"]
        b["trades"] += 1
        lvl = round(math.floor(tr["price"] / step + 1e-9) * step, 10)
        cell = b["levels"].setdefault(lvl, {"buy": 0.0, "sell": 0.0})
        cell["buy" if tr["buy"] else "sell"] += tr["qty"]
    out: List[Dict[str, Any]] = []
    cvd = 0.0
    for k in sorted(bars):
        b = bars[k]
        levels = [{"price": p, "buy": round(v["buy"], 8), "sell": round(v["sell"], 8)}
                  for p, v in sorted(b["levels"].items())]
        buy, sell = sum(x["buy"] for x in levels), sum(x["sell"] for x in levels)
        delta = buy - sell
        cvd += delta
        poc = max(levels, key=lambda x: x["buy"] + x["sell"])["price"]
        val, vah = _value_area(levels)
        by_price = {x["price"]: x for x in levels}
        for x in levels:
            below = by_price.get(round(x["price"] - step, 10))
            above = by_price.get(round(x["price"] + step, 10))
            x["buy_imb"] = bool(below and x["buy"] > 0 and x["buy"] >= ratio * max(below["sell"], 1e-12))
            x["sell_imb"] = bool(above and x["sell"] > 0 and x["sell"] >= ratio * max(above["buy"], 1e-12))
        out.append({"t": b["t"], "open": b["open"], "high": b["high"], "low": b["low"], "close": b["close"],
                    "volume": round(buy + sell, 8), "buy": round(buy, 8), "sell": round(sell, 8),
                    "delta": round(delta, 8), "cvd": round(cvd, 8), "poc": poc, "val": val, "vah": vah,
                    "trades": b["trades"], "levels": levels,
                    "stacked_buy": _longest_run([x["buy_imb"] for x in levels]) >= min_stack,
                    "stacked_sell": _longest_run([x["sell_imb"] for x in levels]) >= min_stack})
    deltas = sorted(abs(b["delta"]) for b in out)
    cut = deltas[int(0.9 * (len(deltas) - 1))] if deltas else 0.0
    for b in out:
        moved = b["close"] - b["open"]
        b["absorption"] = bool(cut > 0 and abs(b["delta"]) >= cut and moved * b["delta"] < 0)
    return {"status": "OK", "step": step, "bar_seconds": bar_seconds, "bars": out, "summary": summarize(out)}


def _longest_run(flags: Sequence[bool]) -> int:
    best = cur = 0
    for f in flags:
        cur = cur + 1 if f else 0
        best = max(best, cur)
    return best


def summarize(bars: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """What a trader reads off a footprint chart, in numbers (also fed to the AI chart digest)."""
    if not bars:
        return {}
    vol = sum(b["volume"] for b in bars)
    buy = sum(b["buy"] for b in bars)
    last = bars[-1]
    n = min(5, len(bars))
    recent = bars[-n:]
    price_move = recent[-1]["close"] - recent[0]["open"]
    cvd_move = sum(b["delta"] for b in recent)
    div = None
    if price_move > 0 and cvd_move < 0:
        div = "bearish"          # price up on net selling: buyers are not the ones moving it
    elif price_move < 0 and cvd_move > 0:
        div = "bullish"
    return {"bars": len(bars), "buy_share": round(buy / vol, 4) if vol else None, "cvd": last["cvd"],
            "last_delta": last["delta"], "last_poc": last["poc"], "last_value_area": [last["val"], last["vah"]],
            "stacked_buy_bars": sum(1 for b in bars if b["stacked_buy"]),
            "stacked_sell_bars": sum(1 for b in bars if b["stacked_sell"]),
            "absorption_bars": sum(1 for b in bars if b["absorption"]),
            "recent_cvd_divergence": div}


def footprint(symbol: str, minutes: float = 30, bar_seconds: int = 60, get: Callable = _get,
              progress: Callable[[str], None] = lambda _t: None) -> Dict[str, Any]:
    if not symbol.isalnum() or not 5 <= len(symbol) <= 20:
        raise ValueError("Invalid symbol")
    minutes = max(1.0, min(float(minutes), 240.0))
    if bar_seconds not in (15, 30, 60, 300, 900):
        raise ValueError("bar must be 15, 30, 60, 300 or 900 seconds")
    trades = fetch_trades(symbol, minutes, get=get, progress=progress)
    out = build(trades, bar_seconds)
    covered = (trades[-1]["t"] - trades[0]["t"]) / 60 if len(trades) > 1 else 0.0
    out.update(symbol=symbol, minutes=minutes, trades=len(trades), covered_minutes=round(covered, 1),
               truncated=covered < minutes * 0.9 and len(trades) >= MAX_CALLS * 1000 * 0.9, method=__doc__)
    return out
