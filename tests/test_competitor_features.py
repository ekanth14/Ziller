"""Features taken from the 2026-12 scan of similar projects (docs/COMPETITOR_SCAN.md):
strategy verdict (0xarchive-quant), factor IC lab (Hyper-Alpha-Arena / Qlib), Chronos-Bolt forecasts (Hugging Face)
and the AI scoreboard's skill-vs-luck test (Alpha Arena)."""
import math
import random
import sqlite3
import time

import numpy as np
import pytest

from cryptoscope.desk import verdict as vd
from cryptoscope.desk.ai_journal import AIJournal, skill_vs_luck
from cryptoscope.desk.strategy_lab import all_strategies, backtest
from cryptoscope.engines import jobs, runner
from cryptoscope.quant import factor_ic as fic


def _candles(n=700, step=3600, seed=3, t_end=None):
    rnd = random.Random(seed)
    t0 = (t_end or 1_790_000_000) - n * step
    out, px = [], 100.0
    for i in range(n):
        o = px
        px = max(1.0, px * (1 + 0.02 * math.sin(i / 25) / 10 + rnd.gauss(0, 0.01)))
        out.append({"open_time": float(t0 + i * step), "open": o, "high": max(o, px) * 1.003, "low": min(o, px) * 0.997,
                    "close": px, "volume": 1000 + rnd.random() * 500})
    return out


@pytest.fixture
def ledger_path(tmp_path, monkeypatch):
    path = tmp_path / "trial_ledger.db"
    monkeypatch.setattr(vd, "LEDGER_PATH", path)
    monkeypatch.setattr(vd, "_ledger", None)
    return path


# ------------------------------------------------------------------------------------------- verdict building blocks
def test_fast_return_matches_the_lab_backtest():
    c = _candles()
    for key in ("ema_cross", "rsi2", "donchian"):
        pos = [1 if p else 0 for p in all_strategies()[key][2](c)]
        o = np.array([b["open"] for b in c])
        cl = np.array([b["close"] for b in c])
        assert math.isclose(vd.fast_return(o, cl, np.array(pos), 0.001), backtest(c, pos, 10, 8760)["total_return"],
                            rel_tol=1e-9, abs_tol=1e-12)


def test_random_placement_keeps_trades_holding_lengths_and_exposure():
    rnd = random.Random(5)
    pos = [0] * 5 + [1] * 3 + [0] * 2 + [1] * 7 + [0] * 1 + [1] * 2 + [0] * 10
    runs = sorted(vd.runs_and_gaps(pos)[0])
    for _ in range(300):
        q = vd.random_placement(pos, rnd)
        assert len(q) == len(pos) and sum(q) == sum(pos)
        assert sorted(vd.runs_and_gaps(q)[0]) == runs                 # runs never merge: same trades, same lengths


def test_resample_shifts_the_bar_clock_and_keeps_only_complete_bars():
    fine = [{"open_time": 7200.0 + i * 900, "open": i, "high": i + 1, "low": i - 1, "close": i + 0.5, "volume": 1.0}
            for i in range(16)]
    on_hour = vd.resample(fine, 3600, 0)
    shifted = vd.resample(fine, 3600, 900)
    assert [b["open_time"] for b in on_hour] == [7200, 10800, 14400, 18000]
    assert [b["open_time"] for b in shifted] == [8100, 11700, 15300]          # incomplete edge buckets dropped
    assert shifted[0]["open"] == 1 and shifted[0]["close"] == 4.5 and shifted[0]["volume"] == 4


def test_hashes_are_deterministic_and_sensitive():
    c = _candles(200)
    assert vd.data_hash(c) == vd.data_hash([dict(b) for b in c])
    c2 = [dict(b) for b in c]
    c2[-1]["close"] *= 1.0001
    assert vd.data_hash(c2) != vd.data_hash(c)


