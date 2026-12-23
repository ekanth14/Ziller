"""Strategy controllers (idea from Hummingbot V2 controllers; independent implementation).

Every strategy that sends trade ideas (trend_structure, lab:<key> for promoted Lab strategies, tradingview:<name>,
manual) is a controller with its own settings, editable live from the Bots page without restarting the fleet:
  enabled       off = its new entries are vetoed (open positions are still managed to their exits)
  budget_pct    the most of the account's NAV this strategy may have invested at once (0 - 1)
  max_positions the most positions this strategy may hold at once
  symbols       optional list of coins it may trade (empty = any coin the fleet trades)
  size_mult     set by the learning agent's edge sizer (learning/adapt.py): 1.0 until the strategy has a proven edge
                after fees; up to 33 % of NAV per order while it keeps it; 0.5 while it is losing
  scale_out     set by the learning agent: take half the profit at half-way to the target and move the stop to
                break-even, when replays show that this beats the plain bracket for this strategy
  pinned        the operator keeps this strategy trading in PAPER mode: the learning agent's decay rule shrinks it
                to the minimum size instead of switching it off (outside PAPER the decay rule still switches it off)
  off_by        who switched it off: "learning" (the decay rule; it switches it back on when the evidence clears, or
                in PAPER mode for a probation at minimum size after retry_at) or "admin" (stays off until an admin)
The market regime (work/runtime/regime.json, BTC jump model, learning/adapt.py) scales every budget down in a bear
regime. RiskBot reads work/runtime/controllers.json before every entry (re-read when the file changes). A controller can only
veto or shrink a trade; the account-wide limits still apply on top. A strategy with no entry runs with defaults.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
FILE = ROOT / "work" / "runtime" / "controllers.json"
DEFAULT = {"enabled": True, "budget_pct": 1.0, "max_positions": 10, "symbols": [], "size_mult": 1.0, "scale_out": False,
           "pinned": False}
REGIME_FILE = ROOT / "work" / "runtime" / "regime.json"


class Controllers:
    def __init__(self, path: Path = FILE, regime_file: Optional[Path] = None):
        self.path = Path(path)
        self.regime_file = Path(regime_file) if regime_file else self.path.parent / "regime.json"
        self._mtime: Optional[float] = None
        self._data: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()

    def all(self) -> Dict[str, Dict[str, Any]]:
        try:
            m = os.path.getmtime(self.path)
        except OSError:
            return {}
        if m != self._mtime:
            try:
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
                self._mtime = m
            except (OSError, ValueError):
                return dict(self._data)
        return dict(self._data)

    def get(self, strategy: str) -> Dict[str, Any]:
        return {**DEFAULT, **self.all().get(strategy, {})}

    def update(self, strategy: str, changes: Dict[str, Any], by: str = "admin") -> Dict[str, Any]:
        if not re.fullmatch(r"[A-Za-z0-9_:.\-]{1,60}", strategy or ""):
            raise ValueError("invalid strategy id")
        clean: Dict[str, Any] = {}
        for k, v in changes.items():
            if k == "enabled":
                clean[k] = bool(v)
            elif k == "budget_pct":
                v = float(v)
                if not 0 <= v <= 1:
                    raise ValueError("budget_pct must be between 0 and 1")
                clean[k] = v
            elif k == "max_positions":
                v = int(v)
                if not 0 <= v <= 100:                  # as many as the fleet has coins (desk/fleet_coins.py)
                    raise ValueError("max_positions must be 0-100")
                clean[k] = v
            elif k == "size_mult":
                v = float(v)
                if not 0.25 <= v <= 2.0:
                    raise ValueError("size_mult must be between 0.25 and 2")
                clean[k] = v
            elif k in ("scale_out", "pinned"):
                clean[k] = bool(v)
            elif k == "retry_at":
                clean[k] = None if v is None else float(v)
            elif k == "off_count":
                clean[k] = max(0, min(int(v), 20))
            elif k == "auto_note":
                clean[k] = str(v)[:300]
            elif k == "symbols":
                syms = [str(s).upper().strip() for s in (v or []) if str(s).strip()]
                if any(not re.fullmatch(r"[A-Z0-9]{5,20}", s) for s in syms):
                    raise ValueError("invalid symbol in symbols")
                clean[k] = syms
            else:
                raise ValueError(f"unknown setting {k}")
        if "enabled" in clean:                     # remember who switched it off: learning can undo only its own
            learning = str(by).startswith("learning")
            clean["off_by"] = None if clean["enabled"] else ("learning" if learning else "admin")
            if clean["enabled"] or not learning:
                clean.setdefault("retry_at", None)
        with self._lock:
            data = self.all()
            data[strategy] = {**DEFAULT, **data.get(strategy, {}), **clean, "updated_at": time.time(), "by": str(by)[:80]}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
            self._mtime = None
        return data[strategy]

    def check(self, strategy: str, symbol: str, usd: float, nav: float,
              open_by_strategy: Dict[str, Dict[str, float]]) -> Tuple[Optional[str], float]:
        """(veto reason or None, the largest USD size this controller allows for the new entry)."""
        c = self.get(strategy)
        if not c["enabled"]:
            return f"CONTROLLER_OFF: strategy {strategy} is switched off", 0.0
        if c["symbols"] and symbol not in c["symbols"]:
            return f"CONTROLLER_SYMBOLS: {strategy} is limited to {', '.join(c['symbols'])}", 0.0
        mine = open_by_strategy.get(strategy, {})
        if len(mine) >= int(c["max_positions"]):
            return f"CONTROLLER_MAX_POSITIONS: {strategy} already holds {len(mine)} (max {c['max_positions']})", 0.0
        room = float(c["budget_pct"]) * self.regime_factor() * nav - sum(mine.values())
        if room <= 0:
            return f"CONTROLLER_BUDGET: {strategy} has used its {c['budget_pct']:.0%} budget", 0.0
        return None, min(usd, room)


    def regime_factor(self) -> float:
        """1.0 in a bull regime, smaller in a bear regime (budget multiplier, never above 1)."""
        try:
            doc = json.loads(self.regime_file.read_text(encoding="utf-8"))
            if time.time() - float(doc.get("at", 0)) > 3 * 86400:       # stale: no effect
                return 1.0
            return min(1.0, max(0.0, float(doc.get("budget_factor", 1.0))))
        except (OSError, ValueError, TypeError):
            return 1.0

    def regime(self) -> Dict[str, Any]:
        try:
            return json.loads(self.regime_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}


def known_strategies(runtime: Path = ROOT / "work" / "runtime", controllers: Optional[Controllers] = None) -> List[Dict[str, Any]]:
    """Every strategy seen in the journal or configured, with its settings, for the Bots page."""
    import sqlite3
    seen: Dict[str, Dict[str, Any]] = {}
    db = Path(runtime) / "trading_journal.db"
    if db.exists():
        try:
            with sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=5) as conn:
                for sid, n, last in conn.execute("SELECT strategy_id, count(*), max(timestamp) FROM trade_intents GROUP BY strategy_id"):
                    if sid:
                        seen[sid] = {"intents": n, "last_intent": last}
        except sqlite3.Error:
            pass
    ctl = controllers or Controllers()
    for sid in ctl.all():
        seen.setdefault(sid, {"intents": 0, "last_intent": None})
    return [{"strategy": sid, **info, **ctl.get(sid), "configured": sid in ctl.all()} for sid, info in sorted(seen.items())]
