"""Interval scout: 15m replay of slow-interval entries, trial counting, recommendation rules, promotion ownership,
and LabSignalBot on slow bars."""
import asyncio
import json
import math
import random

import pytest

from cryptoscope.desk import interval_scout as S
from cryptoscope.desk.engine import INTERVALS

NOW = 1_800_000_000.0          # a multiple of 900 s: 15m bars line up with UTC hours


def _walk(n, step, seed, drift=0.0, vol=0.004):
    rng = random.Random(seed)
    t0 = NOW - n * step
    price, out = 100.0, []
    for i in range(n):
        o = price
        price *= math.exp(drift + rng.gauss(0, vol))
        hi, lo = max(o, price) * (1 + abs(rng.gauss(0, vol / 3))), min(o, price) * (1 - abs(rng.gauss(0, vol / 3)))
        out.append({"open_time": t0 + i * step, "open": o, "high": hi, "low": lo, "close": price, "volume": 1.0})
    return out


def _fetch_factory(calls, seed=None):
    """Random-walk candles covering exactly the requested window, plus one still-open bar that must be dropped."""
    def fetch(sym, iv, start, end):
        n = round((end - start) / INTERVALS[iv])
        calls.append((sym, iv, n))
        bars = _walk(n, INTERVALS[iv], seed if seed is not None else sum(map(ord, sym + iv)))
        bars.append({**bars[-1], "open_time": NOW - INTERVALS[iv] / 2})
        return bars
    return fetch


def test_history_windows():
    assert S.history_days("1m") == pytest.approx(3.0)
    assert S.history_days("15m") == pytest.approx(45.0)
    assert S.history_days("1h") == pytest.approx(180.0)
    assert S.history_days("4h") == S.history_days("1d") == pytest.approx(365.0)      # replay window cap


def test_resample_keeps_only_complete_aligned_groups():
    base = _walk(4 * 10, 900, 1)                                        # 10 whole hours, starting on the hour
    base = base[1:]                                                     # first hour now incomplete
    hours = S.resample(base, 3600)
    assert all(h["open_time"] % 3600 == 0 for h in hours) and len(hours) == 9
    first = [b for b in base if hours[0]["open_time"] <= b["open_time"] < hours[0]["open_time"] + 3600]
    assert hours[0]["open"] == first[0]["open"] and hours[0]["close"] == first[-1]["close"]
    assert hours[0]["high"] == max(b["high"] for b in first) and hours[0]["low"] == min(b["low"] for b in first)
    gap = base[:12] + base[13:]                                         # a missing 15m bar spoils its hour
    assert len(S.resample(gap, 3600)) == len(hours) - 1


def test_slow_position_takes_effect_on_the_15m_bar_that_closes_with_it():
    base = _walk(4 * 6, 900, 2)                                         # 6 whole hours
    hours = S.resample(base, 3600)
    pos = [0, 1, 1, 0, 1, 0]
    carried = S.carry_to_base(hours, pos, base, 3600)
    # hour k closes with 15m bar 4k+3; its position holds from there until the next hour closes
    assert carried == [0] * 7 + [1] * 8 + [0] * 4 + [1] * 4 + [0]
    # causality: the position set on hour 1's close is not visible on any earlier 15m bar
    assert carried.index(1) == 4 * 1 + 3


