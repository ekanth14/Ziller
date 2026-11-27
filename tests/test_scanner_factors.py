"""Liu-Tsyvinski-Wu momentum and size ranks: shown as columns, weight 0 in the live score."""
import math

from cryptoscope.desk import scanner as sc_mod
from cryptoscope.desk.scanner import FACTOR_WEIGHTS, MarketScanner, _rank, _z


def _ticker(sym, vol):
    return {"symbol": sym, "lastPrice": "10", "priceChangePercent": "1", "quoteVolume": str(vol),
            "highPrice": "10.5", "lowPrice": "9.5", "count": 1000}


def _klines(drift, n=90):
    out, p = [], 100.0
    for i in range(n):
        o = p
        p *= math.exp(drift + 0.03 * math.sin(i * 1.7))
        out.append({"open_time": i * 86400, "open": o, "high": max(o, p) * 1.01, "low": min(o, p) * 0.99,
                    "close": p, "volume": 1000.0})
    return out


COINS = {"AAAUSDT": (0.010, 400e6), "BBBUSDT": (0.006, 90e6), "CCCUSDT": (0.002, 30e6), "DDDUSDT": (-0.004, 15e6)}


def _scan(market_caps=None):
    tickers = [_ticker(s, v) for s, (_d, v) in COINS.items()]
    return MarketScanner(book_fetcher=None, tickers_fetcher=lambda: tickers, live_symbols=lambda: set(COINS),
                         klines_fetcher=lambda s, i, n: _klines(COINS[s][0], n), market_caps=market_caps).scan("PAPER")


def test_size_rank_uses_market_cap_when_available():
    caps = {"AAA": 1e8, "BBB": 5e9, "CCC": 2e10, "DDD": 3e9}       # opposite of the volume order for AAA/CCC
    r = _scan(lambda: caps)
    by = {x["symbol"]: x for x in r["ranked"]}
    assert r["params"]["size_source"] == "market_cap"
    assert by["AAAUSDT"]["size_rank"] == 1.0 and by["CCCUSDT"]["size_rank"] == 0.0   # smallest cap ranks highest
    assert by["BBBUSDT"]["market_cap"] == 5e9


def test_size_falls_back_to_volume_when_caps_are_missing_or_fail():
    r = _scan(lambda: {"AAA": 1e8})                                   # 1 of 4 coins has a cap: too few
    assert r["params"]["size_source"] == "quote_volume"
    assert {x["symbol"]: x["size_rank"] for x in r["ranked"]}["DDDUSDT"] == 1.0

    def broken():
        raise TimeoutError
    assert _scan(broken)["params"]["size_source"] == "quote_volume"
    r = _scan(lambda: {"AAA": 1e8, "BBB": 5e9, "CCC": 2e10})         # 3 of 4: DDD has no cap -> no size rank
    assert {x["symbol"]: x["size_rank"] for x in r["ranked"]}["DDDUSDT"] is None


def test_fetch_market_caps_keeps_largest_duplicate_and_last_good_map(monkeypatch):
    calls = []

    def fake_get(url, timeout=10):
        calls.append(url)
        if "page=1" in url:
            return [{"symbol": "abc", "market_cap": 9e9}, {"symbol": "abc", "market_cap": 1e6}, {"symbol": "x", "market_cap": None}]
        return [{"symbol": "def", "market_cap": 2e9}]
    monkeypatch.setattr(sc_mod, "_get", fake_get)
    monkeypatch.setitem(sc_mod._caps_cache, "at", 0.0)
    monkeypatch.setitem(sc_mod._caps_cache, "caps", {})
    assert sc_mod.fetch_market_caps() == {"ABC": 9e9, "DEF": 2e9}
    assert sc_mod.fetch_market_caps() == {"ABC": 9e9, "DEF": 2e9} and len(calls) == 2   # cached
    monkeypatch.setitem(sc_mod._caps_cache, "at", 0.0)
    monkeypatch.setattr(sc_mod, "_get", lambda url, timeout=10: (_ for _ in ()).throw(TimeoutError()))
    assert sc_mod.fetch_market_caps() == {"ABC": 9e9, "DEF": 2e9}                       # outage keeps last good map


def test_rank_is_percentile_with_ties():
    assert _rank([3.0, 1.0, 2.0]) == [1.0, 0.0, 0.5]
    assert _rank([1.0, 1.0, 2.0]) == [0.25, 0.25, 1.0]
    assert _rank([5.0]) == [0.5]


def test_factor_ranks_are_columns_and_do_not_change_the_score():
    assert FACTOR_WEIGHTS == {"ltw_momentum": 0.0, "ltw_size": 0.0}
    r = _scan()
    by = {x["symbol"]: x for x in r["ranked"]}
    assert by["AAAUSDT"]["mom_rank"] == 1.0 and by["DDDUSDT"]["mom_rank"] == 0.0     # strongest 3-week return
    assert by["DDDUSDT"]["size_rank"] == 1.0 and by["AAAUSDT"]["size_rank"] == 0.0   # smallest coin ranks highest
    assert r["params"]["factor_weights"] == FACTOR_WEIGHTS
    scored = r["ranked"]
    zm = _z([x["factors"]["momentum"] for x in scored])
    z7 = _z([x["factors"]["r7"] for x in scored])
    zv = _z([math.log(x["quote_volume"]) for x in scored])
    za = _z([x["factors"]["atr_pct"] for x in scored])
    for x, a, b, c, d in zip(scored, zm, z7, zv, za):
        assert x["score"] == round(0.45 * a + 0.25 * b + 0.20 * c - 0.10 * d, 4)


def test_nonzero_weight_would_move_the_score(monkeypatch):
    base = {x["symbol"]: x["score"] for x in _scan()["ranked"]}
    monkeypatch.setitem(sc_mod.FACTOR_WEIGHTS, "ltw_size", 0.5)
    moved = {x["symbol"]: x["score"] for x in _scan()["ranked"]}
    assert moved["DDDUSDT"] > base["DDDUSDT"] and moved["AAAUSDT"] < base["AAAUSDT"]
