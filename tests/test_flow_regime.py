import math
import random

import pytest

from cryptoscope.derivatives import liquidity as L
from cryptoscope.derivatives import regime as R


@pytest.mark.parametrize("signs,name", [
    ((1, 1, 1, 1), "SPOT_LED_UP"), ((1, 1, 0, 1), "LEVERAGE_LED_UP"), ((1, 1, -1, 1), "LEVERAGE_LED_UP"),
    ((1, -1, 0, 1), "SHORT_COVERING"), ((-1, 1, 0, -1), "LEVERAGE_LED_DOWN"), ((-1, -1, 0, -1), "LONG_UNWIND"),
    ((-1, 1, -1, -1), "SPOT_LED_DOWN"), ((0, 0, 1, 1), "ABSORBED_BUYING"), ((0, 0, -1, 0), "ABSORBED_SELLING"),
    ((0, 1, 1, -1), "BUILDING"), ((0, 0, 0, 0), "QUIET"), ((1, 0, 0, 0), "MIXED_UP"), ((-1, 0, 1, 0), "MIXED_DOWN")])
def test_every_combination_has_the_right_name(signs, name):
    assert R.classify(*signs) == name


def test_all_81_combinations_are_covered():
    r = (-1, 0, 1)
    assert {R.classify(a, b, c, d) for a in r for b in r for c in r for d in r} == set(R.REGIMES)


def _noise(n=400, seed=1):
    rnd = random.Random(seed)
    p, oi, out = 100.0, 1e6, []
    for i in range(n):
        o = p
        p *= math.exp(rnd.gauss(0, 0.002))
        oi *= math.exp(rnd.gauss(0, 0.001))
        out.append({"t": i * 900.0, "open": o, "high": max(o, p) * 1.0005, "low": min(o, p) * 0.9995, "close": p, "oi": oi,
                    "spot": rnd.gauss(0, 1e5), "perp": rnd.gauss(0, 1e6)})
    return out


def test_leverage_without_spot_is_recognised():
    bars = _noise()
    for i, b in enumerate(bars[-12:]):
        k = 1 + 0.004 * (i + 1)
        b.update(close=bars[-13]["close"] * k, oi=bars[-13]["oi"] * k, perp=5e6, spot=0.0)
    a = R.analyse(bars)
    assert a["regime"] == "LEVERAGE_LED_UP" and a["signs"] == {"price": 1, "oi": 1, "spot": 0, "perp": 1}
    for b in bars[-12:]:
        b["spot"] = 5e5
    assert R.analyse(bars)["regime"] == "SPOT_LED_UP"


def test_past_readings_do_not_change_when_new_bars_arrive():
    bars = _noise(500)
    early, late = R.analyse(bars[:400])["series"]["regime"], R.analyse(bars)["series"]["regime"]
    assert early == late[:400]
    a, b = L.standing(bars[:400]), L.standing(bars)
    assert a == b[:400]


def test_random_prices_show_no_edge():
    found = sum(o["edge"] for s in range(12) for o in R.analyse(_noise(500, s))["history"])
    assert found <= 1


def test_oi_concentration():
    c = R.concentration([{"venue": v, "oi_usd": x} for v, x in (("a", 80.0), ("b", 10.0), ("c", 10.0), ("d", None))])
    assert c["hhi"] == pytest.approx(0.66) and c["venues"] == 3 and "a holds 80%" in c["note"]
    assert R.concentration([{"venue": "a", "oi_usd": 5.0}]) is None


def test_okx_spot_is_coins_and_futures_are_dollars_in_pages():
    urls = []

    def get(url):
        urls.append(url)
        if "SPOT" in url:
            return {"data": [["900000", "1", "3"], ["1200000", "1", "1"]]}
        n = 100 if "end=" not in url else 20
        return {"data": [[str((1000 - len(urls) * 100 - i) * 300_000), "10", "15"] for i in range(n)]}
    assert R._okx("ETH", "SPOT", "5m", {900.0: 1500.0}, get) == {900.0: 3000.0}
    perp = R._okx("ETH", "CONTRACTS", "5m", {}, get, pause=lambda s: None)
    assert len(perp) == 120 and set(perp.values()) == {5.0} and len(urls) == 3
    assert "unit=2" in urls[1] and "end=" in urls[2]


def _flat(n, oi):
    return [{"t": i, "high": 100.1, "low": 99.9, "close": 100.0, "oi": oi(i)} for i in range(n)]


def test_new_positions_sit_at_their_liquidation_prices_until_swept():
    bars = _flat(3, lambda i: 1000.0 + 100 * (i >= 1))
    s = L.standing(bars)[-1]
    assert sum(s["long"].values()) == pytest.approx(100 * 100, rel=0.01) == sum(s["short"].values())
    prices = sorted(L._price(k) for k in s["long"])
    assert prices[0] == pytest.approx(90.45, rel=0.003) and prices[-1] == pytest.approx(99.5, rel=0.003)
    bars.append({"t": 3, "high": 100.0, "low": 96.0, "close": 97.0, "oi": 1100.0})
    left = L.standing(bars)[-1]["long"]
    assert {round(L._price(k)) for k in left} == {90}             # 25x, 50x and 100x longs are gone
    bars.append({"t": 4, "high": 97.1, "low": 96.9, "close": 97.0, "oi": 550.0})
    assert sum(L.standing(bars)[-1]["long"].values()) == pytest.approx(sum(left.values()) / 2)


def test_the_magnet_claim_is_tested_not_assumed():
    r = [L.magnet_test(b, L.standing(b)) for b in (_noise(500, s) for s in range(8))]
    assert sum(abs(x["z"]) >= 2 for x in r if "z" in x) <= 2
    m = L.build_map(_noise(500))
    assert m["above"][0]["distance"] > 0 > m["below"][0]["distance"] and len(m["cells"]) < 12000