def test_scout_counts_every_trial_downloads_15m_once_and_drops_open_bars(tmp_path):
    calls = []
    keys = ["ema_cross", "donchian", "bollinger"]
    rep = S.run_scout(["AUSDT", "BUSDT"], fetch=_fetch_factory(calls), intervals=("15m", "1h", "4h"), keys=keys,
                      now=NOW, promoted_path=tmp_path / "p.json", report_path=tmp_path / "r.json", bar_budget=600)
    assert rep["n_trials"] == 3 * 3 * 2                                 # strategies x intervals x coins
    assert calls == [("AUSDT", "15m", 9600), ("BUSDT", "15m", 9600)]    # 4h: 600 bars = 100 days of 15m, shared
    for sym in ("AUSDT", "BUSDT"):
        per = rep["coins"][sym]["intervals"]
        assert per["15m"]["bars"] == 600 and per["15m"]["replayed_on"] is None
        assert 599 <= per["1h"]["bars"] <= 600 and 599 <= per["4h"]["bars"] <= 600
        for iv in ("15m", "1h", "4h"):
            assert per[iv]["status"] == "OK" and per[iv]["candidates"] == 3
            assert per[iv]["to"] + INTERVALS[iv] <= NOW                  # only closed bars
        for iv in ("1h", "4h"):                                         # the live bracket: 15m ATR, 16 x 15m limit
            assert per[iv]["replayed_on"] == "15m" and per[iv]["time_limit_bars"] == 16
    assert json.loads((tmp_path / "r.json").read_text())["n_trials"] == 18
    assert rep["recorded_intervals"] == ["1h", "4h"] and rep["replayed_on"] == {"1h": "15m", "4h": "15m"}


def test_random_walk_recommends_nothing(tmp_path):
    rep = S.run_scout(["XUSDT"], fetch=_fetch_factory([]), intervals=("15m", "1h"), keys=["ema_cross", "rsi2", "bollinger"],
                      now=NOW, promoted_path=tmp_path / "p.json", report_path=None, bar_budget=600)
    r = rep["coins"]["XUSDT"]["recommendation"]
    assert r["interval"] is None and "no interval passed" in r["why"]
    assert not (tmp_path / "p.json").exists() or json.loads((tmp_path / "p.json").read_text())["promoted"] == []


def test_short_history_is_reported_not_scored(tmp_path):
    def fetch(sym, iv, a, b):
        return _walk(400, INTERVALS[iv], 1)                              # 100 hours of 15m bars
    rep = S.run_scout(["NEWUSDT"], fetch=fetch, intervals=("1h",), keys=["ema_cross"], now=NOW, report_path=None,
                      promoted_path=tmp_path / "p.json")
    assert rep["coins"]["NEWUSDT"]["intervals"]["1h"]["status"] == "INSUFFICIENT_DATA"
    assert rep["coins"]["NEWUSDT"]["recommendation"]["interval"] is None


def test_a_failing_fetch_never_stops_the_scout(tmp_path):
    def fetch(sym, iv, a, b):
        if iv == "15m":
            raise RuntimeError("candles unavailable")
        return _walk(400, INTERVALS[iv], 2)
    rep = S.run_scout(["XUSDT"], fetch=fetch, intervals=("5m", "1h", "4h"), keys=["ema_cross"], now=NOW,
                      report_path=None, promoted_path=tmp_path / "p.json")
    per = rep["coins"]["XUSDT"]["intervals"]
    assert per["1h"]["status"] == per["4h"]["status"] == "ERROR" and "candles unavailable" in per["1h"]["error"]
    assert per["5m"]["status"] == "OK"
    with pytest.raises(ValueError):
        S.run_scout(["XUSDT"], fetch=fetch, intervals=("2h",), report_path=None)


def test_recommend_prefers_most_passes_then_expectancy():
    def s(iv, passed, exp, dsr=0.5):
        return {"status": "OK", "interval": iv, "passed": passed, "passed_mean_expectancy": exp,
                "closest": {"dsr_p": dsr}}
    per = {"15m": s("15m", ["a"], 0.004), "1h": s("1h", ["a", "b"], 0.001), "4h": s("4h", ["a", "b"], 0.003)}
    assert S.recommend(per)["interval"] == "4h"
    none = S.recommend({"15m": s("15m", [], None, 0.3), "1h": s("1h", [], None, 0.08)})
    assert none["interval"] is None and none["closest"] == "1h"


