"""Machine-learned coin ranking for the rotation (idea from Microsoft Qlib's Alpha158 + LightGBM workflow;
independent implementation).

At every rebalance each coin in the point-in-time universe gets features from its own past daily closes and
dollar volume. The model is trained only on PAST rebalances whose forward return has fully happened (purged), with
the label = the coin's cross-sectional percentile rank of its next-period return, and predicts today's ranks.

Features (all trailing, at the rebalance date): returns over 1, 3, 7, 14, 28 and 56 days; 20-day volatility;
28-day max drawdown; distance to the 20- and 50-day average; 7-day vs 30-day dollar-volume ratio; 14-day RSI.
Model: LightGBM regressor (small, regularised); numpy ridge regression if LightGBM is unavailable.
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence

import numpy as np

FEATURES = ("r1", "r3", "r7", "r14", "r28", "r56", "vol20", "mdd28", "d_sma20", "d_sma50", "dv_ratio", "rsi14")
MIN_HISTORY = 60


def features(closes: Sequence[Optional[float]], dvol: Optional[Sequence[Optional[float]]], t: int) -> Optional[List[float]]:
    if t < MIN_HISTORY:
        return None
    px = [closes[i] for i in range(t - MIN_HISTORY, t + 1)]
    if any(v is None or v <= 0 for v in px):
        return None
    c = px[-1]
    r = [px[i] / px[i - 1] - 1 for i in range(1, len(px))]
    ret = lambda d: c / px[-1 - d] - 1  # noqa: E731
    sd20 = float(np.std(r[-20:], ddof=1))
    w28 = px[-29:]
    peak, mdd = w28[0], 0.0
    for v in w28:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    g = [max(0.0, x) for x in r[-14:]]
    l_ = [max(0.0, -x) for x in r[-14:]]
    rsi = 1.0 if sum(l_) == 0 else 1 - 1 / (1 + sum(g) / sum(l_))
    dv_ratio = 0.0
    if dvol is not None:
        d7 = [v for v in dvol[t - 6:t + 1] if v]
        d30 = [v for v in dvol[t - 29:t + 1] if v]
        if d7 and d30:
            dv_ratio = math.log((sum(d7) / len(d7)) / (sum(d30) / len(d30)))
    return [ret(1), ret(3), ret(7), ret(14), ret(28), ret(56), sd20, mdd,
            c / (sum(px[-20:]) / 20) - 1, c / (sum(px[-50:]) / 50) - 1, dv_ratio, rsi]


def _ranks(values: Dict[str, float]) -> Dict[str, float]:
    order = sorted(values, key=lambda s: values[s])
    n = len(order)
    return {s: (i + 0.5) / n for i, s in enumerate(order)} if n else {}


class Ranker:
    """Collects (features, later rank) samples as the backtest walks forward and predicts only from finished ones."""

    def __init__(self, horizon: int, min_samples: int = 200):
        self.horizon, self.min_samples = horizon, min_samples
        self.pending: List[tuple] = []          # (t, {sym: features})
        self.X: List[List[float]] = []
        self.y: List[float] = []

    def observe(self, t: int, feats: Dict[str, List[float]], closes: Dict[str, Sequence[Optional[float]]]) -> None:
        """Record today's features; move every past snapshot whose forward window has ended into the training set."""
        still = []
        for t0, snap in self.pending:
            if t0 + self.horizon <= t:
                fwd = {s: closes[s][t0 + self.horizon] / closes[s][t0] - 1 for s in snap
                       if closes[s][t0] and closes[s][t0 + self.horizon]}
                for s, rk in _ranks(fwd).items():
                    self.X.append(snap[s])
                    self.y.append(rk)
            else:
                still.append((t0, snap))
        self.pending = still + [(t, feats)]

    def predict(self, feats: Dict[str, List[float]]) -> Optional[Dict[str, float]]:
        """Predicted percentile scores, or None until there are enough finished samples."""
        if len(self.y) < self.min_samples or not feats:
            return None
        syms = list(feats)
        X, Xt = np.asarray(self.X, float), np.asarray([feats[s] for s in syms], float)
        try:
            import lightgbm as lgb
            m = lgb.LGBMRegressor(n_estimators=120, learning_rate=0.05, num_leaves=7, min_child_samples=20,
                                  subsample=0.8, subsample_freq=1, colsample_bytree=0.8, reg_lambda=1.0, verbose=-1)
            m.fit(X, np.asarray(self.y))
            pred = m.predict(Xt)
        except Exception:
            mu, sd = X.mean(0), X.std(0) + 1e-9
            Z = np.c_[np.ones(len(X)), (X - mu) / sd]
            beta = np.linalg.solve(Z.T @ Z + 1.0 * np.eye(Z.shape[1]), Z.T @ np.asarray(self.y))
            pred = np.c_[np.ones(len(Xt)), (Xt - mu) / sd] @ beta
        return _ranks(dict(zip(syms, map(float, pred))))
