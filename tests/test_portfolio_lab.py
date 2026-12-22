"""Portfolio Lab: alignment, rebalancing arithmetic, fees, trend switch and input validation."""
import math

import pytest

from cryptoscope.desk.portfolio_lab import align, parse_assets, run_portfolio_lab, simulate

DAY = 86400
T0 = 1_767_225_600  # 2026-01-01 00:00 UTC


def _series(prices, start=T0):
    return [{"open_time": start + i * DAY, "close": p} for i, p in enumerate(prices)]


def test_align_keeps_only_shared_dates():
    a = _series([1, 2, 3, 4])
    b = _series([10, 20, 30], start=T0 + DAY)
    d = align({"A": a, "B": b})
    assert d["times"] == [T0 + DAY, T0 + 2 * DAY, T0 + 3 * DAY]
    assert d["closes"] == {"A": [2, 3, 4], "B": [10, 20, 30]}


def test_rebalancing_harvests_a_mean_reverting_pair_and_pays_fees():
    # A alternates x2 / x0.5, B is flat: an untouched mix ends where it started, a rebalanced one grows.
    n = 61                                             # ends on a x1 day, so holding gains nothing
    a = [100 * (2 if i % 2 else 1) for i in range(n)]
    data = align({"A": _series(a), "B": _series([100] * n)})
    hold = simulate(data["times"], data["closes"], "hold_mix", "never", 0.0, 0.0)
    band = simulate(data["times"], data["closes"], "equal", "band", 0.0, 0.0)
    assert hold["total_return"] == pytest.approx(0.0, abs=1e-12)
    assert band["total_return"] > 0.5 and band["rebalances"] > 20
    paid = simulate(data["times"], data["closes"], "equal", "band", 0.0, 10.0)
    assert paid["total_return"] < band["total_return"] and paid["fees_paid"] > 0


def test_cash_sleeve_and_buy_and_hold_math():
    n = 10
    data = align({"BTC": _series([100 * 1.1 ** i for i in range(n)])})
    r = simulate(data["times"], data["closes"], "equal", "never", 0.5, 0.0)
    assert r["total_return"] == pytest.approx(0.5 * (1.1 ** 9 - 1), rel=1e-9)   # half in cash earns nothing
    assert r["final_weights"]["CASH"] > 0
    btc = simulate(data["times"], data["closes"], "btc_only", "monthly", 0.5, 10.0)
    assert btc["total_return"] == pytest.approx(1.1 ** 9 * 0.999 - 1, rel=1e-9)   # one buy, one fee


def test_trend_mix_moves_a_falling_asset_to_cash():
    n = 200
    up = [100 * math.exp(0.01 * i) for i in range(n)]
    down = [100 * math.exp(-0.01 * i) for i in range(n)]
    data = align({"UP": _series(up), "DOWN": _series(down)})
    r = simulate(data["times"], data["closes"], "trend", "monthly", 0.0, 10.0)
    assert r["final_weights"]["DOWN"] == 0.0 and r["final_weights"]["CASH"] > 0.4   # its share waits in cash
    eq = simulate(data["times"], data["closes"], "equal", "monthly", 0.0, 10.0)
    assert r["max_drawdown"] > eq["max_drawdown"] - 1e-12 or r["total_return"] > eq["total_return"]


def test_run_lab_reports_every_mix_and_validates_inputs():
    n = 200
    c = {"BTC": _series([100 * (1 + 0.1 * math.sin(i / 9)) for i in range(n)]),
         "ETH": _series([50 * (1 + 0.2 * math.sin(i / 7)) for i in range(n)])}
    r = run_portfolio_lab(c, "monthly", 0.1, 10)
    assert r["status"] == "OK" and r["days"] == n
    assert [x["mix"] for x in r["results"]] == ["equal", "inverse_vol", "hrp", "erc", "vol_target", "trend", "hold_mix",
                                            "btc_only"]
    for x in r["results"]:
        assert x["max_drawdown"] <= 0 and len(x["curve"]) == len(r["times"])
    assert run_portfolio_lab({"BTC": _series([1.0] * 50)})["status"] == "INSUFFICIENT_DATA"
    with pytest.raises(ValueError):
        run_portfolio_lab(c, "daily")
    with pytest.raises(ValueError):
        run_portfolio_lab(c, cash=0.99)


def test_parse_assets():
    assert parse_assets("btc, ethusdt,BTC,usdt") == ["BTC", "ETH"]
    assert parse_assets(None) == ["BTC", "ETH"]
    for bad in ["BTC;ETH", "A,B", "A1,B2,C3,D4,E5,F6,G7,H8,I9"]:
        with pytest.raises(ValueError):
            parse_assets(bad)
