"""Catalog additions: new Lab strategies (bias-checked), extra formulas (known values), microstructure / HFT
analytics (planted answers), and the catalog itself (>= 50 per category, every file it names exists)."""
import math
import random
import re
from pathlib import Path

import numpy as np
import pytest

from core.quant import formulas_extra as F
from cryptoscope.desk import strategy_lab as L
from cryptoscope.desk.bias_check import lookahead, startup
from cryptoscope.quant import microstructure as M

ROOT = Path(__file__).resolve().parents[1]


def candles(n=500, seed=4):
    rnd, p, out = random.Random(seed), 100.0, []
    for i in range(n):
        o = p
        p = max(1.0, p * math.exp(rnd.gauss(0.0003, 0.02)))
        out.append({"open_time": 1.7e9 + 86400 * i, "open": o, "high": max(o, p) * (1 + abs(rnd.gauss(0, 0.005))),
                    "low": min(o, p) * (1 - abs(rnd.gauss(0, 0.005))), "close": p, "volume": 1000 + rnd.random() * 900})
    return out


# --------------------------------------------------------------------------- strategies
NEW = list(L.STRATEGIES)[38:]


def test_strategy_count_and_new_candidates_are_causal():
    assert len(L.STRATEGIES) == 91 and len(NEW) == 53   # +10 quant-guide (test_guide_strategies), +8 research, +2 SMC liquidity
    c = candles()
    for key in NEW:
        fn = L.STRATEGIES[key][2]
        pos = fn(c)
        assert len(pos) == len(c) and set(pos) <= {0, 1}, key
        assert lookahead(fn, c, cuts=4)["status"] == "PASS", key
        assert startup(fn, c, offsets=(25, 60))["status"] == "OK", key


def test_some_new_strategies_trade_on_random_data():
    c = candles(800, seed=9)
    trading = [k for k in NEW if sum(1 for a, b in zip(L.STRATEGIES[k][2](c), L.STRATEGIES[k][2](c)[1:]) if b > a) >= 3]
    assert len(trading) >= 20                                     # rules are not dead code


# --------------------------------------------------------------------------- formulas
def test_return_ratios_known_values():
    r = [0.1, -0.05, 0.1, -0.05]
    assert F.cagr(r, 4) == pytest.approx((1.1 * 0.95) ** 2 - 1)
    assert F.payoff_ratio([0.02, 0.04, -0.01, -0.03]) == pytest.approx(0.03 / 0.02)
    assert F.cpc_index([0.02, 0.04, -0.01, -0.03]) == pytest.approx((0.06 / 0.04) * 0.5 * 1.5)
    assert F.recovery_factor([0.1, -0.2, 0.3]) == pytest.approx((1.1 * 0.8 * 1.3 - 1) / 0.2)
    assert F.pain_index([0.1, -0.1, 0.0]) == pytest.approx((0 + 0.1 + 0.1) / 3)
    assert F.downside_deviation([0.1, -0.1, 0.0, -0.2]) == pytest.approx(math.sqrt((0.01 + 0.04) / 4))
    assert F.kappa_ratio([0.01, -0.02, 0.03, -0.01], order=2) == pytest.approx(0.0025 / math.sqrt((0.0004 + 0.0001) / 4))


def test_tail_and_volatility_estimators():
    rnd = np.random.default_rng(1)
    normal = rnd.normal(0, 0.01, 4000)
    assert F.cornish_fisher_var(normal) == pytest.approx(1.645 * 0.01, rel=0.08)          # ~ normal VaR when no skew
    fat = rnd.standard_t(3, 20000) * 0.01
    assert 2.0 < F.hill_tail_index(fat, tail=0.02) < 4.5                                   # t(3) has tail index 3
    assert F.ewma_vol(normal, 252) == pytest.approx(0.01 * math.sqrt(252), rel=0.25)
    o = np.full(500, 100.0); c = o * np.exp(rnd.normal(0, 0.01, 500))
    h, l = np.maximum(o, c) * 1.002, np.minimum(o, c) * 0.998
    assert 0.1 < F.rogers_satchell_vol(o, h, l, c, 252) < 0.4
    assert 0.9 < F.shannon_entropy(rnd.uniform(-1, 1, 5000)) <= 1.0


