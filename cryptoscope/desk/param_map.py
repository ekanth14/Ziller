"""Parameter robustness map for Lab strategies (ideas from backtesting.py's `Backtest.optimize` heatmaps and
vectorbt's broadcast parameter sweeps; independent implementation, no code from either project).

Every Lab strategy runs with fixed, published parameters. This map asks: is that choice special? The
strategy is backtested on a 2-D grid of its two main parameters, with the same candles, fees and execution
as the Lab (decided on bar t's close, filled at bar t+1's open). All grid cells are backtested at once:
positions are stacked into one matrix and the returns are computed with array operations (vectorbt's
idea), which matches the Lab's own `backtest()` bar for bar.

What it reports
  heatmap        annualised Sharpe of every cell (and total return, trades, max drawdown)
  plateau        median Sharpe of the default's 8 neighbours / the default's Sharpe. Near or above 1 means
                 the default sits on a plateau; near 0 or negative means a lone peak that will not survive
                 small changes (overfitting risk)
  positive cells share of the grid with Sharpe > 0
  best cell DSR  the best cell's Deflated-Sharpe p-value with trials = cells searched. Picking the best
                 cell is a search; a high p means even the best is consistent with luck
Verdict ROBUST / FRAGILE / NO EDGE is descriptive only. Nothing here changes a strategy's parameters or
the promotion gate: choosing the best cell from this map would be exactly the overfitting it measures.
"""
from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional, Sequence

import numpy as np

Candles = Sequence[Dict[str, float]]

# strategy key -> (x name, x values, y name, y values); the defaults are always on the grid
GRIDS: Dict[str, tuple] = {
    "ema_cross":    ("fast", [6, 8, 10, 12, 15, 18, 21], "slow", [20, 26, 30, 40, 50, 60, 80]),
    "donchian":     ("entry", [10, 15, 20, 25, 30, 40, 55], "exit", [5, 7, 10, 15, 20]),
    "bollinger":    ("n", [10, 14, 20, 26, 30, 40], "k", [1.5, 1.75, 2.0, 2.25, 2.5, 3.0]),
    "rsi2":         ("entry", [5, 8, 10, 15, 20, 25], "trend", [50, 75, 100, 150, 200]),
    "keltner":      ("n", [10, 14, 20, 26, 30, 40], "mult", [1.0, 1.5, 2.0, 2.5, 3.0]),
    "ts_momentum":  ("look", [10, 15, 20, 30, 45, 60, 90], "trend", [20, 30, 50, 75, 100]),
    "golden_cross": ("fast", [20, 30, 40, 50, 60, 75], "slow", [100, 150, 200, 250]),
    "supertrend":   ("n", [7, 10, 14, 20, 30], "mult", [1.5, 2.0, 2.5, 3.0, 3.5, 4.0]),
    "vol_tsmom":    ("look", [10, 15, 20, 30, 45, 60], "enter_z", [0.5, 0.75, 1.0, 1.25, 1.5]),
    "vwap_revert":  ("n", [10, 14, 20, 30, 40], "k", [1.5, 2.0, 2.5, 3.0]),
}
INVALID = {"ema_cross": lambda p: p["fast"] >= p["slow"], "golden_cross": lambda p: p["fast"] >= p["slow"]}


def vector_backtest(c: Candles, positions: np.ndarray, fee_bps: float, bars_per_year: float) -> Dict[str, np.ndarray]:
    """Lab backtest for many position series at once (rows = parameter sets, columns = bars).

    Same rules as strategy_lab.backtest: the position decided on bar t-1's close is held over bar t, entries
    fill at bar t's open, exits at bar t's open, `fee_bps` per side."""
    P = np.asarray(positions, dtype=np.int8)
    k, n = P.shape
    o = np.array([b["open"] for b in c], float)
    cl = np.array([b["close"] for b in c], float)
    fee = fee_bps / 10000
    cur = P[:, :-1]                                             # held over bars 1..n-1
    prev = np.concatenate([np.zeros((k, 1), np.int8), P[:, :-2]], axis=1)
    entry, exit_, hold = (cur == 1) & (prev == 0), (cur == 0) & (prev == 1), (cur == 1) & (prev == 1)
    r = np.zeros((k, n - 1))
    r = np.where(entry, cl[1:] / o[1:] * (1 - fee) - 1, r)
    r = np.where(exit_, o[1:] / cl[:-1] * (1 - fee) - 1, r)
    r = np.where(hold, cl[1:] / cl[:-1] - 1, r)
    curve = np.cumprod(1 + r, axis=1)
    peak = np.maximum.accumulate(np.concatenate([np.ones((k, 1)), curve], axis=1), axis=1)[:, 1:]
    sd = r.std(axis=1, ddof=1)
    sharpe = np.where(sd > 0, r.mean(axis=1) / np.where(sd > 0, sd, 1) * math.sqrt(bars_per_year), 0.0)
    trades = entry.sum(axis=1)
    return {"returns": r, "sharpe": sharpe, "total_return": curve[:, -1] - 1,
            "max_drawdown": np.minimum((curve / peak - 1).min(axis=1), 0.0), "trades": trades,
            "exposure": cur.mean(axis=1)}


