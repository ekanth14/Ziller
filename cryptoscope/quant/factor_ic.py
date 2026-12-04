"""Factor IC lab: which coin characteristics actually rank next-period returns across the liquid Binance universe.

Ideas from Hyper-Alpha-Arena (factors scored by IC, ICIR, win rate and decay half-life; P5-P95 thresholds),
Microsoft Qlib / RD-Agent(Q) (cross-sectional rank IC as the yardstick for a factor) and Harvey-Liu-Zhu (t > 3 for
a factor found by searching many). Independent code; public Binance data only, research only.

Method
  universe   the `top` most traded USDT spot pairs (stablecoins, leveraged tokens and pegs excluded), daily or 4h bars
  factor     value known at bar t's close (no future data)
  IC_t       Spearman rank correlation, across coins, of factor_t with the return from close t to close t+h
  mean IC, ICIR = mean / sd, win rate = share of IC_t > 0
  t-stat     computed on non-overlapping bars (every h-th IC), so overlapping horizons are not double counted
  decay      IC of the factor lagged k bars against the next 1-bar return; half-life = first lag where |IC|
             falls below half of the lag-0 |IC|
  quintile excess      mean return of the top / bottom 20 % of coins by the factor minus the universe mean, per
                       h-bar period (shows which end of the ranking carries the effect: for spot, the end to avoid
                       matters as much as the end to buy)
  significant          |t| >= 3 (many factors x horizons are searched here, so 2 is not enough)
"""
from __future__ import annotations

import json
import math
import time
from typing import Any, Callable, Dict, List, Optional, Sequence
from urllib.request import Request, urlopen

import numpy as np

HORIZONS = (1, 3, 5, 10, 20)
# not crypto risk: pegs, gold, wrapped/staked copies (on top of the scanner's stablecoin list)
EXTRA_SKIP = {"XAUT", "PAXG", "WBTC", "WBETH", "BNSOL", "USDT"}
MIN_DAILY_VOL = 0.006          # below ~11 % annualised the coin behaves like a peg

Candles = Sequence[Dict[str, float]]


def _get(path: str) -> Any:
    err = None
    for base in ("https://api.binance.com", "https://data-api.binance.vision"):
        try:
            with urlopen(Request(base + path, headers={"User-Agent": "ZILLERS-FactorIC/1.0"}), timeout=10) as r:  # noqa: S310
                return json.loads(r.read().decode("utf-8"))
        except Exception as exc:
            err = exc
    raise RuntimeError(f"Binance unavailable: {type(err).__name__}")


def crypto_bases() -> Optional[set]:
    """Coins in the shared CoinPaprika / CoinLore snapshot (2,000 by market cap): tokenized stocks are not in it."""
    try:
        from cryptoscope.market_data.coin_markets import snapshot
        caps = snapshot().caps()
        return {k.upper() for k in caps} or None
    except Exception:
        return None


def universe(top: int = 30, get: Callable[[str], Any] = _get, crypto: Optional[set] = None) -> List[str]:
    from cryptoscope.desk.scanner import LEVERAGED, STABLE_BASES
    rows = [t for t in get("/api/v3/ticker/24hr") if t["symbol"].endswith("USDT")]
    out = []
    for t in sorted(rows, key=lambda t: -float(t["quoteVolume"])):
        base = t["symbol"][:-4]
        if base in STABLE_BASES or base in EXTRA_SKIP or base.endswith(LEVERAGED) or float(t["lastPrice"]) <= 0:
            continue
        if crypto is not None and base not in crypto:
            continue
        out.append(t["symbol"])
        if len(out) >= top:
            break
    return out


# ------------------------------------------------------------------------------------------------ factors
def _roll(x: np.ndarray, n: int, f) -> np.ndarray:
    out = np.full(len(x), np.nan)
    for i in range(n - 1, len(x)):
        out[i] = f(x[i - n + 1:i + 1])
    return out


