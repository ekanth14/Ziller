"""ZILLERS decision model: a small LightGBM classifier trained on the fleet's OWN scored decisions.

THX-02 and Laya (agents/decision_models.py) are general decision classifiers that were never trained on markets.
This model is: every TradeIntent the learning agent replayed (approved or vetoed) is a training row, with the context
features the lessons use (strategy, coin, bracket profile, hour, weekend, reward/risk, volatility, 15 m trend, 24 h
move, BTC regime, debate verdict, THX-02/Laya probability) and the label "made money after fees".

Validation (no lookahead): rows in time order, 5 expanding walk-forward folds with a 6 h embargo between the training
data and each test fold. Every row's probability comes from a model that never saw it or anything after it.
  take  = OOS p >= 0.5, skip = OOS p < 0.5
  ENFORCE only if take and skip each have >= 30 rows, skip averaged a loss, and the take-minus-skip difference has
  Welch t >= 2. Otherwise the model runs in shadow (its probability is logged, nothing is blocked).
Enforced, it is veto-only: RiskBot (via learning/guard.py) vetoes an entry whose p < 0.5. Retrained at most every
6 h. CPU-only, ~1 s. The same evidence rule decides whether THX-02 / Laya are enforced (work/runtime/meta_enforce.json).
"""
from __future__ import annotations

import json
import math
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

CATS = ("strategy", "symbol", "profile", "hour_utc", "weekend", "rr", "vol", "trend15", "move24h", "btc_regime", "debate", "meta")
EMBARGO_S = 6 * 3600
MIN_ROWS = 150


def _welch(a: List[float], b: List[float]) -> Tuple[float, float, float]:
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    va = sum((x - ma) ** 2 for x in a) / max(1, len(a) - 1)
    vb = sum((x - mb) ** 2 for x in b) / max(1, len(b) - 1)
    se = math.sqrt(va / len(a) + vb / len(b))
    return ma, mb, (ma - mb) / se if se > 0 else 0.0


def evidence(take: List[float], skip: List[float]) -> Dict[str, Any]:
    if len(take) < 30 or len(skip) < 30:
        return {"enforce": False, "why": f"not enough evidence yet (take {len(take)}, skip {len(skip)}; need 30 each)",
                "take_n": len(take), "skip_n": len(skip)}
    mt, ms, t = _welch(take, skip)
    ok = t >= 2 and mt > ms and ms < 0
    return {"enforce": ok, "take_n": len(take), "skip_n": len(skip), "take_mean": mt, "skip_mean": ms, "t": t,
            "why": (f"skipped trades averaged {ms:+.3%} vs taken {mt:+.3%} (t {t:.1f})" +
                    ("" if ok else " - not significant, shadow only"))}


def _auc(p: List[float], y: List[int]) -> Optional[float]:
    pos = sum(y)
    neg = len(y) - pos
    if not pos or not neg:
        return None
    order = sorted(range(len(p)), key=lambda i: p[i])
    ranks = [0.0] * len(p)
    for r, i in enumerate(order, 1):
        ranks[i] = r
    return (sum(ranks[i] for i in range(len(p)) if y[i]) - pos * (pos + 1) / 2) / (pos * neg)


