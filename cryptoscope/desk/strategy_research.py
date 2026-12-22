"""Research strategies (2026-12-06): eight long-only rules from the market-microstructure, time-series and
seasonality literature, written for the Strategy Lab (closed bars; decided on bar t's close, filled at t+1's open).

Each maps candles to positions (1 = long, 0 = cash) from bars up to t only. They are registered in
strategy_lab.STRATEGIES, so the Lab backtests them, the daily strategy search tries them (with @trend / @range
variants where the family has one) and none trades before the promotion gate passes it. docs/STRATEGY_RESEARCH.md
has the formulas, sources and the first gate results.

  Kalman trend        local linear trend filter on log price (level + slope; noise from an EWMA of squared returns,
                      level / slope process noise 1e-2 / 1e-4 of it); enter when the filtered slope's t-statistic > 2
                      with price above the level; exit when the slope turns negative (Harvey 1989)
  IBS reversion       internal bar strength (close - low) / (high - low) < 0.15 on a full bar (range > 0.5 ATR14) in
                      an uptrend (close > EMA100); exit IBS > 0.7, close > the previous high, or 8 bars (Pagonidis 2014)
  Variance-ratio switch  Lo-MacKinlay VR(4) over 96 bars. VR > 1.2 (returns persist): momentum entry when the 4-bar
                      return > 0 and close > EMA20, exit close < EMA20. VR < 0.8 (returns revert): buy a 4-bar return
                      more than 1.5 sd below its mean, exit close >= SMA20. Both at most 16 bars (Lo & MacKinlay 1988)
  Hour drift          time-of-day seasonality learned from the past only: the mean log return of the coming UTC hour
                      over the last 288 bars (12 days of 1h bars), one non-overlapping sample a day; enter on the hour
                      when it is > 8 bp with t > 3 (about p < 0.05 after testing 24 hours) on >= 10 samples, hold that
                      hour. 4h bars use their hour, daily bars the weekday. Bars shorter than 1h never collect 10 samples
                      in 288 bars, so it stays flat there: a Lab strategy may not need more than 300 bars of history
                      (bias_check.startup), or its live decisions would differ from the backtest
  Taker flow          order imbalance from Binance taker volume, OI = 2 * taker_buy / volume - 1, EWMA(4); enter when
                      its 96-bar z-score > 2 on an up bar above EMA50; exit z < 0, close < EMA20 or 8 bars (order
                      imbalance predicts returns: Chordia & Subrahmanyam 2004). Needs taker_buy_volume (Binance
                      klines field 9); candles without it give no trades
  Permutation-entropy trend  Bandt-Pompe permutation entropy (order 3) of the last 48 closes; enter when it is in the
                      lowest 20 % of its last 200 values (an orderly market) with a positive 24-bar return above EMA50;
                      exit when it rises above its median, close < EMA20, or 16 bars (Bandt & Pompe 2002)
  Volume shock        log-volume z-score against the previous 96 bars > 2.5 on an up bar closing in its top 30 %, above
                      EMA50: the high-volume return premium; exit close < the shock bar's low or 8 bars
                      (Gervais, Kaniel & Mingelgrin 2001)
  Clenow momentum     90-bar least-squares fit of log price on time: enter when R^2 > 0.6, slope > 0 and close > EMA50
                      (a steady trend, not a spike); exit when R^2 < 0.3 or the slope turns negative (Clenow 2015)
"""
from __future__ import annotations

import math
from collections import deque
from typing import Callable, Dict, List, Optional, Sequence

import numpy as np

Candles = Sequence[Dict[str, float]]


# --------------------------------------------------------------------------- helpers (causal: bar i uses bars <= i)
def _arr(c: Candles, key: str) -> np.ndarray:
    return np.array([float(b.get(key, 0.0) or 0.0) for b in c], dtype=float)


def _ema(x: np.ndarray, n: int) -> np.ndarray:
    k, out = 2.0 / (n + 1), np.empty(len(x))
    for i, v in enumerate(x):
        out[i] = v if i == 0 else k * v + (1 - k) * out[i - 1]
    return out


def _roll_mean_std(x: np.ndarray, n: int):
    """Mean and sample sd of x[i-n+1 .. i] (NaN before n values). Prefix sums: a shorter history gives the same
    numbers for the same bars, so the lookahead check sees identical decisions."""
    x = np.asarray(x, dtype=float)
    m, s = np.full(len(x), np.nan), np.full(len(x), np.nan)
    if len(x) < n or n < 2:
        return m, s
    cs, cs2 = np.concatenate(([0.0], np.cumsum(x))), np.concatenate(([0.0], np.cumsum(x * x)))
    tot, tot2 = cs[n:] - cs[:-n], cs2[n:] - cs2[:-n]
    mean = tot / n
    var = np.maximum(tot2 / n - mean * mean, 0.0) * n / (n - 1)
    m[n - 1:], s[n - 1:] = mean, np.sqrt(var)
    return m, s


