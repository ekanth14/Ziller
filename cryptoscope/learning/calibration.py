"""Do the decision models' probabilities mean anything? Checked against what happened to each trade afterwards.

THX-02 and Laya give every proposed trade a probability of winning. This compares those numbers with the outcomes the
learning agent has recorded for all of them, taken or not:
  AUC          chance that a random winner got a higher number than a random loser. 0.5 = no information
  skill        Brier score against always answering the average win rate. Above 0 = better than that
  calibrated   the same after re-scaling the numbers (Platt), fitted on the first 70% of the period and judged on the
               last 30% only
  abstain      split-conformal on the re-scaled numbers: at 80% confidence, how often the model can name a side at all.
               The rest is "no opinion". `coverage` = how often the truth was inside its answer, 80% or more if honest
Many proposals are the same coin minutes apart and share one outcome, so only the first per coin and hour is counted.

Report only. It changes no veto: whether a model's veto counts is decided in learning/decision_model.py.
"""
from __future__ import annotations

import math
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

MODELS = {"thx02_p": "THX-02", "laya_p": "Laya", "mean_p": "Both together"}
CONFIDENCE = 0.8
MIN_ROWS = 100


def load(journal: Path, learning: Path) -> List[Dict[str, Any]]:
    """One row per coin and hour, oldest first: the model answers and whether the trade won after costs."""
    ro = lambda p: closing(sqlite3.connect(Path(p).resolve().as_uri() + "?mode=ro", uri=True, timeout=10))  # noqa: E731
    with ro(learning) as db:
        ret = {i: r for i, r in db.execute("SELECT intent_id, ret FROM decisions WHERE ret IS NOT NULL")}
    with ro(journal) as db:
        rows = db.execute("SELECT timestamp, intent_id, symbol, thx02_p, laya_p, mean_p FROM meta_labels ORDER BY timestamp").fetchall()
    out, seen = [], set()
    for ts, intent, sym, a, b, m in rows:
        key = (sym, int(ts // 3600))
        if intent not in ret or key in seen or m is None:
            continue
        seen.add(key)
        out.append({"ts": ts, "symbol": sym, "thx02_p": a, "laya_p": b, "mean_p": m, "won": int(ret[intent] > 0)})
    return out


def auc(p: Sequence[float], y: Sequence[int]) -> Optional[Tuple[float, float]]:
    """(AUC, standard error by Hanley-McNeil), ties counted as half."""
    n1 = sum(y)
    n0 = len(y) - n1
    if not n1 or not n0:
        return None
    order = sorted(range(len(p)), key=lambda i: p[i])
    rank, i = [0.0] * len(p), 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and p[order[j + 1]] == p[order[i]]:
            j += 1
        for k in range(i, j + 1):
            rank[order[k]] = (i + j) / 2 + 1
        i = j + 1
    a = (sum(r for r, w in zip(rank, y) if w) - n1 * (n1 + 1) / 2) / (n1 * n0)
    q1, q2 = a / (2 - a), 2 * a * a / (1 + a)
    return a, math.sqrt(max(0.0, (a * (1 - a) + (n1 - 1) * (q1 - a * a) + (n0 - 1) * (q2 - a * a)) / (n1 * n0)))


def brier(p: Sequence[float], y: Sequence[int]) -> float:
    return sum((a - b) ** 2 for a, b in zip(p, y)) / len(y)


def _logit(p: float) -> float:
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def platt(p: Sequence[float], y: Sequence[int], steps: int = 50) -> Tuple[float, float]:
    """a, b of 1 / (1 + exp(-(a * logit(p) + b))), Newton's method with a small ridge."""
    x, a, b = [_logit(v) for v in p], 0.0, 0.0
    for _ in range(steps):
        ga = gb = 0.0
        haa = hbb = 1e-3
        hab = 0.0
        for xi, yi in zip(x, y):
            q = 1 / (1 + math.exp(-max(-30.0, min(30.0, a * xi + b))))
            w = q * (1 - q)
            ga, gb = ga + (q - yi) * xi, gb + q - yi
            haa, hab, hbb = haa + w * xi * xi, hab + w * xi, hbb + w
        det = haa * hbb - hab * hab
        da, db = (hbb * ga - hab * gb) / det, (haa * gb - hab * ga) / det
        a, b = a - da, b - db
        if abs(da) + abs(db) < 1e-9:
            break
    return a, b


def conformal(p: Sequence[float], y: Sequence[int], q: Sequence[float], z: Sequence[int],
              confidence: float = CONFIDENCE) -> Dict[str, float]:
    """Fitted on (p, y), applied to (q, z): share with exactly one possible side, how often that side was right, and how
    often the truth was among the possible sides."""
    s = sorted(1 - a if b else a for a, b in zip(p, y))
    limit = s[min(len(s) - 1, math.ceil((len(s) + 1) * confidence) - 1)]
    named = right = covered = 0
    for a, b in zip(q, z):
        win, lose = 1 - a <= limit, a <= limit
        covered += win if b else lose
        if win != lose:
            named += 1
            right += int(win) == b
    return {"named": named / len(q), "right": right / named if named else None, "coverage": covered / len(q)}


def judge(rows: Sequence[Dict[str, Any]], key: str) -> Dict[str, Any]:
    d = [(r[key], r["won"]) for r in rows if r.get(key) is not None]
    out: Dict[str, Any] = {"model": MODELS[key], "n": len(d)}
    if len(d) < MIN_ROWS:
        return {**out, "verdict": f"{len(d)} independent outcomes so far; {MIN_ROWS} are needed"}
    p, y = [a for a, _ in d], [b for _, b in d]
    base, cut = sum(y) / len(y), int(0.7 * len(d))
    a = auc(p, y)
    if a is None:
        return {**out, "verdict": "all outcomes are the same"}
    # equal-count bins: these models answer in a narrow band, and equal-width bins would be empty
    order = sorted(d)
    size = max(20, len(order) // 6)
    bins = [order[i:i + size] for i in range(0, len(order), size)]
    if len(bins) > 1 and len(bins[-1]) < size // 2:
        bins[-2:] = [bins[-2] + bins[-1]]
    ptr, ytr, pte, yte = p[:cut], y[:cut], p[cut:], y[cut:]
    ka, kb = platt(ptr, ytr)
    scale = lambda v, k: 1 / (1 + math.exp(-(k[0] * _logit(v) + k[1])))  # noqa: E731
    fixed = [scale(v, (ka, kb)) for v in pte]
    mid = int(0.4 * len(d))                       # re-scaled on the first 40%, limit set on the next 30%, judged on the rest
    k0 = platt(p[:mid], y[:mid])
    conf = conformal([scale(v, k0) for v in p[mid:cut]], y[mid:cut], [scale(v, k0) for v in pte], yte)
    ref = brier([sum(ytr) / len(ytr)] * len(yte), yte)
    z = (a[0] - 0.5) / a[1] if a[1] else 0.0
    out.update(base_rate=base, said=sum(p) / len(p), auc=a[0], auc_se=a[1], z=z,
               skill=1 - brier(p, y) / brier([base] * len(y), y), calibrated_skill=1 - brier(fixed, yte) / ref if ref else None,
               platt=[ka, kb], test_n=len(yte), conformal=conf,
               bins=[{"said": sum(x for x, _ in b) / len(b), "won": sum(w for _, w in b) / len(b), "n": len(b)} for b in bins])
    out["informative"] = bool(z >= 3 and out["calibrated_skill"] and out["calibrated_skill"] > 0)
    gap = out["said"] - base
    out["verdict"] = (
        "carries information: higher numbers won more often" if out["informative"] else
        "points the wrong way: higher numbers won LESS often" if z <= -3 else
        "no usable information yet: read its number as 'no opinion'") + (
        f". It says {out['said']:.0%} on average, but {base:.0%} won" if abs(gap) >= 0.05 else "")
    return out


def report(journal: Path, learning: Path) -> Dict[str, Any]:
    if not Path(journal).is_file() or not Path(learning).is_file():
        return {"status": "EMPTY", "why": "no recorded decisions yet", "models": [], "method": __doc__}
    rows = load(journal, learning)
    return {"status": "OK", "rows": len(rows), "from": rows[0]["ts"] if rows else None, "to": rows[-1]["ts"] if rows else None,
            "confidence": CONFIDENCE, "models": [judge(rows, k) for k in MODELS], "method": __doc__}