def _rsi(cl: np.ndarray, n: int = 14) -> np.ndarray:
    d = np.diff(cl, prepend=cl[0])
    up, dn = np.clip(d, 0, None), np.clip(-d, 0, None)
    out = np.full(len(cl), np.nan)
    if len(cl) <= n:
        return out
    au, ad = up[1:n + 1].mean(), dn[1:n + 1].mean()
    for i in range(n, len(cl)):
        if i > n:
            au, ad = (au * (n - 1) + up[i]) / n, (ad * (n - 1) + dn[i]) / n
        out[i] = 100.0 if ad == 0 else 100 - 100 / (1 + au / ad)
    return out


def factor_panel(c: Candles, btc: Optional[np.ndarray] = None) -> Dict[str, np.ndarray]:
    """Every factor for one coin, aligned to its bars (value at index t uses bars <= t only)."""
    o = np.array([b["open"] for b in c], float)
    h = np.array([b["high"] for b in c], float)
    lo = np.array([b["low"] for b in c], float)
    cl = np.array([b["close"] for b in c], float)
    v = np.array([b["volume"] for b in c], float)
    qv = v * cl
    lr = np.diff(np.log(cl), prepend=np.nan)

    def ret(n):
        out = np.full(len(cl), np.nan)
        out[n:] = cl[n:] / cl[:-n] - 1
        return out
    sma50 = _roll(cl, 50, np.mean)
    vol20 = _roll(lr, 20, lambda x: np.nanstd(x, ddof=1))
    vol5 = _roll(lr, 5, lambda x: np.nanstd(x, ddof=1))
    lqv = np.log(np.maximum(qv, 1e-9))
    f = {
        "mom_1": ret(1), "mom_5": ret(5), "mom_20": ret(20), "mom_60": ret(60),
        "mom_60_skip5": np.concatenate([np.full(5, np.nan), ret(55)[:-5]]) if len(cl) > 5 else ret(55),
        "vol_20": vol20, "vol_ratio_5_20": vol5 / vol20,
        "volume_z_20": (lqv - _roll(lqv, 20, np.mean)) / _roll(lqv, 20, lambda x: np.std(x, ddof=1)),
        "turnover_trend": _roll(qv, 5, np.mean) / _roll(qv, 20, np.mean),
        "rsi_14": _rsi(cl), "dist_sma50": cl / sma50 - 1,
        "dist_high_20": cl / _roll(h, 20, np.max) - 1,
        "range_14": _roll((h - lo) / cl, 14, np.mean),
        "amihud_20": _roll(np.abs(lr) / np.maximum(qv, 1.0) * 1e9, 20, np.nanmean),
        "skew_20": _roll(lr, 20, lambda x: float(((x - x.mean()) ** 3).mean() / (x.std() ** 3 + 1e-18))),
        "max_ret_20": _roll(lr, 20, np.nanmax),
        "close_loc_5": _roll((cl - lo) / np.maximum(h - lo, 1e-12), 5, np.mean),
        "up_share_20": _roll((lr > 0).astype(float), 20, np.mean),
        "trend_r2_20": _roll(np.log(cl), 20, _r2),
        "gap_1": np.concatenate([[np.nan], o[1:] / cl[:-1] - 1]),
    }
    if btc is not None and len(btc) == len(cl):
        br = np.diff(np.log(btc), prepend=np.nan)
        f["beta_btc_60"] = _roll_pair(lr, br, 60, lambda a, b: np.cov(a, b)[0, 1] / (np.var(b, ddof=1) + 1e-18))
        f["idio_vol_60"] = _roll_pair(lr, br, 60, _idio)
    return f


def _r2(y: np.ndarray) -> float:
    x = np.arange(len(y), dtype=float)
    if np.isnan(y).any():
        return np.nan
    c = np.corrcoef(x, y)[0, 1]
    return float(c * c * np.sign(c))                     # signed: + for a clean uptrend, - for a clean downtrend


def _idio(a: np.ndarray, b: np.ndarray) -> float:
    beta = np.cov(a, b)[0, 1] / (np.var(b, ddof=1) + 1e-18)
    return float(np.std(a - beta * b, ddof=1))


