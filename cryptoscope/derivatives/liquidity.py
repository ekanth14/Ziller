"""Estimated liquidation map: where leveraged positions opened in the last days would be force-closed.

No exchange publishes entry prices or leverage, so this is a model, not data:
  opened     every contract that open interest gained in a bar has one new long and one new short, entered at that bar's
             typical price, split over 10x / 25x / 50x / 100x by the weights in MIX
  liquidated a level is removed once the price has traded through it
  closed     when open interest falls, all standing levels shrink in proportion
The common claim is that price is drawn to the big clusters. `magnet_test` checks it on the same bars: how often the
price reached the nearest big cluster, against a level at the same distance on the other side, which a random walk
reaches equally often.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence

MIX = {10: 0.30, 25: 0.35, 50: 0.20, 100: 0.15}
MAINTENANCE = 0.005
BIN = 0.0025                # 0.25% price steps
SPAN = 0.12                 # shown up to 12% either side


def _bin(price: float) -> int:
    return math.floor(math.log(price) / BIN)


def _price(b: int) -> float:
    return math.exp((b + 0.5) * BIN)


def standing(bars: Sequence[Dict[str, float]]) -> List[Dict[str, Dict[int, float]]]:
    """After each bar: {'long': {bin: USD}, 'short': {bin: USD}} still waiting. Uses only bars up to that one."""
    longs: Dict[int, float] = {}
    shorts: Dict[int, float] = {}
    out = []
    for i, b in enumerate(bars):
        lo, hi = _bin(b["low"]), _bin(b["high"])
        longs = {k: v for k, v in longs.items() if k < lo}
        shorts = {k: v for k, v in shorts.items() if k > hi}
        if i:
            d = b["oi"] - bars[i - 1]["oi"]
            if d < 0 and bars[i - 1]["oi"] > 0:
                keep = max(0.0, 1 + d / bars[i - 1]["oi"])
                longs, shorts = {k: v * keep for k, v in longs.items()}, {k: v * keep for k, v in shorts.items()}
            elif d > 0:
                entry = (b["high"] + b["low"] + b["close"]) / 3
                for lev, w in MIX.items():
                    kl, ks = _bin(entry * (1 - 1 / lev) / (1 - MAINTENANCE)), _bin(entry * (1 + 1 / lev) / (1 + MAINTENANCE))
                    if kl < _bin(b["close"]):
                        longs[kl] = longs.get(kl, 0.0) + d * entry * w
                    if ks > _bin(b["close"]):
                        shorts[ks] = shorts.get(ks, 0.0) + d * entry * w
        out.append({"long": dict(longs), "short": dict(shorts)})
    return out


def clusters(level: Dict[int, float], price: float, n: int = 3) -> List[Dict[str, float]]:
    """The `n` largest groups (three neighbouring steps) with their distance from the price."""
    left, out = dict(level), []
    while left and len(out) < n:
        k = max(left, key=lambda j: sum(left.get(j + d, 0.0) for d in (-1, 0, 1)))
        usd = sum(left.pop(k + d, 0.0) for d in (-1, 0, 1))
        out.append({"price": _price(k), "usd": usd, "distance": _price(k) / price - 1})
    return out


def magnet_test(bars: Sequence[Dict[str, float]], levels: Sequence[Dict[str, Dict[int, float]]], horizon: int = 24,
                every: int = 6, warmup: int = 100) -> Dict[str, Any]:
    hit = mirror = n = 0
    for i in range(warmup, len(bars) - horizon, every):
        price = bars[i]["close"]
        c = [x for side in ("long", "short") for x in clusters(levels[i][side], price, 1)
             if 0.003 <= abs(x["distance"]) <= 0.05]
        if not c:
            continue
        d = max(c, key=lambda x: x["usd"])["distance"]
        ahead = bars[i + 1:i + 1 + horizon]
        up, down = max(b["high"] for b in ahead) / price - 1, min(b["low"] for b in ahead) / price - 1
        size = abs(d)
        reached_up, reached_down = up >= size, down <= -size
        n += 1
        hit += reached_up if d > 0 else reached_down
        mirror += reached_down if d > 0 else reached_up
    if n < 20:
        return {"n": n, "verdict": "not enough history to test the magnet idea on this coin"}
    a, b = hit / n, mirror / n
    # the samples overlap (one every `every` bars, each looking `horizon` ahead): count only the independent ones
    eff = max(1.0, n * every / horizon)
    z = (a - b) / math.sqrt(max(1e-9, (a * (1 - a) + b * (1 - b)) / eff))
    good = "the price did reach the cluster side more often" if z >= 2 else \
        "the price reached the other side more often" if z <= -2 else "no pull towards the clusters beyond chance"
    return {"n": n, "independent": eff, "reached": a, "mirror": b, "z": z, "horizon": horizon, "verdict": good}


def build_map(bars: Sequence[Dict[str, float]], columns: int = 96) -> Optional[Dict[str, Any]]:
    if len(bars) < 50:
        return None
    levels, price = standing(bars), bars[-1]["close"]
    lo, hi = _bin(price * (1 - SPAN)), _bin(price * (1 + SPAN))
    step = max(1, math.ceil(len(bars) / columns))
    picks = list(range(len(bars) - 1, -1, -step))[::-1]
    cells, top = [], 0.0
    for x, i in enumerate(picks):
        for side in ("long", "short"):
            for k, v in levels[i][side].items():
                if lo <= k <= hi and v > 0:
                    cells.append([x, k - lo, round(v), 0 if side == "long" else 1])
                    top = max(top, v)
    cells = [c for c in cells if c[2] >= 0.01 * top]           # faint cells are invisible and most of the payload
    last = levels[-1]
    return {"price": price, "t": [bars[i]["t"] for i in picks], "close": [bars[i]["close"] for i in picks],
            "rows": hi - lo + 1, "low": _price(lo), "high": _price(hi), "bin": BIN, "cells": cells, "max": top,
            "below": clusters({k: v for k, v in last["long"].items() if k >= lo}, price),
            "above": clusters({k: v for k, v in last["short"].items() if k <= hi}, price),
            "mix": MIX, "magnet": magnet_test(bars, levels), "method": __doc__}