def test_regime_tests():
    rnd = np.random.default_rng(2)
    walk = 100 * np.exp(np.cumsum(rnd.normal(0, 0.01, 3000)))
    assert 0.4 < F.hurst_exponent(walk) < 0.6
    ou, x = [], 0.0
    for _ in range(3000):
        x = 0.5 * x + rnd.normal(0, 0.01)
        ou.append(100 * math.exp(x))
    assert F.hurst_exponent(ou) < 0.3
    vr = F.variance_ratio(ou, q=5)
    assert vr["vr"] < 0.6 and vr["z"] < -1.96                    # mean reversion detected
    assert abs(F.variance_ratio(walk, q=5)["z"]) < 3


def test_sharpe_variants_and_capture():
    rnd = np.random.default_rng(3)
    iid = rnd.normal(0.001, 0.01, 2000)
    plain = iid.mean() / iid.std(ddof=1) * math.sqrt(252)
    assert F.lo_adjusted_sharpe(iid, 252) == pytest.approx(plain, rel=0.15)                 # no autocorrelation: same
    smooth = np.convolve(iid, np.ones(5) / 5, mode="valid")                                 # positively autocorrelated
    naive = smooth.mean() / smooth.std(ddof=1) * math.sqrt(252)
    assert F.lo_adjusted_sharpe(smooth, 252) < 0.7 * naive
    b = rnd.normal(0, 0.01, 500)
    cap = F.capture_ratios(2 * b, b)
    assert cap["up_capture"] == pytest.approx(2.0, rel=0.05) and cap["down_capture"] == pytest.approx(2.0, rel=0.05)
    assert F.information_coefficient([1, 2, 3, 4, 5], [10, 20, 30, 40, 50]) == pytest.approx(1.0)


def test_portfolio_tools():
    rnd = np.random.default_rng(4)
    calm, wild = rnd.normal(0, 0.01, 300), rnd.normal(0, 0.05, 300)
    w = F.hrp_weights([calm, calm + rnd.normal(0, 0.001, 300), wild])
    assert sum(w) == pytest.approx(1.0) and w[2] < min(w[0], w[1])                          # risky asset gets least
    x = np.cumsum(rnd.normal(0, 1, 400)) + 100
    y = 2.0 * x + 5 + rnd.normal(0, 0.1, 400)
    b, a = F.kalman_hedge_ratio(y, x, delta=1e-5)[-1]
    assert b == pytest.approx(2.0, abs=0.1)
    assert F.volatility_target_weight(rnd.normal(0, 0.02, 300), 0.10, 252) == pytest.approx(0.10 / (0.02 * math.sqrt(252)), rel=0.1)


def test_event_sampling():
    prices = [100, 100.5, 101, 101.6, 100.9, 100.0, 99.0, 99.5]
    ev = F.cusum_filter(prices, 0.015)
    assert ev and all(isinstance(i, int) for i in ev)
    bars = F.dollar_bars([(i, 100.0, 1.0) for i in range(25)], 1000)
    assert len(bars) == 2 and bars[0]["volume"] == 10


# --------------------------------------------------------------------------- microstructure
def test_spread_estimators_recover_a_planted_spread():
    rnd = np.random.default_rng(5)
    mid = 100 + np.cumsum(rnd.normal(0, 0.01, 5000))
    s = 0.10                                                                                # 10-cent spread
    trades = mid + s / 2 * rnd.choice([-1, 1], 5000)                                        # bid-ask bounce
    assert M.roll_spread(trades) * 100 == pytest.approx(s, rel=0.25)
    assert M.roll_spread(np.cumsum(np.ones(50)) + 100) is None                              # positive autocov: undefined
    h = np.maximum(mid, mid) * 1.004
    assert M.corwin_schultz(h, mid * 0.996) is not None
    assert M.abdi_ranaldo(mid, mid * 1.004, mid * 0.996) is not None
    assert M.amihud([0.01, -0.02], [1e6, 2e6]) == pytest.approx((1e-8 + 1e-8) / 2)


