import pytest

from cryptoscope.derivatives import funding as F
from cryptoscope.derivatives import venues as V


def _row(venue, rate, hours, mark=100.0, vol=5e7, oi=5e7, base="ABC"):
    return V.row(venue, base + "USDT", base, rate, hours, mark, 1_800_000_000_000, oi, vol)


def test_the_same_displayed_rate_is_ranked_by_its_interval():
    # 0.01% shown everywhere: 10.95% a year at 8 h, 21.9% at 4 h, 87.6% at 1 h
    aprs = [_row("binance", 0.0001, h)["apr"] for h in (8, 4, 1)]
    assert aprs == pytest.approx([0.1095, 0.219, 0.876])
    p = F.best_pair([_row("binance", 0.0001, 8), _row("hyperliquid", 0.0001, 1)])
    assert (p["long"]["venue"], p["short"]["venue"]) == ("binance", "hyperliquid")
    # a higher displayed 8 h rate can still be the CHEAPER leg
    p = F.best_pair([_row("binance", 0.0004, 8), _row("hyperliquid", 0.0001, 1)])
    assert p["long"]["venue"] == "binance" and p["net_hourly"] == pytest.approx(0.0001 - 0.00005)


def test_contract_multipliers():
    assert V.split_multiplier("1000PEPE") == ("PEPE", 1000) and V.split_multiplier("kPEPE") == ("PEPE", 1000)
    assert V.split_multiplier("SHIB1000") == ("SHIB", 1000) and V.split_multiplier("1000000MOG") == ("MOG", 1e6)
    assert V.split_multiplier("ETH") == ("ETH", 1) and V.split_multiplier("1INCH") == ("1INCH", 1)
    assert V.row("bybit", "1000PEPEUSDT", "1000PEPE", 0.0001, 8, 0.012)["mark"] == pytest.approx(0.000012)


def test_a_reused_ticker_with_another_price_is_dropped():
    g = V.by_coin([_row("binance", 0, 8, 100), _row("bybit", 0, 8, 100.5), _row("okx", 0, 8, 3.0)])
    assert [r["venue"] for r in g["ABC"]] == ["binance", "bybit"]
    assert "ABC" not in V.by_coin([_row("binance", 0, 8, 100), _row("okx", 0, 8, 3.0)])


def test_walk_and_round_trip_cost():
    assert F.walk([(100, 1), (110, 10)], 210) == (pytest.approx(105.0), 1.0)
    assert F.walk([(100, 1)], 400)[1] == pytest.approx(0.25)
    p = F.best_pair([_row("binance", 0.0, 8), _row("bybit", 0.0008, 8)])
    tight = {"bids": [(99.99, 1e6)], "asks": [(100.01, 1e6)]}
    c = F.cost_with_books(p, 1000, tight, tight)
    assert c["cost"] == pytest.approx(2 * (0.0005 + 0.00055) + 4 * 0.0001, rel=1e-3)
    assert c["breakeven_h"] == pytest.approx(c["cost"] / 0.0001)
    # the long leg 1% dearer than the short one is a cost; 1% cheaper is not income
    dear = {"bids": [(100.99, 1e6)], "asks": [(101.01, 1e6)]}
    assert F.cost_with_books(p, 1000, dear, tight)["cost"] == pytest.approx(c["cost"] + 0.00995, rel=1e-2)
    assert F.cost_with_books(p, 1000, tight, dear)["cost"] == pytest.approx(c["cost"], rel=1e-2)


def test_liquidation_at_five_times_leverage():
    m = F.liquidation_moves(5)
    assert m["short"] == pytest.approx(0.194, abs=0.001) and m["long"] == pytest.approx(-0.196, abs=0.001)


def test_history_compares_hours_not_settlements():
    now = 1_800_000_000 // 28800 * 28800
    p = F.best_pair([_row("binance", 0.0008, 8), _row("hyperliquid", 0.0002, 1)])
    long_hist = [(now - 28800 * k, 0.0008) for k in range(11, -1, -1)]          # 0.0001 per hour
    short_hist = [(now - 3600 * k, 0.0002) for k in range(90, -1, -1)]
    h = F.held_up(p, long_hist, short_hist, now)
    assert h["hours"] == 72 and h["share_positive"] == 1.0 and h["settled_hourly"] == pytest.approx(0.0001)
    flip = [(t, 0.0002 if i % 2 else -0.0002) for i, (t, _r) in enumerate(short_hist)]
    assert F.held_up(p, long_hist, flip, now)["share_positive"] == pytest.approx(0.5, abs=0.02)


def test_a_spike_and_a_delisting_are_called_out():
    p = F.best_pair([_row("binance", 0.0, 8), _row("bybit", 0.004, 8, vol=3e6, oi=5e4)])
    p.update(filled=0.4, history={"hours": 72, "share_positive": 0.9, "settled_hourly": 0.00001})
    w = " | ".join(F.warnings(p, 1000, 5, 0, lambda s: [{"scope": "spot", "date": "2026-12-30"}]))
    for text in ("1% of bybit's open interest", "thin volume on bybit", "only hold 40%", "spike", "liquidates", "delisting"):
        assert text in w


def test_one_dead_exchange_does_not_break_the_board():
    def get(url, body=None):
        if "bybit" in url:
            raise OSError("blocked")
        if "hyperliquid" in url:
            return [{"universe": [{"name": "ETH"}, {"name": "OLD", "isDelisted": True}]},
                    [{"funding": "0.00001", "markPx": "1500", "openInterest": "10", "dayNtlVlm": "1e9"}, {}]]
        raise OSError("down")
    rows, errors = V.fetch_all(get)
    assert [r["base"] for r in rows] == ["ETH"] and set(errors) == {"binance", "bybit", "okx", "bitget"}


def test_the_snapshot_is_downloaded_once_for_everybody():
    clock, calls = [0.0], []

    def fetch():
        calls.append(1)
        return [_row("binance", 0.0001, 8)], {"okx": "down"}
    s = V.Snapshot(fetch, ttl=45, clock=lambda: clock[0])
    assert s.coin("ABC")[0]["venue"] == "binance" and s.coin("NOPE") == [] and s.get()[1] == {"okx": "down"}
    assert len(calls) == 1
    clock[0] = 46
    s.get()
    assert len(calls) == 2


def test_the_shortlist_keeps_liquid_coins_next_to_the_spikes():
    pairs = [{"n": i, "long": {"volume_usd": i}, "short": {"volume_usd": i}} for i in range(30)]
    assert [p["n"] for p in F.shortlist(pairs, 6)] == [0, 1, 2, 3, 29, 28]
    assert len(F.shortlist(pairs[:2], 6)) == 2


def test_a_contract_with_a_chinese_name_gets_a_valid_address(monkeypatch):
    seen = []

    class Reply:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b"{}"
    monkeypatch.setattr(V.urllib.request, "urlopen", lambda req, timeout: seen.append(req.full_url) or Reply())
    V.http("https://fapi.binance.com/fapi/v1/depth?symbol=\u9f99\u867eUSDT&limit=100")
    assert seen[0].isascii() and "%E9%BE%99" in seen[0] and "&limit=100" in seen[0]
