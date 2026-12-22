"""Nightly forecast scoreboard: Chronos-Bolt, TimesFM and Kronos on the same coins, the same candles, the same windows.

Each model gets identical input (the same closed 1 h candles, fetched once per coin) and is judged by the same
rolling-origin worker (engines/workers/chronos_forecast.py) on identical origins, so the numbers compare model with
model, not model-on-one-day with model-on-another. The models are zero-shot (none was trained on 2026 bars).

Is a model any good? Its direction calls are compared with the best constant call on the same bars (always up or
always down, whichever was right more often): a model that says "up" in a rising week is not skilled. Pooled over
the coins of the latest night:
- n_effective = called origins / horizon per coin (overlapping h-bar windows share most of their outcome);
- one-sided binomial test (normal approximation) of the pooled hits against the pooled constant-call rate;
- Bonferroni over the models compared, since the best of three looks good by chance more often than one.
Coins move together (BTC drags the rest), so even a pass is a research lead, never a trading signal.
Nights are not pooled: each night's 30 % test window overlaps the previous one's by ~90 %, so pooling would count
the same bars again. The history shows how each model's hit rate moves from night to night.

Research only: nothing here places, sizes or approves a trade.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from cryptoscope.engines import runner

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / "work" / "runtime" / "forecast_board.json"
CHRONOS = "amazon/chronos-bolt-small"
TIMESFM = "google/timesfm-2.5-200m-pytorch"
KRONOS = "NeoQuasar/Kronos-small"
MODELS = (CHRONOS, TIMESFM, KRONOS)
LABELS = {CHRONOS: "Chronos-Bolt small", TIMESFM: "TimesFM 2.5", KRONOS: "Kronos small"}
COINS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT")
INTERVAL, STEP_S, HORIZON, BARS = "1h", 3600, 6, 1000
MAX_ORIGINS = 120                  # the same for every model (Kronos needs ~7 min per coin on CPU at 120)
KEEP_RUNS = 60
CACHE = ROOT / "work" / "runtime" / "forecast_cache.json"
CACHE_TTL_S = 3600.0               # a Lab forecast less than an hour old is shown at once, also after a restart
RUN_AT_IST_HOUR = 2                # 02:00 IST: the quietest hour for the desk
IST = 19800
ALPHA = 0.05


def engine_for(model: str) -> str:
    return "kronos" if "kronos" in model.lower() else "chronos"


def load(path: Optional[Path] = None) -> Dict[str, Any]:
    try:
        d = json.loads(Path(path or STORE).read_text(encoding="utf-8"))
        return d if isinstance(d.get("runs"), list) else {"runs": []}
    except (OSError, ValueError, AttributeError):
        return {"runs": []}


def _save(data: Dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def _row(model: str, symbol: str, out: Dict[str, Any], took: float) -> Dict[str, Any]:
    if out.get("status") != "OK":
        return {"model": model, "symbol": symbol, "status": "ERROR", "error": str(out.get("error", "failed"))[:200],
                "took_s": round(took, 1)}
    rule = out.get("rule") or {}
    keys = ("hit_rate", "hit_p_value", "n_effective", "up_share", "rank_ic", "mae", "mae_no_change", "mae_skill",
            "coverage_80", "origins", "eval_from", "eval_to", "last_close", "last_time", "latest")
    return {"model": model, "symbol": symbol, "status": "OK", **{k: out.get(k) for k in keys},
            "rule_return": rule.get("return"), "buy_hold": rule.get("buy_hold"), "took_s": round(took, 1)}


def run_board(klines: Callable[[str, str, int], list], run: Callable = runner.run,
              installed: Callable[[str], bool] = runner.installed, coins: Sequence[str] = COINS,
              models: Sequence[str] = MODELS, now: Optional[float] = None,
              progress: Callable[[str], None] = lambda _t: None,
              on_result: Callable[[str, str, Dict[str, Any]], None] = lambda *_a: None) -> Dict[str, Any]:
    """One night: every installed model on every coin, identical candles and origins. Never raises."""
    now = time.time() if now is None else now
    models = [m for m in models if installed(engine_for(m))]
    results: List[Dict[str, Any]] = []
    for i, sym in enumerate(coins):
        try:
            c = [b for b in klines(sym, INTERVAL, BARS) if b["open_time"] + STEP_S <= now]   # closed bars only
        except Exception as err:
            results += [{"model": m, "symbol": sym, "status": "ERROR", "error": f"candles: {type(err).__name__}"}
                        for m in models]
            continue
        for m in models:
            progress(f"{sym} ({i + 1}/{len(coins)}) · {LABELS.get(m, m)}")
            t0 = time.time()
            try:
                out = run(engine_for(m), "chronos_forecast.py",
                          {"candles": c, "interval": INTERVAL, "horizon": HORIZON, "context": 512, "eval_share": 0.3,
                           "max_origins": MAX_ORIGINS, "samples": 8, "fee_bps": 10.0, "model": m},
                          timeout=3600)
            except Exception as err:
                out = {"status": "ERROR", "error": f"{type(err).__name__}: {err}"}
            results.append(_row(m, sym, out, time.time() - t0))
            if out.get("status") == "OK":
                try:
                    on_result(sym, m, {**out, "symbol": sym, "interval": INTERVAL, "fee_bps": 10.0})
                except Exception:
                    pass
    return {"at": now, "interval": INTERVAL, "horizon": HORIZON, "bars": BARS, "max_origins": MAX_ORIGINS,
            "coins": list(coins), "models": list(models), "results": results}


def cache_key(symbol: str, interval: str, fee_bps: float, horizon: int, model: str) -> str:
    return f"{symbol}|{interval}|{float(fee_bps):g}|{int(horizon)}|{model}"


def cache_get(key: str, now: Optional[float] = None, path: Optional[Path] = None,
              ttl: float = CACHE_TTL_S) -> Optional[Dict[str, Any]]:
    """The stored forecast for `key` if it finished less than `ttl` seconds ago, with its finish time."""
    now = time.time() if now is None else now
    try:
        hit = json.loads(Path(path or CACHE).read_text(encoding="utf-8")).get(key)
    except (OSError, ValueError, AttributeError):
        return None
    if not hit or now - float(hit.get("at", 0)) >= ttl:
        return None
    return {**hit["result"], "job": "DONE", "finished_at": hit["at"], "cached": "disk"}


_cache_lock = threading.Lock()


def cache_put(key: str, result: Dict[str, Any], now: Optional[float] = None, path: Optional[Path] = None) -> None:
    """Store a finished forecast (OK results only). Entries older than a day are dropped on every write."""
    if result.get("status") != "OK":
        return
    now = time.time() if now is None else now
    path = Path(path or CACHE)
    with _cache_lock:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            data = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            data = {}
        data = {k: v for k, v in data.items() if now - float(v.get("at", 0)) < 86400}
        data[key] = {"at": now, "result": {k: v for k, v in result.items() if k not in ("job", "finished_at", "cached")}}
        _save(data, path)


def _p_greater(hits: float, n: int, p0: float) -> Optional[float]:
    """One-sided P(X >= hits) for X ~ Binomial(n, p0), normal approximation with continuity correction."""
    if n <= 0:
        return None
    p0 = min(max(p0, 1e-6), 1 - 1e-6)
    sd = math.sqrt(n * p0 * (1 - p0))
    z = (hits - 0.5 - n * p0) / sd
    return 0.5 * math.erfc(z / math.sqrt(2))


def leaderboard(run_rec: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Per model, pooled over the night's coins: hit rate vs the best constant call, with a Bonferroni verdict."""
    if not run_rec:
        return []
    models = run_rec.get("models") or sorted({r["model"] for r in run_rec.get("results", [])})
    bar = ALPHA / max(1, len(models))
    out = []
    for m in models:
        rows = [r for r in run_rec.get("results", []) if r["model"] == m and r.get("status") == "OK"
                and r.get("hit_rate") is not None and r.get("n_effective")]
        failed = sum(1 for r in run_rec.get("results", []) if r["model"] == m and r.get("status") != "OK")
        n = sum(int(r["n_effective"]) for r in rows)
        if not n:
            out.append({"model": m, "label": LABELS.get(m, m), "coins": 0, "failed": failed, "verdict": "no result"})
            continue
        hits = sum(r["hit_rate"] * r["n_effective"] for r in rows)
        base = sum(max(r["up_share"], 1 - r["up_share"]) * r["n_effective"] for r in rows) / n
        p = _p_greater(round(hits), n, base)
        hit = hits / n

        def avg(k):
            v = [r[k] for r in rows if r.get(k) is not None]
            return sum(v) / len(v) if v else None
        verdict = ("beats the best constant call" if p is not None and p < bar else
                   "no better than a constant call" if hit <= base else "ahead, but could be luck")
        out.append({"model": m, "label": LABELS.get(m, m), "coins": len(rows), "failed": failed,
                    "n_effective": n, "hit_rate": hit, "constant_hit": base, "p_value": p, "bonferroni_alpha": bar,
                    "verdict": verdict, "rank_ic": avg("rank_ic"), "mae_skill": avg("mae_skill"),
                    "coverage_80": avg("coverage_80"), "rule_return": avg("rule_return"),
                    "minutes": round(sum(r.get("took_s") or 0 for r in rows) / 60, 1)})
    return sorted(out, key=lambda d: (d.get("hit_rate") is None, -(d.get("hit_rate") or 0)))


