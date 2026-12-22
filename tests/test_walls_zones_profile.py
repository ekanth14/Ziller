import math
import random

import pytest

from cryptoscope.derivatives.walls import WallTracker
from cryptoscope.desk import profile as P
from cryptoscope.desk import zones as Z


# ------------------------------------------------------------------ walls
def _book(t, wall=None, price=99.5):
    w = WallTracker(min_usd=10_000)
    bids, asks = [(100 - 0.01 * i, 5.0) for i in range(1, 90)], [(100 + 0.01 * i, 5.0) for i in range(1, 90)]
    w.update(t, bids, asks)
    if wall:
        w.update(t, [(price, wall)], [])
    return w


def _come_near(w, ts, p):
    """The best bid walks down to `p`."""
    w.update(ts, [(100 - 0.01 * i, 0) for i in range(1, 90) if 100 - 0.01 * i > p + 0.001],
             [(100 + 0.01 * i, 0) for i in range(1, 90)] + [(p + 0.05 + 0.01 * i, 5.0) for i in range(90)])


def _go_back(w, ts, p):
    w.update(ts, [(100 - 0.01 * i, 5.0) for i in range(1, 90)],
             [(p + 0.05 + 0.01 * i, 0) for i in range(90)] + [(100 + 0.01 * i, 5.0) for i in range(1, 90)])


def test_a_wall_withdrawn_far_from_the_price_is_routine():
    w = _book(0, 500)
    w.update(5, [(99.5, 0)], [])
    r = w.report(6)
    assert [x["result"] for x in r["ended"]] == ["MOVED"] and r["sides"]["bid"]["tested"] == 0
    assert "too few to judge" in r["reading"]


def test_close_is_not_reached():
    w = _book(0, 500)
    w.update(4, [(100 - 0.01 * i, 0) for i in range(1, 49)], [])      # best bid 99.51, one step above the wall
    w.update(5, [(99.5, 0)], [])
    assert [x["result"] for x in w.report(6)["ended"]] == ["MOVED"]


def test_a_wall_withdrawn_when_the_price_arrives_is_pulled():
    w = _book(0, 500)
    _come_near(w, 4, 99.5)
    w.update(5, [(99.5, 0)], [])
    assert [x["result"] for x in w.report(6)["ended"]] == ["PULLED"]


def test_a_wall_eaten_by_trades_is_filled():
    w = _book(0, 500)
    w.trade(3, 99.5, 480, sell=True)
    w.trade(3, 99.5, 900, sell=False)                      # a buy cannot consume a bid
    w.update(5, [(99.5, 20)], [])
    e = w.report(6)["ended"][0]
    assert e["result"] == "FILLED" and e["traded_share"] == pytest.approx(0.96)


def test_hidden_size_and_flicker():
    w = _book(0, 500)
    w.trade(3, 99.5, 800, sell=True)
    assert w.report(6)["standing"][0]["result"] == "REFILLED"
    f = _book(0, 500)
    f.update(0.4, [(99.5, 0)], [])                         # gone in under a second: noise
    assert f.report(6)["ended"] == []


def test_only_a_repeated_pattern_is_called_out():
    w = _book(0)
    for n in range(6):
        p = round(99.5 - 0.01 * n, 2)
        w.update(10 * n, [(p, 500)], [])
        _come_near(w, 10 * n + 4, p)
        w.update(10 * n + 5, [(p, 0)], [])
        _go_back(w, 10 * n + 6, p)
        assert ("do not trust the visible support" in w.report(10 * n + 7)["reading"]) == (n >= 4)


# ------------------------------------------------------------------ zones
def _walk(n, seed):
    rnd, p, out = random.Random(seed), 100.0, []
    for i in range(n):
        o, path = p, [p]
        for _ in range(12):
            path.append(path[-1] * math.exp(rnd.gauss(0, 0.0015)))
        p = path[-1]
        out.append({"open_time": i * 900, "open": o, "high": max(path), "low": min(path), "close": p, "volume": 100.0})
    return out


def test_zones_never_repaint():
    c = _walk(500, 3)
    strip = lambda zs, end: [(z["side"], z["origin"], z["made_at"], z["low"], z["high"],  # noqa: E731
                              [e for e in z["log"] if e[0] < end]) for z in zs if z["made_at"] < end]
    whole = strip(Z.zones(c), 350)
    assert whole and strip(Z.zones(c[:350]), 350) == whole


def test_states_only_move_forward_and_broken_zones_are_kept():
    order = {"CANDIDATE": 0, "ACTIVE": 1, "MITIGATED": 2, "BREAKER": 3, "ARCHIVED": 4, "REJECTED": 9}
    zs = [z for s in range(4) for z in Z.zones(_walk(600, s))]
    for z in zs:
        rank = [order[s] for _i, s in z["log"]]
        assert rank == sorted(rank) and z["state"] == z["log"][-1][1]
    assert {z["state"] for z in zs} >= {"BREAKER", "ARCHIVED", "REJECTED"} and {z["side"] for z in zs} == {"bull", "bear"}


def test_random_prices_give_zones_no_credit():
    # measured over 160 series: mean z -0.02, spread 1.00. Two in twelve beyond 2 is ordinary luck, so test the average
    z = [g["z"] for g in (Z.scorecard(c, Z.zones(c)) for c in (_walk(900, s) for s in range(40))) if g["held"] is not None]
    assert len(z) >= 30 and abs(sum(z) / len(z)) < 0.5 and not any(abs(x) >= 3.5 for x in z)


# ------------------------------------------------------------------ profile
def test_poc_value_area_and_naked_poc():
    day = lambda d, p: [{"open_time": d * 86400 + i * 300, "open": p, "high": p + (3 if i == 50 else 1),  # noqa: E731
                         "low": p - 1, "close": p, "volume": 10.0} for i in range(288)]
    r = P.build(day(0, 100) + day(1, 110) + day(2, 110.2))
    assert [round(d["poc"]) in (99, 100, 101) for d in r["days"]][0] and r["days"][0]["complete"] and r["days"][2]["today"]
    assert [n["day"] for n in r["naked"]] == [0]
    v = r["days"][0]
    assert v["val"] <= v["poc"] <= v["vah"] < v["high"] and v["singles"] and not v["poor_high"] and v["poor_low"]
    assert sum(x[1] for x in v["levels"]) == pytest.approx(2880)
