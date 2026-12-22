"""Portfolio Lab: backtest simple crypto allocations with periodic rebalancing, net of fees.

Data: Binance daily candles for each asset's USDT pair, aligned on the dates all assets share. Cash is
USDT and earns nothing. Each mix starts fully invested at its target weights on the first shared close.

Mixes (the risk sleeve is 1 - cash; cash stays fixed)
  Equal weight        every asset gets the same share of the sleeve
  Inverse volatility  share proportional to 1 / sd(daily log returns, last 60 days)
  HRP                 Hierarchical Risk Parity (Lopez de Prado): cluster the assets by correlation of the last
                      60 daily log returns, then split the sleeve top-down by inverse cluster variance
  Equal risk          risk budgeting: weights where every asset adds the same share of portfolio variance
                      (w_i * (Cov w)_i equal), on the covariance of the last 60 daily log returns
  Vol target 40%      equal weight scaled down so the forecast portfolio volatility is at most 40% a year:
                      per-asset GARCH(1,1) next-day volatility (refit every 30 days on up to 365 days) and the
                      60-day correlation; the rest waits in USDT, never more than the sleeve (no leverage)
  Equal + trend       equal weight, but an asset whose 90-day return is <= 0 is held in cash instead
                      (time-series momentum as an on/off switch per asset, checked every day;
                      the weights of assets that stay on follow the rebalance schedule)
  HRP, Equal risk and Vol target fall back to equal weight until 20 daily returns exist.
  Buy & hold mix      equal weight at the start, never rebalanced (shows what rebalancing adds)
  BTC only            100% BTC buy and hold (benchmark)

Rebalancing: never, weekly (Mondays), monthly (first day of the month), quarterly, or "band": trade
back to target whenever any asset drifts more than 5 percentage points from it (checked daily).
Weights are decided on a day's close from data up to that close and traded at that close; they earn
returns from the next day on. Every trade pays `fee_bps` per side on the notional traded.

Metrics: total return, CAGR, annualised volatility, Sharpe, max drawdown, Calmar, number of
rebalances, annualised turnover (sum of |weight changes| per year), fees paid as % of starting equity,
and the final weights. Past results do not predict future returns.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from functools import lru_cache
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

REBALANCE = ("never", "weekly", "monthly", "quarterly", "band")
BAND = 0.05
VOL_DAYS, TREND_DAYS = 60, 90
MIN_HISTORY = 20                      # daily returns needed before hrp / erc / vol_target leave equal weight
VOL_TARGET = 0.40                     # annualised portfolio volatility the vol_target mix aims for
GARCH_REFIT, GARCH_WINDOW, GARCH_MIN = 30, 365, 60
MIX_LABELS = {"equal": "Equal weight", "inverse_vol": "Inverse volatility", "hrp": "HRP",
              "erc": "Equal risk", "vol_target": "Vol target 40%", "trend": "Equal + trend",
              "hold_mix": "Buy & hold mix", "btc_only": "BTC only"}


def align(candles: Dict[str, Sequence[Dict[str, float]]]) -> Dict[str, object]:
    """Closes on the dates every asset has, oldest first: {"times": [...], "closes": {asset: [...]}}."""
    by_asset = {a: {int(b["open_time"]): float(b["close"]) for b in c} for a, c in candles.items()}
    common = sorted(set.intersection(*(set(d) for d in by_asset.values()))) if by_asset else []
    return {"times": common, "closes": {a: [d[t] for t in common] for a, d in by_asset.items()}}


def _is_rebalance_day(rule: str, t_prev: int, t: int) -> bool:
    a, b = datetime.fromtimestamp(t_prev, timezone.utc), datetime.fromtimestamp(t, timezone.utc)
    if rule == "weekly":
        return b.isocalendar()[:2] != a.isocalendar()[:2]
    if rule == "monthly":
        return (b.year, b.month) != (a.year, a.month)
    if rule == "quarterly":
        return (b.year, (b.month - 1) // 3) != (a.year, (a.month - 1) // 3)
    return False


def _sd(xs: Sequence[float]) -> float:
    if len(xs) < 2:
        return 0.0
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def _log_returns(closes: Dict[str, List[float]], assets: List[str], lo: int, i: int) -> Optional[np.ndarray]:
    """Daily log returns for days lo..i (inclusive), one row per asset; None if a price is not positive."""
    lo = max(1, lo)
    if i < lo:
        return np.zeros((len(assets), 0))
    px = np.array([closes[a][lo - 1: i + 1] for a in assets], dtype=float)
    if (px <= 0).any():
        return None
    return np.diff(np.log(px), axis=1)


def erc_weights(cov: np.ndarray, tol: float = 1e-12, max_iter: int = 1000) -> Optional[np.ndarray]:
    """Equal Risk Contribution weights (sum 1): every w_i * (cov w)_i is the same.

    Cyclical coordinate descent on min 0.5 y'Cy - sum(log y) / n (convex, unique positive solution;
    Griveau-Billion, Richard & Roncalli 2013); w = y / sum(y). None if a variance is not positive."""
    cov = np.asarray(cov, dtype=float)
    n = len(cov)
    d = np.diag(cov)
    if n == 0 or not np.all(np.isfinite(cov)) or (d <= 0).any():
        return None
    b = 1.0 / n
    y = 1.0 / np.sqrt(d)
    for _ in range(max_iter):
        prev = y.copy()
        for k in range(n):
            c = cov[k] @ y - d[k] * y[k]
            y[k] = (-c + math.sqrt(c * c + 4 * d[k] * b)) / (2 * d[k])
        if np.max(np.abs(y - prev)) <= tol * np.max(np.abs(y)):
            break
    return y / y.sum()


@lru_cache(maxsize=4096)
def _garch_fit(rets: Tuple[float, ...]) -> Tuple[float, float, float]:
    """GARCH(1,1) (omega, alpha, beta) by Gaussian maximum likelihood (core.quant.levels), cached per window."""
    from core.quant.levels.level5_timeseries import estimate_garch11_parameters
    p = estimate_garch11_parameters(list(rets))
    return p["omega"], p["alpha"], p["beta"]


def garch_next_vol(closes: Sequence[float], i: int) -> Optional[float]:
    """Next-day volatility (daily sd of log returns) forecast on day i's close, using closes[: i + 1] only.
    Parameters are refit every GARCH_REFIT days on up to GARCH_WINDOW returns; the variance is filtered daily."""
    from core.quant.levels.level5_timeseries import forecast_garch11_next
    if i < 1 or any(c <= 0 for c in closes[max(0, i - GARCH_WINDOW - GARCH_REFIT): i + 1]):
        return None
    k = i - i % GARCH_REFIT                         # last refit day <= i
    lo = max(1, k - GARCH_WINDOW + 1)
    fit = [math.log(closes[t] / closes[t - 1]) for t in range(lo, k + 1)]
    if len(fit) < GARCH_MIN:                        # too short to fit: sample variance of what exists
        r = [math.log(closes[t] / closes[t - 1]) for t in range(max(1, i - VOL_DAYS + 1), i + 1)]
        sd = _sd(r)
        return sd if sd > 0 else None
    omega, alpha, beta = _garch_fit(tuple(round(x, 12) for x in fit))
    s2 = float(np.var(fit, ddof=1)) or 1e-12
    path = fit + [math.log(closes[t] / closes[t - 1]) for t in range(k + 1, i + 1)]
    for x in path[:-1]:
        s2 = forecast_garch11_next(s2, x, omega, alpha, beta)
    return math.sqrt(forecast_garch11_next(s2, path[-1], omega, alpha, beta))


def target_weights(mix: str, assets: List[str], closes: Dict[str, List[float]], i: int, cash: float) -> Dict[str, float]:
    """Target weights at day i using closes[: i + 1] only."""
    sleeve = 1.0 - cash
    if mix == "btc_only":
        return {a: (1.0 if a == "BTC" else 0.0) for a in assets}
    if mix == "inverse_vol":
        inv = {}
        for a in assets:
            lo = max(1, i - VOL_DAYS + 1)
            rets = [math.log(closes[a][k] / closes[a][k - 1]) for k in range(lo, i + 1) if closes[a][k - 1] > 0]
            sd = _sd(rets)
            inv[a] = 1.0 / sd if sd > 0 else 0.0
        total = sum(inv.values())
        if total <= 0:
            return {a: sleeve / len(assets) for a in assets}
        return {a: sleeve * v / total for a, v in inv.items()}
    if mix in ("hrp", "erc", "vol_target"):
        equal = {a: sleeve / len(assets) for a in assets}
        rets = _log_returns(closes, assets, i - VOL_DAYS + 1, i)
        if rets is None or rets.shape[1] < MIN_HISTORY:
            return equal
        if mix == "hrp":
            if len(assets) == 1:
                return equal
            from core.quant.formulas_extra import hrp_weights
            w = hrp_weights(rets.tolist())
            return equal if w is None else {a: sleeve * v for a, v in zip(assets, w)}
        if mix == "erc":
            w = erc_weights(np.atleast_2d(np.cov(rets)))
            return equal if w is None else {a: sleeve * float(v) for a, v in zip(assets, w)}
        vols = [garch_next_vol(closes[a], i) for a in assets]
        if any(v is None or not math.isfinite(v) for v in vols):
            return equal
        corr = np.atleast_2d(np.corrcoef(rets)) if len(assets) > 1 else np.ones((1, 1))
        corr = np.nan_to_num(corr, nan=0.0)
        np.fill_diagonal(corr, 1.0)
        sd = np.array(vols)
        w = np.full(len(assets), sleeve / len(assets))
        port_vol = math.sqrt(max(0.0, float(w @ (corr * np.outer(sd, sd)) @ w)) * 365)
        scale = min(1.0, VOL_TARGET / port_vol) if port_vol > 0 else 1.0
        return {a: float(v) * scale for a, v in zip(assets, w)}
    if mix == "trend":
        return {a: (sleeve / len(assets) if i >= TREND_DAYS and closes[a][i] > closes[a][i - TREND_DAYS] else 0.0)
                for a in assets}
    return {a: sleeve / len(assets) for a in assets}     # equal / hold_mix


def simulate(times: List[int], closes: Dict[str, List[float]], mix: str, rebalance: str, cash: float,
             fee_bps: float) -> Dict[str, object]:
    assets, n, fee = list(closes), len(times), fee_bps / 10000
    w = target_weights(mix, assets, closes, 0, cash)
    equity, fees, turnover, rebalances = 1.0, 0.0, sum(abs(v) for v in w.values()), 1
    fees += equity * turnover * fee
    equity -= equity * turnover * fee
    curve, rets = [equity], []
    for i in range(1, n):
        port_r = sum(w[a] * (closes[a][i] / closes[a][i - 1] - 1) for a in assets)
        new_eq = equity * (1 + port_r)
        # weights drift with prices; cash = 1 - sum(w)
        grown = {a: w[a] * closes[a][i] / closes[a][i - 1] for a in assets}
        total = (1 - sum(w.values())) + sum(grown.values())
        w = {a: g / total for a, g in grown.items()}
        rets.append(new_eq / equity - 1)
        equity = new_eq
        if mix not in ("hold_mix", "btc_only"):
            tgt = target_weights(mix, assets, closes, i, cash)
            due = (rebalance == "band" and any(abs(w[a] - tgt[a]) > BAND for a in assets)) or \
                  _is_rebalance_day(rebalance, times[i - 1], times[i]) or \
                  (mix == "trend" and any((tgt[a] == 0) != (w[a] < 1e-12) for a in assets) and rebalance != "never")
            if due:
                traded = sum(abs(tgt[a] - w[a]) for a in assets)
                if traded > 1e-9:
                    cost = equity * traded * fee
                    fees += cost
                    equity -= cost
                    rets[-1] = equity / (curve[-1]) - 1
                    turnover += traded
                    rebalances += 1
                    w = tgt
        curve.append(equity)
    years = (n - 1) / 365 if n > 1 else 0
    peak, mdd = 1.0, 0.0
    for v in curve:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    mean = sum(rets) / len(rets) if rets else 0.0
    sd = _sd(rets)
    cagr = curve[-1] ** (1 / years) - 1 if years > 0 and curve[-1] > 0 else None
    return {"mix": mix, "label": MIX_LABELS[mix], "total_return": curve[-1] - 1, "cagr": cagr,
            "vol": sd * math.sqrt(365), "sharpe": mean / sd * math.sqrt(365) if sd else 0.0, "max_drawdown": mdd,
            "calmar": cagr / -mdd if cagr is not None and mdd < 0 else None, "rebalances": rebalances,
            "turnover_per_year": turnover / years if years else None, "fees_paid": fees,
            "final_weights": {**{a: round(v, 4) for a, v in w.items()}, "CASH": round(1 - sum(w.values()), 4)},
            "curve": curve}


def run_portfolio_lab(candles: Dict[str, Sequence[Dict[str, float]]], rebalance: str = "monthly", cash: float = 0.0,
                      fee_bps: float = 10.0, min_days: int = 120) -> Dict[str, object]:
    if rebalance not in REBALANCE:
        raise ValueError(f"rebalance must be one of {', '.join(REBALANCE)}")
    if not 0.0 <= cash <= 0.95:
        raise ValueError("cash must be between 0 and 0.95")
    if not 1 <= len(candles) <= 8:
        raise ValueError("choose 1 to 8 assets")
    data = align(candles)
    times, closes = data["times"], data["closes"]
    if len(times) < min_days:
        return {"status": "INSUFFICIENT_DATA", "days": len(times), "required": min_days}
    mixes = ["equal", "inverse_vol", "hrp", "erc", "vol_target", "trend", "hold_mix"] + (["btc_only"] if "BTC" in closes else [])
    results = [simulate(times, closes, m, rebalance, cash, fee_bps) for m in mixes]
    step = max(1, len(times) // 300)
    return {"status": "OK", "assets": list(closes), "rebalance": rebalance, "cash": cash, "fee_bps": fee_bps,
            "days": len(times), "from": times[0], "to": times[-1], "times": times[::step],
            "results": [{**r, "curve": r["curve"][::step]} for r in results],
            "method": __doc__.split("Mixes", 1)[1].strip()}


def load_candles(assets: List[str], fetch: Callable[[str, str, int], list], days: int = 1000) -> Dict[str, list]:
    """Daily candles for each asset's USDT pair (fetch = cryptoscope.desk.feed.fetch_klines)."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=min(8, len(assets))) as pool:
        got = list(pool.map(lambda a: fetch(f"{a}USDT", "1d", days), assets))
    return dict(zip(assets, got))


def parse_assets(text: Optional[str]) -> List[str]:
    assets = []
    for a in (text or "BTC,ETH").upper().replace(" ", "").split(","):
        a = a[:-4] if a.endswith("USDT") and len(a) > 4 else a
        if not a.isalnum() or not 2 <= len(a) <= 12:
            raise ValueError(f"invalid asset {a!r}")
        if a not in assets and a != "USDT":
            assets.append(a)
    if not 1 <= len(assets) <= 8:
        raise ValueError("choose 1 to 8 assets")
    return assets
