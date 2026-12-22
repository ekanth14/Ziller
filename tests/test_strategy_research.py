"""Research strategies (2026-12-06, cryptoscope/desk/strategy_research.py): registered in the Lab, causal, trading
on synthetic data, and each formula behaves as documented."""
import math
import random

import numpy as np

from cryptoscope.desk import strategy_lab as L
from cryptoscope.desk import strategy_research as R
from cryptoscope.desk.bias_check import lookahead
from cryptoscope.learning.features import _bar

T0 = 1_790_000_000 - 1_790_000_000 % 86400          # a UTC midnight


def walk(n=3000, step=900, seed=1, taker=True):
    rnd, out, p = random.Random(seed), [], 100.0
    for i in range(n):
        o = p
        p = max(1.0, p * (1 + rnd.gauss(0.0001 + 0.002 * math.sin(i / 200), 0.006)))
        v = 1000 + rnd.random() * 900 * (3 if rnd.random() < 0.03 else 1)
        b = {"open_time": T0 + i * step, "open": o, "high": max(o, p) * (1 + abs(rnd.gauss(0, 0.002))),
             "low": min(o, p) * (1 - abs(rnd.gauss(0, 0.002))), "close": p, "volume": v}
        if taker:
            b["taker_buy_volume"] = v * min(0.95, max(0.05, rnd.gauss(0.5, 0.08)))
        out.append(b)
    return out


def entries(pos):
    return [i for i in range(1, len(pos)) if pos[i] == 1 and pos[i - 1] == 0]


def test_registered_with_regime_variants_and_causal():
    c = walk()
    assert set(R.RESEARCH_STRATEGIES) <= set(L.STRATEGIES) and len(L.STRATEGIES) == 91
    assert {"kalman_trend@trend", "ibs_revert@range", "taker_flow@trend", "clenow_momentum@trend"} <= set(L.REGIME_STRATEGIES)
    for key, (_, _, fn) in R.RESEARCH_STRATEGIES.items():
        pos = fn(c)
        assert len(pos) == len(c) and set(pos) <= {0, 1}, key
        assert lookahead(fn, c, cuts=4)["status"] == "PASS", key
        assert entries(pos) or key == "hour_drift", f"{key} never trades on a 3,000-bar 15m walk"   # hour_drift: 1h+
        assert fn(c[:5]) == [0] * 5, key                                   # too little history: flat, no error


def test_kalman_trend_follows_a_clean_trend_and_skips_a_falling_one():
    rnd = random.Random(2)
    up = [100 * math.exp(0.001 * i + rnd.gauss(0, 0.0005)) for i in range(400)]
    mk = lambda xs: [{"open_time": T0 + i * 900, "open": x, "high": x * 1.001, "low": x * 0.999, "close": x, "volume": 1}
                     for i, x in enumerate(xs)]                            # noqa: E731
    assert sum(R.s_kalman_trend(mk(up))[100:]) > 250
    assert sum(R.s_kalman_trend(mk([100 * math.exp(-0.001 * i) for i in range(400)]))) == 0


def test_ibs_buys_a_close_near_the_low_in_an_uptrend():
    c = [{"open_time": T0 + i * 900, "open": 100 + i * 0.1, "high": 100.6 + i * 0.1, "low": 99.6 + i * 0.1,
          "close": 100.4 + i * 0.1, "volume": 1} for i in range(200)]
    c[150] = {**c[150], "high": 116.0, "low": 113.5, "close": 113.7}        # IBS 0.08 on a wide bar, above EMA100
    pos = R.s_ibs_revert(c)
    assert entries(pos) == [150] and pos[151] == 0                         # next close above the low bar's high: out


def test_permutation_entropy_and_clenow_fit():
    x = np.arange(100, dtype=float)
    assert R._perm_entropy(x, 48)[60] == 0.0                               # a monotone series has one pattern
    noise = np.array(random.Random(3).sample(range(10000), 2000), dtype=float)
    assert np.nanmean(R._perm_entropy(noise, 48)) > 0.9
    exp_trend = [{"open_time": T0 + i * 900, "open": 100 * 1.001 ** i, "high": 100 * 1.001 ** i, "low": 100 * 1.001 ** i,
                  "close": 100 * 1.001 ** i, "volume": 1} for i in range(200)]
    pos = R.s_clenow_momentum(exp_trend)                                    # R^2 = 1, slope > 0: long from bar 90
    assert pos[90] == 1 and sum(pos) == 110


def test_hour_drift_learns_a_rising_hour_and_holds_it_one_hour():
    rnd, c, p = random.Random(4), [], 100.0
    for i in range(24 * 40):                                               # 40 days of 1h bars
        o = p
        hour = (T0 + i * 3600) // 3600 % 24
        p *= (1.005 + rnd.gauss(0, 0.001)) if hour == 13 else (1 + rnd.gauss(0, 0.002))
        c.append({"open_time": T0 + i * 3600, "open": o, "high": max(o, p), "low": min(o, p), "close": p, "volume": 1})
    pos = R.s_hour_drift(c)
    ent = entries(pos)
    assert len(ent) >= 20 and all((c[i]["open_time"] + 3600) // 3600 % 24 == 13 for i in ent)
    assert all(pos[i + 1] == 0 for i in ent)                               # one bar = one hour, then out
    assert min(ent) >= 24 * 10                                             # not before 10 days of samples
    assert sum(R.s_hour_drift(walk())) == 0                                # 15m bars: 288 bars = 3 samples an hour


def test_taker_flow_needs_taker_volume_and_buys_aggressive_buying():
    assert sum(R.s_taker_flow(walk(taker=False))) == 0
    c = walk(seed=5)
    for i in range(1500, 1504):                                            # four bars of 95 % taker buys, rising
        c[i]["taker_buy_volume"] = 0.95 * c[i]["volume"]
        c[i]["close"] = c[i]["open"] * 1.004
        c[i]["high"] = max(c[i]["high"], c[i]["close"])
    pos = R.s_taker_flow(c)
    above = [i for i in range(1500, 1504) if c[i]["close"] > R._ema(R._arr(c, "close"), 50)[i]]
    if above:                                                              # needs the uptrend filter to hold too
        assert any(pos[i] for i in range(1500, 1506))


def test_volume_shock_rides_the_shock_bar_until_its_low_breaks():
    c = [{"open_time": T0 + i * 900, "open": 100 + i * 0.01, "high": 100.2 + i * 0.01, "low": 99.9 + i * 0.01,
          "close": 100.1 + i * 0.01, "volume": 1000 * (1 + 0.1 * math.sin(i))} for i in range(200)]
    c[150] = {**c[150], "high": 103.0, "close": 102.9, "volume": 20000}     # volume z >> 2.5, closes at the top
    c[153] = {**c[153], "close": c[150]["low"] - 0.5, "low": c[150]["low"] - 0.6}
    pos = R.s_volume_shock(c)
    assert entries(pos) == [150] and pos[152] == 1 and pos[153] == 0


def test_aggregated_bars_keep_taker_volume_only_when_every_bar_has_it():
    g = [{"open_time": T0 + 60 * k, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 10, "taker_buy_volume": 4}
         for k in range(15)]
    assert _bar(g, 900)["taker_buy_volume"] == 60
    partial = g[:-1] + [{k: v for k, v in g[-1].items() if k != "taker_buy_volume"}]
    assert "taker_buy_volume" not in _bar(partial, 900)