def _roll_pair(a, b, n, f):
    out = np.full(len(a), np.nan)
    for i in range(n, len(a)):
        x, y = a[i - n + 1:i + 1], b[i - n + 1:i + 1]
        if not (np.isnan(x).any() or np.isnan(y).any()):
            out[i] = f(x, y)
    return out


# ------------------------------------------------------------------------------------------------ IC
def _spearman(x: np.ndarray, y: np.ndarray) -> float:
    ok = ~(np.isnan(x) | np.isnan(y))
    if ok.sum() < 8:
        return np.nan
    rx, ry = _rank(x[ok]), _rank(y[ok])
    sx, sy = rx.std(), ry.std()
    return float(((rx - rx.mean()) * (ry - ry.mean())).mean() / (sx * sy)) if sx > 0 and sy > 0 else np.nan


def _rank(x: np.ndarray) -> np.ndarray:
    order = np.argsort(x, kind="mergesort")
    r = np.empty(len(x))
    r[order] = np.arange(len(x), dtype=float)
    # average ties
    xs = x[order]
    i = 0
    while i < len(xs):
        j = i
        while j + 1 < len(xs) and xs[j + 1] == xs[i]:
            j += 1
        if j > i:
            r[order[i:j + 1]] = (i + j) / 2
        i = j + 1
    return r


def evaluate(panel: Dict[str, Dict[str, np.ndarray]], closes: Dict[str, np.ndarray], horizons=HORIZONS,
             max_lag: int = 10, min_bars: int = 60) -> Dict[str, Any]:
    """panel: symbol -> factor -> series; closes: symbol -> close series; all aligned on the same bars."""
    syms = sorted(closes)
    n = min(len(closes[s]) for s in syms)
    C = np.vstack([closes[s][-n:] for s in syms])                         # coins x bars
    fwd = {hz: np.full_like(C, np.nan) for hz in horizons}
    for hz in horizons:
        fwd[hz][:, :-hz] = C[:, hz:] / C[:, :-hz] - 1
    names = sorted(set.intersection(*[set(panel[s]) for s in syms]))
    out = []
    for name in names:
        F = np.vstack([panel[s][name][-n:] for s in syms])
        row: Dict[str, Any] = {"factor": name, "by_horizon": {}}
        for hz in horizons:
            ics = np.array([_spearman(F[:, t], fwd[hz][:, t]) for t in range(min_bars, n - hz)])
            ics = ics[~np.isnan(ics)]
            if len(ics) < 10:
                continue
            nonover = ics[::hz]
            sd = ics.std(ddof=1)
            t_stat = nonover.mean() / (nonover.std(ddof=1) / math.sqrt(len(nonover))) if len(nonover) > 2 and nonover.std(ddof=1) > 0 else 0.0
            tq, bq = [], []
            for t in range(min_bars, n - hz):
                f, r = F[:, t], fwd[hz][:, t]
                ok = ~(np.isnan(f) | np.isnan(r))
                if ok.sum() < 10:
                    continue
                k = max(1, int(ok.sum() * 0.2))
                srt = np.argsort(f[ok])
                tq.append(r[ok][srt[-k:]].mean() - r[ok].mean())
                bq.append(r[ok][srt[:k]].mean() - r[ok].mean())
            tq_arr = np.array(tq[::hz]) if tq else np.array([])
            bq_arr = np.array(bq[::hz]) if bq else np.array([])
            row["by_horizon"][hz] = {"ic": float(ics.mean()), "icir": float(ics.mean() / sd) if sd > 0 else 0.0,
                                     "win_rate": float((ics > 0).mean()), "t": float(t_stat), "n": int(len(ics)),
                                     "top_q_excess": float(tq_arr.mean()) if len(tq_arr) else None,
                                     "bottom_q_excess": float(bq_arr.mean()) if len(bq_arr) else None}
        lag_ic = []
        for k in range(0, max_lag + 1):
            ics = [_spearman(F[:, t - k], fwd[1][:, t]) for t in range(min_bars + k, n - 1)]
            ics = [x for x in ics if not math.isnan(x)]
            lag_ic.append(float(np.mean(ics)) if ics else None)
        row["decay"] = lag_ic
        row["half_life"] = _half_life(lag_ic)
        cur = F[:, -1]
        okc = cur[~np.isnan(cur)]
        row["percentiles"] = {p: float(np.percentile(okc, p)) for p in (5, 25, 50, 75, 95)} if len(okc) else {}
        best = max(row["by_horizon"].items(), key=lambda kv: abs(kv[1]["t"]), default=(None, None))
        row["best_horizon"] = best[0]
        row["significant"] = bool(best[1] and abs(best[1]["t"]) >= 3)
        if best[1]:
            sign = 1 if best[1]["ic"] > 0 else -1
            order = [syms[i] for i in np.argsort(-sign * np.nan_to_num(cur, nan=-sign * np.inf))]
            row["today_top"] = order[:5]
            row["direction"] = "high is better" if sign > 0 else "low is better"
        out.append(row)
    out.sort(key=lambda r: -abs((r["by_horizon"].get(r["best_horizon"]) or {}).get("t", 0)) if r["best_horizon"] else 0)
    return {"coins": syms, "bars": n, "factors": out, "horizons": list(horizons),
            "significant": [r["factor"] for r in out if r["significant"]]}


