"""Learn lessons from scored trade decisions - and unlearn them when the market changes.

A lesson is a context (one feature bucket, or two together, e.g. "btc_regime = BTC down AND vol = high") in
which taking the trade has lost money. Evidence required, so noise does not become a rule:
  - at least MIN_N decisions in that context within the rolling window (LOOKBACK_DAYS),
  - their average net return is below zero AND below the other decisions' (both one-sided t-tests),
  - the result survives Benjamini-Hochberg false-discovery control across every context tested
    (many contexts are tested; some would look bad by luck),
  - it holds out of sample: the newest 30 % of that context's decisions lost money too,
  - it is a context, not the whole system: it covers at most MAX_SHARE of the decisions and at least MIN_REST
    decisions fall outside it (whether the fleet as a whole has an edge is the Lab gate's question),
  - an ACTIVE veto needs evidence from at least MIN_DAYS different days (one market episode is not enough).
  Contexts that select exactly the same decisions are merged into the simplest one.
Status
  ACTIVE   all of the above (q < Q_ACTIVE)            -> RiskBot vetoes matching entries
  CAUTION  significant before the FDR correction only -> RiskBot halves the size
  RETIRED  was ACTIVE, but the decisions matching it since activation made money (>= RETIRE_N of them):
           the lesson stopped being true; it may only come back after RETIRE_COOLDOWN_DAYS
Lessons can only veto or shrink trades. They never add a trade, enlarge one or loosen any other gate.

Gate audit: for every existing veto reason the outcomes of the trades it blocked are compared with the trades
that were approved. It is a report for the operator; gates are never relaxed automatically.
"""
from __future__ import annotations

import hashlib
import math
from itertools import combinations
from statistics import NormalDist, mean, pstdev
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from cryptoscope.learning.features import FEATURES

MIN_N = 20
MIN_N_CAUTION = 12
Q_ACTIVE = 0.10
P_CAUTION = 0.05
OOS_SHARE = 0.30
RETIRE_N = 15
RETIRE_COOLDOWN_DAYS = 7
LOOKBACK_DAYS = 60
PAIR_FEATURES = ("strategy", "profile", "hour_utc", "weekend", "vol", "trend15", "btc_regime", "move24h", "rr")
CAUTION_SIZE = 0.5
MAX_SHARE = 0.5
MIN_REST = 20
MIN_DAYS = 3
Q_KEEP = 0.25          # an ACTIVE lesson stays while q < Q_KEEP (hysteresis, so lessons do not flicker)
P_KEEP = 0.10          # a CAUTION lesson stays while p < P_KEEP
_N = NormalDist()

Condition = Tuple[Tuple[str, str], ...]


def lesson_id(cond: Condition) -> str:
    return hashlib.sha1("|".join(f"{k}={v}" for k, v in cond).encode()).hexdigest()[:10]


def describe(cond: Condition) -> str:
    return " AND ".join(f"{k} = {v}" for k, v in cond)


def matches(cond: Condition, features: Dict[str, str]) -> bool:
    return all(features.get(k) == v for k, v in cond)


def _t_p_less(x: Sequence[float], mu0: float = 0.0) -> float:
    """One-sided p-value that mean(x) < mu0 (normal approximation of the t-test; fine for n >= 12)."""
    n = len(x)
    if n < 3:
        return 1.0
    m, sd = mean(x), pstdev(x) * math.sqrt(n / (n - 1))
    if sd <= 0:
        return 0.0 if m < mu0 else 1.0
    return _N.cdf((m - mu0) / (sd / math.sqrt(n)))


def _welch_p_less(a: Sequence[float], b: Sequence[float]) -> float:
    """One-sided p-value that mean(a) < mean(b)."""
    if len(a) < 3 or len(b) < 3:
        return 1.0
    va = pstdev(a) ** 2 * len(a) / (len(a) - 1)
    vb = pstdev(b) ** 2 * len(b) / (len(b) - 1)
    se = math.sqrt(va / len(a) + vb / len(b))
    if se <= 0:
        return 0.0 if mean(a) < mean(b) else 1.0
    return _N.cdf((mean(a) - mean(b)) / se)


def bh_qvalues(pvals: Sequence[float]) -> List[float]:
    """Benjamini-Hochberg adjusted p-values (q-values), same order as the input."""
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    q = [1.0] * m
    best = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        best = min(best, pvals[i] * m / rank)
        q[i] = best
    return q