def _atr(c: Candles, n: int = 14) -> np.ndarray:
    h, lo, cl = _arr(c, "high"), _arr(c, "low"), _arr(c, "close")
    tr = np.empty(len(c))
    if len(c):
        tr[0] = h[0] - lo[0]
    for i in range(1, len(c)):
        tr[i] = max(h[i] - lo[i], abs(h[i] - cl[i - 1]), abs(lo[i] - cl[i - 1]))
    out, a = np.full(len(c), np.nan), None
    for i in range(len(c)):                       # Wilder smoothing, as strategy_lab.atr
        if i == n - 1:
            a = float(np.mean(tr[:n]))
        elif i >= n:
            a = (a * (n - 1) + tr[i]) / n
        if a is not None:
            out[i] = a
    return out


def _run(n: int, start: int, enter: Callable[[int], bool], exit_: Callable[[int], bool],
         max_bars: Optional[int] = None) -> List[int]:
    """Long from an entry until the exit rule (or `max_bars` bars in the trade); no re-entry on the exit bar."""
    pos, cur, held = [0] * n, 0, 0
    for i in range(max(1, start), n):
        if cur == 0:
            if enter(i):
                cur, held = 1, 0
        else:
            held += 1
            if exit_(i) or (max_bars is not None and held >= max_bars):
                cur = 0
        pos[i] = cur
    return pos


def _gt(a, b) -> bool:
    """a > b, False when either side is missing (NaN / None)."""
    return a is not None and b is not None and not (math.isnan(a) or math.isnan(b)) and a > b