class DecisionModel:
    def __init__(self, runtime: Path):
        self.runtime = Path(runtime)
        self.meta_file = self.runtime / "decision_model.json"
        self.model_file = self.runtime / "decision_model.txt"
        self._booster = None
        self._loaded_at = None

    # ------------------------------------------------------------------ encoding
    @staticmethod
    def vocab(rows: List[Dict[str, Any]]) -> List[str]:
        seen = sorted({f"{k}={r['features'].get(k)}" for r in rows for k in CATS})
        return seen

    @staticmethod
    def encode(feats: Dict[str, Any], vocab: List[str]) -> List[float]:
        have = {f"{k}={feats.get(k)}" for k in CATS}
        return [1.0 if v in have else 0.0 for v in vocab]

    @staticmethod
    def _fit(X, y):
        import lightgbm as lgb
        import numpy as np
        params = {"objective": "binary", "learning_rate": 0.05, "num_leaves": 7, "min_data_in_leaf": 20,
                  "feature_fraction": 0.8, "bagging_fraction": 0.8, "bagging_freq": 1, "lambda_l2": 1.0,
                  "verbose": -1, "seed": 7, "num_threads": 2}
        return lgb.train(params, lgb.Dataset(np.asarray(X, dtype=float), label=np.asarray(y)), num_boost_round=120)

    # ------------------------------------------------------------------ train + validate
    def train(self, rows: List[Dict[str, Any]], now: Optional[float] = None) -> Dict[str, Any]:
        now = time.time() if now is None else now
        data = sorted((r for r in rows if r.get("ret") is not None and r.get("features")), key=lambda r: r["ts"])
        if len(data) < MIN_ROWS:
            doc = {"status": "INSUFFICIENT_DATA", "rows": len(data), "required": MIN_ROWS, "enforced": False, "trained_at": now}
            self._write(doc)
            return doc
        vocab = self.vocab(data)
        X = [self.encode(r["features"], vocab) for r in data]
        y = [1 if r["ret"] > 0 else 0 for r in data]
        n, folds = len(data), 5
        first = n // 2
        edges = [first + (n - first) * k // folds for k in range(folds + 1)]
        oos_p: List[Optional[float]] = [None] * n
        for a, b in zip(edges[:-1], edges[1:]):
            t_start = data[a]["ts"]
            train_idx = [i for i in range(a) if data[i]["ts"] < t_start - EMBARGO_S]
            if len(train_idx) < 80 or len({y[i] for i in train_idx}) < 2:
                continue
            m = self._fit([X[i] for i in train_idx], [y[i] for i in train_idx])
            for i, p in zip(range(a, b), m.predict([X[i] for i in range(a, b)])):
                oos_p[i] = float(p)
        idx = [i for i in range(n) if oos_p[i] is not None]
        take = [data[i]["ret"] for i in idx if oos_p[i] >= 0.5]
        skip = [data[i]["ret"] for i in idx if oos_p[i] < 0.5]
        ev = evidence(take, skip)
        final = self._fit(X, y)
        self.runtime.mkdir(parents=True, exist_ok=True)
        final.save_model(str(self.model_file))
        span = (data[-1]["ts"] - data[0]["ts"]) / 86400
        if span < 3:
            ev = {**ev, "enforce": False, "why": f"decisions cover only {span:.1f} days; walk-forward needs >= 3 days of history"}
        doc = {"status": "OK", "trained_at": now, "rows": n, "oos_rows": len(idx), "threshold": 0.5, "history_days": span,
               "auc_oos": _auc([oos_p[i] for i in idx], [y[i] for i in idx]), "enforced": ev["enforce"], "evidence": ev,
               "vocab": vocab, "method": __doc__.strip()}
        self._write(doc)
        self._booster = None
        return doc

    def _write(self, doc: Dict[str, Any]) -> None:
        self.runtime.mkdir(parents=True, exist_ok=True)
        tmp = self.meta_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=1, default=float), encoding="utf-8")
        tmp.replace(self.meta_file)

    def status(self) -> Dict[str, Any]:
        try:
            d = json.loads(self.meta_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"status": "NOT_TRAINED", "enforced": False}
        return {k: v for k, v in d.items() if k not in ("vocab", "method")}

    # ------------------------------------------------------------------ live use
    def predict(self, feats: Dict[str, Any]) -> Optional[float]:
        try:
            doc = json.loads(self.meta_file.read_text(encoding="utf-8"))
            if doc.get("status") != "OK":
                return None
            mtime = self.model_file.stat().st_mtime
            if self._booster is None or self._loaded_at != mtime:
                import lightgbm as lgb
                self._booster, self._loaded_at = lgb.Booster(model_file=str(self.model_file)), mtime
            return float(self._booster.predict([self.encode(feats, doc["vocab"])])[0])
        except Exception:
            return None                                  # no model / unreadable: no opinion, never a block

    def gate(self, feats: Dict[str, Any]) -> Dict[str, Any]:
        """{'p': prob or None, 'veto': bool}. Veto only when the model is ENFORCED (proven on walk-forward data)."""
        p = self.predict(feats) if feats else None
        st = self.status()
        veto = bool(st.get("enforced")) and p is not None and p < float(st.get("threshold", 0.5))
        return {"p": p, "veto": veto, "enforced": bool(st.get("enforced"))}


def evaluate_meta_models(journal: Path, rows: List[Dict[str, Any]], out_file: Path, now: float) -> Dict[str, Any]:
    """THX-02 / Laya: enforce their veto only if their shadow answers separated winners from losers (same rule)."""
    rets = {r["intent_id"]: r["ret"] for r in rows if r.get("ret") is not None}
    res: Dict[str, Any] = {"at": now}
    if Path(journal).exists():
        with closing(sqlite3.connect(Path(journal).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
            ml = db.execute("SELECT intent_id, mean_p FROM meta_labels WHERE mean_p IS NOT NULL").fetchall()
        take = [rets[i] for i, p in ml if i in rets and p >= 0.5]
        skip = [rets[i] for i, p in ml if i in rets and p < 0.5]
        res.update(evidence(take, skip))
    else:
        res.update(enforce=False, why="no journal")
    tmp = Path(out_file).with_suffix(".tmp")
    tmp.write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    tmp.replace(out_file)
    return res
