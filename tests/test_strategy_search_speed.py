"""The sequential luck test, and the shortcuts of the learning agent's search: same answers with less work."""
import math
import random

import numpy as np
import pytest

from cryptoscope.desk import engine, interval_scout, strategy_lab as lab, verdict
from cryptoscope.learning import adapt


def candles(n, seed=5, step=900):
    r, p, out = random.Random(seed), 100.0, []
    for i in range(n):
        o, p = p, p * math.exp(r.gauss(0.0001, 0.006))
        out.append({"open_time": 1_700_006_400 + i * step, "open": o, "high": max(o, p) * (1 + r.random() * 0.003),
                    "low": min(o, p) * (1 - r.random() * 0.003), "close": p, "volume": 1000 * (0.5 + r.random())})
    return out


# ---------------------------------------------------------------- luck test
def rule(edge, seed=0, n=1000):
    g = np.random.default_rng(seed)
    votes = np.where(g.random(n) < 0.3, 1, -1)
    return votes, g.normal(0, 0.01, n) + edge * votes


def test_a_strong_rule_can_clear_the_bar_for_91_strategies():
    votes, fwd = rule(0.003)
    assert engine.significance(votes, fwd, tests=91) < 0.05 / 91
    assert engine.significance(votes, fwd) > 0.05 / 91          # 1,000 draws alone cannot show it: the smallest p is 1/1,001


def test_a_hopeless_rule_stops_early_and_a_strong_one_uses_the_limit():
    votes, fwd = rule(0.0)
    v = votes.astype(float)
    hits, used = engine.permutation_hits(v, fwd, 18_200, 50, 7, len(v), 0.0)
    assert hits == 50 and used < 250
    hits, used = engine.permutation_hits(v, fwd, 700, 50, 7, len(v), 1.0)
    assert (hits, used) == (0, 700)


def test_noise_passes_no_more_often_than_it_should():
    """A valid p-value is below x in a share x of pure-noise rules (400 rules: 20 expected at 0.05, 0.2 at the bar)."""
    ps = np.array([engine.significance(*rule(0.0, seed), tests=91) for seed in range(1000, 1400)])
    assert 8 <= np.sum(ps <= 0.05) <= 36
    assert np.sum(ps <= 0.05 / 91) <= 2


# ---------------------------------------------------------------- the agent's search
KEYS = ["ema_cross", "supertrend", "rsi2", "bollinger", "adx_trend", "zscore_revert_hurst", "mtf_ema_cross"]


def gates(result):
    return [(r["key"], r.get("error"), r.get("gate")) for r in result["results"]]


def test_gate_only_search_gives_the_same_gates_in_the_same_order(monkeypatch):
    c, keys = candles(900), KEYS + [k for k in lab.REGIME_STRATEGIES if k.split("@")[0] in KEYS]
    fast = lab.run_lab(c, "15m", 10, only=keys, catalog=False, detail=False)
    monkeypatch.setattr(lab, "position_runner", lambda bars: lambda fn: fn(bars))      # every strategy runs on its own
    full = lab.run_lab(c, "15m", 10, only=keys)
    assert len(fast["results"]) == len(keys) and gates(fast) == gates(full) and fast["gate"] == full["gate"]
    slim, rich = fast["results"][0], full["results"][0]
    assert "p_value" not in slim and "catalog" not in fast and "p_value" in rich
    assert all(slim[k] == rich[k] for k in slim)


def test_every_variant_matches_its_own_full_run():
    c = candles(500)
    run = lab.position_runner(c)
    variants = {k: v[2] for k, v in {**lab.STRATEGIES, **lab.REGIME_STRATEGIES}.items() if hasattr(v[2], "base")}
    assert len(variants) > 60
    for key, fn in variants.items():
        assert run(fn) == fn(c), key


def test_a_base_strategy_runs_once():
    calls = []

    def base(c):
        calls.append(1)
        return [1] * len(c)
    c = candles(200)
    run = lab.position_runner(c)
    for fn in (base, lab._in_regime(base, "trend"), lab._in_regime(base, "range"), lab._mtf(base)):
        run(fn)
    assert len(calls) == 1


def test_a_broken_base_strategy_is_reported_for_each_variant(monkeypatch):
    def broken(c):
        raise ZeroDivisionError
    monkeypatch.setitem(lab.STRATEGIES, "broken", ("Broken", "trend", broken))
    monkeypatch.setitem(lab.REGIME_STRATEGIES, "broken@trend", ("Broken", "trend", lab._in_regime(broken, "trend")))
    rows = lab.run_lab(candles(300), "15m", 10, only=["broken", "broken@trend", "rsi2"], catalog=False, detail=False)["results"]
    assert {r["key"]: r.get("error") for r in rows} == {"broken": "ZeroDivisionError", "broken@trend": "ZeroDivisionError", "rsi2": None}


def test_the_agent_asks_for_the_gate_only(monkeypatch, tmp_path):
    asked = {}
    real = lab.run_lab
    monkeypatch.setattr(lab, "run_lab", lambda *a, **k: asked.update(k) or real(*a, **k))
    c = candles(700)
    res = adapt.gate_search(lambda *_: c, ["XUSDT"], 10, c[-1]["open_time"] + 1000, (("15m", 7),), ["rsi2", "rsi2@range"],
                            tmp_path / "promoted.json", lambda _t: None, "strategy")
    assert asked["detail"] is False and asked["catalog"] is False and res["tested"] == 2


@pytest.mark.parametrize("interval", ["15m", "1h"])
def test_interval_scout_is_unchanged_by_sharing(monkeypatch, interval):
    c, keys = candles(2600), ["rsi2", "rsi2@range", "ema_cross", "ema_cross@trend"]
    call = ((lambda: interval_scout.evaluate_interval(c, "15m", keys, 10, 8)) if interval == "15m"
            else (lambda: interval_scout.evaluate_replay(c, "1h", keys, 10, 8)))
    shared = call()
    monkeypatch.setattr(lab, "position_runner", lambda bars: lambda fn: fn(bars))
    assert shared["status"] == "OK" and shared == call()


def test_a_variant_fingerprint_covers_its_base_and_its_filter():
    prints = {verdict.code_hash(f) for f in (lab._mtf(lab.s_supertrend), lab._mtf(lab.s_ema_cross), lab._hurst(lab.s_supertrend, "trend"),
                                             lab._in_regime(lab.s_supertrend, "trend"), lab.s_supertrend)}
    assert len(prints) == 5 and None not in prints
