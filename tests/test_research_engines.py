"""Research engines (VectorBT, NautilusTrader, HftBacktest + Avellaneda-Stoikov, TensorTrade PPO).

Unit tests run everywhere. The engine runs are skipped unless work/environments/<name> exists; they use synthetic
candles and a synthetic order-book recording, so they need no network."""
import gzip
import json
import math
import os
import time

import pytest

from cryptoscope.engines import avellaneda_stoikov as avs
from cryptoscope.engines import jobs, runner


def _candles(n=600, step=3600, seed=3):
    import random
    rnd = random.Random(seed)
    out, px, t0 = [], 100.0, 1_790_000_000 - n * step
    for i in range(n):
        o = px
        px = max(1.0, px * (1 + 0.02 * math.sin(i / 25) / 10 + rnd.gauss(0, 0.01)))
        out.append({"open_time": t0 + i * step, "open": o, "high": max(o, px) * 1.003, "low": min(o, px) * 0.997,
                    "close": px, "volume": 1000 + rnd.random() * 500})
    return out


# ---------------------------------------------------------------- Avellaneda-Stoikov (KalshiMarketMaker model)
def test_avellaneda_stoikov_quotes_widen_with_risk_and_skew_with_inventory():
    bid, ask = avs.quotes(100.0, 0.0, gamma=0.1, sigma=1.0, tau=60, kappa=1.0)
    assert bid < 100 < ask and abs((100 - bid) - (ask - 100)) < 1e-12          # flat inventory: symmetric
    assert avs.spread_bps(0.1, 2.0, 60, 1.0) > avs.spread_bps(0.1, 1.0, 60, 1.0)   # more volatility, wider
    long_bid, long_ask = avs.quotes(100.0, 3.0, 0.1, 1.0, 60, 1.0)
    assert long_bid < bid and long_ask < ask                                    # long: both quotes move down
    # textbook terms: gamma sigma^2 tau + 2/gamma ln(1 + gamma/kappa)
    assert math.isclose(avs.spread_bps(0.1, 1.0, 60, 1.0), 0.1 * 60 + 20 * math.log(1.1))


def test_kappa_fit_recovers_an_exponential_arrival_rate():
    import random
    rnd = random.Random(1)
    true_k = 0.8
    depths = [rnd.expovariate(true_k) for _ in range(20_000)]                   # P(d >= x) = exp(-k x)
    a, k = avs.fit_kappa(depths, seconds=1000.0, grid_step=0.25, grid_max=4.0)
    assert abs(k - true_k) < 0.05 and math.isclose(a, 20.0, rel_tol=0.1)
    assert avs.fit_kappa([0.1, 0.2], 10.0) == (None, None)                     # too few points: no fit


def test_market_score_requires_beating_two_maker_fees():
    assert avs.market_score(spread_bps_now=30, sigma=0.5, kappa=1, gamma=0.1, tau=60, maker_fee_bps=10) == 10
    assert avs.market_score(spread_bps_now=1, sigma=0.5, kappa=1, gamma=0.1, tau=60, maker_fee_bps=10) < 0


def test_market_selection_ranks_pairs_by_edge_after_fees():
    tickers = [{"symbol": "AUSDT", "quoteVolume": "9e7", "bidPrice": "0.997", "askPrice": "1.003"},   # 60 bp spread
               {"symbol": "BUSDT", "quoteVolume": "8e7", "bidPrice": "99.99", "askPrice": "100.01"},  # 2 bp spread
               {"symbol": "USDCUSDT", "quoteVolume": "1e9", "bidPrice": "1", "askPrice": "1.0001"}]

    def get(path):
        if path.startswith("/api/v3/ticker/24hr"):
            return tickers
        return [[0, 0, 0, 0, str(100 * (1 + 0.0001 * (i % 2))), 0] for i in range(61)]
    r = jobs.market_selection(maker_fee_bps=10, get=get)
    assert [p["symbol"] for p in r["pairs"]] == ["AUSDT", "BUSDT"]             # stablecoin pair skipped
    assert r["worth_quoting"] == ["AUSDT"]


# ---------------------------------------------------------------- Lab plan + comparison (Nautilus cross-check)
def test_lab_plan_matches_the_lab_rule_and_compare_matches_by_signal_bar():
    c = _candles(400)
    p = jobs.lab_plan(c, "ema_cross", fee_bps=10)
    assert p["trades"] and len(p["buys"]) >= len(p["trades"])
    t = p["trades"][0]
    i = next(k for k, x in enumerate(c) if x["open_time"] == t["signal"])
    assert t["entry"] == c[i + 1]["open"]                                       # filled at the next bar's open
    same = [{**z, "fees": 0.0} for z in p["trades"]]
    m = jobs.compare(p["trades"], same)
    assert m["trades"]["matched"] == len(p["trades"]) and m["max_gap"] == 0 and m["same_sign"] == 1
    with pytest.raises(ValueError):
        jobs.lab_plan(c, "no_such_strategy")


