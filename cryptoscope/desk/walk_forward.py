"""Walk-forward optimisation of a Lab strategy's two main parameters (ideas from freqtrade hyperopt and Jesse's
optimiser, done the honest way; independent implementation).

Anchored walk-forward: the history after the warm-up is cut into `folds` consecutive test windows. For each window
the parameter cell with the best Sharpe on ALL bars before it is chosen (no peeking), then traded on that window
only. The test windows are stitched into one out-of-sample record, which is compared with the Lab's default
parameters over exactly the same windows.

Reported
  OOS Sharpe / return    stitched walk-forward record vs the default parameters
  WF efficiency          mean test Sharpe / mean train Sharpe of the chosen cells (Pardo: > 0.5 is healthy)
  parameter stability    how often the chosen cell changed between windows
  DSR p                  Deflated Sharpe of the stitched record with trials = every cell searched: choosing the
                         best of many cells is a search, and only a low p means it beat luck
Nothing here changes a strategy's parameters or the promotion gate.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List

import numpy as np


def _sharpe(r: np.ndarray, ppy: float) -> float:
    sd = r.std(ddof=1) if len(r) > 1 else 0.0
    return float(r.mean() / sd * math.sqrt(ppy)) if sd > 0 else 0.0


def run_walk_forward(c, key: str, interval: str = "1d", fee_bps: float = 10.0, folds: int = 5,
                     min_train: int = 250) -> Dict[str, Any]:
    from core.quant.validation import deflated_sharpe
    from cryptoscope.desk.engine import INTERVALS, YEAR_SECONDS
    from cryptoscope.desk.param_map import GRIDS, INVALID, _default_params, vector_backtest
    from cryptoscope.desk.strategy_lab import STRATEGIES
    if key not in GRIDS or key not in STRATEGIES:
        raise ValueError(f"no parameter grid for '{key}'")
    if interval not in INTERVALS:
        raise ValueError("Unsupported interval")
    n = len(c)
    if n < min_train + folds * 30:
        return {"status": "INSUFFICIENT_DATA", "bars": n, "required": min_train + folds * 30}
    label, _f, fn = STRATEGIES[key]
    xn, xs, yn, ys = GRIDS[key]
    default = _default_params(fn)
    cells, rows = [], []
    for y in ys:
        for x in xs:
            p = {xn: x, yn: y}
            if INVALID.get(key, lambda _: False)(p):
                continue
            cells.append(p)
            rows.append(list(fn(c, **p)))          # causal rules: positions on the full history = live positions
    ppy = YEAR_SECONDS / INTERVALS[interval]
    R = vector_backtest(c, np.array(rows), fee_bps, ppy)["returns"]          # cells x (n - 1)
    d_idx = next((i for i, p in enumerate(cells) if p == {xn: default.get(xn), yn: default.get(yn)}), None)
    edges = [min_train + round((n - 1 - min_train) * k / folds) for k in range(folds + 1)]
    windows, wf, dflt, chosen = [], [], [], []
    for a, b in zip(edges, edges[1:]):
        train = R[:, :a]
        scores = np.array([_sharpe(row, ppy) for row in train])
        best = int(np.argmax(scores))
        test_best, test_def = R[best, a:b], (R[d_idx, a:b] if d_idx is not None else np.zeros(b - a))
        wf.append(test_best)
        dflt.append(test_def)
        chosen.append(best)
        windows.append({"from": c[a]["open_time"], "to": c[min(b, n - 1)]["open_time"], "params": cells[best],
                        "train_sharpe": float(scores[best]), "test_sharpe": _sharpe(test_best, ppy),
                        "test_return": float(np.prod(1 + test_best) - 1),
                        "default_test_return": float(np.prod(1 + test_def) - 1), "default_test_sharpe": _sharpe(test_def, ppy)})
    oos, oos_def = np.concatenate(wf), np.concatenate(dflt)
    dsr = deflated_sharpe(list(oos[oos != 0]), n_trials=len(cells))
    train_mean = np.mean([w["train_sharpe"] for w in windows])
    efficiency = float(np.mean([w["test_sharpe"] for w in windows]) / train_mean) if train_mean > 0 else None
    changes = sum(1 for p, q in zip(chosen, chosen[1:]) if p != q)
    wf_sharpe, def_sharpe = _sharpe(oos, ppy), _sharpe(oos_def, ppy)
    if dsr["p_value"] < 0.05 and wf_sharpe > def_sharpe:
        verdict = "OPTIMISATION HELPS"
    elif wf_sharpe > def_sharpe:
        verdict = "BETTER, NOT SIGNIFICANT"
    else:
        verdict = "DEFAULTS ARE AS GOOD"
    return {"status": "OK", "key": key, "label": label, "interval": interval, "bars": n, "fee_bps": fee_bps, "folds": folds,
            "cells": len(cells), "default": {xn: default.get(xn), yn: default.get(yn)}, "windows": windows,
            "oos_sharpe": wf_sharpe, "oos_return": float(np.prod(1 + oos) - 1),
            "default_oos_sharpe": def_sharpe, "default_oos_return": float(np.prod(1 + oos_def) - 1),
            "efficiency": efficiency, "param_changes": changes, "dsr_p": dsr["p_value"], "verdict": verdict,
            "method": __doc__.strip()}
