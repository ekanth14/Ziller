"""Quant formulas the catalog (docs/QUANT_CATALOG.md) found missing from ZILLERS. Each follows its published
definition (reference in the docstring). Plain lists in, plain numbers out; None when the input is too short.

Conventions: `r` = per-period simple returns (not annualised); `ppy` = periods per year; prices are positive.
"""
from __future__ import annotations

import math
from statistics import NormalDist
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

_N = NormalDist()


def _arr(x) -> np.ndarray:
    return np.asarray(x, dtype=float)


def _equity(r: Sequence[float]) -> np.ndarray:
    return np.cumprod(1 + _arr(r))


def _drawdowns(r: Sequence[float]) -> np.ndarray:
    eq = np.concatenate([[1.0], _equity(r)])
    return eq / np.maximum.accumulate(eq) - 1


# --------------------------------------------------------------------------- returns & growth
def cagr(r: Sequence[float], ppy: float) -> Optional[float]:
    """Compound annual growth rate: (final equity)^(ppy / n) - 1."""
    if len(r) < 2:
        return None
    eq = _equity(r)[-1]
    return float(eq ** (ppy / len(r)) - 1) if eq > 0 else -1.0


def downside_deviation(r: Sequence[float], mar: float = 0.0) -> Optional[float]:
    """sqrt(mean(min(r - MAR, 0)^2)) over ALL periods (Sortino & Price 1994)."""
    x = _arr(r)
    return float(np.sqrt(np.mean(np.minimum(x - mar, 0) ** 2))) if len(x) > 1 else None


# --------------------------------------------------------------------------- drawdown-based ratios
def sterling_ratio(r: Sequence[float], ppy: float, excess: float = 0.10) -> Optional[float]:
    """CAGR / (|average of the yearly worst drawdowns| + 10 %), simplified to the average drawdown depth of each
    calendar-free year-long block (Deane Sterling Jones; the 10 % cushion as originally published)."""
    g = cagr(r, ppy)
    if g is None:
        return None
    block = max(2, int(ppy))
    worst = [abs(_drawdowns(r[i:i + block]).min()) for i in range(0, len(r), block) if len(r[i:i + block]) > 1]
    return g / (float(np.mean(worst)) + excess) if worst else None


def burke_ratio(r: Sequence[float], ppy: float) -> Optional[float]:
    """CAGR / sqrt(sum of squared drawdown depths at each drawdown's trough) (Burke 1994)."""
    g, dd = cagr(r, ppy), _drawdowns(r)
    troughs, cur = [], 0.0
    for d in dd:
        if d < 0:
            cur = min(cur, d)
        elif cur < 0:
            troughs.append(cur)
            cur = 0.0
    if cur < 0:
        troughs.append(cur)
    denom = math.sqrt(sum(t * t for t in troughs))
    return g / denom if g is not None and denom > 0 else None


def pain_index(r: Sequence[float]) -> Optional[float]:
    """Mean absolute drawdown over every period (Zephyr Associates)."""
    return float(np.mean(np.abs(_drawdowns(r)[1:]))) if len(r) > 1 else None


def pain_ratio(r: Sequence[float], ppy: float) -> Optional[float]:
    """CAGR / Pain index."""
    g, p = cagr(r, ppy), pain_index(r)
    return g / p if g is not None and p else None


def martin_ratio(r: Sequence[float], ppy: float) -> Optional[float]:
    """CAGR / Ulcer index, with Ulcer = sqrt(mean(drawdown^2)) (Martin 1987; = Ulcer Performance Index)."""
    g = cagr(r, ppy)
    ui = float(np.sqrt(np.mean(_drawdowns(r)[1:] ** 2))) if len(r) > 1 else None
    return g / ui if g is not None and ui else None


def recovery_factor(r: Sequence[float]) -> Optional[float]:
    """Total net return / |maximum drawdown|."""
    if len(r) < 2:
        return None
    mdd = abs(float(_drawdowns(r).min()))
    return float(_equity(r)[-1] - 1) / mdd if mdd > 0 else None