def _edge_15m(hours, seed, mode="fast"):
    """15m bars where, after three falling hourly closes, the first 15m bar of the next hour rallies 1.3%:
    buying at that bar's open (as the live bot would, right after the hourly close) hits a 15m-ATR target."""
    rng = random.Random(seed)
    t0 = NOW - hours * 3600
    price, out, downs = 100.0, [], 0
    for h in range(hours):
        rally, hour_open = downs >= 3, price
        for q in range(4):
            o = price
            if rally and mode == "fast" and q == 0:
                close, hi, lo = o * 1.012, o * 1.013, o * 0.9995
            elif rally and mode == "slow":              # dip 0.6% first, then climb: +2.5% by the hour's close
                step = {0: (0.995, 1.0005, 0.994), 1: (1.003, 1.004, 0.994), 2: (1.013, 1.014, 1.002),
                        3: (1.025, 1.026, 1.012)}[q]
                close, hi, lo = (hour_open * x for x in step)
                o = out[-1]["close"] if q else o
            else:
                close = o * math.exp(rng.gauss(0, 0.002))
                hi = max(o, close) * (1 + abs(rng.gauss(0, 0.0007)))
                lo = min(o, close) * (1 - abs(rng.gauss(0, 0.0007)))
            out.append({"open_time": t0 + (4 * h + q) * 900, "open": o, "high": hi, "low": lo, "close": close, "volume": 1.0})
            price = close
        downs = 0 if rally else (downs + 1 if price < hour_open else 0)
    return out


def test_scout_finds_a_planted_hourly_edge_replayed_on_15m_and_promotes_it(tmp_path, monkeypatch):
    from cryptoscope.desk import strategy_lab as L

    def planted(c):
        pos = [0] * len(c)
        for i in range(3, len(c)):
            if c[i]["close"] < c[i - 1]["close"] < c[i - 2]["close"] < c[i - 3]["close"]:
                pos[i] = 1
        return pos

    monkeypatch.setitem(L.STRATEGIES, "planted_dip", ("Planted dip", "test", planted))

    def fetch(sym, iv, a, b):
        assert iv == "15m"
        return _edge_15m(round((b - a) / 3600), 5)

    path = tmp_path / "promoted.json"
    rep = S.run_scout(["XUSDT"], fetch=fetch, intervals=("1h",), keys=["planted_dip", "ema_cross", "bollinger"],
                      now=NOW, promoted_path=path, report_path=None, bar_budget=3000)
    s = rep["coins"]["XUSDT"]["intervals"]["1h"]
    assert s["passed"] == ["planted_dip"], s["closest"]
    assert rep["coins"]["XUSDT"]["recommendation"]["interval"] == "1h"
    promoted = json.loads(path.read_text())["promoted"]
    assert [(p["symbol"], p["interval"], p["strategy"]) for p in promoted] == [("XUSDT", "1h", "planted_dip")]


def test_an_edge_that_needs_the_slow_bars_own_atr_is_not_promoted(tmp_path, monkeypatch):
    """After three falling hours the next hour dips 0.6% in its first 15 minutes, then ends +2.5%. Gated on the 1h
    bars themselves (old method: bracket from 1h ATR) that hour clears the target without touching the wider stop,
    so it looks like an edge. The live bot sizes the bracket from 15m ATR, its ~0.5% stop is hit in the first 15
    minutes, and the 15m replay correctly finds nothing to promote."""
    from cryptoscope.desk import strategy_lab as L

    def planted(c):
        return [1 if i >= 3 and c[i]["close"] < c[i - 1]["close"] < c[i - 2]["close"] < c[i - 3]["close"] else 0
                for i in range(len(c))]
    monkeypatch.setitem(L.STRATEGIES, "planted_dip", ("Planted dip", "test", planted))
    base = _edge_15m(3000, 5, mode="slow")
    keys, n_trials = ["planted_dip", "ema_cross", "bollinger"], 3
    old = S.evaluate_interval(S.resample(base, 3600), "1h", keys, 10.0, n_trials)
    old_gate = {r["key"]: r["gate"] for r in old["results"]}["planted_dip"]
    assert old_gate["passed"], old_gate["reasons"]                    # what the old method would have promoted
    new = S.evaluate_replay(base, "1h", keys, 10.0, n_trials)
    new_gate = {r["key"]: r["gate"] for r in new["results"]}["planted_dip"]
    assert not new_gate["passed"] and new_gate["expectancy"] < 0       # what the live bot would actually get


