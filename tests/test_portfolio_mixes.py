"""Portfolio Lab risk mixes: HRP, Equal Risk Contribution and GARCH vol target (sleeve sums, risk parity,
HRP wrapper, no leverage, no look-ahead)."""
import math

import numpy as np
import pytest

from core.quant.formulas_extra import hrp_weights
from cryptoscope.desk.portfolio_lab import (MIX_LABELS, VOL_DAYS, VOL_TARGET, _garch_fit, align, erc_weights,
                                            garch_next_vol, simulate, target_weights)

DAY = 86400
T0 = 1_767_225_600  # 2026-01-01 00:00 UTC


def _closes(n=400, seed=7, vols=(0.02, 0.04, 0.06), common=0.6):
    """Correlated random-walk closes with different volatilities."""
    rng = np.random.default_rng(seed)
    z0 = rng.standard_normal(n)
    out = {}
    for k, v in enumerate(vols):
        z = common * z0 + math.sqrt(1 - common ** 2) * rng.standard_normal(n)
        out[f"A{k}"] = list(100 * np.exp(np.cumsum(v * z)))
    return out


def _rets(closes, assets, i):
    lo = max(1, i - VOL_DAYS + 1)
    return np.array([[math.log(closes[a][t] / closes[a][t - 1]) for t in range(lo, i + 1)] for a in assets])


@pytest.mark.parametrize("mix", ["hrp", "erc"])
@pytest.mark.parametrize("cash", [0.0, 0.25])
def test_weights_sum_to_the_sleeve(mix, cash):
    c = _closes()
    assets = list(c)
    for i in (5, 30, 120, 399):
        w = target_weights(mix, assets, c, i, cash)
        assert sum(w.values()) == pytest.approx(1 - cash, abs=1e-9)
        assert all(v >= 0 for v in w.values())


def test_too_little_history_falls_back_to_equal_weight():
    c = _closes()
    assets = list(c)
    for mix in ("hrp", "erc", "vol_target"):
        w = target_weights(mix, assets, c, 10, 0.1)
        assert all(v == pytest.approx(0.9 / 3) for v in w.values())


def test_erc_risk_contributions_are_equal():
    c = _closes()
    assets = list(c)
    w = target_weights("erc", assets, c, 250, 0.0)
    x = np.array([w[a] for a in assets])
    cov = np.cov(_rets(c, assets, 250))
    rc = x * (cov @ x)
    assert np.max(rc) - np.min(rc) < 1e-8 * rc.sum()
    assert x[0] > x[1] > x[2]                                    # the calmest asset carries the most weight
    # a hand-made covariance with strong correlation structure
    cov = np.array([[0.04, 0.018, 0.002, 0.0], [0.018, 0.09, 0.01, 0.005],
                    [0.002, 0.01, 0.0225, 0.003], [0.0, 0.005, 0.003, 0.16]])
    e = erc_weights(cov)
    rc = e * (cov @ e)
    assert e.sum() == pytest.approx(1.0) and np.allclose(rc, rc.mean(), rtol=1e-8)
    assert erc_weights(np.array([[0.0, 0.0], [0.0, 1.0]])) is None


def test_hrp_matches_formulas_extra():
    c = _closes()
    assets = list(c)
    for i, cash in ((80, 0.0), (300, 0.2)):
        w = target_weights("hrp", assets, c, i, cash)
        ref = hrp_weights(_rets(c, assets, i).tolist())
        assert [w[a] for a in assets] == pytest.approx([(1 - cash) * v for v in ref], rel=1e-12)


def test_vol_target_never_levers_and_scales_down_wild_assets():
    calm = _closes(vols=(0.004, 0.005), seed=3)                  # ~8% a year: stays fully invested
    wild = _closes(vols=(0.05, 0.06, 0.07), seed=4)              # ~100%+ a year: mostly in USDT
    for c, cash in ((calm, 0.0), (calm, 0.3), (wild, 0.0), (wild, 0.3)):
        assets = list(c)
        for i in range(1, 400, 7):
            w = target_weights("vol_target", assets, c, i, cash)
            assert sum(w.values()) <= 1 - cash + 1e-12 and all(v >= 0 for v in w.values())
    assert sum(target_weights("vol_target", list(calm), calm, 300, 0.0).values()) == pytest.approx(1.0)
    wild_w = sum(target_weights("vol_target", list(wild), wild, 300, 0.0).values())
    assert 0.2 < wild_w < 0.8


def test_vol_target_hits_its_target_on_forecast_vol():
    c = _closes(vols=(0.05, 0.06, 0.07), seed=4)
    assets, i = list(c), 300
    w = np.array([target_weights("vol_target", assets, c, i, 0.0)[a] for a in assets])
    sd = np.array([garch_next_vol(c[a], i) for a in assets])
    corr = np.corrcoef(_rets(c, assets, i))
    assert math.sqrt(w @ (corr * np.outer(sd, sd)) @ w * 365) == pytest.approx(VOL_TARGET, rel=1e-9)


@pytest.mark.parametrize("mix", ["hrp", "erc", "vol_target"])
def test_weights_are_causal(mix):
    c = _closes()
    assets = list(c)
    for i in (25, 90, 200, 330):
        before = target_weights(mix, assets, c, i, 0.1)
        shocked = {a: v[: i + 1] + [p * (3 if k % 2 else 0.2) for k, p in enumerate(v[i + 1:])] for a, v in c.items()}
        assert target_weights(mix, assets, shocked, i, 0.1) == before
        cut = {a: v[: i + 1] for a, v in c.items()}
        assert target_weights(mix, assets, cut, i, 0.1) == before


def test_garch_fit_recovers_known_parameters():
    rng = np.random.default_rng(11)
    om, a, b = 2e-5, 0.10, 0.85
    s2, r = om / (1 - a - b), []
    for _ in range(3000):
        x = rng.standard_normal() * math.sqrt(s2)
        r.append(x)
        s2 = om + a * x * x + b * s2
    _, fa, fb = _garch_fit(tuple(r))
    assert abs(fa - a) < 0.05 and abs(fb - b) < 0.06


def test_new_mixes_simulate_end_to_end():
    c = _closes()
    data = align({a: [{"open_time": T0 + k * DAY, "close": p} for k, p in enumerate(v)] for a, v in c.items()})
    for mix in ("hrp", "erc", "vol_target"):
        r = simulate(data["times"], data["closes"], mix, "monthly", 0.0, 10.0)
        assert r["label"] == MIX_LABELS[mix] and r["max_drawdown"] <= 0 and len(r["curve"]) == 400
        assert r["final_weights"]["CASH"] >= -1e-9