# ---------------------------------------------------------------- runner safety
def test_workers_never_get_credentials(monkeypatch):
    monkeypatch.setenv("BINANCE_TESTNET_API_KEY", "x")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "y")
    monkeypatch.setenv("ZILLERS_SIDECAR_TOKEN", "z")
    env = runner.child_env()
    assert not any(k.startswith(("BINANCE", "TELEGRAM")) or k == "ZILLERS_SIDECAR_TOKEN" for k in env)
    assert env["PYTHONPATH"] == str(runner.ROOT)


def test_a_missing_engine_says_how_to_install_it(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ENV_ROOT", tmp_path)
    assert runner.status()["vectorbt"]["installed"] is False
    with pytest.raises(runner.EngineError, match="setup_engines.py vectorbt"):
        runner.run("vectorbt", "vbt_sweep.py", {})


# ---------------------------------------------------------------- real engine runs (skipped when not installed)
needs = lambda name: pytest.mark.skipif(not runner.installed(name), reason=f"{name} environment not installed")  # noqa: E731


@needs("vectorbt")
def test_vectorbt_sweep_judges_the_best_cell_out_of_sample():
    r = jobs.vbt_sweep(_candles(600), "1h", fee_bps=10)
    assert r["status"] == "OK" and set(r["families"]) == {"ma_cross", "rsi_reversion", "bollinger_reversion"}
    f = next(f for f in r["families"].values() if f["status"] == "OK")
    assert f["in_sample"]["trades"] >= 5 and "total_return" in f["out_of_sample"] and 0 <= f["oos_positive_share"] <= 1


@needs("nautilus")
def test_nautilus_replays_the_lab_trades_within_a_few_basis_points():
    c = _candles(500)
    r = jobs.nautilus_crosscheck(c, "TESTUSDT", "ema_cross", "1h", 10)
    m = r["comparison"]
    assert r["status"] == "OK" and m["trades"]["matched"] == m["trades"]["lab"] > 0
    assert m["max_gap"] < 0.003                                                 # close-vs-next-open + rounding only


def _recording(tmp_path, seconds=120):
    """A synthetic Binance spot recording: book diffs every 100 ms, trades hitting both sides."""
    t0 = time.time_ns()
    lines, uid, mid = [], 1000, 1.0
    snap = {"lastUpdateId": uid, "bids": [[f"{mid - 0.0001 * k:.4f}", "5000"] for k in range(1, 30)],
            "asks": [[f"{mid + 0.0001 * k:.4f}", "5000"] for k in range(1, 30)]}
    for step in range(seconds * 10):
        ts = t0 + step * 100_000_000
        if step == 2:
            lines.append(f"{ts} {json.dumps({'snapshot': snap})}")
        uid += 1
        lines.append(f"{ts} " + json.dumps({"stream": "x@depth@100ms", "data": {
            "e": "depthUpdate", "E": ts // 1_000_000 - 5, "U": uid, "u": uid,
            "b": [[f"{mid - 0.0001:.4f}", str(4000 + step % 7 * 100)]], "a": [[f"{mid + 0.0001:.4f}", str(4000 + step % 5 * 100)]]}}))
        if step % 3 == 0:
            lines.append(f"{ts + 1000} " + json.dumps({"stream": "x@trade", "data": {
                "e": "trade", "E": ts // 1_000_000, "T": ts // 1_000_000 - 2, "p": f"{mid + (0.0002 if step % 2 else -0.0002):.4f}",
                "q": "3000", "m": step % 2 == 0}}))
    f = tmp_path / "rec.jsonl.gz"
    with gzip.open(f, "wt", encoding="utf-8") as out:
        out.write("\n".join(lines) + "\n")
    return f


@needs("hftbacktest")
def test_hftbacktest_market_maker_runs_net_and_gross_on_a_recording(tmp_path):
    f = _recording(tmp_path)
    r = runner.run("hftbacktest", "hft_mm.py", {"file": str(f), "tick_size": 0.0001, "lot_size": 1.0, "maker_fee_bps": 10,
                                                "gamma": 0.1, "tau_s": 60, "order_notional": 100, "max_position": 5,
                                                "warmup_s": 15}, timeout=600)
    assert r["status"] == "OK" and r["events"] > 1000
    assert r["net"]["fee_bps"] == 10 and r["gross"]["fee_bps"] == 0
    assert r["net"]["steps"] == r["gross"]["steps"] > 1000
    assert r["net"]["fees_paid"] >= 0 and r["gross"]["fees_paid"] == 0
    assert r["net"]["pnl"] <= r["gross"]["pnl"] + 1e-9                           # fees can only cost


@needs("tensortrade")
@pytest.mark.skipif(os.environ.get("ZILLERS_SLOW_TESTS") != "1", reason="PPO training: set ZILLERS_SLOW_TESTS=1")
def test_tensortrade_ppo_reports_every_seed_out_of_sample():
    r = jobs.rl_ppo(_candles(400), "1h", 10, timesteps=2048, symbol="TESTUSDT")
    assert r["status"] == "OK" and r["seeds"] == 3 and len(r["runs"]) == 3
    assert r["oos_min"] <= r["oos_mean"] <= r["oos_max"]
