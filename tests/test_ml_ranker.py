"""Feature 4: Qlib-style ML ranking learns only from finished past rebalances."""
import math
import random

import pytest

from cryptoscope.desk.ml_ranker import Ranker, features
from cryptoscope.desk.rotation import rotation_backtest


def test_features_need_history_and_are_finite():
    closes = [100 * 1.01 ** i for i in range(80)]
    assert features(closes, None, 30) is None
    f = features(closes, [1e6] * 80, 70)
    assert len(f) == 12 and all(math.isfinite(x) for x in f) and f[0] == pytest.approx(0.01)


def test_ranker_waits_for_finished_windows_and_learns_a_planted_signal():
    rnd = random.Random(1)
    r = Ranker(horizon=7, min_samples=50)
    syms = [f"C{i}" for i in range(12)]
    closes = {s: [100.0] * 400 for s in syms}
    for t in range(60, 380, 7):
        feats = {s: [rnd.gauss(0, 1)] + [0.0] * 11 for s in syms}          # feature 0 decides next week's return
        for s in syms:
            for d in range(1, 8):
                closes[s][t + d] = closes[s][t] * (1 + 0.01 * feats[s][0] * d / 7)
            for u in range(t + 8, 400):
                closes[s][u] = closes[s][t + 7]
        before = len(r.y)
        r.observe(t, feats, closes)
        assert len(r.y) - before in (0, len(syms))                         # only whole finished snapshots move in
        assert all(t0 > t - 7 for t0, _ in r.pending)                      # unfinished ones stay pending
    test = {s: [x] + [0.0] * 11 for s, x in zip(syms, [i - 6 for i in range(12)])}
    pred = r.predict(test)
    assert pred is not None and pred["C11"] > pred["C0"]
    assert Ranker(7, min_samples=10_000).predict(test) is None


def test_rotation_ml_selection_runs():
    rnd = random.Random(3)
    times = [1.6e9 + 86400 * i for i in range(500)]
    closes = {}
    for s in [f"C{i}USDT" for i in range(10)]:
        p, xs = 100.0, []
        for _ in times:
            p *= math.exp(rnd.gauss(0.0005, 0.03))
            xs.append(p)
        closes[s] = xs
    btc = [100 * 1.001 ** i for i in range(500)]                           # gate open
    r = rotation_backtest(closes, btc, times, k=3, selection="ml")
    assert r["params"]["selection"] == "ml" and r["params"]["ml_rebalances"] > 0
    with pytest.raises(ValueError):
        rotation_backtest(closes, btc, times, selection="astrology")