def _half_life(lag_ic: List[Optional[float]]) -> Optional[int]:
    if not lag_ic or lag_ic[0] is None or abs(lag_ic[0]) < 1e-9:
        return None
    for k, v in enumerate(lag_ic):
        if v is None or abs(v) < abs(lag_ic[0]) / 2 or (v * lag_ic[0] < 0):
            return k
    return None                                              # still above half after max_lag bars


def run(interval: str = "1d", top: int = 30, bars: int = 500, klines: Optional[Callable] = None,
        get: Callable[[str], Any] = _get, progress: Callable[[str], None] = lambda _t: None) -> Dict[str, Any]:
    from cryptoscope.desk.feed import fetch_klines
    if interval not in ("4h", "1d"):
        raise ValueError("Pick 4h or 1d bars")
    klines = klines or fetch_klines
    progress("universe")
    syms = universe(top, get, crypto_bases())
    if "BTCUSDT" not in syms:
        syms = ["BTCUSDT"] + syms[:-1]
    data: Dict[str, List[Dict[str, float]]] = {}
    for i, s in enumerate(syms):
        progress(f"candles {i + 1}/{len(syms)}: {s}")
        try:
            c = klines(s, interval, bars)
        except Exception:
            continue
        c = [b for b in c if b["open_time"] + (86400 if interval == "1d" else 14400) <= time.time()]   # closed only
        lr = np.diff(np.log([b["close"] for b in c])) if len(c) > 30 else np.array([0.0])
        if len(c) >= bars * 0.6 and (s == "BTCUSDT" or float(np.std(lr[-60:])) >= MIN_DAILY_VOL * (1.0 if interval == "1d" else math.sqrt(1 / 6))):
            data[s] = c
    if len(data) < 10 or "BTCUSDT" not in data:
        raise ValueError("Not enough coins with history")
    # align on common open times
    common = sorted(set.intersection(*[set(int(b["open_time"]) for b in c) for c in data.values()]))
    if len(common) < 120:
        # drop the youngest coins until 120 common bars exist
        for s in sorted(data, key=lambda s: len(data[s])):
            if s == "BTCUSDT":
                continue
            data.pop(s)
            common = sorted(set.intersection(*[set(int(b["open_time"]) for b in c) for c in data.values()]))
            if len(common) >= 120 or len(data) <= 10:
                break
    keep = set(common)
    data = {s: [b for b in c if int(b["open_time"]) in keep] for s, c in data.items()}
    btc = np.array([b["close"] for b in data["BTCUSDT"]], float)
    progress("factors")
    panel = {s: factor_panel(c, btc) for s, c in data.items()}
    closes = {s: np.array([b["close"] for b in c], float) for s, c in data.items()}
    progress("rank IC, decay, quintiles")
    out = evaluate(panel, closes)
    out.update(status="OK", interval=interval, from_t=common[0], to_t=common[-1],
               dropped=[s for s in syms if s not in data], method=__doc__.split("Method", 1)[1].strip())
    return out