def candidate_conditions(rows: Sequence[Dict[str, Any]]) -> List[Condition]:
    seen: Dict[Condition, int] = {}
    for r in rows:
        f = r["features"]
        singles = [(k, f[k]) for k in FEATURES if f.get(k) not in (None, "n/a")]
        for s in singles:
            seen[(s,)] = seen.get((s,), 0) + 1
        pairable = [s for s in singles if s[0] in PAIR_FEATURES]
        for a, b in combinations(pairable, 2):
            seen[(a, b)] = seen.get((a, b), 0) + 1
    return [c for c, n in seen.items() if n >= MIN_N_CAUTION]


def evaluate(rows: Sequence[Dict[str, Any]], now: float) -> List[Dict[str, Any]]:
    """Every context with enough decisions, with its statistics, q-value and suggested status (no memory)."""
    rows = [r for r in rows if r.get("ret") is not None and r["ts"] >= now - LOOKBACK_DAYS * 86400]
    out, seen_sets = [], set()
    # rows indexed by each (feature, value): a context's rows are then one set intersection instead of two passes
    # of matches() over every row (1.3 M calls, ~1.2 s on each Learning page poll, 14 Dec)
    by_fv: Dict[Tuple[str, Any], set] = {}
    for i, r in enumerate(rows):
        for kv in r["features"].items():
            try:
                by_fv.setdefault(kv, set()).add(i)
            except TypeError:                            # an unhashable feature value: matches() handles it below
                pass
    every = range(len(rows))
    for cond in sorted(candidate_conditions(rows), key=lambda c: (len(c), c)):     # simplest first
        try:
            members = set.intersection(*(by_fv.get(tuple(c), set()) for c in cond)) if cond else set(every)
        except TypeError:
            members = {i for i in every if matches(cond, rows[i]["features"])}
        inside = sorted((rows[i] for i in members), key=lambda r: r["ts"])
        rest = [rows[i]["ret"] for i in every if i not in members]
        key = frozenset(r["intent_id"] for r in inside)
        if key in seen_sets or len(inside) > MAX_SHARE * len(rows) or len(rest) < MIN_REST:
            continue                                     # a duplicate of a simpler context, or not a context at all
        seen_sets.add(key)
        x = [r["ret"] for r in inside]
        p = max(_t_p_less(x), _welch_p_less(x, rest) if len(rest) >= 3 else 0.0)
        k = max(1, int(round(len(x) * OOS_SHARE)))
        newest = x[-k:]
        out.append({"id": lesson_id(cond), "conditions": [list(c) for c in cond], "text": describe(cond),
                    "n": len(x), "mean": mean(x), "win_rate": sum(v > 0 for v in x) / len(x),
                    "rest_mean": mean(rest) if rest else None, "p": p, "oos_n": len(newest), "oos_mean": mean(newest),
                    "days": len({int(r["ts"] // 86400) for r in inside}),
                    "first_ts": inside[0]["ts"], "last_ts": inside[-1]["ts"]})
    for c, q in zip(out, bh_qvalues([c["p"] for c in out])):
        c["q"] = q
        if c["n"] >= MIN_N and c["mean"] < 0 and q < Q_ACTIVE and c["oos_mean"] < 0 and c["days"] >= MIN_DAYS:
            c["suggested"] = "ACTIVE"
        elif c["n"] >= MIN_N_CAUTION and c["mean"] < 0 and c["p"] < P_CAUTION:
            c["suggested"] = "CAUTION"
        else:
            c["suggested"] = None
    return out


def update(previous: Dict[str, Dict[str, Any]], rows: Sequence[Dict[str, Any]], now: float) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]]]:
    """New lesson book from the previous one and all scored decisions. Returns (book, changes)."""
    stats = {c["id"]: c for c in evaluate(rows, now)}
    book: Dict[str, Dict[str, Any]] = {}
    changes: List[Dict[str, Any]] = []

    def change(lesson, old, new, why):
        changes.append({"id": lesson["id"], "text": lesson["text"], "from": old, "to": new, "why": why, "at": now})

    for lid, old in previous.items():
        cond = tuple(tuple(c) for c in old["conditions"])
        s = stats.get(lid)
        lesson = {**old, **({k: v for k, v in s.items() if k != "suggested"} if s else {})}
        status = old["status"]
        if status in ("ACTIVE", "CAUTION"):
            since = [r["ret"] for r in rows if r.get("ret") is not None and r["ts"] > old.get("since", now)
                     and matches(cond, r["features"])]
            lesson["post_n"], lesson["post_mean"] = len(since), (mean(since) if since else None)
            if len(since) >= RETIRE_N and mean(since) > 0:
                lesson.update(status="RETIRED", retired_at=now)
                change(lesson, status, "RETIRED", f"{len(since)} matching decisions since it was learned made "
                                                  f"{mean(since) * 100:+.2f}% on average: the market changed")
            elif s and s["suggested"] == "ACTIVE" and status == "CAUTION":
                lesson["status"] = "ACTIVE"                  # stronger evidence: from half size to veto
                change(lesson, status, "ACTIVE", f"q {s['q']:.3f}, mean {s['mean'] * 100:+.2f}% over {s['n']}")
            elif s and s["mean"] < 0 and (s["q"] < Q_KEEP if status == "ACTIVE" else s["p"] < P_KEEP):
                pass                                         # hysteresis: keep a lesson while the evidence is still near
            elif s and s["suggested"] == "CAUTION" and status == "ACTIVE":
                lesson["status"] = "CAUTION"
                change(lesson, status, "CAUTION", f"weaker evidence: q {s['q']:.3f}, mean {s['mean'] * 100:+.2f}% over {s['n']}")
            else:
                lesson.update(status="RETIRED", retired_at=now)
                change(lesson, status, "RETIRED", "the evidence no longer holds in the last "
                                                  f"{LOOKBACK_DAYS} days")
        elif status == "RETIRED" and s and s["suggested"] and now - old.get("retired_at", 0) >= RETIRE_COOLDOWN_DAYS * 86400:
            lesson.update(status=s["suggested"], since=now)
            change(lesson, "RETIRED", s["suggested"], f"the evidence came back: mean {s['mean'] * 100:+.2f}% over {s['n']}")
        book[lid] = lesson
    for lid, s in stats.items():
        if lid in book or not s["suggested"]:
            continue
        lesson = {k: v for k, v in s.items() if k != "suggested"}
        lesson.update(status=s["suggested"], since=now, learned_at=now)
        book[lid] = lesson
        change(lesson, None, s["suggested"], f"{s['n']} decisions lost {s['mean'] * 100:+.2f}% on average "
                                             f"(others {((s['rest_mean'] or 0) * 100):+.2f}%), q {s['q']:.3f}")
    return book, changes


