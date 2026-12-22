"""Who is moving the price: spot buyers, or leverage? Spot and perpetual order flow next to open interest.

CVD (cumulative volume delta) = market buys - market sells, in USD, summed over Binance and OKX (15m
bars: Binance only). Spot and perpetual are kept apart, because one mixed line hides the difference that matters: the same +2% with spot buying behind it, or with
nothing but new leverage. Each window of N bars is described by four changes: price, open interest, spot CVD, perp CVD.
A change counts as up or down when it is beyond half of its own usual size, measured on EARLIER bars only.

Every regime is then checked on this coin's own history: what the price did after each earlier episode, next to what it
did after any bar. A reading with no edge there is a description, not a signal, and nothing here places or sizes a trade.
"""
from __future__ import annotations

import math
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from cryptoscope.derivatives.venues import http, split_multiplier

STEP = {"5m": 300, "15m": 900, "1h": 3600}
BAND = 0.5                  # of the usual size of a change
MIN_HISTORY = 60            # earlier windows needed before a bar is judged

REGIMES: Dict[str, Tuple[str, str]] = {
    "SPOT_LED_UP": ("Spot-led rise", "Real coins are being bought. The sturdier kind of rise."),
    "LEVERAGE_LED_UP": ("Leverage-led rise", "New futures longs push the price while spot does not follow. Fragile: it "
                                             "unwinds quickly if the price stalls."),
    "SHORT_COVERING": ("Short covering", "Price up while open interest falls: shorts are closing. Ends when they are done."),
    "SPOT_LED_DOWN": ("Spot-led fall", "Real coins are being sold, not just futures positions."),
    "LEVERAGE_LED_DOWN": ("New shorts", "Futures shorts push the price while spot does not sell. Fuel for a squeeze if it fails."),
    "LONG_UNWIND": ("Longs closing", "Price and open interest fall together: longs are closing or being liquidated."),
    "ABSORBED_BUYING": ("Buying absorbed", "Heavy market buying, yet the price does not rise: a large seller is taking it."),
    "ABSORBED_SELLING": ("Selling absorbed", "Heavy market selling, yet the price does not fall: a large buyer is taking it."),
    "BUILDING": ("Positions building", "Open interest grows with no direction yet: a larger move often follows, either way."),
    "MIXED_UP": ("Rise, mixed flow", "Price up without a clear driver in the flow."),
    "MIXED_DOWN": ("Fall, mixed flow", "Price down without a clear driver in the flow."),
    "QUIET": ("Quiet", "Nothing beyond this coin's usual noise."),
}


def classify(price: int, oi: int, spot: int, perp: int) -> str:
    """Regime from four signs (-1, 0, +1)."""
    if price > 0:
        if spot > 0:
            return "SPOT_LED_UP"
        if oi > 0 and perp > 0:
            return "LEVERAGE_LED_UP"
        return "SHORT_COVERING" if oi < 0 else "MIXED_UP"
    if price < 0:
        if spot < 0:
            return "SPOT_LED_DOWN"
        if oi > 0 and perp < 0:
            return "LEVERAGE_LED_DOWN"
        return "LONG_UNWIND" if oi < 0 else "MIXED_DOWN"
    if spot + perp >= 1 and min(spot, perp) >= 0:
        return "ABSORBED_BUYING"
    if spot + perp <= -1 and max(spot, perp) <= 0:
        return "ABSORBED_SELLING"
    return "BUILDING" if oi > 0 else "QUIET"


def _changes(x: Sequence[float], w: int, relative: bool) -> List[Optional[float]]:
    return [None if i < w else (x[i] / x[i - w] - 1 if relative else x[i] - x[i - w]) for i in range(len(x))]


def _signs(ch: Sequence[Optional[float]]) -> List[Optional[int]]:
    """Sign of each change against the root-mean-square of the EARLIER ones (no look-ahead)."""
    out: List[Optional[int]] = []
    n, ss = 0, 0.0
    for c in ch:
        if c is None:
            out.append(None)
            continue
        size = math.sqrt(ss / n) if n else 0.0
        out.append(None if n < MIN_HISTORY else (0 if abs(c) <= BAND * size else (1 if c > 0 else -1)))
        n, ss = n + 1, ss + c * c
    return out


