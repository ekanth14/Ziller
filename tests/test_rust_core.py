"""The Rust core must return exactly what the Python code returns (no tolerance).

Skipped when the library is not built or cannot be loaded. Build with: python rust/build.py
"""
import math
import random

import numpy as np
import pytest

from core.quant import jump_model, rustcore
from cryptoscope.desk import engine, strategy_lab

pytestmark = pytest.mark.skipif(not rustcore.AVAILABLE, reason="zillers_core shared library not available")


def closes(n, seed, vol=0.012):
    r, p, out = random.Random(seed), 100.0, []
    for _ in range(n):
        p *= math.exp(r.gauss(0.0002, vol))
        out.append(p)
    return out


def both(monkeypatch, fn):
    """(Rust result, Python result). Fails if the Rust library was never asked or declined to answer."""
    answered = []
    with monkeypatch.context() as m:
        for name in ("permutation_hits", "jump_states", "regime_labels"):
            real = getattr(rustcore, name)
            m.setattr(rustcore, name, lambda *a, _real=real, **k: answered.append(_real(*a, **k)) or answered[-1])
        fast = fn()
    assert answered and answered[-1] is not None, "the Rust core did not answer"
    with monkeypatch.context() as m:
        m.setattr(rustcore, "_LIB", None)
        return fast, fn()


@pytest.mark.parametrize("n", [20, 21, 127, 128, 129, 137, 500, 999, 5759])
@pytest.mark.parametrize("seed", [7, 0, 12345])
def test_significance_is_identical(monkeypatch, n, seed):
    r = random.Random(n + seed)
    for flat in (0, n // 3):
        votes = [0] * flat + [r.choice((1, -1)) for _ in range(n - flat)]
        fwd = [r.gauss(0.0003, 0.01) for _ in range(n)]
        fast, ref = both(monkeypatch, lambda: engine.significance(votes, fwd, trials=300, seed=seed))
        assert fast == ref


def test_significance_ties_count_the_same(monkeypatch):
    """Equal returns make every permutation tie with the real edge, so one rounding difference would flip the answer."""
    votes = [1 if i % 3 else -1 for i in range(400)]
    for fwd in ([0.001] * 400, [0.0] * 400, [0.1 if i % 2 else 0.3 for i in range(400)]):
        fast, ref = both(monkeypatch, lambda: engine.significance(votes, fwd))
        assert fast == ref


@pytest.mark.parametrize("edge", [0.0, 0.0006, 0.0012, 0.004])
def test_sequential_stop_is_identical(monkeypatch, edge):
    """Weak, middling and strong rules stop at different draws: early, across a block border, and at the limit."""
    g = np.random.default_rng(3)
    votes = np.where(g.random(600) < 0.4, 1, -1)
    fwd = g.normal(0, 0.01, 600) + edge * votes
    fast, ref = both(monkeypatch, lambda: engine.significance(votes, fwd, tests=12))
    assert fast == ref
    args = (votes.astype(float), fwd, 2400, 50, 7, 600, float((votes * fwd).mean()))
    assert rustcore.permutation_hits(*args) == engine.permutation_hits(*args)


@pytest.mark.parametrize("n,seed", [(300, 1), (700, 2), (1500, 3), (2600, 4)])
def test_jump_states_are_identical(monkeypatch, n, seed):
    c, times = closes(n, seed), [1_700_000_000_000 + i * 900_000 for i in range(n)]
    for kw in ({"fit_window": 250, "times": times, "lam": 20.0, "refit": 25}, {"fit_window": 250, "times": times},
               {"fit_window": 100, "refit": 40}, {"refit": 60, "lam": 5.0, "decode_window": 30, "w": 7}):
        fast, ref = both(monkeypatch, lambda: jump_model.online_bull_states(c, **kw))
        assert fast == ref
        assert {0, 1} & set(fast)


def test_jump_states_with_flat_stretches(monkeypatch):
    for c in ([100.0] * 400, [100.0] * 200 + closes(200, 9)):
        fast, ref = both(monkeypatch, lambda: jump_model.online_bull_states(c, refit=30))
        assert fast == ref


def test_unusable_prices_go_to_python():
    assert rustcore.jump_states([100.0] * 200 + [0.0] * 50, 50.0, 150, 60, 10, None, np.ones(250, bool)) is None
    assert rustcore.regime_labels([1.0] * 99 + [math.nan], 20) is None
    assert jump_model.online_bull_states([100.0] * 10) == [None] * 10


@pytest.mark.parametrize("n,vol", [(10, 0.01), (61, 0.01), (400, 0.0005), (3000, 0.02)])
def test_regime_labels_are_identical(monkeypatch, n, vol):
    candles = [{"open_time": i, "open": p, "high": p, "low": p, "close": p, "volume": 1.0} for i, p in enumerate(closes(n, n, vol))]
    for c in (candles, [{**b, "close": 5.0} for b in candles]):
        fast, ref = both(monkeypatch, lambda: strategy_lab.regime_labels(c))
        assert fast == ref


def test_switched_off_library_still_answers(monkeypatch):
    monkeypatch.setattr(rustcore, "_LIB", None)
    assert rustcore.regime_labels([1.0] * 100, 20) is None
    assert rustcore.permutation_hits(np.ones(30), np.ones(30), 10, 5, 7, 30, 1.0) is None
    assert engine.significance([1, -1] * 20, [0.01, -0.01] * 20) is not None
