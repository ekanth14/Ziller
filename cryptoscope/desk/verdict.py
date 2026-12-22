"""Strategy verdict: a trial ledger, null tests, a clock gauntlet and a sealed (forward) holdout.

Ideas from 0xarchive-quant (trial ledger, deflated Sharpe over every trial, sealed holdout, flipped/random nulls,
clock gauntlet, verdict ladder, result hashes) and olaxbt/ai-market-maker (data pinned by hash). Independent code.

Ladder (each rung needs the one before it):
  LOSES_AFTER_COSTS  the Lab backtest (next-open fills, fee per side) does not make money, or < 5 trades
  FAILS_NULLS        the strategy does not beat its flipped twin (long exactly when it is flat), or at least 5 % of
                     500 random placements of the same trades (same count, same holding lengths, same exposure)
                     earn as much
  IN_SAMPLE_ONLY     the last 30 % of the bars lose money
  HOLDS_OOS          the deflated Sharpe, counting EVERY distinct strategy ever tried on this coin and interval
                     (the trial ledger), is below 0.95
  PASSES_DSR         deflated Sharpe >= 0.95
  PASSES_HOLDOUT /   only after SEAL: the strategy is committed with its code fingerprint; the holdout is the bars
  FAILS_HOLDOUT      that close AFTER the seal, so nothing could have been tuned on them. It opens once, when at
                     least `min_holdout_bars` have closed; the first result is stored and never re-rolled.
Clock gauntlet: the same strategy on the same span with the bar clock shifted (e.g. 1h bars built from 15m bars
starting at :00, :15, :30, :45). A result whose sign flips with the clock gets a "clock luck" note.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import math
import random
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
LEDGER_PATH = ROOT / "work" / "runtime" / "trial_ledger.db"
Candles = Sequence[Dict[str, float]]
RUNGS = ["LOSES_AFTER_COSTS", "FAILS_NULLS", "IN_SAMPLE_ONLY", "HOLDS_OOS", "PASSES_DSR"]
# target interval -> (finer interval it is rebuilt from, number of clock phases)
GAUNTLET = {"5m": ("1m", 5), "15m": ("5m", 3), "30m": ("5m", 6), "1h": ("15m", 4), "4h": ("1h", 4), "1d": ("4h", 6)}
STEP = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800}
SCHEMA = """
CREATE TABLE IF NOT EXISTS trials (
    symbol TEXT NOT NULL, interval TEXT NOT NULL, strategy TEXT NOT NULL, params TEXT NOT NULL, source TEXT NOT NULL,
    first_at REAL NOT NULL, last_at REAL NOT NULL, runs INTEGER NOT NULL, trade_sharpe REAL, trades INTEGER,
    total_return REAL, data_hash TEXT, result_hash TEXT,
    PRIMARY KEY (symbol, interval, strategy, params));
CREATE TABLE IF NOT EXISTS seals (
    symbol TEXT NOT NULL, interval TEXT NOT NULL, strategy TEXT NOT NULL, fee_bps REAL NOT NULL,
    sealed_at REAL NOT NULL, last_bar REAL NOT NULL, code_hash TEXT, verdict TEXT NOT NULL,
    opened_at REAL, holdout TEXT, opens INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (symbol, interval, strategy));
