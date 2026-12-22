"""Feature 5: 1-minute replay of bars where a bracket touched both stop and target."""
import pytest

from cryptoscope.desk import intrabar as IB


def test_first_touch_order():
    m = lambda lo, hi: {"low": lo, "high": hi}  # noqa: E731
    assert IB.first_touch([m(99.5, 100.5), m(99.6, 101.2), m(98.0, 100.0)], 99.0, 101.0) == "TARGET"
    assert IB.first_touch([m(98.9, 100.5), m(99.6, 101.2)], 99.0, 101.0) == "STOP"
    assert IB.first_touch([m(98.0, 102.0)], 99.0, 101.0) == "STOP"           # both in one minute: still a stop
    assert IB.first_touch([m(99.5, 100.5)], 99.0, 101.0) is None


def test_ambiguous_bar_is_rescored_from_minutes(monkeypatch):
    from cryptoscope.desk import strategy_lab as L
    n = 80
    c = [{"open_time": 1e9 + 3600 * i, "open": 100.0, "high": 100.3, "low": 99.7, "close": 100.0, "volume": 1} for i in range(n)]
    c[40]["high"], c[40]["low"] = 110.0, 90.0                                # one bar touches both barriers
    entry_at = {41}

    def strat(cs):
        return [1 if i in (39, 40, 41) else 0 for i in range(len(cs))]      # 0 -> 1 on bar 39: entry at bar 40's open
    monkeypatch.setitem(L.STRATEGIES, "planted", ("Planted", "test", strat))

    def fetch(symbol, interval, start, end):                               # inside that hour the price rose first
        return [{"open_time": start + 60 * k, "open": 100, "high": 100 + k, "low": 100 - (k - 30 if k > 30 else 0) * 0.5,
                 "close": 100, "volume": 1} for k in range(60)]
    r = IB.run_intrabar(c, "XUSDT", "planted", "1h", fetch=fetch)
    assert r["ambiguous"] == 1 and r["target_first"] == 1
    assert r["expectancy_after"] > r["expectancy_before"]
    with pytest.raises(ValueError):
        IB.run_intrabar(c, "XUSDT", "nope", "1h", fetch=fetch)
