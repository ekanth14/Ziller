"""Interval scout: which candle interval, if any, gives the Lab strategies a provable edge after fees.

The fleet trades on 15-minute candles because that was the default, not because it was tested. The scout tests the
same question for every interval (1m, 5m, 15m, 30m, 1h, 4h, 1d) the honest way, and only lets a result change what
the fleet trades when it passes the Lab's existing promotion gate.

Method, per coin and interval
  Data       Binance spot candles, closed bars only. 1m / 5m / 15m get the same BAR_BUDGET (4,320 bars): 3 days of 1m,
             15 days of 5m, 45 days of 15m. 30m / 1h / 4h / 1d are built from 15m candles (UTC-aligned, complete
             groups only) over min(4,320 bars, REPLAY_DAYS = 365 days): 90 days of 30m, 180 days of 1h, 365 days of
             4h and 1d. One 15m download per coin serves all of them.
  Signals    Every Lab candidate (strategy_lab.STRATEGIES plus the regime-gated variants) on that interval. An entry is
             a bar where the position turns 0 -> 1, decided on the bar's close (no look-ahead).
  Trades     Exactly the trade the bot would place, fee >= 10 bp per side (strategy_lab.gate_candidates):
               15m:          StrategyBot's SCALP bracket from ATR14% of 15m bars, time limit 16 x 15 min.
               30m ... 1d:   replayed on 15m bars as the live bot trades them. LabSignalBot emits the entry when the
                             slow bar closes; StrategyBot sizes the bracket from the ATR of its own 15m candles and
                             counts the time limit in 15m bars. So the slow position is carried onto the 15m grid (it
                             flips on the 15m bar that closes with the slow bar, entry at the next 15m open) and the
                             15m gate runs on it. Gating on the slow bars themselves would size stops from a 4h / 1d
                             ATR the bot never uses.
               1m / 5m:      the native gate, as the learning agent's scalper search uses (bracket from that
                             interval's ATR; live trades size from 15m ATR, a known difference owned by that search).
  Gate       Unchanged Lab promotion gate: >= 100 out-of-sample trades, Deflated Sharpe p < 0.05, PBO < 0.30,
             expectancy after fees > 0, and decisions that do not change when the future is cut away.
  Selection  Picking the best interval is itself a search, and the best of many backtests looks good by luck
             (Bailey & Lopez de Prado 2014, "The Deflated Sharpe Ratio"). So the Deflated Sharpe of every candidate
             is deflated by ALL trials of the run: strategies x intervals x coins, not only that interval's strategies.
             This is stricter than the daily searches in learning/adapt.py, never looser.

Ranking and recommendation
  Per interval: number of gate passes, share of candidates with positive out-of-sample expectancy after fees
  ("breadth", descriptive only), median expectancy, the best expectancy among candidates with >= 100 OOS trades
  (the gate's sample floor), and the closest candidate (lowest DSR p among those with >= 30 OOS trades; with fewer
  trades a Deflated Sharpe is noise).
  Recommended interval for a coin = the one with the most passes (ties: higher mean expectancy of the passes).
  With no pass anywhere there is NO recommendation: the fleet keeps 15m and the report says nothing proved an edge.

What it changes
  Passes on 30m / 1h / 4h / 1d are recorded in work/runtime/promoted_strategies.json (strategy_lab.record_promotions,
  replacing that coin's earlier entries for those intervals, so strategies that stop passing are demoted).
  LabSignalBot then trades them after each such bar closes; every downstream gate (debate, meta-label, RiskBot,
  sizing) still applies. 1m / 5m / 15m promotions stay owned by the learning agent's daily scalper and strategy
  searches, so the two never overwrite each other; the scout only reports on those intervals.
  Paper / testnet only, like the rest of the fleet. Past results do not predict future returns.

Evidence behind the design: costs dominate short intervals (in published Bitcoin tests with 0.1% costs, intraday
rules below ~30 minutes rarely survive; technical-rule profitability changes far more with costs on 1-minute than on
daily data), intraday crypto predictability exists but is weak (Shen, Urquhart & Wang 2022, Financial Review), and
testing many rules without a data-snooping correction overstates results (White 2000; Hansen 2005).

Run:  python -m cryptoscope.desk.interval_scout --symbols BTCUSDT ETHUSDT SOLUSDT [--no-record]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from cryptoscope.desk.engine import INTERVALS

ROOT = Path(__file__).resolve().parents[2]
REPORT_PATH = ROOT / "work" / "runtime" / "interval_scout.json"
SCOUT_INTERVALS = ("1m", "5m", "15m", "30m", "1h", "4h", "1d")
RECORDS = ("30m", "1h", "4h", "1d")            # intervals whose promotions the scout owns
REPLAY = ("30m", "1h", "4h", "1d")             # entries on these are replayed on 15m bars, as the live bot trades them
BASE, BASE_S = "15m", 900
REPLAY_DAYS = 365
BAR_BUDGET = 4320
MIN_BARS = 300
CLOSEST_MIN_TRADES = 30                         # a "closest" candidate needs this many OOS trades to mean anything


def history_days(interval: str, bars: int = BAR_BUDGET) -> float:
    days = bars * INTERVALS[interval] / 86400
    return min(days, REPLAY_DAYS) if interval in REPLAY else days


def resample(c: Sequence[Dict[str, float]], seconds: int, base_s: int = BASE_S) -> List[Dict[str, float]]:
    """Aggregate base-interval candles into UTC-aligned bars of `seconds`; only complete groups are kept."""
    per = seconds // base_s
    out: List[Dict[str, float]] = []
    group: List[Dict[str, float]] = []

    def flush():
        if len(group) == per:
            start = group[0]["open_time"] - group[0]["open_time"] % seconds
            if all(g["open_time"] == start + k * base_s for k, g in enumerate(group)):
                out.append({"open_time": start, "open": group[0]["open"], "high": max(g["high"] for g in group),
                            "low": min(g["low"] for g in group), "close": group[-1]["close"],
                            "volume": sum(g.get("volume", 0.0) for g in group)})
    for b in c:
        if group and b["open_time"] - b["open_time"] % seconds != group[0]["open_time"] - group[0]["open_time"] % seconds:
            flush()
            group = []
        group.append(b)
    flush()
    return out


def carry_to_base(slow: Sequence[Dict[str, float]], pos: Sequence[int], base: Sequence[Dict[str, float]],
                  seconds: int, base_s: int = BASE_S) -> List[int]:
    """The slow position as the live bot holds it on the base grid: a slow bar's position takes effect on the base
    bar that closes with it (decided on that close, traded from the next base open) and lasts until the next slow
    close. Base bars before the first slow close are flat."""
    out = [0] * len(base)
    j_of_close = {b["open_time"] + base_s: j for j, b in enumerate(base)}
    marks = sorted((j_of_close[s["open_time"] + seconds], int(p)) for s, p in zip(slow, pos)
                   if s["open_time"] + seconds in j_of_close)
    for (j, p), nxt in zip(marks, marks[1:] + [(len(base), 0)]):
        for t in range(j, nxt[0]):
            out[t] = p
    return out


def candidate_keys() -> List[str]:
    from cryptoscope.desk.strategy_lab import REGIME_STRATEGIES, STRATEGIES
    return list(STRATEGIES) + list(REGIME_STRATEGIES)


def evaluate_interval(c: Sequence[Dict[str, float]], interval: str, keys: Sequence[str], fee_bps: float,
                      n_trials: int) -> Dict[str, Any]:
    """Gate every candidate on one coin and interval. The result has the shape strategy_lab.record_promotions reads."""
    from cryptoscope.desk.strategy_lab import _refuse_lookahead, all_strategies, gate_candidates, position_runner
    if len(c) < MIN_BARS:
        return {"status": "INSUFFICIENT_DATA", "interval": interval, "bars": len(c), "required": MIN_BARS}
    strategies = all_strategies()
    positions, rows, errors, run = {}, [], [], position_runner(c)
    for key in keys:
        if key not in strategies:
            continue
        try:
            positions[key] = list(run(strategies[key][2]))
        except Exception as exc:           # one broken strategy never stops the scout
            errors.append({"key": key, "error": type(exc).__name__})
    try:
        gate = gate_candidates(c, positions, interval, fee_bps, n_trials=n_trials)
    except Exception as exc:               # a gate that fails to run must never look like a pass
        return {"status": "ERROR", "interval": interval, "bars": len(c), "error": type(exc).__name__}
    for key in positions:
        label, family, fn = strategies[key]
        g = gate["candidates"].get(key) or {"passed": False, "reasons": ["not evaluated"]}
        if g.get("passed"):
            _refuse_lookahead(g, fn, c)
        rows.append({"key": key, "label": label, "family": family, "gate": g})
    return {"status": "OK", "interval": interval, "bars": len(c), "from": c[0]["open_time"], "to": c[-1]["open_time"],
            "results": rows, "errors": errors,
            "gate": {k: v for k, v in gate.items() if k != "candidates"}}


def evaluate_replay(base: Sequence[Dict[str, float]], interval: str, keys: Sequence[str], fee_bps: float,
                    n_trials: int) -> Dict[str, Any]:
    """Gate a slow interval's candidates on the 15m grid, as the live bot trades them (see "Trades" above).
    The result keeps `interval` = the slow interval, so record_promotions files it under that interval."""
    from cryptoscope.desk.strategy_lab import _refuse_lookahead, all_strategies, gate_candidates, position_runner
    seconds = INTERVALS[interval]
    slow = resample(base, seconds)
    if len(slow) < MIN_BARS:
        return {"status": "INSUFFICIENT_DATA", "interval": interval, "bars": len(slow), "required": MIN_BARS}
    base = [b for b in base if b["open_time"] >= slow[0]["open_time"]]
    strategies = all_strategies()
    positions, rows, errors, run = {}, [], [], position_runner(slow)
    for key in keys:
        if key not in strategies:
            continue
        try:
            positions[key] = carry_to_base(slow, list(run(strategies[key][2])), base, seconds)
        except Exception as exc:           # one broken strategy never stops the scout
            errors.append({"key": key, "error": type(exc).__name__})
    try:
        gate = gate_candidates(base, positions, BASE, fee_bps, n_trials=n_trials)
    except Exception as exc:               # a gate that fails to run must never look like a pass
        return {"status": "ERROR", "interval": interval, "bars": len(slow), "error": type(exc).__name__}
    for key in positions:
        label, family, fn = strategies[key]
        g = gate["candidates"].get(key) or {"passed": False, "reasons": ["not evaluated"]}
        if g.get("passed"):
            _refuse_lookahead(g, fn, slow)    # the strategy's decisions on its own bars must not use the future
        rows.append({"key": key, "label": label, "family": family, "gate": g})
    return {"status": "OK", "interval": interval, "bars": len(slow), "from": slow[0]["open_time"],
            "to": slow[-1]["open_time"], "replayed_on": BASE, "base_bars": len(base),
            "results": rows, "errors": errors, "gate": {k: v for k, v in gate.items() if k != "candidates"}}


def summarize(res: Dict[str, Any]) -> Dict[str, Any]:
    """Per-interval numbers for the report (no curves, no per-trade data)."""
    if res.get("status") != "OK":
        return {k: res.get(k) for k in ("status", "interval", "bars", "required", "error")}
    gates = [(r["key"], r["gate"]) for r in res["results"]]
    exp = [g["expectancy"] for _, g in gates if g.get("expectancy") is not None]
    passed = [(k, g) for k, g in gates if g.get("passed")]
    scored = [(k, g) for k, g in gates if (g.get("oos_trades") or 0) >= CLOSEST_MIN_TRADES]
    best = min(scored, key=lambda kg: (kg[1].get("dsr_p", 1.0), -(kg[1].get("expectancy") or -9)), default=None)
    from cryptoscope.desk.strategy_lab import GATE
    big = [(k, g) for k, g in gates if (g.get("oos_trades") or 0) >= GATE["min_oos_trades"] and g.get("expectancy") is not None]
    top = max(big, key=lambda kg: kg[1]["expectancy"], default=None)
    return {"status": "OK", "interval": res["interval"], "bars": res["bars"], "from": res["from"], "to": res["to"],
            "days": round((res["to"] - res["from"]) / 86400 + INTERVALS[res["interval"]] / 86400, 1),
            "candidates": len(gates), "pbo": res["gate"].get("pbo"), "fee_bps": res["gate"].get("fee_bps"),
            "replayed_on": res.get("replayed_on"), "time_limit_bars": res["gate"].get("horizon_bars"),
            "passed": [k for k, _ in passed],
            "passed_mean_expectancy": statistics.fmean(g["expectancy"] for _, g in passed) if passed else None,
            "breadth": (sum(e > 0 for e in exp) / len(exp)) if exp else None,
            "median_expectancy": statistics.median(exp) if exp else None,
            "best_expectancy_100": None if top is None else {"strategy": top[0], "expectancy": top[1]["expectancy"],
                                                             "oos_trades": top[1]["oos_trades"]},
            "closest": None if best is None else {"strategy": best[0], **{k: best[1].get(k) for k in (
                "oos_trades", "expectancy", "win_rate", "dsr_p", "pbo", "reasons")}}}


def recommend(per_interval: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """The interval with the most gate passes (ties: higher mean expectancy), or none."""
    ok = [s for s in per_interval.values() if s.get("status") == "OK"]
    winners = [s for s in ok if s["passed"]]
    if not winners:
        near = sorted((s for s in ok if s.get("closest")), key=lambda s: s["closest"].get("dsr_p", 1.0))
        return {"interval": None, "why": "no interval passed the promotion gate after fees and the multiple-testing "
                "correction; keep the current interval", "closest": near[0]["interval"] if near else None}
    top = max(winners, key=lambda s: (len(s["passed"]), s["passed_mean_expectancy"] or 0.0))
    return {"interval": top["interval"], "passes": len(top["passed"]),
            "mean_expectancy": top["passed_mean_expectancy"],
            "why": f"{len(top['passed'])} strategy(ies) passed the gate on {top['interval']} bars"}


def _closed(c: List[Dict[str, float]], interval: str, now: float) -> List[Dict[str, float]]:
    return [b for b in c if b["open_time"] + INTERVALS[interval] <= now]


def _peak_rss_mb() -> Optional[float]:
    try:
        import psutil
        return round(psutil.Process(os.getpid()).memory_info().rss / 1e6, 1)
    except Exception:
        return None


def run_scout(symbols: Sequence[str], fetch: Optional[Callable] = None, fee_bps: float = 10.0,
              intervals: Sequence[str] = SCOUT_INTERVALS, keys: Optional[Sequence[str]] = None,
              now: Optional[float] = None, record: bool = True, promoted_path: Optional[Path] = None,
              report_path: Optional[Path] = REPORT_PATH, bar_budget: int = BAR_BUDGET,
              progress: Callable[[str], None] = lambda _t: None) -> Dict[str, Any]:
    """Scout every (coin, interval). One coin-interval at a time, so memory stays near one candle set (~200 MB)."""
    from cryptoscope.desk.strategy_lab import record_promotions
    if fetch is None:
        from cryptoscope.learning.features import klines as fetch
    bad = [iv for iv in intervals if iv not in INTERVALS]
    if bad:
        raise ValueError(f"unsupported interval(s): {', '.join(bad)}")
    now = time.time() if now is None else float(now)
    keys = list(keys or candidate_keys())
    n_trials = max(1, len(keys) * len(intervals) * len(symbols))
    started, rss = time.time(), [_peak_rss_mb() or 0.0]
    coins: Dict[str, Any] = {}
    replay = [iv for iv in intervals if iv in REPLAY]
    base_days = max([history_days(iv, bar_budget) for iv in replay] + ([history_days(BASE, bar_budget)] if BASE in intervals else []),
                    default=0.0)
    for sym in symbols:
        per: Dict[str, Dict[str, Any]] = {}
        base: Optional[List[Dict[str, float]]] = None
        base_error: Optional[str] = None
        if replay:
            progress(f"interval scout {sym} {BASE} candles ({base_days:g} days)")
            try:
                base = _closed(fetch(sym, BASE, now - base_days * 86400, now), BASE, now)
            except Exception as exc:
                base_error = f"{type(exc).__name__}: {exc}"[:160]
        for iv in intervals:
            progress(f"interval scout {sym} {iv}")
            t0 = time.time()
            try:
                if iv in REPLAY:
                    if base is None:
                        raise RuntimeError(base_error or "15m candles unavailable")
                    start = now - history_days(iv, bar_budget) * 86400
                    res = evaluate_replay([b for b in base if b["open_time"] >= start], iv, keys, fee_bps, n_trials)
                else:
                    if iv == BASE and base is not None:
                        c = base[-bar_budget:]
                    else:
                        c = _closed(fetch(sym, iv, now - bar_budget * INTERVALS[iv], now), iv, now)
                    res = evaluate_interval(c, iv, keys, fee_bps, n_trials)
            except Exception as exc:      # one coin / interval failing never stops the scout
                res = {"status": "ERROR", "interval": iv, "error": f"{type(exc).__name__}: {exc}"[:160]}
            if record and iv in RECORDS and res.get("status") == "OK" and res["gate"].get("status") == "OK":
                record_promotions(res, sym, path=promoted_path, keys=set(keys))
            per[iv] = {**summarize(res), "seconds": round(time.time() - t0, 1)}
            rss.append(_peak_rss_mb() or 0.0)
            del res
        del base
        coins[sym] = {"intervals": per, "recommendation": recommend(per)}
    totals: Dict[str, Dict[str, Any]] = {}
    for iv in intervals:
        rows = [coins[s]["intervals"][iv] for s in symbols if coins[s]["intervals"][iv].get("status") == "OK"]
        totals[iv] = {"coins": len(rows), "passed": sum(len(r["passed"]) for r in rows),
                      "breadth": statistics.fmean(r["breadth"] for r in rows if r["breadth"] is not None)
                      if any(r["breadth"] is not None for r in rows) else None,
                      "median_expectancy": statistics.median([r["median_expectancy"] for r in rows
                                                              if r["median_expectancy"] is not None] or [math.nan])}
    report = {"at": now, "symbols": list(symbols), "intervals": list(intervals), "fee_bps": max(10.0, fee_bps),
              "bar_budget": bar_budget, "replay_days": REPLAY_DAYS,
              "replayed_on": {iv: BASE for iv in replay}, "candidates_per_interval": len(keys), "n_trials": n_trials,
              "recorded_intervals": [iv for iv in RECORDS if iv in intervals] if record else [],
              "coins": coins, "by_interval": totals,
              "runtime": {"seconds": round(time.time() - started, 1), "peak_rss_mb": max(rss)},
              "method": __doc__.split("Method, per coin and interval", 1)[1].split("Run:", 1)[0].strip()}
    if report_path is not None:
        try:
            p = Path(report_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
            os.replace(tmp, p)
        except OSError as exc:            # a read-only disk must not lose the result
            report["write_error"] = type(exc).__name__
    return report


def _fmt(v, pct=False, d=2):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "-"
    return f"{v * 100:+.{d}f}%" if pct else f"{v:.{d}f}"


def print_report(report: Dict[str, Any]) -> None:
    print(f"Interval scout: {', '.join(report['symbols'])} | {report['candidates_per_interval']} candidates x "
          f"{len(report['intervals'])} intervals | DSR deflated by {report['n_trials']} trials | fee "
          f"{report['fee_bps']:g} bp/side | {report['runtime']['seconds']} s, peak {report['runtime']['peak_rss_mb']} MB")
    for sym, d in report["coins"].items():
        print(f"\n{sym}")
        print(f"  {'iv':4} {'days':>7} {'bars':>5} {'pass':>4} {'breadth':>8} {'median exp':>10} {'best exp*':>9}  "
              f"closest (strategy, OOS trades, exp, DSR p)")
        for iv, s in d["intervals"].items():
            if s.get("status") != "OK":
                print(f"  {iv:4} {s.get('status')} {s.get('error') or ''} bars={s.get('bars')}")
                continue
            cl = s["closest"] or {}
            b100 = (s.get("best_expectancy_100") or {}).get("expectancy")
            print(f"  {iv:4} {s['days']:7.1f} {s['bars']:5d} {len(s['passed']):4d} {_fmt(s['breadth'], True, 0):>8} "
                  f"{_fmt(s['median_expectancy'], True):>10} {_fmt(b100, True):>9}  {cl.get('strategy')}, {cl.get('oos_trades')}, "
                  f"{_fmt(cl.get('expectancy'), True)}, {_fmt(cl.get('dsr_p'))}")
        r = d["recommendation"]
        print(f"  -> {r['interval'] or 'no interval'}: {r['why']}")
    if report.get("replayed_on"):
        print(f"\nEntries on {', '.join(report['replayed_on'])} are replayed on 15m bars with the live bot's bracket "
              f"(15m ATR, 16 x 15m time limit), over at most {report.get('replay_days')} days.")
    print("* best expectancy per trade, after fees, among candidates with >= 100 out-of-sample trades")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--symbols", nargs="+", default=["BTCUSDT", "ETHUSDT", "SOLUSDT"])
    ap.add_argument("--intervals", nargs="+", default=list(SCOUT_INTERVALS))
    ap.add_argument("--fee-bps", type=float, default=10.0)
    ap.add_argument("--bars", type=int, default=BAR_BUDGET)
    ap.add_argument("--no-record", action="store_true", help="report only; do not change promoted strategies")
    a = ap.parse_args(argv)
    rep = run_scout([s.upper() for s in a.symbols], fee_bps=a.fee_bps, intervals=a.intervals, bar_budget=a.bars,
                    record=not a.no_record, progress=lambda t: print(t, flush=True))
    print_report(rep)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