def analyse(bars: Sequence[Dict[str, float]], window: int = 12) -> Dict[str, Any]:
    """`bars`: [{t, close, oi, spot, perp}] oldest first; spot / perp = net market buying of that bar in USD."""
    if len(bars) < MIN_HISTORY + 2 * window + 2:
        raise ValueError("not enough history to judge this coin")
    close, oi = [b["close"] for b in bars], [b["oi"] for b in bars]
    spot, perp = [], []
    a = b_ = 0.0
    for b in bars:
        a, b_ = a + b["spot"], b_ + b["perp"]
        spot.append(a)
        perp.append(b_)
    ch = {"price": _changes(close, window, True), "oi": _changes(oi, window, True),
          "spot": _changes(spot, window, False), "perp": _changes(perp, window, False)}
    sg = {k: _signs(v) for k, v in ch.items()}
    names = [None if sg["price"][i] is None else classify(*(sg[k][i] for k in ("price", "oi", "spot", "perp")))
             for i in range(len(bars))]
    now = names[-1]
    return {"regime": now, "title": REGIMES[now][0], "meaning": REGIMES[now][1], "window": window,
            "changes": {k: v[-1] for k, v in ch.items()}, "signs": {k: v[-1] for k, v in sg.items()},
            "since": _since(names, bars), "history": outcomes(names, close, window),
            "series": {"t": [b["t"] for b in bars], "close": close, "oi": oi, "spot": spot, "perp": perp, "regime": names}}


def _since(names: Sequence[Optional[str]], bars: Sequence[Dict[str, float]]) -> float:
    i = len(names) - 1
    while i > 0 and names[i - 1] == names[-1]:
        i -= 1
    return bars[i]["t"]


def outcomes(names: Sequence[Optional[str]], close: Sequence[float], horizon: int) -> List[Dict[str, Any]]:
    """Return over the next `horizon` bars from the start of each episode, next to the average of all judged bars. An
    episode that starts inside the previous one's `horizon` is left out: both would count the same price move (on random
    prices that alone raised false alarms from 0.4% to 1.6%)."""
    fwd = [close[i + horizon] / close[i] - 1 if i + horizon < len(close) else None for i in range(len(close))]
    base = [f for n, f in zip(names, fwd) if n and f is not None]
    mean = sum(base) / len(base) if base else None
    out = []
    for key in REGIMES:
        r, last = [], -horizon
        for i in range(1, len(names)):
            if names[i] == key and names[i - 1] != key and fwd[i] is not None and i - last >= horizon:
                r.append(fwd[i])
                last = i
        if not r:
            continue
        m = sum(r) / len(r)
        sd = math.sqrt(sum((x - m) ** 2 for x in r) / (len(r) - 1)) if len(r) > 1 else 0.0
        t = (m - mean) / (sd / math.sqrt(len(r))) if sd > 0 else None
        # 12 regimes are looked at together, so one of them passes |t| > 2 by luck alone; 3 is the usual correction
        out.append({"regime": key, "title": REGIMES[key][0], "episodes": len(r), "mean": m, "baseline": mean,
                    "up_share": sum(1 for x in r if x > 0) / len(r), "t": t,
                    "edge": bool(len(r) >= 20 and t is not None and abs(t) >= 3)})
    return sorted(out, key=lambda o: -o["episodes"])