# --------------------------------------------------------------------------- tail / distribution ratios
def kappa_ratio(r: Sequence[float], order: int = 3, mar: float = 0.0) -> Optional[float]:
    """(mean - MAR) / (lower partial moment of `order`)^(1/order) (Kaplan & Knowles 2004; order 2 = Sortino)."""
    x = _arr(r)
    if len(x) < 3:
        return None
    lpm = np.mean(np.maximum(mar - x, 0) ** order)
    return float((x.mean() - mar) / lpm ** (1 / order)) if lpm > 0 else None


def rachev_ratio(r: Sequence[float], alpha: float = 0.05, beta: float = 0.05) -> Optional[float]:
    """Expected tail gain (top beta) / expected tail loss (bottom alpha) (Biglova, Ortobelli, Rachev & Stoyanov 2004)."""
    x = np.sort(_arr(r))
    n = len(x)
    if n < 20:
        return None
    k_lo, k_hi = max(1, int(n * alpha)), max(1, int(n * beta))
    loss = -x[:k_lo].mean()
    return float(x[-k_hi:].mean() / loss) if loss > 0 else None


def common_sense_ratio(r: Sequence[float]) -> Optional[float]:
    """Tail ratio (95th pct / |5th pct|) x profit factor (Laurent Bernut; as in QuantStats)."""
    x = _arr(r)
    if len(x) < 20:
        return None
    lo, hi = np.percentile(x, 5), np.percentile(x, 95)
    gains, losses = x[x > 0].sum(), -x[x < 0].sum()
    if lo >= 0 or losses <= 0:
        return None
    return float(abs(hi / lo) * gains / losses)


def payoff_ratio(trades: Sequence[float]) -> Optional[float]:
    """Average win / |average loss|."""
    w = [t for t in trades if t > 0]
    l_ = [t for t in trades if t < 0]
    return (sum(w) / len(w)) / abs(sum(l_) / len(l_)) if w and l_ else None


def cpc_index(trades: Sequence[float]) -> Optional[float]:
    """Profit factor x win rate x payoff ratio (QuantStats 'CPC index'; > 1 is desirable)."""
    w = [t for t in trades if t > 0]
    l_ = [t for t in trades if t < 0]
    if not w or not l_:
        return None
    pf = sum(w) / abs(sum(l_))
    return pf * (len(w) / len(trades)) * payoff_ratio(trades)


def cornish_fisher_var(r: Sequence[float], alpha: float = 0.05) -> Optional[float]:
    """Modified (Cornish-Fisher) VaR as a positive loss fraction: the normal quantile adjusted for skew and excess
    kurtosis (Favre & Galeano 2002). Larger than normal VaR for fat-tailed, negatively skewed returns."""
    x = _arr(r)
    if len(x) < 20 or x.std() == 0:
        return None
    m, sd = x.mean(), x.std(ddof=1)
    s = float(((x - m) ** 3).mean() / x.std() ** 3)
    k = float(((x - m) ** 4).mean() / x.std() ** 4) - 3
    z = _N.inv_cdf(alpha)
    zcf = z + (z * z - 1) * s / 6 + (z ** 3 - 3 * z) * k / 24 - (2 * z ** 3 - 5 * z) * s * s / 36
    return float(-(m + zcf * sd))


def hill_tail_index(r: Sequence[float], tail: float = 0.05) -> Optional[float]:
    """Hill estimator of the left-tail index alpha (Hill 1975): lower = fatter tail (alpha < 4: infinite kurtosis)."""
    losses = np.sort(-_arr(r)[_arr(r) < 0])[::-1]
    k = max(5, int(len(r) * tail))
    if len(losses) <= k:
        return None
    logs = np.log(losses[:k]) - np.log(losses[k])
    return float(1 / logs.mean()) if logs.mean() > 0 else None