"""


# ---------------------------------------------------------------------------------------------------- ledger
class TrialLedger:
    """Every distinct strategy configuration tried on a coin + interval, by the Lab, a sweep or a verdict.
    Re-running the same configuration is counted in `runs` but is not a new trial."""

    def __init__(self, path: Path = LEDGER_PATH):
        self.path = Path(path)
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript(SCHEMA)
            db.commit()

    def _db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def log(self, symbol: str, interval: str, rows: Sequence[Dict[str, Any]], source: str) -> int:
        """rows: {strategy, params?, trade_sharpe?, trades?, total_return?, data_hash?, result_hash?}."""
        now = time.time()
        with self._lock, closing(self._db()) as db:
            for r in rows:
                db.execute(
                    "INSERT INTO trials VALUES (?,?,?,?,?,?,?,1,?,?,?,?,?) ON CONFLICT(symbol,interval,strategy,params) DO UPDATE SET "
                    "last_at=excluded.last_at, runs=runs+1, trade_sharpe=excluded.trade_sharpe, trades=excluded.trades, "
                    "total_return=excluded.total_return, data_hash=excluded.data_hash, result_hash=excluded.result_hash",
                    (symbol, interval, str(r["strategy"]), str(r.get("params") or ""), source, now, now,
                     _f(r.get("trade_sharpe")), r.get("trades"), _f(r.get("total_return")), r.get("data_hash"),
                     r.get("result_hash")))
            db.commit()
        return len(rows)

    def count(self, symbol: str, interval: str) -> int:
        with closing(self._db()) as db:
            return int(db.execute("SELECT count(*) FROM trials WHERE symbol=? AND interval=?", (symbol, interval)).fetchone()[0])

    def sharpe_variance(self, symbol: str, interval: str) -> Optional[float]:
        with closing(self._db()) as db:
            xs = [r[0] for r in db.execute("SELECT trade_sharpe FROM trials WHERE symbol=? AND interval=? AND "
                                           "trade_sharpe IS NOT NULL", (symbol, interval))]
        return float(np.var(xs, ddof=1)) if len(xs) >= 2 else None

    def summary(self, symbol: Optional[str] = None) -> Dict[str, Any]:
        cond, args = ("WHERE symbol=?", (symbol,)) if symbol else ("", ())
        with closing(self._db()) as db:
            by = [dict(r) for r in db.execute(f"SELECT symbol, interval, count(*) trials, sum(runs) runs, max(last_at) last_at "
                                              f"FROM trials {cond} GROUP BY symbol, interval ORDER BY trials DESC", args)]
            seals = [dict(r) for r in db.execute(f"SELECT symbol, interval, strategy, fee_bps, sealed_at, opened_at, opens, "
                                                 f"verdict, holdout FROM seals {cond} ORDER BY sealed_at DESC", args)]
        for s in seals:
            s["verdict"] = json.loads(s["verdict"]) if s["verdict"] else None
            s["holdout"] = json.loads(s["holdout"]) if s["holdout"] else None
        return {"markets": by, "seals": seals}

    # -- seals
    def seal(self, symbol, interval, strategy, fee_bps, last_bar, code_hash, verdict) -> Dict[str, Any]:
        with self._lock, closing(self._db()) as db:
            old = db.execute("SELECT * FROM seals WHERE symbol=? AND interval=? AND strategy=?",
                             (symbol, interval, strategy)).fetchone()
            if old:
                return {**dict(old), "already": True}
            db.execute("INSERT INTO seals (symbol, interval, strategy, fee_bps, sealed_at, last_bar, code_hash, verdict) "
                       "VALUES (?,?,?,?,?,?,?,?)", (symbol, interval, strategy, fee_bps, time.time(), last_bar, code_hash,
                                                    json.dumps(verdict)))
            db.commit()
            return dict(db.execute("SELECT * FROM seals WHERE symbol=? AND interval=? AND strategy=?",
                                   (symbol, interval, strategy)).fetchone())

    def get_seal(self, symbol, interval, strategy) -> Optional[Dict[str, Any]]:
        with closing(self._db()) as db:
            r = db.execute("SELECT * FROM seals WHERE symbol=? AND interval=? AND strategy=?", (symbol, interval, strategy)).fetchone()
        return dict(r) if r else None

    def sealed_count(self, symbol, interval) -> int:
        with closing(self._db()) as db:
            return int(db.execute("SELECT count(*) FROM seals WHERE symbol=? AND interval=?", (symbol, interval)).fetchone()[0])

    def store_holdout(self, symbol, interval, strategy, result: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """First open stores the result; later opens only count. Returns the stored row."""
        with self._lock, closing(self._db()) as db:
            cur = None
            if result is not None:
                cur = db.execute("UPDATE seals SET opened_at=?, holdout=?, opens=opens+1 WHERE symbol=? AND interval=? "
                                 "AND strategy=? AND holdout IS NULL",
                                 (time.time(), json.dumps(result), symbol, interval, strategy))
            if cur is None or cur.rowcount == 0:                # already opened: count the peek, keep the first result
                db.execute("UPDATE seals SET opens=opens+1 WHERE symbol=? AND interval=? AND strategy=? "
                           "AND holdout IS NOT NULL", (symbol, interval, strategy))
            db.commit()
            return dict(db.execute("SELECT * FROM seals WHERE symbol=? AND interval=? AND strategy=?",
                                   (symbol, interval, strategy)).fetchone())


def _f(x) -> Optional[float]:
    return float(x) if x is not None and isinstance(x, (int, float)) and math.isfinite(x) else None


_ledger: Optional[TrialLedger] = None


def ledger() -> TrialLedger:
    global _ledger
    if _ledger is None or _ledger.path != LEDGER_PATH:
        _ledger = TrialLedger(LEDGER_PATH)
    return _ledger


# ---------------------------------------------------------------------------------------------------- hashing
def data_hash(c: Candles) -> str:
    h = hashlib.sha256()
    for b in c:
        h.update(("%d|%.10g|%.10g|%.10g|%.10g|%.10g;" % (int(b["open_time"]), b["open"], b["high"], b["low"], b["close"],
                                                        b.get("volume", 0.0))).encode())
    return h.hexdigest()[:16]


def result_hash(pos: Sequence[int], metrics: Dict[str, Any]) -> str:
    keys = ("total_return", "sharpe", "trades", "max_drawdown")
    payload = "".join("1" if p else "0" for p in pos) + json.dumps({k: round(float(metrics.get(k) or 0), 10) for k in keys})
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def code_hash(fn: Callable) -> Optional[str]:
    """Fingerprint of a strategy's source; for a variant, of its base strategy and its filter as well."""
    try:
        parts = [f for f in (fn, getattr(fn, "base", None), getattr(fn, "on", None)) if f is not None]
        return hashlib.sha256("".join(inspect.getsource(f) for f in parts).encode()).hexdigest()[:16]
    except (OSError, TypeError):
        return None


