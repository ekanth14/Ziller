"""Feature 2: walk-forward optimisation chooses only on the past and is judged out of sample."""
import math
import random

import pytest

from cryptoscope.desk.walk_forward import run_walk_forward


def candles(n=900, seed=5):
    rnd, p, out = random.Random(seed), 100.0, []
    for i in range(n):
        o = p
        p *= math.exp(rnd.gauss(0.0004, 0.02))
        out.append({"open_time": 1.7e9 + 86400 * i, "open": o, "high": max(o, p) * 1.004, "low": min(o, p) * 0.996,
                    "close": p, "volume": 1000.0})
    return out


def test_walk_forward_report():
    c = candles()
    r = run_walk_forward(c, "ema_cross", folds=4)
    assert r["status"] == "OK" and len(r["windows"]) == 4 and r["default"] == {"fast": 12, "slow": 26}
    assert all(w["from"] < w["to"] for w in r["windows"]) and 0 <= r["dsr_p"] <= 1
    assert r["verdict"] in {"OPTIMISATION HELPS", "BETTER, NOT SIGNIFICANT", "DEFAULTS ARE AS GOOD"}
    assert 0 <= r["param_changes"] <= 3


def test_choice_uses_only_the_past():
    c = candles()
    full = run_walk_forward(c, "donchian", folds=3)
    t0 = full["windows"][0]["from"]
    rnd = random.Random(99)
    scrambled = [dict(b) for b in c]
    for b in scrambled:                                   # rewrite every bar from the first test window on
        if b["open_time"] >= t0:
            k = math.exp(rnd.gauss(0, 0.05))
            b.update(open=b["open"] * k, high=b["high"] * k * 1.01, low=b["low"] * k * 0.99, close=b["close"] * k)
    again = run_walk_forward(scrambled, "donchian", folds=3)
    assert again["windows"][0]["params"] == full["windows"][0]["params"]
    assert again["windows"][0]["train_sharpe"] == pytest.approx(full["windows"][0]["train_sharpe"])


def test_errors():
    with pytest.raises(ValueError):
        run_walk_forward(candles(), "heikin_ashi")
    assert run_walk_forward(candles(200), "ema_cross")["status"] == "INSUFFICIENT_DATA"