def gate_audit(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Outcome of the trades each existing veto reason blocked, against the approved ones. Report only."""
    scored = [r for r in rows if r.get("ret") is not None]
    approved = [r["ret"] for r in scored if r.get("decision") == "APPROVED"]
    by: Dict[str, List[float]] = {}
    for r in scored:
        if r.get("decision") != "VETOED":
            continue
        for reason in {_reason_key(x) for x in str(r.get("vetoes") or "").split("; ") if x}:
            by.setdefault(reason, []).append(r["ret"])
    out = []
    for reason, x in sorted(by.items(), key=lambda kv: -len(kv[1])):
        p_good = _t_p_less(x)                        # blocked trades lost money: the gate helped
        p_costly = 1 - p_good                         # blocked trades made money: the gate cost money
        verdict = ("helped" if mean(x) < 0 and p_good < 0.05 else
                   "cost money - review" if mean(x) > 0 and p_costly < 0.05 else "no clear effect")
        out.append({"reason": reason, "blocked": len(x), "blocked_mean": mean(x),
                    "blocked_win_rate": sum(v > 0 for v in x) / len(x),
                    "approved_mean": mean(approved) if approved else None, "verdict": verdict})
    return out


def _reason_key(text: str) -> str:
    return text.split(":", 1)[0].split(" (", 1)[0].strip()[:48]


def active_for(book: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """What RiskBot enforces: ACTIVE (veto) and CAUTION (size x CAUTION_SIZE) lessons."""
    return [{"id": l["id"], "conditions": l["conditions"], "text": l["text"], "status": l["status"],
             "size_mult": 0.0 if l["status"] == "ACTIVE" else CAUTION_SIZE,
             "evidence": f"{l['n']} decisions, mean {l['mean'] * 100:+.2f}%, q {l.get('q', 1):.3f}"}
            for l in book.values() if l["status"] in ("ACTIVE", "CAUTION")]


def summarize(rows: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    scored = [r for r in rows if r.get("ret") is not None]

    def block(xs):
        if not xs:
            return {"n": 0}
        m = mean(xs)
        se = (pstdev(xs) * math.sqrt(len(xs) / max(1, len(xs) - 1))) / math.sqrt(len(xs)) if len(xs) > 1 else None
        return {"n": len(xs), "mean": m, "win_rate": sum(v > 0 for v in xs) / len(xs),
                "ci95": [m - 1.96 * se, m + 1.96 * se] if se else None}
    return {"all": block([r["ret"] for r in scored]),
            "approved": block([r["ret"] for r in scored if r.get("decision") == "APPROVED"]),
            "vetoed": block([r["ret"] for r in scored if r.get("decision") == "VETOED"])}