def trade_sharpe(trades: Sequence[float]) -> Optional[float]:
    if len(trades) < 2:
        return None
    sd = float(np.std(trades, ddof=1))
    return float(np.mean(trades) / sd) if sd > 1e-12 else None


# ---------------------------------------------------------------------------------------------------- fast equity
def fast_return(o: np.ndarray, cl: np.ndarray, pos: np.ndarray, fee: float) -> float:
    """Total return with strategy_lab.backtest's rule (position from bar t-1 executed at bar t's open, `fee` per side,
    open trade marked at the last close). Same number as backtest()['total_return'] for the equity curve."""
    eq, cur = 1.0, 0
    for t in range(1, len(o)):
        want = pos[t - 1]
        if want and not cur:
            eq *= (cl[t] / o[t]) * (1 - fee)
            cur = 1
        elif not want and cur:
            eq *= (o[t] / cl[t - 1]) * (1 - fee)
            cur = 0
        elif cur:
            eq *= cl[t] / cl[t - 1]
    return eq - 1


def runs_and_gaps(pos: Sequence[int]) -> Tuple[List[int], List[int], int]:
    """Lengths of the long runs and the flat gaps; and whether the series starts long (1) or flat (0)."""
    runs, gaps, cur, n = [], [], None, 0
    for p in pos:
        p = 1 if p else 0
        if p == cur:
            n += 1
            continue
        if cur is not None:
            (runs if cur else gaps).append(n)
        cur, n = p, 1
    if cur is not None:
        (runs if cur else gaps).append(n)
    return runs, gaps, (1 if pos and pos[0] else 0)


def random_placement(pos: Sequence[int], rnd: random.Random) -> List[int]:
    """The same trades (count and holding lengths) and the same exposure, placed at random: the long runs and the
    flat gaps are shuffled and re-interleaved, so a run never touches another."""
    runs, gaps, _ = runs_and_gaps(pos)
    if not runs:
        return list(pos)
    rnd.shuffle(runs)
    # k runs need k-1 separating gaps of at least 1 bar; the spare flat bars F' are spread uniformly over the
    # k+1 slots (lead, k-1 interior, tail) by stars and bars: k cut points drawn from F'+k positions
    k, flat = len(runs), sum(gaps)
    spare = flat - (k - 1)
    if spare < 0:
        return list(pos)
    cuts = sorted(rnd.sample(range(spare + k), k))
    slots = [cuts[0]] + [cuts[i + 1] - cuts[i] - 1 for i in range(k - 1)] + [spare + k - 1 - cuts[-1]]
    out: List[int] = [0] * slots[0]
    for i, r in enumerate(runs):
        out += [1] * r
        out += [0] * (slots[i + 1] + (1 if i < k - 1 else 0))
    return out


# ---------------------------------------------------------------------------------------------------- data
ENDPOINTS = ("https://api.binance.com", "https://data-api.binance.vision")