def test_kyle_lambda_and_ofi():
    rnd = np.random.default_rng(6)
    flow = rnd.normal(0, 10, 300)
    dmid = 0.003 * flow + rnd.normal(0, 0.005, 300)
    k = M.kyle_lambda(dmid, flow)
    assert k["lambda"] == pytest.approx(0.003, rel=0.1) and k["t"] > 10
    snaps = [(100.0, 5, 100.1, 5), (100.0, 8, 100.1, 5), (100.0, 8, 100.1, 2), (100.05, 3, 100.1, 2)]
    assert M.order_flow_imbalance(snaps) == [3.0, 3.0, 3.0]                                # bid adds, ask shrinks, bid improves


def test_trade_metrics_and_execution():
    mids = [(float(t), 100.0 + 0.01 * t) for t in range(30)]
    trades = [{"t": 1.0, "price": 100.02, "qty": 1, "buy": True}, {"t": 2.0, "price": 100.01, "qty": 1, "buy": False},
              {"t": 3.0, "price": 100.04, "qty": 2, "buy": True}]
    m = M.trade_metrics(trades, mids)
    assert m["effective_spread"] is not None and m["price_impact"] > 0 and m["trades"] == 3
    neutral = M.almgren_chriss(1000, 10, sigma=0.5, eta=0.01, risk_aversion=0.0)
    assert neutral["trades"] == pytest.approx([100] * 10)                                   # risk-neutral = TWAP
    averse = M.almgren_chriss(1000, 10, sigma=0.5, eta=0.01, risk_aversion=1e-2)
    assert averse["trades"][0] > averse["trades"][-1] and sum(averse["trades"]) == pytest.approx(1000)
    assert averse["cost_variance"] < neutral["cost_variance"]
    assert M.pov_schedule(100, [100, 100, 100, 100], 0.3) == [30, 30, 30, 10]


def test_measure_with_a_fake_exchange():
    t = {"now": 1_000.0}

    def clock():
        return t["now"]

    def sleep(s):
        t["now"] += max(s, 1.0)

    def get(path, params):
        if path == "/api/v3/ping":
            return {}, 200.0
        if path == "/api/v3/time":
            return {"serverTime": t["now"] * 1000 + 50}, 200.0
        if path == "/api/v3/depth":
            k = t["now"] - 1000
            return {"bids": [[str(100 + 0.01 * k), "2"], [str(99.9), "5"]], "asks": [[str(100.02 + 0.01 * k), "1"], ["100.5", "5"]]}, 210.0
        return [{"T": int((1000 + i * 0.5) * 1000), "p": str(100.01 + 0.005 * i), "q": "0.1", "m": i % 3 == 0} for i in range(24)], 220.0
    r = M.measure("BTCUSDT", seconds=12, get=get, clock=clock, sleep=sleep)
    assert r["status"] == "OK" and r["latency_ms"]["median"] >= 200 and r["book"]["spread"] > 0
    assert r["feasibility"]["hft_viable"] is False and r["trades"]["trades"] == 24


# --------------------------------------------------------------------------- catalog
def test_catalog_has_50_per_category_and_every_file_exists():
    from cryptoscope.research.catalog import catalog, markdown
    cats = catalog()
    assert set(cats) == {"Algorithms", "Strategies", "Formulas", "HFT techniques & requirements", "Quant analytics"}
    for name, rows in cats.items():
        assert len(rows) >= 50, name
        for e in rows:
            assert e["status"] in {"existing", "added", "no"} and e["where"], e
            for path in re.findall(r"(?:cryptoscope|core)/[\w/-]+(?:\.py|\.js)?", e["where"]):
                assert (ROOT / path).exists(), (name, e["name"], path)
    assert "| Strategies |" in markdown()