def test_scout_never_records_intervals_owned_by_the_daily_searches(tmp_path, monkeypatch):
    seen = []
    from cryptoscope.desk import strategy_lab as L
    monkeypatch.setattr(L, "record_promotions", lambda res, sym, **kw: seen.append(res["interval"]))
    S.run_scout(["XUSDT"], fetch=_fetch_factory([]), intervals=("5m", "15m", "30m", "4h"), keys=["ema_cross"],
                now=NOW, report_path=None, bar_budget=400)
    assert seen == ["30m", "4h"]
    seen.clear()
    S.run_scout(["XUSDT"], fetch=_fetch_factory([]), intervals=("1h",), keys=["ema_cross"], now=NOW, report_path=None,
                record=False, bar_budget=400)
    assert seen == []


def test_lab_signal_bot_trades_slow_bar_promotions(tmp_path):
    from cryptoscope.orchestrator.bots.lab_signal_bot import LabSignalBot
    from cryptoscope.orchestrator.event_bus import EventBus
    from cryptoscope.orchestrator.events import Signal
    path = tmp_path / "p.json"
    path.write_text(json.dumps({"promoted": [{"symbol": "XUSDT", "interval": "4h", "strategy": "ema_cross"}]}))
    step = 14400
    now = 1_800_000_000.0 - 1_800_000_000.0 % step + 30                # 30 s after a 4h bar closed
    from cryptoscope.desk.strategy_lab import STRATEGIES
    closes = [100 - 0.1 * i for i in range(250)] + [75 + 2.0 * i for i in range(30)]
    proto = [{"open_time": i, "open": p, "high": p, "low": p, "close": p, "volume": 1} for i, p in enumerate(closes)]
    pos = STRATEGIES["ema_cross"][2](proto)
    entry = next(i for i in range(251, len(pos)) if pos[i] == 1 and pos[i - 1] == 0)
    closes = closes[: entry + 1]                                         # the EMA cross happens on the last closed bar
    bars = [{"open_time": now - 30 - (len(closes) - i) * step, "open": p, "high": p, "low": p, "close": p, "volume": 1}
            for i, p in enumerate(closes)]
    calls = []

    def fetch(sym, iv, a, b):
        calls.append((sym, iv, round((b - a) / step)))
        return bars

    async def go():
        bot = LabSignalBot(EventBus(), interval="15m", promoted_path=path, fetch=fetch)
        out = []

        async def emit(ev):
            out.append(ev)
        bot.emit = emit
        first = await bot.poll_fast(now)
        again = await bot.poll_fast(now + 600)                        # same 4h bar: not fetched again
        health = bot.get_health_details()
        return first, again, out, health
    first, again, out, health = asyncio.run(go())
    assert calls == [("XUSDT", "4h", 300)] and again == 0
    sigs = [e for e in out if isinstance(e, Signal)]
    assert first == len(sigs) >= 1 and all(s.timeframe == "4h" for s in sigs)
    assert "XUSDT:4h:ema_cross" in health["promoted_for_interval"] and health["state"] == "active"


def test_closest_ignores_tiny_samples_and_best_needs_the_gate_floor():
    def g(oos, exp, p, passed=False):
        return {"oos_trades": oos, "trades": oos, "expectancy": exp, "dsr_p": p, "passed": passed, "reasons": []}
    res = {"status": "OK", "interval": "1h", "bars": 500, "from": 0, "to": 3600 * 499, "gate": {"pbo": 0.4, "fee_bps": 10},
           "results": [{"key": "lucky", "gate": g(5, 0.02, 0.01)}, {"key": "steady", "gate": g(40, 0.001, 0.30)},
                       {"key": "busy", "gate": g(150, -0.001, 0.99)}, {"key": "busier", "gate": g(300, -0.002, 1.0)}]}
    s = S.summarize(res)
    assert s["closest"]["strategy"] == "steady"                       # 5 trades with p 0.01 is noise
    assert s["best_expectancy_100"] == {"strategy": "busy", "expectancy": -0.001, "oos_trades": 150}
    assert s["breadth"] == 0.5 and s["passed"] == []
