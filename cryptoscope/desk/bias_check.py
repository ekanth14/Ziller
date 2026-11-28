"""Bias checks for every Strategy Lab candidate (ideas from freqtrade's `lookahead-analysis` and
`recursive-analysis`; independent implementation, no freqtrade code).

Lookahead
  A causal strategy decides bar j from bars 0..j only, so cutting the history after bar k-1 must not
  change any decision up to k-1. For several cut points k we compare fn(c[:k]) with fn(c)[:k]; any
  difference means the strategy read a bar it could not have seen live (lookahead bias).

Startup sensitivity (recursive analysis)
  Recursive indicators (EMA, ATR, Supertrend, Parabolic SAR, state machines) depend on where the data
  starts. Live signals come from a rolling window, so a strategy must agree with the full-history run
  once it has enough history. For start offsets s we compare fn(c[s:]) with fn(c)[s:] and report how
  many bars it takes until they agree for good ("startup bars"). A strategy that never settles gives
  different live signals than its backtest.

Both checks only re-run the strategy on less data, so they work for discovered rules too.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional, Sequence

Candles = Sequence[Dict[str, float]]
Strategy = Callable[[Candles], Sequence[int]]

CUTS = 8                       # truncation points spread over the history
OFFSETS = (25, 60, 120)        # later start points for the startup check
SETTLE_LIMIT = 300             # more startup bars than this is reported as "does not settle"


def lookahead(fn: Strategy, c: Candles, cuts: int = CUTS, min_bars: int = 120) -> Dict[str, Any]:
    """PASS when no decision changes after the future is cut away; otherwise the first bar that did."""
    n = len(c)
    full = list(fn(c))
    if len(full) != n:
        return {"status": "ERROR", "detail": f"returned {len(full)} positions for {n} bars"}
    points = sorted({int(min_bars + (n - min_bars) * k / (cuts + 1)) for k in range(1, cuts + 1)} - {n})
    biased: List[Dict[str, int]] = []
    for k in points:
        part = list(fn(c[:k]))
        bad = [j for j in range(k) if part[j] != full[j]]
        if bad:
            biased.append({"cut": k, "first_bar": bad[0], "changed": len(bad)})
    return {"status": "FAIL" if biased else "PASS", "cuts": len(points), "biased_cuts": biased[:5]}


def startup(fn: Strategy, c: Candles, offsets: Sequence[int] = OFFSETS) -> Dict[str, Any]:
    """Bars of history a strategy needs before its positions match the full-history run for good."""
    full = list(fn(c))
    worst, rates = 0, []
    for s in offsets:
        if s >= len(c) - 50:
            continue
        part = list(fn(c[s:]))
        diff = [j for j in range(len(part)) if part[j] != full[s + j]]
        settle = diff[-1] + 1 if diff else 0
        worst = max(worst, settle)
        tail = part[SETTLE_LIMIT:]
        rates.append(sum(1 for j in diff if j >= SETTLE_LIMIT) / len(tail) if tail else 0.0)
    settled = worst <= SETTLE_LIMIT
    return {"status": "OK" if settled else "UNSTABLE", "startup_bars": worst,
            "mismatch_after_limit": max(rates) if rates else 0.0}


def check(fn: Strategy, c: Candles) -> Dict[str, Any]:
    started = time.perf_counter()
    try:
        out = {"lookahead": lookahead(fn, c), "startup": startup(fn, c)}
    except Exception as exc:                       # a broken rule is reported, never hidden
        return {"error": type(exc).__name__}
    out["ms"] = round((time.perf_counter() - started) * 1000)
    return out


def check_all(c: Candles, strategies: Optional[Dict[str, tuple]] = None,
              only: Optional[List[str]] = None, progress: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """Run both checks on every Lab candidate (label, family, fn)."""
    if strategies is None:
        from cryptoscope.desk.strategy_lab import all_strategies
        strategies = all_strategies()
    todo = [(k, v) for k, v in strategies.items() if not only or k in only]
    rows = []
    for i, (key, (label, family, fn)) in enumerate(todo, 1):
        if progress:
            progress(f"{i}/{len(todo)} {label}")
        rows.append({"key": key, "label": label, "family": family, **check(fn, c)})
    failed = [r["key"] for r in rows if r.get("lookahead", {}).get("status") == "FAIL"]
    unstable = [r["key"] for r in rows if r.get("startup", {}).get("status") == "UNSTABLE"]
    return {"status": "OK", "bars": len(c), "checked": len(rows), "lookahead_failures": failed,
            "unstable": unstable, "settle_limit": SETTLE_LIMIT, "rows": rows,
            "method": __doc__.strip()}