# --------------------------------------------------------------------------- benchmark-relative
def capture_ratios(r: Sequence[float], bench: Sequence[float]) -> Dict[str, Optional[float]]:
    """Up / down capture (Morningstar): the strategy's geometric mean return per period over the periods when the
    benchmark rose (fell), divided by the benchmark's geometric mean over the same periods. 1 = moves with it."""
    x, b = _arr(r), _arr(bench)
    out: Dict[str, Optional[float]] = {}
    for name, mask in (("up_capture", b > 0), ("down_capture", b < 0)):
        n = int(mask.sum())
        if n < 3 or (1 + x[mask]).min() <= 0:
            out[name] = None
            continue
        gx = np.prod(1 + x[mask]) ** (1 / n) - 1
        gb = np.prod(1 + b[mask]) ** (1 / n) - 1
        out[name] = float(gx / gb) if gb else None
    return out


def m2_measure(r: Sequence[float], bench: Sequence[float], ppy: float, rf: float = 0.0) -> Optional[float]:
    """Modigliani-Modigliani M²: the strategy's Sharpe expressed as a return at the benchmark's volatility."""
    x, b = _arr(r), _arr(bench)
    if len(x) < 3 or x.std(ddof=1) == 0:
        return None
    sharpe = (x.mean() - rf / ppy) / x.std(ddof=1) * math.sqrt(ppy)
    return float(sharpe * b.std(ddof=1) * math.sqrt(ppy) + rf)


def lo_adjusted_sharpe(r: Sequence[float], ppy: float, lags: int = 5) -> Optional[float]:
    """Sharpe annualised with Lo (2002)'s autocorrelation correction instead of sqrt(ppy): serially correlated
    returns (common for smoothed or trend strategies) overstate the naive annual Sharpe."""
    x = _arr(r)
    if len(x) < lags + 10 or x.std(ddof=1) == 0:
        return None
    sr = x.mean() / x.std(ddof=1)
    q = ppy
    xc = x - x.mean()
    rho = [float((xc[k:] * xc[:-k]).sum() / (xc * xc).sum()) for k in range(1, lags + 1)]
    eta = q / math.sqrt(q + 2 * sum((q - k) * rho[k - 1] for k in range(1, lags + 1)))
    return float(sr * eta)


def information_coefficient(scores: Sequence[float], forward: Sequence[float]) -> Optional[float]:
    """Spearman rank correlation between a signal and the following returns (alpha research IC)."""
    a, b = _arr(scores), _arr(forward)
    if len(a) < 5:
        return None
    ra, rb = a.argsort().argsort(), b.argsort().argsort()
    if ra.std() == 0 or rb.std() == 0:
        return None
    return float(np.corrcoef(ra, rb)[0, 1])


# --------------------------------------------------------------------------- volatility estimators
def rogers_satchell_vol(o, h, l_, c, ppy: float) -> Optional[float]:
    """Rogers & Satchell (1991): drift-independent OHLC variance, mean(ln(H/C)ln(H/O) + ln(L/C)ln(L/O))."""
    o, h, l_, c = map(_arr, (o, h, l_, c))
    if len(o) < 2:
        return None
    v = np.log(h / c) * np.log(h / o) + np.log(l_ / c) * np.log(l_ / o)
    return float(math.sqrt(max(v.mean(), 0) * ppy))


def ewma_vol(r: Sequence[float], ppy: float, lam: float = 0.94) -> Optional[float]:
    """RiskMetrics EWMA volatility: sigma²_t = lam sigma²_{t-1} + (1 - lam) r²_{t-1} (J.P. Morgan 1996)."""
    x = _arr(r)
    if len(x) < 10:
        return None
    var = x[:10].var()
    for v in x:
        var = lam * var + (1 - lam) * v * v
    return float(math.sqrt(var * ppy))