# ---------------------------------------------------------------- open interest across venues
def concentration(rows: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Herfindahl index of open interest over venues: 0.2 = evenly over five, 1 = all on one."""
    v = {r["venue"]: r["oi_usd"] for r in rows if (r.get("oi_usd") or 0) > 0}
    total = sum(v.values())
    if len(v) < 2 or total <= 0:
        return None
    share = {k: x / total for k, x in sorted(v.items(), key=lambda kv: -kv[1])}
    hhi = sum(s * s for s in share.values())
    top = next(iter(share))
    note = (f"{top} holds {share[top]:.0%}: a liquidation wave there moves the price everywhere" if hhi >= 0.35 else
            "spread over the exchanges" if hhi <= 0.25 else "moderately concentrated")
    return {"hhi": hhi, "total_usd": total, "share": share, "venues": len(v), "note": note}


# ---------------------------------------------------------------- data
def _okx(coin: str, inst: str, interval: str, px: Dict[float, float], get: Callable, bars: int = 500,
         pause: Callable[[float], None] = time.sleep) -> Dict[float, float]:
    """Net taker USD per bar. Rows are [ts, sells, buys]: SPOT in coins, CONTRACTS in USDT (unit=2), 100 a page."""
    period = "1H" if interval == "1h" else "5m"
    url = "https://www.okx.com/api/v5/rubik/stat/"
    if inst == "SPOT":
        rows = get(f"{url}taker-volume?ccy={coin}&instType=SPOT&period={period}")["data"]
    else:
        rows, end = [], ""
        for page in range(-(-bars // 100)):
            if page:
                pause(0.45)                       # OKX allows 5 requests per 2 seconds here
            got = get(f"{url}taker-volume-contract?instId={coin}-USDT-SWAP&unit=2&limit=100&period={period}{end}")["data"]
            rows += got
            if len(got) < 100:
                break
            end = f"&end={got[-1][0]}"
    out: Dict[float, float] = {}
    for ts, sell, buy in rows:
        t = float(ts) / 1000
        if inst != "SPOT":
            out[t] = float(buy) - float(sell)
        elif t in px:
            out[t] = (float(buy) - float(sell)) * px[t]
    return out


def load(symbol: str, interval: str = "15m", bars: int = 500, get: Callable = http,
         clock: Callable[[], float] = time.time) -> Dict[str, Any]:
    if interval not in STEP:
        raise ValueError("pick 5m, 15m or 1h")
    step, base = STEP[interval], symbol[:-4]
    jobs = {"spot": f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval={interval}&limit={bars}"}
    with ThreadPoolExecutor(4) as pool:
        spot = pool.submit(get, jobs["spot"])
        perp_symbol, perp_rows = symbol, None
        for s in (symbol, "1000" + symbol):
            try:
                perp_rows = get(f"https://fapi.binance.com/fapi/v1/klines?symbol={s}&interval={interval}&limit={bars}")
                perp_symbol = s
                break
            except Exception:
                continue
        if not perp_rows:
            raise ValueError(f"{symbol} has no perpetual on Binance")
        oi_f = pool.submit(get, f"https://fapi.binance.com/futures/data/openInterestHist?symbol={perp_symbol}&period={interval}&limit={bars}")
        s_rows, oi_rows = spot.result(), oi_f.result()
    mult = split_multiplier(perp_symbol[:-4])[1]
    usd = lambda k: 2 * float(k[10]) - float(k[7])  # noqa: E731 - taker-buy quote volume against all quote volume
    s = {k[0] / 1000: k for k in s_rows}
    p = {k[0] / 1000: k for k in perp_rows}
    # open interest is stamped at the END of a bar's start: the value at t + step belongs to bar t
    oi = {o["timestamp"] / 1000 - step: float(o["sumOpenInterest"]) for o in oi_rows}
    done = clock() - step
    ts = [t for t in sorted(s) if t in p and t in oi and t <= done]
    px = {t: float(s[t][4]) for t in ts}
    extra: Dict[str, Dict[float, float]] = {}
    venues, note = ["binance"], None
    if interval == "15m":
        note = "Binance only: OKX keeps too little spot history for 15m bars"
    else:
        try:
            with ThreadPoolExecutor(2) as pool:
                a, b = pool.map(lambda i: _okx(base, i, interval, px, get, bars), ("SPOT", "CONTRACTS"))
            both = [t for t in ts if t in a and t in b]
            # OKX only counts when it covers the stretch: mixing one and two venues would fake a change in flow
            if len(both) >= 300 and both[-1] == ts[-1]:
                extra, ts = {"spot": a, "perp": b}, both
                venues.append("okx")
            else:
                note = "Binance only: OKX has too little history for this coin"
        except Exception as exc:
            note = f"Binance only: OKX did not answer ({type(exc).__name__})"
    out = [{"t": t, "open": float(p[t][1]) / mult, "high": float(p[t][2]) / mult, "low": float(p[t][3]) / mult,
            "close": px[t], "oi": oi[t] * mult, "spot": usd(s[t]) + extra.get("spot", {}).get(t, 0.0),
            "perp": usd(p[t]) + extra.get("perp", {}).get(t, 0.0)} for t in ts]
    return {"symbol": symbol, "perp_symbol": perp_symbol, "interval": interval, "bars": out, "venues": venues, "note": note}


def build(symbol: str, interval: str = "15m", window: int = 12, get: Callable = http,
          coin_rows: Optional[Callable[[str], Sequence[Dict[str, Any]]]] = None,
          progress: Callable[[str], None] = lambda _t: None, clock: Callable[[], float] = time.time) -> Dict[str, Any]:
    from cryptoscope.derivatives import liquidity
    from cryptoscope.derivatives.venues import SNAPSHOT
    progress("spot and futures flow, open interest")
    d = load(symbol, interval, get=get, clock=clock)
    out = {"status": "OK", "generated_at": clock(), **{k: d[k] for k in ("symbol", "perp_symbol", "interval", "venues", "note")},
           **analyse(d["bars"], window), "method": __doc__}
    progress("open interest per exchange")
    try:
        rows = [dict(r) for r in (coin_rows or SNAPSHOT.coin)(symbol[:-4])]
        for r in rows:
            if r["venue"] == "binance" and r["oi_usd"] is None:       # the one venue with no bulk open interest
                r["oi_usd"] = d["bars"][-1]["oi"] * d["bars"][-1]["close"]
        out["concentration"] = concentration(rows)
        out["funding"] = [{k: r[k] for k in ("venue", "rate", "interval_h", "apr", "next_at", "oi_usd")} for r in rows]
    except Exception as exc:
        out["concentration"], out["funding"] = None, []
        out["concentration_error"] = type(exc).__name__
    progress("liquidation map")
    out["map"] = liquidity.build_map(d["bars"])
    return out