# ------------------------------------------------------------------------------------------- ledger + verdict
def test_trial_ledger_counts_distinct_strategies_not_reruns(ledger_path):
    led = vd.ledger()
    led.log("BTCUSDT", "1h", [{"strategy": "a", "trade_sharpe": 0.1}, {"strategy": "b", "trade_sharpe": 0.3}], "lab")
    led.log("BTCUSDT", "1h", [{"strategy": "a", "trade_sharpe": 0.1}], "lab")
    led.log("ETHUSDT", "1h", [{"strategy": "a"}], "lab")
    assert led.count("BTCUSDT", "1h") == 2 and led.count("ETHUSDT", "1h") == 1
    assert math.isclose(led.sharpe_variance("BTCUSDT", "1h"), 0.02)
    runs = {m["symbol"]: m["runs"] for m in led.summary()["markets"]}
    assert runs == {"BTCUSDT": 3, "ETHUSDT": 1}


def test_lab_runs_are_logged_as_trials(ledger_path):
    from cryptoscope.desk.strategy_lab import run_lab
    c = _candles(400, 86400)
    res = run_lab(c, "1d", 10, catalog=False)
    vd.log_lab("TESTUSDT", "1d", c, res)
    tried = len([r for r in res["results"] if "error" not in r])
    assert vd.ledger().count("TESTUSDT", "1d") == tried > 20


def test_verdict_ladder_counts_every_trial_in_the_deflated_sharpe(ledger_path):
    c = _candles(700)
    vd.ledger().log("TESTUSDT", "1h", [{"strategy": f"other{i}", "trade_sharpe": 0.05 * i} for i in range(40)], "lab")
    r = vd.evaluate(c, "ema_cross", "1h", 10, symbol="TESTUSDT", n_random=100)
    assert r["verdict"] in vd.RUNGS and 0 <= r["rung"] <= 4
    assert r["checks"]["deflated_sharpe"]["trials"] == 41                 # 40 earlier + this one
    assert 0 < r["checks"]["nulls"]["random_p"] <= 1 and r["checks"]["nulls"]["random_draws"] == 100
    # rungs are cumulative: a failed check stops the climb
    names = ["after_costs", "nulls", "out_of_sample", "deflated_sharpe"]
    assert all(r["checks"][n]["pass"] for n in names[:r["rung"]])
    if r["rung"] < 4:
        assert not r["checks"][names[r["rung"]]]["pass"]
    assert r["sealable"] == (r["rung"] >= 3)
    with pytest.raises(ValueError):
        vd.evaluate(c, "no_such", "1h")


def test_clock_gauntlet_flags_a_result_that_flips_with_the_clock(ledger_path):
    c = _candles(700, t_end=1_789_999_200)              # bars on the hour, like Binance
    fine = []
    for b in c:                                       # 4 x 15m bars per hour, same path
        for k in range(4):
            px0 = b["open"] + (b["close"] - b["open"]) * k / 4
            px1 = b["open"] + (b["close"] - b["open"]) * (k + 1) / 4
            fine.append({"open_time": b["open_time"] + k * 900, "open": px0, "high": max(px0, px1), "low": min(px0, px1),
                         "close": px1, "volume": b["volume"] / 4})
    r = vd.evaluate(c, "ema_cross", "1h", 10, symbol="TESTUSDT", n_random=20, fine=fine)
    g = r["gauntlet"]
    assert g["built_from"] == "15m" and [p["shift_s"] for p in g["phases"]] == [0, 900, 1800, 2700]
    assert math.isclose(g["phases"][0]["total_return"], r["checks"]["after_costs"]["total_return"], rel_tol=1e-9)
    rets = [p["total_return"] for p in g["phases"]]
    assert g["clock_luck"] == (any(x > 0 for x in rets) and any(x <= 0 for x in rets))