def fetch_range(symbol: str, interval: str, start: float, end: Optional[float] = None, max_bars: int = 20000,
                get: Optional[Callable[[str], Any]] = None) -> List[Dict[str, float]]:
    """Closed and open candles from `start` (seconds) to `end`, paged 1,000 at a time (public Binance klines)."""
    def _get(path: str):
        err = None
        for base in ENDPOINTS:
            try:
                with urlopen(Request(base + path, headers={"User-Agent": "ZILLERS-Verdict/1.0"}), timeout=10) as r:  # noqa: S310
                    return json.loads(r.read().decode("utf-8"))
            except Exception as exc:
                err = exc
        raise RuntimeError(f"Candles unavailable: {type(err).__name__}")
    get = get or _get
    out: List[Dict[str, float]] = []
    t = int(start * 1000)
    end_ms = int((end or time.time()) * 1000)
    while t < end_ms and len(out) < max_bars:
        rows = get("/api/v3/klines?" + urlencode({"symbol": symbol, "interval": interval, "startTime": t,
                                                   "endTime": end_ms, "limit": 1000}))
        if not rows:
            break
        out += [{"open_time": r[0] / 1000.0, "open": float(r[1]), "high": float(r[2]), "low": float(r[3]),
                 "close": float(r[4]), "volume": float(r[5])} for r in rows]
        t = int(rows[-1][0]) + 1
        if len(rows) < 1000:
            break
    return out


