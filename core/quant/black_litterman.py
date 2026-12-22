"""Black-Litterman portfolio construction (Black & Litterman 1992; He & Litterman 1999; Idzorek 2005).

Idea taken from github.com/aardisaputra/uchicago_case3 (3rd place, UChicago Trading Competition 2022), which blends
a market-implied prior with three analysts' price forecasts. This is an independent implementation that also fixes
what that notebook got wrong:
  - the prior uses the risk-aversion delta (the notebook passed tau instead),
  - the view uncertainty Omega follows He & Litterman (tau P Sigma P') or a stated confidence (Idzorek),
  - matrices are solved, never silently replaced by least-squares fallbacks,
  - weights are long-only with a cap (a spot account cannot short); the notebook L2-normalised weights, which
    can go negative.

Formulas
  prior (implied excess returns)  pi    = delta Sigma w_mkt
  posterior mean                  mu_BL = [(tau Sigma)^-1 + P' Omega^-1 P]^-1 [(tau Sigma)^-1 pi + P' Omega^-1 Q]
  posterior covariance            Sigma_BL = Sigma + [(tau Sigma)^-1 + P' Omega^-1 P]^-1
  default Omega                   diag(tau P Sigma P')                              (He & Litterman 1999)
  Omega from confidence c in (0,1] Omega_kk = (1/c - 1) tau (P Sigma P')_kk          (Idzorek-style; c = 1: certain)
  weights                         max w'mu - delta/2 w' Sigma_BL w,  0 <= w_i <= cap,  sum w <= 1 (rest in cash)
"""
from __future__ import annotations

from typing import Dict, List, Optional, Sequence

import numpy as np


def _cov(returns: np.ndarray, shrink: float = 0.1) -> np.ndarray:
    """Sample covariance shrunk towards its diagonal (stabilises small samples)."""
    S = np.cov(returns, rowvar=False)
    S = np.atleast_2d(S)
    return (1 - shrink) * S + shrink * np.diag(np.diag(S))


def implied_returns(cov: np.ndarray, w_mkt: Sequence[float], delta: float = 2.5) -> np.ndarray:
    w = np.asarray(w_mkt, float)
    if w.sum() <= 0:
        raise ValueError("market weights must sum to a positive number")
    return delta * np.asarray(cov, float) @ (w / w.sum())


def view_uncertainty(cov: np.ndarray, P: np.ndarray, tau: float, confidence: Optional[Sequence[float]] = None) -> np.ndarray:
    base = np.diag(np.diag(tau * P @ cov @ P.T))
    if confidence is None:
        return base
    c = np.clip(np.asarray(confidence, float), 1e-6, 1.0)
    return np.diag(np.diag(base) * (1 / c - 1) + 1e-12)


def posterior(cov: np.ndarray, pi: np.ndarray, P: np.ndarray, Q: np.ndarray, tau: float = 0.05,
              omega: Optional[np.ndarray] = None, confidence: Optional[Sequence[float]] = None) -> Dict[str, np.ndarray]:
    """Black-Litterman posterior mean and covariance. P: k x n view matrix, Q: k view returns."""
    S, pi, P, Q = (np.asarray(x, float) for x in (cov, pi, P, Q))
    P = np.atleast_2d(P)
    if P.shape[1] != len(pi) or P.shape[0] != len(Q):
        raise ValueError("P must be k x n with k = len(Q) and n = len(pi)")
    Om = view_uncertainty(S, P, tau, confidence) if omega is None else np.asarray(omega, float)
    tS_inv = np.linalg.inv(tau * S)
    Om_inv = np.linalg.inv(Om)
    M = np.linalg.inv(tS_inv + P.T @ Om_inv @ P)
    mu = M @ (tS_inv @ pi + P.T @ Om_inv @ Q)
    return {"mu": mu, "cov": S + M, "omega": Om}


def optimal_weights(mu: Sequence[float], cov: np.ndarray, delta: float = 2.5, cap: float = 1.0,
                    fully_invested: bool = False) -> np.ndarray:
    """Long-only mean-variance weights for a risk-aversion delta (SLSQP). With fully_invested the weights sum to 1;
    otherwise to at most 1 and the remainder is cash."""
    from scipy.optimize import minimize
    mu, S = np.asarray(mu, float), np.asarray(cov, float)
    n = len(mu)
    if n == 0:
        return np.zeros(0)
    cap = max(cap, 1.0 / n) if fully_invested else cap
    cons = [{"type": "eq" if fully_invested else "ineq", "fun": (lambda w: w.sum() - 1) if fully_invested else (lambda w: 1 - w.sum())}]
    res = minimize(lambda w: -(w @ mu - delta / 2 * w @ S @ w), np.full(n, min(cap, 1.0 / n)),
                   jac=lambda w: -(mu - delta * S @ w), bounds=[(0.0, cap)] * n, constraints=cons, method="SLSQP",
                   options={"maxiter": 200, "ftol": 1e-12})
    w = np.clip(res.x, 0, cap)
    return w / w.sum() if fully_invested and w.sum() > 0 else w


def allocate(returns: Sequence[Sequence[float]], market_weights: Sequence[float], views: Dict[int, float],
             confidence: Optional[Dict[int, float]] = None, tau: float = 0.05, delta: float = 2.5, cap: float = 1.0,
             fully_invested: bool = False) -> Dict[str, List[float]]:
    """One call: returns history (T x n), market weights, absolute views {asset index: expected return per period}
    with optional confidences -> prior, posterior and weights."""
    R = np.asarray(returns, float)
    S = _cov(R)
    pi = implied_returns(S, market_weights, delta)
    if not views:
        w = optimal_weights(pi, S, delta, cap, fully_invested)
        return {"prior": pi.tolist(), "posterior": pi.tolist(), "weights": w.tolist()}
    idx = sorted(views)
    P = np.zeros((len(idx), R.shape[1]))
    for row, i in enumerate(idx):
        P[row, i] = 1.0
    Q = np.array([views[i] for i in idx])
    conf = [confidence[i] for i in idx] if confidence else None
    post = posterior(S, pi, P, Q, tau, confidence=conf)
    w = optimal_weights(post["mu"], post["cov"], delta, cap, fully_invested)
    return {"prior": pi.tolist(), "posterior": post["mu"].tolist(), "weights": w.tolist()}