def test_holdout_only_uses_bars_after_the_seal_and_opens_once(ledger_path):
    now = time.time()
    c = _candles(900, 3600, t_end=now - 3600)
    led = vd.ledger()
    seal_bar = c[700]["open_time"]                    # 199 closed bars after the seal
    led.seal("TESTUSDT", "1h", "ema_cross", 10, seal_bar, vd.code_hash(all_strategies()["ema_cross"][2]), {"verdict": "HOLDS_OOS"})
    early = vd.open_holdout("TESTUSDT", "1h", "ema_cross", min_holdout_bars=500, klines=lambda s, i, n: c)
    assert early["status"] == "WAIT" and early["bars_after_seal"] == 199
    first = vd.open_holdout("TESTUSDT", "1h", "ema_cross", min_holdout_bars=100, klines=lambda s, i, n: c)
    h = first["seal"]["holdout"]
    assert first["status"] == "OK" and h["bars"] == 199 and h["from"] == c[701]["open_time"]
    assert h["verdict"] == ("PASSES_HOLDOUT" if h["return"] > 0 else "FAILS_HOLDOUT") and not h["code_changed"]
    other = [dict(b, close=b["close"] * 2) for b in c]                 # different data later: the first result stands
    again = vd.open_holdout("TESTUSDT", "1h", "ema_cross", min_holdout_bars=100, klines=lambda s, i, n: other)
    assert again["repeat"] and again["seal"]["holdout"] == h and again["seal"]["opens"] == 2
    assert vd.open_holdout("TESTUSDT", "1h", "rsi2", klines=lambda s, i, n: c)["status"] == "NOT_SEALED"


def test_a_weak_strategy_cannot_spend_a_holdout(ledger_path, monkeypatch):
    c = _candles(700)
    monkeypatch.setattr(vd, "run", lambda *a, **k: {**vd.evaluate(c, "ema_cross", "1h", 10, "TESTUSDT", n_random=20),
                                                     "sealable": False, "verdict": "FAILS_NULLS"})
    out = vd.seal("TESTUSDT", "1h", "ema_cross", 10)
    assert out["status"] == "REFUSED" and vd.ledger().sealed_count("TESTUSDT", "1h") == 0


# ------------------------------------------------------------------------------------------- factor IC
def _panel(n_coins=20, n=200, seed=1):
    rnd = np.random.default_rng(seed)
    rets = rnd.normal(0, 0.03, (n_coins, n))
    closes = np.cumprod(1 + rets, axis=1) * 100
    syms = [f"C{i}USDT" for i in range(n_coins)]
    panel = {}
    for i, s in enumerate(syms):
        fwd = np.full(n, np.nan)
        fwd[:-1] = closes[i, 1:] / closes[i, :-1] - 1
        panel[s] = {"oracle": fwd + rnd.normal(0, 0.01, n), "noise": rnd.normal(0, 1, n)}
    return panel, {s: closes[i] for i, s in enumerate(syms)}


def test_factor_ic_finds_a_real_signal_and_not_noise():
    panel, closes = _panel()
    r = fic.evaluate(panel, closes, horizons=(1, 3), max_lag=3, min_bars=20)
    by = {f["factor"]: f for f in r["factors"]}
    assert by["oracle"]["by_horizon"][1]["ic"] > 0.8 and by["oracle"]["significant"]
    assert by["oracle"]["by_horizon"][1]["top_q_excess"] > 0 > by["oracle"]["by_horizon"][1]["bottom_q_excess"]
    assert by["oracle"]["half_life"] == 1                                # tomorrow's return is useless a bar later
    assert abs(by["noise"]["by_horizon"][1]["ic"]) < 0.05 and not by["noise"]["significant"]
    assert r["significant"] == ["oracle"]


def test_factor_values_use_only_past_bars():
    c = _candles(300, 86400)
    full = fic.factor_panel(c)
    cut = fic.factor_panel(c[:200])
    for name, series in cut.items():
        a, b = series[:200], full[name][:200]
        same = np.isclose(a, b, equal_nan=True, rtol=1e-9, atol=1e-12)
        assert same.all(), name


