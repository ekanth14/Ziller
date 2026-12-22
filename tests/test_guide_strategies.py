"""Quant-guide additions to the Strategy Lab: SMC, multi-timeframe confluence, anchored VWAP, Hurst / OU gate."""
import math
import random
import time

from cryptoscope.desk import strategy_lab as L
from cryptoscope.desk.mtf import htf_uptrend
from cryptoscope.desk.smc import anchored_vwap, structure, swings

NEW = ["smc_fvg_discount", "smc_ob_retest", "smc_choch", "avwap_reclaim", "mtf_supertrend", "mtf_ema_cross",
       "mtf_smc_fvg", "zscore_revert_hurst", "bollinger_hurst", "supertrend_hurst"]


def walk(n=900, step=3600, seed=3, t0=1_788_998_400):          # t0 is a UTC midnight (and a 4h boundary)
    rnd, p, out = random.Random(seed), 100.0, []
    for i in range(n):
        drift = 0.002 * math.sin(i / 60)                         # alternating trends so every rule trades
        o = p
        p *= math.exp(drift + rnd.gauss(0, 0.012))
        hi, lo = max(o, p) * (1 + abs(rnd.gauss(0, 0.004))), min(o, p) * (1 - abs(rnd.gauss(0, 0.004)))
        out.append({"open_time": float(t0 + i * step), "open": o, "high": hi, "low": lo, "close": p,
                    "volume": 100 + rnd.random() * 50})
    return out


def bar(t, o, h, low, cl, v=1.0):
    return {"open_time": float(t), "open": o, "high": h, "low": low, "close": cl, "volume": v}


def test_new_strategies_are_registered_causal_and_trade():
    c = walk()
    for key in NEW:
        assert key in L.STRATEGIES, key
        fn = L.STRATEGIES[key][2]
        full = fn(c)
        assert len(full) == len(c) and set(full) <= {0, 1}, key
        assert full[:500] == fn(c[:500]), f"{key} uses future bars"
    traded = [k for k in NEW if sum(1 for i in range(1, len(c)) if L.STRATEGIES[k][2](c)[i] > L.STRATEGIES[k][2](c)[i - 1])]
    assert len(traded) >= 8, traded
    assert len(L.STRATEGIES) == 91   # + 8 research strategies, + 2 SMC liquidity (tests/test_repo_features_3.py)


def test_new_strategies_are_fast_enough_for_the_daily_search():
    c = walk(1000)
    L._MEMO.clear()
    t = time.time()
    for key in NEW:
        L.STRATEGIES[key][2](c)
    assert time.time() - t < 6.0


def test_swings_are_confirmed_k_bars_later():
    highs = [1, 2, 3, 9, 3, 2, 1, 2, 3]
    c = [bar(i, h - 0.5, h, h - 1, h - 0.5) for i, h in enumerate(highs)]
    sw = [s for s in swings(c, 3) if s["kind"] == "high"]
    assert sw == [{"kind": "high", "at": 3, "confirmed": 6, "price": 9}]
    assert not [s for s in swings(c[:6], 3) if s["kind"] == "high"]        # not known before bar 6


def test_bos_choch_fvg_and_order_block_on_a_hand_built_leg():
    # down leg to a swing low at bar 6, a lower high at bar 3, then a bullish impulse with a gap that breaks it
    rows = [(9.0, 9.3, 8.9, 9.2), (9.2, 9.5, 9.1, 9.4), (9.4, 9.7, 9.3, 9.6), (9.6, 9.9, 9.4, 9.5),  # 0-3, high 9.9 @3
            (9.0, 9.1, 8.3, 8.5), (8.5, 8.6, 7.9, 8.0), (8.0, 8.1, 7.0, 7.2),                         # 4-6, low 7.0 @6
            (7.2, 7.8, 7.1, 7.6), (7.6, 7.9, 7.3, 7.4), (7.4, 7.6, 7.2, 7.3),                         # 7-9
            (7.3, 8.6, 7.25, 8.5), (8.5, 9.6, 8.4, 9.5), (9.5, 10.4, 9.0, 10.3)]                     # 10-12 impulse
    c = [bar(i * 3600, *r) for i, r in enumerate(rows)]
    st = structure(c, 3)
    assert st[9]["swing_low"] == 7.0 and st[9]["swing_high"] == 9.9
    assert st[12]["event"] == "choch_up" and st[12]["trend"] == "bull"          # first break up = change of character
    assert (7.6, 8.4, 11) in st[12]["fvgs"]                                      # low[11]=8.4 > high[9]=7.6
    assert st[12]["ob"] == (7.2, 7.6, 9)                                         # last down candle before the impulse
    assert st[11]["event"] is None and st[11]["trend"] is None                   # nothing known before the break


def test_anchored_vwap_starts_at_the_confirmed_swing_low_only():
    c = walk(300)
    av = anchored_vwap(c, 3)
    first_low = min(s["confirmed"] for s in swings(c, 3) if s["kind"] == "low")
    assert all(v is None for v in av[:first_low]) and av[first_low] is not None
    assert av[:200] == anchored_vwap(c[:200], 3)


def test_htf_trend_uses_only_closed_higher_timeframe_bars():
    c = walk(600)                              # 1h bars from a 4h boundary -> 4h buckets
    up = htf_uptrend(c, n=10)
    for i in range(len(c)):
        if (c[i]["open_time"] + 3600) % 14400 != 0 and i > 0:
            assert up[i] == up[i - 1]          # only the bar that closes a 4h bucket can change it
    assert up[:300] == htf_uptrend(c[:300], n=10)
    assert {True, False} <= set(up)


def test_hurst_and_ou_half_life_separate_trend_from_reversion():
    """Persistent returns (AR 0.6 on returns), a mean-reverting price (AR 0.7, half-life ~1.9 bars) and a random walk.
    The 100-bar estimate is biased low, so the reversion gate (H < 0.35, half-life <= 20) must reject random walks."""
    def b(t, p):
        return bar(t, p, p, p, p)
    persistent = reverting = noise = 0
    for seed in range(8):
        rnd, lp, r, x, w = random.Random(seed), 0.0, 0.0, 0.0, 0.0
        tr, rv, rw = [], [], []
        for i in range(400):
            r = 0.6 * r + rnd.gauss(0, 0.01)
            lp += r
            x = 0.7 * x + rnd.gauss(0, 0.01)
            w += rnd.gauss(0, 0.01)
            tr.append(b(i * 3600, 100 * math.exp(lp)))
            rv.append(b(i * 3600, 100 * math.exp(x)))
            rw.append(b(i * 3600, 100 * math.exp(w)))
        persistent += L._hurst_ok(tr, "trend")[-1]
        reverting += L._hurst_ok(rv, "revert")[-1]
        noise += L._hurst_ok(rw, "revert")[-1] + L._hurst_ok(rw, "trend")[-1]
        h_r, hl_r = L.hurst_ou(rv)[-1]
        assert h_r < 0.35 and 0.5 < hl_r < 6
    # measured over 40 random walks x 1,400 bars: the reversion gate is open ~19% of bars, the trend gate ~15%;
    # the gates only filter entries, the verdict ladder's random-placement null judges what is left
    assert reverting == 8 and persistent >= 6 and noise <= 4


def test_gate_takes_fresh_entries_only_and_exits_with_the_gate():
    base = [0, 1, 1, 1, 0, 1, 1, 1]
    ok = [True, False, True, True, True, True, False, True]
    assert L._gate_entries(base, ok) == [0, 0, 0, 0, 0, 1, 0, 0]
