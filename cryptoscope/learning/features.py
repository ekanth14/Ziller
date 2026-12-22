"""Context of a trade decision, as coarse buckets. Computed the same way for past decisions (from Binance
candles that ended before the decision) and for live ones (RiskBot), so a lesson learned from the past means
the same thing when it is applied.

Only bars that had CLOSED before the decision time are used: no lookahead.
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

Candles = Sequence[Dict[str, float]]
HOSTS = ("https://api.binance.com", "https://data-api.binance.vision")
SECONDS = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400}

FEATURES = ("strategy", "symbol", "profile", "hour_utc", "weekend", "vol", "trend15", "btc_regime", "move24h",
            "rr", "debate", "meta", "candle15", "news")


def klines(symbol: str, interval: str, start: float, end: float, timeout: float = 8.0, pause: float = 0.1) -> List[Dict[str, float]]:
    """Binance spot candles with open_time in [start, end), oldest first, paged 1,000 at a time."""
    out: List[Dict[str, float]] = []
    step = SECONDS[interval]
    cursor = int(start * 1000)
    stop = int(end * 1000)
    while cursor < stop:
        q = urllib.parse.urlencode({"symbol": symbol, "interval": interval, "startTime": cursor, "endTime": stop - 1, "limit": 1000})
        rows, err = None, None
        for host in HOSTS:
            try:
                req = urllib.request.Request(f"{host}/api/v3/klines?{q}", headers={"User-Agent": "ZILLERS-Learning/1.0"})
                with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed public hosts
                    rows = json.loads(r.read().decode("utf-8"))
                break
            except Exception as exc:
                err = exc
        if rows is None:
            raise RuntimeError(f"candles unavailable for {symbol}: {type(err).__name__}")
        if not rows:
            break
        out += [{"open_time": r[0] / 1000.0, "open": float(r[1]), "high": float(r[2]), "low": float(r[3]),
                 "close": float(r[4]), "volume": float(r[5]),
                 **({"taker_buy_volume": float(r[9])} if len(r) > 9 else {})} for r in rows]   # field 9: taker buys
        cursor = rows[-1][0] + step * 1000
        if len(rows) < 1000:
            break
        time.sleep(pause)
    return out


def resample(c1m: Candles, seconds: int) -> List[Dict[str, float]]:
    """Aggregate 1m candles into aligned bars of `seconds` (only complete groups are kept)."""
    out: List[Dict[str, float]] = []
    group: List[Dict[str, float]] = []
    for b in c1m:
        start = b["open_time"] - b["open_time"] % seconds
        if group and start != group[0]["open_time"] - group[0]["open_time"] % seconds:
            if len(group) == seconds // 60:
                out.append(_bar(group, seconds))
            group = []
        group.append(b)
    if group and len(group) == seconds // 60:
        out.append(_bar(group, seconds))
    return out


def _bar(g, seconds):
    bar = {"open_time": g[0]["open_time"] - g[0]["open_time"] % seconds, "open": g[0]["open"],
           "high": max(x["high"] for x in g), "low": min(x["low"] for x in g), "close": g[-1]["close"],
           "volume": sum(x["volume"] for x in g)}
    if all("taker_buy_volume" in x for x in g):
        bar["taker_buy_volume"] = sum(x["taker_buy_volume"] for x in g)
    return bar


def closed_before(c: Candles, t: float, seconds: int) -> List[Dict[str, float]]:
    return [b for b in c if b["open_time"] + seconds <= t]


def _ema_last(xs: Sequence[float], n: int) -> Optional[float]:
    if len(xs) < n:
        return None
    k, e = 2 / (n + 1), sum(xs[:n]) / n
    for x in xs[n:]:
        e = x * k + e * (1 - k)
    return e


def _atr_pct(c: Candles, n: int = 14) -> Optional[float]:
    if len(c) < n + 1:
        return None
    trs = [max(c[i]["high"] - c[i]["low"], abs(c[i]["high"] - c[i - 1]["close"]), abs(c[i]["low"] - c[i - 1]["close"]))
           for i in range(len(c) - n, len(c))]
    return sum(trs) / n / c[-1]["close"]


def profile_of(entry: float, stop: float, target: float) -> str:
    s, t = abs(entry - stop) / entry, abs(target - entry) / entry
    return "SWING" if s > 0 and abs(t / s - 2.0) < 0.05 else "SCALP"


def horizon_seconds(entry: float, stop: float, target: float) -> int:
    """StrategyBot brackets: SCALP holds 16 x 15m bars, SWING 48 x 15m bars."""
    return (48 if profile_of(entry, stop, target) == "SWING" else 16) * 900


def candle_bucket(c15: Candles) -> str:
    """Candlestick pattern(s) on the last closed 15 m bar (desk/candle_patterns.py), as one bucket."""
    from cryptoscope.desk.candle_patterns import LOOKBACK, PATTERNS, detect
    if len(c15) < LOOKBACK + 1:
        return "n/a"
    dirs = {PATTERNS[k][1] for k in detect(c15, len(c15) - 1)}
    if not dirs:
        return "none"
    if 1 in dirs and -1 in dirs:
        return "mixed"
    return "bull pattern" if 1 in dirs else "bear pattern" if -1 in dirs else "doji"


def _news(symbol: str, t: float) -> str:
    try:
        from cryptoscope.agents.news_sentiment import tone_bucket
        return tone_bucket(symbol, t)
    except Exception:                                  # no store / unreadable: unknown, never a lesson
        return "n/a"


def context(decision: Dict[str, Any], c15: Candles, btc1h: Candles, news: Optional[str] = None) -> Dict[str, str]:
    """Bucketed features of one decision. `c15` / `btc1h` hold only bars closed before the decision.
    `news` overrides the finBERT tone bucket (tests); by default it is read from the news store as of the decision."""
    t = float(decision["timestamp"])
    entry, stop, target = float(decision["entry_price"]), float(decision["stop_loss"]), float(decision["take_profit"])
    dt = datetime.fromtimestamp(t, timezone.utc)
    f: Dict[str, str] = {
        "strategy": str(decision.get("strategy_id") or "unknown"),
        "symbol": str(decision["symbol"]),
        "profile": profile_of(entry, stop, target),
        "hour_utc": f"{dt.hour // 6 * 6:02d}-{dt.hour // 6 * 6 + 5:02d}",
        "weekend": "weekend" if dt.weekday() >= 5 else "weekday",
    }
    s, tg = abs(entry - stop) / entry, abs(target - entry) / entry
    rr = tg / s if s else 0.0
    f["rr"] = "<1" if rr < 1 else "1-1.5" if rr < 1.5 else ">=1.5"
    a = _atr_pct(c15)
    f["vol"] = "n/a" if a is None else "low <0.4%" if a < 0.004 else "mid 0.4-0.8%" if a < 0.008 else "high >0.8%"
    closes = [b["close"] for b in c15]
    e50 = _ema_last(closes, 50)
    f["trend15"] = "n/a" if e50 is None else "above EMA50" if closes[-1] > e50 else "below EMA50"
    if len(c15) >= 97:
        m = closes[-1] / closes[-97] - 1
        f["move24h"] = "down >3%" if m < -0.03 else "up >3%" if m > 0.03 else "flat ±3%"
    else:
        f["move24h"] = "n/a"
    bc = [b["close"] for b in btc1h]
    be = _ema_last(bc, 50)
    f["btc_regime"] = "n/a" if be is None else "BTC up" if bc[-1] > be else "BTC down"
    verdict, conv = str(decision.get("verdict") or "n/a").upper(), decision.get("conviction")
    if verdict.startswith("APPROVE"):
        f["debate"] = "approve strong" if conv is not None and float(conv) >= 60 else "approve weak"
    else:
        f["debate"] = "reject" if verdict.startswith("REJECT") else "n/a"
    p = decision.get("meta_p")
    f["meta"] = "n/a" if p is None else "<0.45" if p < 0.45 else ">0.55" if p > 0.55 else "0.45-0.55"
    f["candle15"] = candle_bucket(c15)
    f["news"] = news if news is not None else _news(f["symbol"], t)
    return f