def _step_seconds(c: Candles) -> float:
    """Bar spacing from the first bars only, so a shorter history never changes it."""
    t = [b["open_time"] for b in c[:51]]
    d = sorted(t[i] - t[i - 1] for i in range(1, len(t)) if t[i] > t[i - 1])
    return float(d[len(d) // 2]) if d else 0.0


# --------------------------------------------------------------------------- strategies
def s_kalman_trend(c: Candles, q_level: float = 1e-2, q_slope: float = 1e-4, z_in: float = 2.0) -> List[int]:
    n = len(c)
    if n < 3:
        return [0] * n
    y = np.log(np.maximum(_arr(c, "close"), 1e-12))
    level, slope, lvl = y[0], 0.0, np.full(n, np.nan)
    p00, p01, p11, var = 1e-4, 0.0, 1e-6, None
    sl, z = np.zeros(n), np.zeros(n)
    for i in range(1, n):
        r = y[i] - y[i - 1]
        var = r * r if var is None else 0.96 * var + 0.04 * r * r
        R = max(var, 1e-14)
        level, slope = level + slope, slope                              # predict: F = [[1, 1], [0, 1]]
        p00, p01, p11 = p00 + 2 * p01 + p11 + q_level * R, p01 + p11, p11 + q_slope * R
        S = p00 + R                                                       # update with H = [1, 0]
        k0, k1 = p00 / S, p01 / S
        e = y[i] - level
        level, slope = level + k0 * e, slope + k1 * e
        p00, p01, p11 = p00 - k0 * p00, p01 - k0 * p01, p11 - k1 * p01
        lvl[i], sl[i] = level, slope
        z[i] = slope / math.sqrt(p11) if p11 > 0 else 0.0
    return _run(n, 60, lambda i: z[i] > z_in and y[i] > lvl[i], lambda i: sl[i] < 0)


def s_ibs_revert(c: Candles, lo: float = 0.15, hi: float = 0.7, trend: int = 100, hold: int = 8) -> List[int]:
    n = len(c)
    h, l, cl = _arr(c, "high"), _arr(c, "low"), _arr(c, "close")
    rng = h - l
    ibs = np.where(rng > 0, (cl - l) / np.where(rng > 0, rng, 1.0), 0.5)
    a, e = _atr(c, 14), _ema(cl, trend)
    return _run(n, trend, lambda i: _gt(rng[i], 0.5 * a[i]) and ibs[i] < lo and cl[i] > e[i],
                lambda i: ibs[i] > hi or cl[i] > h[i - 1], hold)


def s_vr_switch(c: Candles, q: int = 4, w: int = 96, hi: float = 1.2, lo: float = 0.8, z_in: float = 1.5,
                hold: int = 16) -> List[int]:
    n = len(c)
    cl = _arr(c, "close")
    if n < w + q + 2:
        return [0] * n
    r = np.diff(np.log(np.maximum(cl, 1e-12)), prepend=math.log(max(cl[0], 1e-12)))
    cs = np.cumsum(r)
    rq = np.zeros(n)
    rq[q:] = cs[q:] - cs[:-q]                                             # overlapping q-bar log returns
    _, s1 = _roll_mean_std(r, w)
    mq, sq = _roll_mean_std(rq, w - q + 1)
    with np.errstate(divide="ignore", invalid="ignore"):
        vr = (sq * sq) / (q * s1 * s1)
        zq = (rq - mq) / sq
    e20, m20 = _ema(cl, 20), _roll_mean_std(cl, 20)[0]
    pos, cur, held, mode = [0] * n, 0, 0, ""
    for i in range(w + q + 1, n):
        if cur == 0:
            if _gt(vr[i], hi) and rq[i] > 0 and cl[i] > e20[i]:
                cur, held, mode = 1, 0, "trend"
            elif _gt(lo, vr[i]) and _gt(-z_in, zq[i]):
                cur, held, mode = 1, 0, "revert"
        else:
            held += 1
            if held >= hold or (mode == "trend" and cl[i] < e20[i]) or (mode == "revert" and cl[i] >= m20[i]):
                cur = 0
        pos[i] = cur
    return pos


def s_hour_drift(c: Candles, window: int = 288, min_samples: int = 10, min_edge: float = 0.0008,
                 t_min: float = 3.0) -> List[int]:
    n = len(c)
    step = _step_seconds(c)
    if n < 3 or step <= 0:
        return [0] * n
    daily = step >= 86400
    hold = 1 if step >= 3600 else max(1, int(round(3600 / step)))         # bars in one hour (1 for 1h and up)
    t, cl = _arr(c, "open_time"), _arr(c, "close")
    logc = np.log(np.maximum(cl, 1e-12))

    def bucket(ts: float) -> int:
        return int(ts // 86400 + 3) % 7 if daily else int(ts // 3600) % 24    # weekday (1970-01-01 = Thu = 3) or hour

    def on_the_hour(i: int) -> bool:                                       # the hold starts at hh:00 (sub-hour bars)
        return step >= 3600 or (t[i] + step) % 3600 == 0

    samples: Dict[int, deque] = {}                                        # bucket -> (bar, return), oldest first
    pos, cur, held = [0] * n, 0, 0
    for i in range(1, n):
        j = i - hold                                                      # a sample whose hour has fully closed
        if j >= 0 and on_the_hour(j):
            samples.setdefault(bucket(t[j] + step), deque()).append((j, logc[j + hold] - logc[j]))
        if cur == 1:
            held += 1
            if held >= hold:
                cur = 0
            pos[i] = cur
            continue
        if not on_the_hour(i):
            continue
        q = samples.get(bucket(t[i] + step))
        while q and q[0][0] < i - window:                                 # older than the learning window
            q.popleft()
        xs = [v for _, v in q] if q else []
        if len(xs) >= min_samples:
            m, sd = float(np.mean(xs)), float(np.std(xs, ddof=1))
            if m > min_edge and (sd == 0 or m / (sd / math.sqrt(len(xs))) > t_min):
                cur, held = 1, 0
        pos[i] = cur
    return pos


def s_taker_flow(c: Candles, span: int = 4, w: int = 96, z_in: float = 2.0, hold: int = 8) -> List[int]:
    n = len(c)
    if n < w + span + 2 or not all("taker_buy_volume" in b for b in c):
        return [0] * n                                                    # no taker volume, no order flow
    vol, tb = _arr(c, "volume"), _arr(c, "taker_buy_volume")
    op, cl = _arr(c, "open"), _arr(c, "close")
    oi = np.where(vol > 0, 2 * tb / np.where(vol > 0, vol, 1.0) - 1, 0.0)
    f = _ema(oi, span)
    m, s = _roll_mean_std(f, w)
    with np.errstate(divide="ignore", invalid="ignore"):
        z = (f - m) / s
    e20, e50 = _ema(cl, 20), _ema(cl, 50)
    return _run(n, w + span, lambda i: _gt(z[i], z_in) and cl[i] > op[i] and cl[i] > e50[i],
                lambda i: _gt(0.0, z[i]) or cl[i] < e20[i], hold)


def _perm_entropy(x: np.ndarray, w: int = 48) -> np.ndarray:
    """Normalised permutation entropy (order 3, delay 1) of x[i-w+1 .. i]; NaN before w values."""
    n, out = len(x), np.full(len(x), np.nan)
    if n < max(w, 3):
        return out
    a, b, d = x[:-2], x[1:-1], x[2:]
    code = (a < b).astype(int) * 4 + (b < d).astype(int) * 2 + (a < d).astype(int)   # 6 reachable codes
    onehot = np.zeros((len(code), 8))
    onehot[np.arange(len(code)), code] = 1.0
    cs = np.vstack([np.zeros(8), np.cumsum(onehot, axis=0)])
    k = w - 2                                                             # patterns in a window of w values
    for i in range(w - 1, n):
        p = (cs[i - 1] - cs[i - 1 - k]) / k                               # patterns ending at i-k+2 .. i
        p = p[p > 0]
        out[i] = float(-(p * np.log(p)).sum() / math.log(6))
    return out


def s_pe_trend(c: Candles, w: int = 48, rank_n: int = 200, look: int = 24, hold: int = 16) -> List[int]:
    n = len(c)
    cl = _arr(c, "close")
    pe = _perm_entropy(cl, w)
    rank = np.full(n, np.nan)
    for i in range(w + rank_n, n):
        win = pe[i - rank_n + 1:i + 1]
        rank[i] = float(np.mean(win <= pe[i]))
    e20, e50 = _ema(cl, 20), _ema(cl, 50)
    return _run(n, w + rank_n, lambda i: _gt(0.2001, rank[i]) and cl[i] > cl[i - look] and cl[i] > e50[i],
                lambda i: _gt(rank[i], 0.5) or cl[i] < e20[i], hold)


def s_volume_shock(c: Candles, w: int = 96, z_in: float = 2.5, hold: int = 8) -> List[int]:
    n = len(c)
    op, h, l, cl = _arr(c, "open"), _arr(c, "high"), _arr(c, "low"), _arr(c, "close")
    lv = np.log1p(np.maximum(_arr(c, "volume"), 0.0))
    m, s = _roll_mean_std(lv, w)
    rng = h - l
    e50 = _ema(cl, 50)
    pos, cur, held, floor = [0] * n, 0, 0, 0.0
    for i in range(w + 1, n):
        if cur == 0:
            sd = s[i - 1]                                                 # against the previous w bars
            if _gt(sd, 0) and (lv[i] - m[i - 1]) / sd > z_in and cl[i] > op[i] and rng[i] > 0 \
                    and (cl[i] - l[i]) / rng[i] > 0.7 and cl[i] > e50[i]:
                cur, held, floor = 1, 0, l[i]
        else:
            held += 1
            if cl[i] < floor or held >= hold:
                cur = 0
        pos[i] = cur
    return pos


def s_clenow_momentum(c: Candles, w: int = 90, r2_in: float = 0.6, r2_out: float = 0.3) -> List[int]:
    n = len(c)
    cl = _arr(c, "close")
    if n < w + 2:
        return [0] * n
    y = np.log(np.maximum(cl, 1e-12))
    y = y - y[0]                                                          # smaller sums, same fit
    t = np.arange(n, dtype=float)
    pre = lambda v: np.concatenate(([0.0], np.cumsum(v)))                # noqa: E731
    sy, sty, syy = pre(y), pre(t * y), pre(y * y)
    xm, vx = (w - 1) / 2.0, (w * w - 1) / 12.0                           # local x = 0 .. w-1
    slope, r2 = np.full(n, np.nan), np.full(n, np.nan)
    for i in range(w - 1, n):
        a = i - w + 1
        Sy, Sty, Syy = sy[i + 1] - sy[a], sty[i + 1] - sty[a], syy[i + 1] - syy[a]
        ym = Sy / w
        cov = (Sty - a * Sy) / w - xm * ym
        vy = Syy / w - ym * ym
        slope[i] = cov / vx
        r2[i] = cov * cov / (vx * vy) if vy > 1e-18 else 0.0
    e50 = _ema(cl, 50)
    return _run(n, w, lambda i: _gt(r2[i], r2_in) and slope[i] > 0 and cl[i] > e50[i],
                lambda i: _gt(r2_out, r2[i]) or slope[i] < 0)


# key -> (label, family, positions function); families with a regime variant get "<key>@trend" / "<key>@range"
RESEARCH_STRATEGIES: Dict[str, tuple] = {
    "kalman_trend": ("Kalman local-linear trend", "trend", s_kalman_trend),
    "ibs_revert": ("IBS reversion in an uptrend", "mean reversion", s_ibs_revert),
    "vr_switch": ("Variance-ratio regime switch", "regime", s_vr_switch),
    "hour_drift": ("Hour-of-day drift (learned, UTC)", "seasonality", s_hour_drift),
    "taker_flow": ("Taker order-flow imbalance", "volume", s_taker_flow),
    "pe_trend": ("Permutation-entropy orderly trend", "trend", s_pe_trend),
    "volume_shock": ("High-volume shock continuation", "volume", s_volume_shock),
    "clenow_momentum": ("Clenow regression momentum (R²)", "momentum", s_clenow_momentum),
}
