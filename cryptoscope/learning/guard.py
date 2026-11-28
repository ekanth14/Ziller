"""RiskBot's view of the learning agent's lessons (work/runtime/lessons.json).

Before every entry RiskBot asks `check(intent, debate)`: the live context is computed with the same code as
the scored history (closed 15m bars of the coin, closed 1h bars of BTC), then
  - any matching ACTIVE lesson vetoes the entry,
  - otherwise matching CAUTION lessons halve the size (the smallest multiplier applies, never a product
    that grows),
  - no match: no change.
It can only veto or shrink. If the lessons file or the candles are unavailable it changes nothing (the
other gates still apply in full) and says why in the log.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from cryptoscope.learning.features import context, klines
from cryptoscope.learning.lessons import matches

logger = logging.getLogger(__name__)


class LessonGuard:
    def __init__(self, path: Path, fetch: Callable = klines, ttl: float = 60.0):
        self.path, self.fetch, self.ttl = Path(path), fetch, ttl
        self._lessons: List[Dict[str, Any]] = []
        self._mtime: Optional[float] = None
        self._candles: Dict[Tuple[str, str], Tuple[float, list]] = {}
        self._lock = threading.Lock()
        self.vetoes = 0
        self.shrinks = 0

    def lessons(self) -> List[Dict[str, Any]]:
        try:
            st = os.stat(self.path)
            m = (st.st_mtime_ns, st.st_size)       # size too: two quick rewrites can share one mtime tick
        except OSError:
            return []
        if m != self._mtime:
            try:
                self._lessons = list(json.loads(self.path.read_text(encoding="utf-8")).get("lessons", []))
                self._mtime = m
            except (OSError, ValueError):
                logger.warning("lessons file unreadable; no lessons applied")
                return []
        return self._lessons

    def _bars(self, symbol: str, interval: str, seconds: int, n: int, now: float) -> list:
        key = (symbol, interval)
        with self._lock:
            hit = self._candles.get(key)
            if hit and now - hit[0] < self.ttl:
                return hit[1]
        bars = [b for b in self.fetch(symbol, interval, now - (n + 2) * seconds, now) if b["open_time"] + seconds <= now]
        with self._lock:
            self._candles[key] = (now, bars)
        return bars

    def check(self, intent: Any, debate: Any = None, now: Optional[float] = None) -> Dict[str, Any]:
        """{'veto': bool, 'size_mult': float <= 1, 'matched': [lesson texts], 'features': {...}}"""
        lessons = self.lessons()
        model = self._model()
        if not lessons and not model.status().get("status") == "OK":
            return {"veto": False, "size_mult": 1.0, "matched": [], "features": None}
        now = time.time() if now is None else now
        meta = getattr(debate, "meta", None) or {}
        decision = {"timestamp": now, "symbol": intent.symbol, "strategy_id": getattr(intent, "strategy_id", None),
                    "entry_price": intent.entry_price, "stop_loss": intent.stop_loss, "take_profit": intent.take_profit,
                    "verdict": getattr(debate, "verdict", None), "conviction": getattr(debate, "conviction_score", None),
                    "meta_p": meta.get("mean_p") if isinstance(meta, dict) else None}
        try:
            feats = context(decision, self._bars(intent.symbol, "15m", 900, 110, now),
                            self._bars("BTCUSDT", "1h", 3600, 70, now))
        except Exception as exc:
            logger.warning("lesson check skipped for %s: candles unavailable (%s)", intent.symbol, type(exc).__name__)
            return {"veto": False, "size_mult": 1.0, "matched": [], "features": None, "error": type(exc).__name__}
        hit = [l for l in lessons if matches(tuple(tuple(c) for c in l["conditions"]), feats)]
        dm = model.gate(feats)                      # ZILLERS decision model: veto only when proven (enforced)
        if dm["veto"]:
            hit.append({"status": "ACTIVE", "text": f"decision model p {dm['p']:.2f} < 0.50", "evidence": "walk-forward proven",
                        "size_mult": 0.0})
        veto = any(l["status"] == "ACTIVE" for l in hit)
        mult = 0.0 if veto else min([1.0] + [min(1.0, max(0.0, float(l.get("size_mult", 1.0)))) for l in hit])
        if veto:
            self.vetoes += 1
        elif mult < 1.0:
            self.shrinks += 1
        return {"veto": veto, "size_mult": mult, "matched": [f"{l['status']}: {l['text']} ({l.get('evidence', '')})" for l in hit],
                "features": feats, "model_p": dm["p"], "model_enforced": dm["enforced"]}

    def _model(self):
        if getattr(self, "_dm", None) is None:
            from cryptoscope.learning.decision_model import DecisionModel
            self._dm = DecisionModel(self.path.parent)
        return self._dm