def _default_params(fn: Callable) -> Dict[str, Any]:
    import inspect
    return {k: v.default for k, v in inspect.signature(fn).parameters.items() if v.default is not inspect.Parameter.empty}


def run_map(c: Candles, key: str, interval: str = "1d", fee_bps: float = 10.0,
            progress: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    from core.quant.validation import deflated_sharpe
    from cryptoscope.desk.engine import INTERVALS, YEAR_SECONDS
    from cryptoscope.desk.strategy_lab import STRATEGIES
    if key not in GRIDS or key not in STRATEGIES:
        raise ValueError(f"no parameter grid for '{key}'")
    if interval not in INTERVALS:
        raise ValueError("Unsupported interval")
    if len(c) < 250:
        return {"status": "INSUFFICIENT_DATA", "bars": len(c), "required": 250}
    label, _family, fn = STRATEGIES[key]
    xn, xs, yn, ys = GRIDS[key]
    default = _default_params(fn)
    cells: List[Dict[str, Any]] = []
    rows: List[List[int]] = []
    for j, y in enumerate(ys):
        if progress:
            progress(f"{label}: {yn}={y} ({j + 1}/{len(ys)})")
        for x in xs:
            p = {xn: x, yn: y}
            if INVALID.get(key, lambda _: False)(p):
                cells.append({**p, "valid": False})
                continue
            cells.append({**p, "valid": True, "row": len(rows)})
            rows.append(list(fn(c, **p)))
    bpy = YEAR_SECONDS / INTERVALS[interval]
    res = vector_backtest(c, np.array(rows), fee_bps, bpy)
    for cell in cells:
        if cell.get("valid"):
            i = cell.pop("row")
            cell.update(sharpe=float(res["sharpe"][i]), total_return=float(res["total_return"][i]),
                        max_drawdown=float(res["max_drawdown"][i]), trades=int(res["trades"][i]),
                        exposure=float(res["exposure"][i]))
    valid = [x for x in cells if x.get("valid")]
    grid = {(x[xn], x[yn]): x for x in valid}
    d = grid.get((default.get(xn), default.get(yn)))
    xi, yi = xs.index(d[xn]) if d else None, ys.index(d[yn]) if d else None
    neigh = [grid[(xs[a], ys[b])]["sharpe"] for a in range(len(xs)) for b in range(len(ys))
             if d and (a, b) != (xi, yi) and abs(a - xi) <= 1 and abs(b - yi) <= 1 and (xs[a], ys[b]) in grid]
    best = max(valid, key=lambda x: x["sharpe"])
    best_i = [i for i, x in enumerate(c for c in cells if c.get("valid")) if x is best][0]
    dsr = deflated_sharpe(list(res["returns"][best_i][res["returns"][best_i] != 0]), n_trials=len(valid))
    sharpes = np.array([x["sharpe"] for x in valid])
    plateau = (float(np.median(neigh)) / d["sharpe"]) if d and neigh and d["sharpe"] > 0 else None
    positive = float((sharpes > 0).mean())
    if not d or d["sharpe"] <= 0:
        verdict = "NO EDGE" if positive < 0.5 else "DEFAULT WEAK"
    elif plateau is not None and plateau >= 0.5 and positive >= 0.6:
        verdict = "ROBUST"
    else:
        verdict = "FRAGILE"
    rank = float((sharpes < d["sharpe"]).mean()) if d else None
    return {"status": "OK", "key": key, "label": label, "interval": interval, "bars": len(c), "fee_bps": fee_bps,
            "x": {"name": xn, "values": xs}, "y": {"name": yn, "values": ys}, "default": {xn: default.get(xn), yn: default.get(yn)},
            "cells": cells, "default_cell": d, "best_cell": best, "neighbours_median_sharpe": float(np.median(neigh)) if neigh else None,
            "plateau": plateau, "positive_share": positive, "default_percentile": rank, "median_sharpe": float(np.median(sharpes)),
            "best_dsr_p": dsr["p_value"], "trials": len(valid), "verdict": verdict, "method": __doc__.strip()}


def available() -> List[Dict[str, str]]:
    from cryptoscope.desk.strategy_lab import STRATEGIES
    return [{"key": k, "label": STRATEGIES[k][0], "x": g[0], "y": g[2]} for k, g in GRIDS.items() if k in STRATEGIES]
