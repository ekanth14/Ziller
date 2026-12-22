"""Multi-timeframe confluence: the higher-timeframe (HTF) trend, known at each lower-timeframe bar's close.

HTF bars are built from the strategy's own candles on UTC-aligned buckets (1h -> 4h, 1d -> 1w, ...). A bucket is
used only once its LAST lower-timeframe bar has closed, so bar i never sees an HTF bar that is still forming.
HTF uptrend = HTF close above EMA(n) of HTF closes and that EMA higher than one HTF bar earlier.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Sequence

Candles = Sequence[Dict[str, float]]

# lower-timeframe bar seconds -> higher-timeframe bucket seconds
HTF_OF = {60: 900, 300: 3600, 900: 3600, 1800: 14400, 3600: 14400, 14400: 86400, 86400: 604800}
WEEK_OFFSET = 4 * 86400            # Unix day 0 was a Thursday; weekly buckets start Monday 00:00 UTC


def bar_seconds(c: Candles) -> int:
    """The usual spacing between bars (most common of the first 50 gaps, so a missing bar does not skew it)."""
    if len(c) < 2:
        return 0
    gaps = [int(round(c[i]["open_time"] - c[i - 1]["open_time"])) for i in range(1, min(len(c), 51))]
    return max(set(gaps), key=gaps.count)


def htf_uptrend(c: Candles, n: int = 50, htf: Optional[int] = None) -> List[Optional[bool]]:
    """Per lower-timeframe bar: True / False once enough closed HTF bars exist, else None."""
    step = bar_seconds(c)
    htf = htf or HTF_OF.get(step)
    out: List[Optional[bool]] = [None] * len(c)
    if not step or not htf or htf <= step:
        return out
    offset = WEEK_OFFSET if htf == 604800 else 0
    k, e, prev_e, closes = 2 / (n + 1), None, None, 0
    state: Optional[bool] = None
    for i, b in enumerate(c):
        end = b["open_time"] + step                       # this bar's close time
        if (end - offset) % htf == 0:                     # it closes an HTF bucket: that HTF bar is now final
            close = b["close"]
            prev_e = e
            e = close if e is None else k * close + (1 - k) * e
            closes += 1
            if closes > n and prev_e is not None:
                state = close > e and e > prev_e
        out[i] = state
    return out
