"""Black-Litterman (idea from github.com/aardisaputra/uchicago_case3, implemented to the papers, with its bugs fixed)."""
import math
import random

import numpy as np
import pytest

from core.quant import black_litterman as BL

S = np.array([[0.04, 0.006, 0.002], [0.006, 0.09, 0.01], [0.002, 0.01, 0.0225]])
W_MKT = [0.5, 0.3, 0.2]


def test_prior_uses_delta_not_tau():
    pi = BL.implied_returns(S, W_MKT, delta=2.5)
    assert pi == pytest.approx(2.5 * S @ np.array(W_MKT))                 # the notebook multiplied by tau (0.05)


def test_no_view_information_keeps_the_prior_and_certain_views_win():
    pi = BL.implied_returns(S, W_MKT, 2.5)
    P, Q = np.array([[1.0, 0, 0]]), np.array([0.20])
    vague = BL.posterior(S, pi, P, Q, tau=0.05, omega=np.array([[1e9]]))
    assert vague["mu"] == pytest.approx(pi, abs=1e-6)
    sure = BL.posterior(S, pi, P, Q, tau=0.05, confidence=[1.0])
    assert sure["mu"][0] == pytest.approx(0.20, abs=1e-4)
    half = BL.posterior(S, pi, P, Q, tau=0.05, confidence=[0.5])["mu"][0]
    assert pi[0] < half < 0.20                                            # in between, tilted towards the view


def test_he_litterman_default_omega_and_posterior_covariance():
    pi = BL.implied_returns(S, W_MKT, 2.5)
    P, Q = np.array([[0, 1.0, -1.0]]), np.array([0.02])                  # relative view: asset 2 beats asset 3
    post = BL.posterior(S, pi, P, Q, tau=0.05)
    assert post["omega"][0, 0] == pytest.approx(0.05 * (P @ S @ P.T)[0, 0])
    assert np.all(np.linalg.eigvalsh(post["cov"]) > 0) and np.all(np.diag(post["cov"]) > np.diag(S))


def test_long_only_weights_and_unconstrained_identity():
    mu = np.array([0.08, 0.05, -0.02])
    w = BL.optimal_weights(mu, S, delta=2.5, cap=0.6)
    assert np.all(w >= -1e-9) and np.all(w <= 0.6 + 1e-9) and w.sum() <= 1 + 1e-9 and w[2] == pytest.approx(0, abs=1e-6)
    full = BL.optimal_weights(mu, S, delta=2.5, fully_invested=True)
    assert full.sum() == pytest.approx(1.0)
    pi = BL.implied_returns(S, W_MKT, 2.5)                                # with only the prior, the optimiser returns
    assert BL.optimal_weights(pi, S, 2.5, cap=1.0) == pytest.approx(W_MKT, abs=1e-3)  # the market portfolio


def test_allocate_from_return_history():
    rnd = random.Random(1)
    R = [[rnd.gauss(0.001, 0.02), rnd.gauss(0.0, 0.03), rnd.gauss(0.0005, 0.015)] for _ in range(250)]
    base = BL.allocate(R, W_MKT, {})
    bullish = BL.allocate(R, W_MKT, {1: 0.01}, {1: 0.8})
    assert bullish["weights"][1] > base["weights"][1] and bullish["posterior"][1] > bullish["prior"][1]
    with pytest.raises(ValueError):
        BL.implied_returns(S, [0, 0, 0])


def test_rotation_black_litterman_weights():
    from cryptoscope.desk.rotation import _weights
    rnd = random.Random(2)
    closes = {}
    for s, drift in (("AAA", 0.002), ("BBB", 0.0), ("CCC", -0.001)):
        p, xs = 100.0, []
        for _ in range(120):
            p *= math.exp(rnd.gauss(drift, 0.02))
            xs.append(p)
        closes[s] = xs
    dv = {s: [1e6] * 120 for s in closes}
    w = _weights(["AAA", "BBB", "CCC"], "black_litterman", closes, 110, {"AAA": 0.9, "BBB": 0.5, "CCC": 0.2}, dv)
    assert sum(w.values()) == pytest.approx(1.0) and all(v >= 0 for v in w.values())
    assert w.get("AAA", 0) > w.get("CCC", 0)
    assert _weights(["AAA"], "black_litterman", closes, 110, {}, dv) == {"AAA": 1.0}   # one coin: falls back to equal