def history(data: Dict[str, Any], limit: int = 30) -> List[Dict[str, Any]]:
    """Per night and model: the pooled hit rate and the constant-call rate (a trend, not a test)."""
    rows = []
    for rec in data.get("runs", [])[-limit:]:
        for d in leaderboard(rec):
            if d.get("hit_rate") is not None:
                rows.append({"at": rec["at"], "model": d["model"], "label": d["label"], "hit_rate": d["hit_rate"],
                             "constant_hit": d["constant_hit"], "mae_skill": d["mae_skill"]})
    return rows


def due(last_at: Optional[float], now: float, hour_ist: int = RUN_AT_IST_HOUR) -> bool:
    """True once per IST day, at or after `hour_ist`, if no run has finished since that hour today."""
    local = now + IST
    day_start = local - local % 86400
    slot = day_start + hour_ist * 3600 - IST          # today's slot, back in UTC seconds
    if now < slot:
        return False
    return last_at is None or last_at < slot


class ForecastBoard:
    def __init__(self, klines: Callable[[str, str, int], list], path: Optional[Path] = None, run: Callable = runner.run,
                 installed: Callable[[str], bool] = runner.installed, cache_path: Optional[Path] = None):
        self.klines, self.path, self.run, self.installed = klines, Path(path or STORE), run, installed
        self.cache_path = Path(cache_path) if cache_path else (self.path.parent / CACHE.name if path else CACHE)
        self._lock = threading.Lock()
        self.state: Dict[str, Any] = {"running": False, "progress": None, "started_at": None, "last_error": None}

    def available(self) -> bool:
        return self.installed("chronos") or self.installed("kronos")

    def refresh(self, now: Optional[float] = None) -> Dict[str, Any]:
        if not self._lock.acquire(blocking=False):
            return {"status": "BUSY"}
        try:
            self.state.update(running=True, started_at=time.time(), last_error=None, progress="starting")
            rec = run_board(self.klines, self.run, self.installed, now=now,
                            progress=lambda t: self.state.update(progress=t),
                            on_result=lambda sym, m, out: cache_put(cache_key(sym, INTERVAL, 10.0, HORIZON, m), out,
                                                                    path=self.cache_path))
            data = load(self.path)
            data["runs"] = (data.get("runs", []) + [rec])[-KEEP_RUNS:]
            _save(data, self.path)
            return {"status": "OK", "results": len(rec["results"])}
        except Exception as err:                       # a failed night is reported, never raised into the server
            self.state["last_error"] = f"{type(err).__name__}: {err}"[:200]
            return {"status": "ERROR", "error": self.state["last_error"]}
        finally:
            self.state.update(running=False, progress=None)
            self._lock.release()

    def run_async(self) -> bool:
        if self.state["running"] or not self.available():
            return False
        threading.Thread(target=self.refresh, name="forecast-board", daemon=True).start()
        return True

    def view(self) -> Dict[str, Any]:
        data = load(self.path)
        latest = data["runs"][-1] if data["runs"] else None
        return {"latest": latest, "board": leaderboard(latest), "history": history(data),
                "state": dict(self.state), "available": self.available(),
                "enabled": os.environ.get("ZILLERS_FORECAST_BOARD", "1") != "0",
                "schedule": f"daily at {RUN_AT_IST_HOUR:02d}:00 IST", "models": [LABELS[m] for m in MODELS],
                "coins": list(COINS), "method": __doc__}

    def start(self, check_every_s: float = 600.0) -> None:
        """Nightly loop. Off with ZILLERS_FORECAST_BOARD=0 or when no forecast engine is installed."""
        if os.environ.get("ZILLERS_FORECAST_BOARD", "1") == "0" or not self.available():
            return

        def loop():
            while True:
                time.sleep(check_every_s)
                runs = load(self.path).get("runs", [])
                if due(runs[-1]["at"] if runs else None, time.time()):
                    self.refresh()
        threading.Thread(target=loop, name="forecast-board-nightly", daemon=True).start()