def resample(fine: Candles, step: int, phase: int) -> List[Dict[str, float]]:
    """Bars of `step` seconds built from finer bars, with bucket boundaries shifted by `phase` seconds.
    Only complete buckets are kept."""
    if not fine:
        return []
    fine_step = int(round(fine[1]["open_time"] - fine[0]["open_time"])) if len(fine) > 1 else step
    need = max(1, step // max(1, fine_step))
    buckets: Dict[int, List[Dict[str, float]]] = {}
    for b in fine:
        k = int((b["open_time"] - phase) // step)
        buckets.setdefault(k, []).append(b)
    out = []
    for k in sorted(buckets):
        bs = buckets[k]
        if len(bs) != need:
            continue
        out.append({"open_time": float(k * step + phase), "open": bs[0]["open"], "high": max(x["high"] for x in bs),
                    "low": min(x["low"] for x in bs), "close": bs[-1]["close"], "volume": sum(x["volume"] for x in bs)})
    return out


# ---------------------------------------------------------------------------------------------------- verdict
def _bpy(interval: str) -> float:
    return 365 * 86400 / STEP[interval]


def evaluate(c: Candles, key: str, interval: str, fee_bps: float = 10.0, symbol: str = "TEST",
             n_random: int = 500, seed: int = 11, fine: Optional[Candles] = None, ledger_: Optional[TrialLedger] = None,
             log: bool = True) -> Dict[str, Any]:
    """Rungs LOSES_AFTER_COSTS .. PASSES_DSR on these candles; the clock gauntlet when `fine` bars are given."""
    from core.quant.validation import deflated_sharpe
    from cryptoscope.desk.strategy_lab import all_strategies, backtest
    strategies = all_strategies()
    if key not in strategies:
        raise ValueError("Unknown strategy")
    if interval not in STEP:
        raise ValueError("Unsupported interval")
    if len(c) < 150:
        raise ValueError("Need at least 150 bars")
    label, family, fn = strategies[key]
    led = ledger_ or ledger()
    pos = [1 if p else 0 for p in fn(c)]
    bpy = _bpy(interval)
    fee = fee_bps / 10000
    m = backtest(c, pos, fee_bps, bpy)
    trades = list((m.get("report") or {}).get("trade_returns") or [])
    dh, rh = data_hash(c), result_hash(pos, m)
    if log:
        led.log(symbol, interval, [{"strategy": key, "trade_sharpe": trade_sharpe(trades), "trades": m["trades"],
                                    "total_return": m["total_return"], "data_hash": dh, "result_hash": rh}], "verdict")
    o = np.array([b["open"] for b in c], float)
    cl = np.array([b["close"] for b in c], float)
    bh = cl[-1] / o[0] - 1

    flipped = [0 if p else 1 for p in pos]
    flip_ret = fast_return(o, cl, np.array(flipped), fee)
    rnd = random.Random(seed)
    rand = [fast_return(o, cl, np.array(random_placement(pos, rnd)), fee) for _ in range(n_random)] if any(pos) else []
    p_random = (1 + sum(1 for r in rand if r >= m["total_return"])) / (1 + len(rand)) if rand else 1.0

    n_trials = max(1, led.count(symbol, interval))
    dsr = deflated_sharpe(trades, n_trials, led.sharpe_variance(symbol, interval))
    checks = {
        "after_costs": {"pass": m["total_return"] > 0 and m["trades"] >= 5, "total_return": m["total_return"],
                        "trades": m["trades"], "buy_hold": bh},
        "nulls": {"pass": m["total_return"] > flip_ret and p_random <= 0.05, "flipped_return": flip_ret,
                  "random_p": p_random, "random_median": float(np.median(rand)) if rand else None,
                  "random_draws": len(rand)},
        "out_of_sample": {"pass": (m.get("out_of_sample_return") or 0) > 0, "in_sample_return": m.get("in_sample_return"),
                          "out_of_sample_return": m.get("out_of_sample_return")},
        "deflated_sharpe": {"pass": dsr["dsr"] >= 0.95, "dsr": dsr["dsr"], "trade_sharpe": dsr["sharpe"],
                            "trials": n_trials},
    }
    rung = 0
    for name in ("after_costs", "nulls", "out_of_sample", "deflated_sharpe"):
        if not checks[name]["pass"]:
            break
        rung += 1
    verdict = RUNGS[rung] if rung < 4 else "PASSES_DSR"
    notes = []
    gauntlet = clock_gauntlet(fine, fn, interval, fee_bps, c[0]["open_time"], c[-1]["open_time"]) if fine else None
    if gauntlet and gauntlet.get("phases"):
        rets = [p["total_return"] for p in gauntlet["phases"]]
        if any(r > 0 for r in rets) and any(r <= 0 for r in rets):
            notes.append("clock luck: the result changes sign when the bar clock moves")
            gauntlet["clock_luck"] = True
    if checks["deflated_sharpe"]["trials"] > 1 and not checks["deflated_sharpe"]["pass"] and checks["out_of_sample"]["pass"]:
        notes.append(f"{n_trials} strategies have been tried on {symbol} {interval}; the best of that many is expected "
                     f"to look good by luck")
    return {"status": "OK", "symbol": symbol, "interval": interval, "strategy": key, "label": label, "family": family,
            "fee_bps": fee_bps, "bars": len(c), "from": c[0]["open_time"], "to": c[-1]["open_time"],
            "verdict": verdict, "rung": rung, "ladder": RUNGS + ["PASSES_HOLDOUT"], "checks": checks,
            "sharpe": m["sharpe"], "max_drawdown": m["max_drawdown"], "gauntlet": gauntlet, "notes": notes,
            "data_hash": dh, "result_hash": rh, "code_hash": code_hash(fn), "sealable": rung >= 3,
            "seal": _seal_out(led.get_seal(symbol, interval, key)), "sealed_on_market": led.sealed_count(symbol, interval)}


def clock_gauntlet(fine: Candles, fn: Callable, interval: str, fee_bps: float, start: float, end: float) -> Dict[str, Any]:
    from cryptoscope.desk.strategy_lab import backtest
    if interval not in GAUNTLET:
        return {"phases": [], "note": f"no finer bars to shift the {interval} clock"}
    sub, k = GAUNTLET[interval]
    step = STEP[interval]
    phases = []
    for i in range(k):
        shift = i * (step // k)
        bars = [b for b in resample(fine, step, shift) if start <= b["open_time"] <= end + step]
        if len(bars) < 150:
            continue
        m = backtest(bars, [1 if p else 0 for p in fn(bars)], fee_bps, _bpy(interval))
        phases.append({"shift_s": shift, "bars": len(bars), "total_return": m["total_return"], "sharpe": m["sharpe"],
                       "trades": m["trades"]})
    rets = [p["total_return"] for p in phases]
    return {"built_from": sub, "phases": phases,
            "spread": (max(rets) - min(rets)) if rets else None, "clock_luck": False}


def run(symbol: str, interval: str, key: str, fee_bps: float = 10.0, klines: Optional[Callable] = None,
        gauntlet: bool = True, progress: Callable[[str], None] = lambda _t: None) -> Dict[str, Any]:
    """Fetch 1,000 bars (and the finer bars for the gauntlet) and evaluate."""
    from cryptoscope.desk.feed import fetch_klines
    klines = klines or fetch_klines
    progress("candles")
    c = [b for b in klines(symbol, interval, 1000)]
    c = c[:-1] if c and c[-1]["open_time"] + STEP[interval] > time.time() else c          # closed bars only
    fine = None
    if gauntlet and interval in GAUNTLET and c:
        progress(f"{GAUNTLET[interval][0]} bars for the clock gauntlet")
        try:
            fine = fetch_range(symbol, GAUNTLET[interval][0], c[0]["open_time"], c[-1]["open_time"] + STEP[interval] - 1,
                               max_bars=len(c) * (STEP[interval] // STEP[GAUNTLET[interval][0]]) + 2000)
        except Exception:
            fine = None
    progress("ladder, nulls and gauntlet")
    return evaluate(c, key, interval, fee_bps, symbol=symbol, fine=fine)


def seal(symbol: str, interval: str, key: str, fee_bps: float = 10.0, klines: Optional[Callable] = None) -> Dict[str, Any]:
    """Commit a strategy: only bars that close after this moment can open its holdout."""
    res = run(symbol, interval, key, fee_bps, klines=klines, gauntlet=False)
    if not res["sealable"]:
        return {"status": "REFUSED", "error": f"{res['verdict']}: only a strategy that holds out of sample is worth "
                                               f"spending a holdout on", "verdict": res}
    led = ledger()
    row = led.seal(symbol, interval, key, fee_bps, res["to"], res["code_hash"],
                   {k: res[k] for k in ("verdict", "rung", "data_hash", "result_hash", "bars")})
    return {"status": "OK", "sealed": row, "verdict": res}


def open_holdout(symbol: str, interval: str, key: str, min_holdout_bars: int = 100,
                 klines: Optional[Callable] = None) -> Dict[str, Any]:
    """Judge a sealed strategy on the bars that closed after its seal, once."""
    from cryptoscope.desk.strategy_lab import all_strategies, backtest
    led = ledger()
    s = led.get_seal(symbol, interval, key)
    if not s:
        return {"status": "NOT_SEALED", "error": "Seal the strategy first"}
    if s["holdout"]:
        row = led.store_holdout(symbol, interval, key, None)
        return {"status": "OK", "seal": _seal_out(row), "repeat": True,
                "note": f"opened {row['opens']} times; the first result stands"}
    fn = all_strategies()[key][2]
    now_hash = code_hash(fn)
    from cryptoscope.desk.feed import fetch_klines
    klines = klines or fetch_klines
    c = klines(symbol, interval, 1000)
    c = [b for b in c if b["open_time"] + STEP[interval] <= time.time()]
    after = [i for i, b in enumerate(c) if b["open_time"] > s["last_bar"]]
    if len(after) < min_holdout_bars:
        return {"status": "WAIT", "bars_after_seal": len(after), "need": min_holdout_bars,
                "ready_at": s["last_bar"] + (min_holdout_bars + 1) * STEP[interval],
                "error": f"{len(after)} of {min_holdout_bars} bars have closed since the seal"}
    k = after[0]
    pos = [1 if p else 0 for p in fn(c)]
    m = backtest(c, pos, s["fee_bps"], _bpy(interval))
    curve = m["curve"]
    hold_ret = curve[-1] / curve[k - 1] - 1
    bh = c[-1]["close"] / c[k]["open"] - 1
    entries = sum(1 for t in range(k, len(pos)) if pos[t] and not pos[t - 1])
    result = {"bars": len(c) - k, "from": c[k]["open_time"], "to": c[-1]["open_time"], "return": hold_ret,
              "buy_hold": bh, "entries": entries, "pass": hold_ret > 0,
              "verdict": "PASSES_HOLDOUT" if hold_ret > 0 else "FAILS_HOLDOUT",
              "code_changed": bool(s["code_hash"] and now_hash and s["code_hash"] != now_hash),
              "sealed_on_market": led.sealed_count(symbol, interval)}
    row = led.store_holdout(symbol, interval, key, result)
    return {"status": "OK", "seal": _seal_out(row), "repeat": False}


def _seal_out(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    out = dict(row)
    for k in ("verdict", "holdout"):
        out[k] = json.loads(out[k]) if out.get(k) else None
    return out


def log_lab(symbol: str, interval: str, candles: Candles, result: Dict[str, Any]) -> None:
    """Record every strategy the Lab just backtested as a trial (never raises)."""
    try:
        dh = data_hash(candles)
        rows = [{"strategy": r["key"], "trades": r.get("trades"), "total_return": r.get("total_return"),
                 "trade_sharpe": trade_sharpe((r.get("report") or {}).get("trade_returns") or []), "data_hash": dh}
                for r in result.get("results", []) if "error" not in r]
        ledger().log(symbol, interval, rows, "lab")
    except Exception:
        pass