def test_factor_universe_skips_stables_leveraged_and_non_crypto():
    tickers = [{"symbol": s, "quoteVolume": str(v), "lastPrice": "1"} for s, v in
               [("BTCUSDT", 9e9), ("USDCUSDT", 8e9), ("NVDABUSDT", 7e9), ("ETHUSDT", 6e9), ("BTCUPUSDT", 5e9),
                ("XAUTUSDT", 4e9), ("SOLUSDT", 3e9), ("BTCEUR", 9e9)]]
    assert fic.universe(10, lambda p: tickers, crypto={"BTC", "ETH", "SOL", "XAUT"}) == ["BTCUSDT", "ETHUSDT", "SOLUSDT"]


# ------------------------------------------------------------------------------------------- AI scoreboard skill vs luck
def _rows(actions_fwd, th=0.001):
    return [{"action": a, "fwd_return": f, "threshold": th,
             "correct": int(f > th if a == "BUY" else f < -th if a == "SELL" else abs(f) <= th)} for a, f in actions_fwd]


def test_skill_vs_luck_compares_with_the_best_constant_rule():
    rnd = random.Random(2)
    fwd = [rnd.gauss(0.002, 0.01) for _ in range(400)]                  # a rising market: always-BUY is right often
    always_buy = skill_vs_luck(_rows([("BUY", f) for f in fwd]), horizon=1)
    assert always_buy["baseline"] == "always BUY" and always_buy["p_skill"] > 0.4
    assert always_buy["skill"].startswith("no better")
    oracle = skill_vs_luck(_rows([("BUY" if f > 0 else "SELL", f) for f in fwd]), horizon=1)
    assert oracle["p_skill"] < 0.001 and oracle["skill"] == "beats the best constant rule"
    # overlapping 5-bar outcomes: the same hit rate is worth 5x fewer independent decisions
    assert skill_vs_luck(_rows([("BUY" if f > 0 else "SELL", f) for f in fwd]), horizon=5)["n_effective"] == 80
    assert skill_vs_luck(_rows([("BUY", 0.01)] * 5), 1)["skill"] == "too few scored"


def test_scoreboard_reports_skill_for_every_system(tmp_path):
    j = AIJournal(str(tmp_path / "j.db"), horizon=1)
    c = _candles(60, 3600)
    for i, b in enumerate(c[:-2]):
        j.record("TESTUSDT", "1h", b["open_time"], b["close"], 0.001, [{"system": "bull", "action": "BUY"},
                                                                       {"system": "flat", "action": "HOLD"}])
    j.score("TESTUSDT", "1h", c, len(c) - 1)
    board = {s["system"]: s for s in j.scoreboard()["systems"]}
    assert set(board) == {"bull", "flat"}
    assert all("skill" in s and "baseline_hit" in s for s in board.values())


# ------------------------------------------------------------------------------------------- Chronos (Hugging Face)
def _weights_cached():
    return any((runner.HF_HOME / "hub").glob("models--amazon--chronos-bolt-small*")) if (runner.HF_HOME / "hub").is_dir() else False


@pytest.mark.skipif(not runner.installed("chronos") or not _weights_cached(),
                    reason="chronos environment or amazon/chronos-bolt-small weights not installed")
def test_chronos_forecast_runs_out_of_sample_on_candles():
    c = _candles(260)
    r = runner.run("chronos", "chronos_forecast.py", {"candles": c, "interval": "1h", "horizon": 3, "context": 128,
                                                     "eval_share": 0.3, "max_origins": 20, "fee_bps": 10}, timeout=600)
    assert r["status"] == "OK" and r["origins"] == 20 and len(r["latest"]) == 3
    assert 0 <= r["hit_rate"] <= 1 and 0 <= r["coverage_80"] <= 1
    assert all(p["q10"] <= p["q50"] <= p["q90"] for p in r["latest"])


def test_chronos_job_rejects_unknown_intervals():
    with pytest.raises(ValueError):
        jobs.chronos_forecast([], "7m")