# --------------------------------------------------------------------------- regime / memory tests
def hurst_exponent(prices: Sequence[float], max_lag: int = 50) -> Optional[float]:
    """Hurst exponent from the scaling of lagged log-price differences: std(p_{t+k} - p_t) ~ k^H.
    H < 0.5 mean reversion, 0.5 random walk, > 0.5 trending."""
    p = np.log(_arr(prices))
    lags = [k for k in range(2, max_lag) if k < len(p) // 2]
    if len(lags) < 5:
        return None
    tau = [np.std(p[k:] - p[:-k]) for k in lags]
    if min(tau) <= 0:
        return None
    return float(np.polyfit(np.log(lags), np.log(tau), 1)[0])


def variance_ratio(prices: Sequence[float], q: int = 5) -> Optional[Dict[str, float]]:
    """Lo-MacKinlay (1988) variance ratio VR(q) = Var(q-period return) / (q Var(1-period)), with the
    heteroskedasticity-robust z statistic. VR > 1 trending, < 1 mean reverting; |z| > 1.96 is significant."""
    lp = np.log(_arr(prices))
    r = np.diff(lp)
    n = len(r)
    if n < 4 * q:
        return None
    mu = r.mean()
    v1 = ((r - mu) ** 2).sum() / (n - 1)
    rq = lp[q:] - lp[:-q]
    m = q * (n - q + 1) * (1 - q / n)
    vq = ((rq - q * mu) ** 2).sum() / m
    vr = vq / v1
    d = (r - mu) ** 2
    theta = sum((2 * (q - j) / q) ** 2 * (d[j:] * d[:-j]).sum() / d.sum() ** 2 for j in range(1, q))
    z = (vr - 1) / math.sqrt(theta) if theta > 0 else 0.0
    return {"vr": float(vr), "z": float(z), "p_value": float(2 * (1 - _N.cdf(abs(z))))}


def shannon_entropy(r: Sequence[float], bins: int = 20) -> Optional[float]:
    """Entropy of the return distribution in bits, normalised to [0, 1] by log2(bins): 1 = maximally unpredictable."""
    x = _arr(r)
    if len(x) < bins:
        return None
    h, _ = np.histogram(x, bins=bins)
    p = h[h > 0] / h.sum()
    return float(-(p * np.log2(p)).sum() / math.log2(bins))


# --------------------------------------------------------------------------- portfolio construction
def hrp_weights(returns: Sequence[Sequence[float]]) -> Optional[List[float]]:
    """Hierarchical Risk Parity (López de Prado 2016): cluster assets by correlation distance
    sqrt((1 - rho) / 2), order them along the tree, then split weight top-down by inverse cluster variance.
    `returns` = one list of returns per asset, equal length. No matrix inversion, so stable with few observations."""
    R = _arr(returns)
    if R.ndim != 2 or R.shape[0] < 2 or R.shape[1] < 10:
        return None
    cov, corr = np.cov(R), np.corrcoef(R)
    n = len(cov)
    dist = np.sqrt(np.clip((1 - corr) / 2, 0, 1))
    clusters = {i: [i] for i in range(n)}
    order_of = {i: [i] for i in range(n)}
    active = set(range(n))
    nxt = n
    while len(active) > 1:                                    # single-linkage agglomeration
        best, pair = None, None
        for a in active:
            for b in active:
                if a < b:
                    d = min(dist[i, j] for i in clusters[a] for j in clusters[b])
                    if best is None or d < best:
                        best, pair = d, (a, b)
        a, b = pair
        clusters[nxt] = clusters[a] + clusters[b]
        order_of[nxt] = order_of[a] + order_of[b]
        active -= {a, b}
        active.add(nxt)
        nxt += 1
    order = order_of[active.pop()]

    def cvar(idx):
        sub = cov[np.ix_(idx, idx)]
        w = 1 / np.diag(sub)
        w /= w.sum()
        return float(w @ sub @ w)
    w = np.ones(n)
    stack = [order]
    while stack:
        items = stack.pop()
        if len(items) < 2:
            continue
        left, right = items[:len(items) // 2], items[len(items) // 2:]
        vl, vr = cvar(left), cvar(right)
        alpha = 1 - vl / (vl + vr)
        w[left] *= alpha
        w[right] *= 1 - alpha
        stack += [left, right]
    return [float(v) for v in w / w.sum()]


def kalman_hedge_ratio(y: Sequence[float], x: Sequence[float], delta: float = 1e-4, obs_var: float = 1e-3) -> Optional[List[Tuple[float, float]]]:
    """Time-varying hedge ratio and intercept of y = a + b x with a Kalman filter (random-walk state; Chan 2013).
    Returns (b_t, a_t) per bar using data up to t only, for pairs trading on a drifting relationship."""
    y, x = _arr(y), _arr(x)
    if len(y) != len(x) or len(y) < 5:
        return None
    theta, P = np.zeros(2), np.eye(2)
    Q = delta / (1 - delta) * np.eye(2)
    out = []
    for yt, xt in zip(y, x):
        F = np.array([xt, 1.0])
        P = P + Q
        e = yt - F @ theta
        S = F @ P @ F + obs_var
        K = P @ F / S
        theta = theta + K * e
        P = P - np.outer(K, F) @ P
        out.append((float(theta[0]), float(theta[1])))
    return out


def volatility_target_weight(r: Sequence[float], target_annual: float, ppy: float, cap: float = 1.0) -> Optional[float]:
    """Exposure that targets an annual volatility: target / realised (capped). Moreira & Muir (2017)."""
    x = _arr(r)
    if len(x) < 10 or x.std(ddof=1) == 0:
        return None
    return float(min(cap, target_annual / (x.std(ddof=1) * math.sqrt(ppy))))


def cusum_filter(prices: Sequence[float], threshold: float) -> List[int]:
    """Symmetric CUSUM event filter (López de Prado 2018, ch. 2.5.2): indices where the cumulative log-return drift
    since the last event exceeds +/- threshold. Samples bars when something happened, not every bar."""
    lp = np.log(_arr(prices))
    events, s_pos, s_neg = [], 0.0, 0.0
    for i in range(1, len(lp)):
        d = lp[i] - lp[i - 1]
        s_pos, s_neg = max(0.0, s_pos + d), min(0.0, s_neg + d)
        if s_pos > threshold:
            events.append(i)
            s_pos = 0.0
        elif s_neg < -threshold:
            events.append(i)
            s_neg = 0.0
    return events


def dollar_bars(trades: Sequence[Tuple[float, float, float]], dollars_per_bar: float) -> List[Dict[str, float]]:
    """Dollar bars (López de Prado 2018, ch. 2.3): a new OHLCV bar each time `dollars_per_bar` has traded.
    trades: (time, price, qty). Bars sampled by activity have closer-to-normal returns than time bars."""
    bars, cur, acc = [], None, 0.0
    for t, p, q in trades:
        if cur is None:
            cur = {"t": t, "open": p, "high": p, "low": p, "close": p, "volume": 0.0}
        cur["high"], cur["low"], cur["close"] = max(cur["high"], p), min(cur["low"], p), p
        cur["volume"] += q
        acc += p * q
        if acc >= dollars_per_bar:
            bars.append(cur)
            cur, acc = None, 0.0
    return bars


def full_extra_report(r: Sequence[float], ppy: float, trades: Sequence[float] = (), bench: Optional[Sequence[float]] = None) -> Dict[str, Optional[float]]:
    """Every scalar metric above for one strategy (the Lab report shows them)."""
    out: Dict[str, Optional[float]] = {
        "sterling": sterling_ratio(r, ppy), "burke": burke_ratio(r, ppy), "pain_index": pain_index(r),
        "pain_ratio": pain_ratio(r, ppy), "martin": martin_ratio(r, ppy), "recovery_factor": recovery_factor(r),
        "kappa3": kappa_ratio(r, 3), "rachev": rachev_ratio(r), "common_sense": common_sense_ratio(r),
        "cornish_fisher_var95": cornish_fisher_var(r), "hill_tail_alpha": hill_tail_index(r),
        "ewma_vol": ewma_vol(r, ppy), "lo_sharpe": lo_adjusted_sharpe(r, ppy), "entropy": shannon_entropy(r),
        "downside_dev": downside_deviation(r), "payoff_ratio": payoff_ratio(trades), "cpc_index": cpc_index(trades),
    }
    if bench is not None and len(bench) == len(r):
        out.update(capture_ratios(r, bench))
        out["m2"] = m2_measure(r, bench, ppy)
    return out
