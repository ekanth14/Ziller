"""Google TimesFM 2.5 (google/timesfm-2.5-200m-pytorch) as a second forecaster next to Chronos-Bolt: same worker,
same rolling-origin report. The model runs skip when the engine environment or the weights are missing; the real
BTCUSDT 1h run also skips when Binance cannot be reached."""
import math
import random

import pytest

from cryptoscope.engines import jobs, runner


def _candles(n=260, step=3600, seed=3, t_end=1_790_000_000):
    rnd = random.Random(seed)
    t0 = t_end - n * step
    out, px = [], 100.0
    for i in range(n):
        o = px
        px = max(1.0, px * (1 + 0.02 * math.sin(i / 25) / 10 + rnd.gauss(0, 0.01)))
        out.append({"open_time": float(t0 + i * step), "open": o, "high": max(o, px) * 1.003, "low": min(o, px) * 0.997,
                    "close": px, "volume": 1000 + rnd.random() * 500})
    return out


def _cached(repo):
    hub = runner.HF_HOME / "hub"
    return hub.is_dir() and any(hub.glob("models--" + repo.replace("/", "--") + "*"))


ready = pytest.mark.skipif(not runner.installed("chronos") or not _cached(jobs.TIMESFM),
                           reason="chronos environment or google/timesfm-2.5-200m-pytorch weights not installed")
REPORT_KEYS = {"status", "model", "horizon", "context", "origins", "bars", "eval_from", "eval_to", "hit_rate",
               "hit_p_value", "n_effective", "up_share", "rank_ic", "mae", "mae_no_change", "mae_skill", "coverage_80",
               "rule", "last_close", "last_time", "latest", "recent"}


def _run(c, model, origins=20, horizon=3):
    return runner.run("chronos", "chronos_forecast.py", {"candles": c, "interval": "1h", "horizon": horizon,
                                                         "context": 128, "eval_share": 0.3, "max_origins": origins,
                                                         "fee_bps": 10, "model": model}, timeout=900)


def test_forecast_job_rejects_unknown_models():
    with pytest.raises(ValueError):
        jobs.chronos_forecast(_candles(), "1h", model="someone/else")
    assert jobs.TIMESFM in jobs.FORECAST_MODELS and jobs.CHRONOS in jobs.FORECAST_MODELS


@ready
def test_timesfm_gives_the_same_report_as_chronos_on_synthetic_candles():
    c = _candles()
    r = _run(c, jobs.TIMESFM)
    assert r["status"] == "OK" and r["model"] == jobs.TIMESFM and r["origins"] == 20 and len(r["latest"]) == 3
    assert REPORT_KEYS <= set(r)
    assert 0 <= r["hit_rate"] <= 1 and 0 <= r["coverage_80"] <= 1 and r["mae"] > 0
    assert all(p["q10"] <= p["q50"] <= p["q90"] for p in r["latest"])
    assert all(row["lo"] <= row["pred"] <= row["hi"] for row in r["recent"])
    if _cached(jobs.CHRONOS):                                   # same origins, same report, other model
        k = _run(c, jobs.CHRONOS)
        assert set(k) == set(r) and [x["t"] for x in k["recent"]] == [x["t"] for x in r["recent"]]
        assert [x["real"] for x in k["recent"]] == [x["real"] for x in r["recent"]]


@ready
def test_timesfm_runs_out_of_sample_on_real_btcusdt_1h():
    import time
    from cryptoscope.desk.feed import fetch_klines
    try:
        bars = [b for b in fetch_klines("BTCUSDT", "1h", 400) if b["open_time"] + 3600 <= time.time()]
    except Exception as e:                                       # offline: nothing to test against
        pytest.skip(f"Binance klines unavailable: {e}")
    r = jobs.timesfm_forecast(bars, "1h", horizon=6, symbol="BTCUSDT")
    assert r["status"] == "OK" and r["symbol"] == "BTCUSDT" and r["model"] == jobs.TIMESFM
    assert r["bars"] == len(bars) and r["origins"] > 50 and len(r["latest"]) == 6
    assert r["last_time"] == bars[-1]["open_time"]
    assert all(p["q10"] <= p["q50"] <= p["q90"] for p in r["latest"])
    assert 0.5 * r["last_close"] < r["latest"][-1]["q50"] < 1.5 * r["last_close"]
