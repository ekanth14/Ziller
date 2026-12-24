"""How fast ZILLERS sees a price and acts on it, for the Speed panel on the System page.

The AI and order times come from the trade records of the last 24 hours, the price age and the exit check from the health
file of the running fleet. Read-only; what is not known is None, never a guess."""
from __future__ import annotations

import math
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional

HOURS = 24
EXIT_CHECK_S = 3.0          # OrchestratorEngine.EXIT_CHECK_S (a test keeps them equal)


def _spread(values: List[float]) -> Dict[str, Any]:
    """How long it typically takes, and how long 9 out of 10 take at most."""
    v = sorted(x for x in values if x is not None and x >= 0)
    if not v:
        return {"n": 0, "typical_s": None, "slow_s": None}
    return {"n": len(v), "typical_s": round(v[len(v) // 2], 2), "slow_s": round(v[math.ceil(0.9 * len(v)) - 1], 2)}


def _column(path: Path, sql: str, since: float) -> List[float]:
    if not Path(path).is_file():
        return []
    try:
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            return [row[0] for row in db.execute(sql, (since,))]
    except sqlite3.Error:
        return []


def speed_report(journal: Path, health: Optional[Dict[str, Any]], now: float) -> Dict[str, Any]:
    bots = (health or {}).get("bots") or {}

    def details(name: str) -> Dict[str, Any]:
        return (bots.get(name) or {}).get("details") or {}
    since, execution = now - HOURS * 3600, details("execution_bot")
    return {
        "hours": HOURS,
        "prices": details("data_bot").get("price_age"),
        "exits": {"every_s": EXIT_CHECK_S, "last_s": execution["seconds_since_exit_check"],
                  "open": execution.get("active_positions_count")} if "seconds_since_exit_check" in execution else None,
        "price_moved_skips": execution.get("price_moved_skips"),
        "ai": _spread(_column(journal, "SELECT d.timestamp - i.timestamp FROM trade_intents i JOIN debates d USING(intent_id) "
                                       "WHERE i.timestamp > ? "       # refused by the risk checks = the AI was never asked
                                       "AND coalesce(d.risk_summary, '') NOT LIKE 'Risk pre-checks failed%'", since)),
        "order": _spread(_column(journal, "SELECT o.timestamp - d.timestamp FROM debates d JOIN orders o USING(intent_id) "
                                          "WHERE o.side = 'BUY' AND d.timestamp > ?", since)),
    }
