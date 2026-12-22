"""Which losing trades deserve a second look, costliest first, with what usually happened in the same situation.

  weight     the loss in USD, halved for every 30 days of age, times 1.5 when it lost clearly more than its stop allowed.
             Losing the planned amount is the price of trading; losing more than planned is a fault to find
  R          result divided by the loss planned at entry (stop distance plus fees both ways). -1 = stopped out as planned
  unwatched  hours the trade was open while ZILLERS was off, seen as gaps of over 30 minutes in its signal log. A paper
             stop is only checked while the fleet runs, so the price can go far past it. This was the cause of $1,388 of
             the first $1,686 of recorded losses (23 Dec 2026)
  similar    all recorded proposals, traded or not, that share at least 70% of the entry conditions: how many won, and
             their average result. That tells one unlucky trade from a setup that keeps losing
Read-only. Rules that act on such patterns come from the learning agent, which needs statistical evidence first.
"""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional

HALF_LIFE_D = 30.0
OVERSHOOT_R = 1.5
FEES = 0.002                                # both ways
OFF_S = 1800.0                              # longer than this without one signal: the fleet was off
SKIP = ("symbol",)                          # the coin's name is not a condition


def _db(path: Path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    return closing(db)


def _off_hours(gaps: List[Any], start: float, end: float) -> float:
    return sum(max(0.0, min(end, b) - max(start, a)) for a, b in gaps) / 3600


def _similar(features: Dict[str, Any], pool: List[Dict[str, Any]], own: str) -> Optional[Dict[str, Any]]:
    keys = [k for k in features if k not in SKIP]
    if not keys:
        return None
    r = [d["ret"] for d in pool if d["intent_id"] != own
         and sum(d["features"].get(k) == features[k] for k in keys) >= 0.7 * len(keys)]
    return {"n": len(r), "won": sum(x > 0 for x in r) / len(r), "mean": sum(r) / len(r)} if r else {"n": 0}


def report(journal: Path, learning: Path, since: float = 0.0, now: Optional[float] = None, limit: int = 12) -> Dict[str, Any]:
    now = time.time() if now is None else now
    if not Path(journal).is_file():
        return {"status": "EMPTY", "why": "no closed trades yet", "trades": [], "method": __doc__}
    with _db(journal) as db:
        closed = [dict(r) for r in db.execute("SELECT * FROM positions_closed WHERE timestamp >= ? ORDER BY timestamp", (since,))]
        seen = [r[0] for r in db.execute("SELECT timestamp FROM signals ORDER BY timestamp")]
        gaps = [(a, b) for a, b in zip(seen, seen[1:]) if b - a > OFF_S]
        # the entry behind a close: the last filled buy of that coin before it
        for t in closed:
            e = db.execute("""SELECT f.timestamp AS opened_at, o.intent_id, i.entry_price AS planned, i.stop_loss, i.strategy_id FROM fills f
                              JOIN orders o ON o.order_id = f.order_id JOIN trade_intents i ON i.intent_id = o.intent_id
                              WHERE f.symbol = ? AND f.side = 'BUY' AND f.timestamp <= ? ORDER BY f.timestamp DESC LIMIT 1""",
                           (t["symbol"], t["timestamp"])).fetchone()
            t.update(dict(e) if e else {"opened_at": None, "intent_id": None, "planned": None, "stop_loss": None, "strategy_id": None})
    pool: List[Dict[str, Any]] = []
    if Path(learning).is_file():
        with _db(learning) as db:
            for r in db.execute("SELECT intent_id, features, ret FROM decisions WHERE ret IS NOT NULL AND features IS NOT NULL"):
                try:
                    pool.append({"intent_id": r["intent_id"], "features": json.loads(r["features"]), "ret": r["ret"]})
                except ValueError:
                    continue
    by_id = {d["intent_id"]: d["features"] for d in pool}
    out = []
    for t in closed:
        risk = ((t["entry_price"] - t["stop_loss"] + FEES * t["entry_price"]) * t["quantity"]
                if t["stop_loss"] and t["stop_loss"] < t["entry_price"] else None)
        t["unwatched_h"] = _off_hours(gaps, t["opened_at"], t["timestamp"]) if t["opened_at"] else 0.0
        t["r"] = t["pnl_usd"] / risk if risk else None
        if t["pnl_usd"] >= 0:
            continue
        over = t["r"] is not None and t["r"] < -OVERSHOOT_R
        weight = -t["pnl_usd"] * 0.5 ** ((now - t["timestamp"]) / 86400 / HALF_LIFE_D) * (1.5 if over else 1.0)
        f = by_id.get(t["intent_id"])
        out.append({"symbol": t["symbol"], "closed_at": t["timestamp"], "pnl_usd": t["pnl_usd"], "pnl_pct": t["pnl_pct"],
                    "r": t["r"], "overshoot": over, "unwatched_h": t["unwatched_h"], "reason": t["exit_reason"], "minutes": (t["duration_seconds"] or 0) / 60,
                    "strategy": t["strategy_id"], "conditions": f, "similar": _similar(f, pool, t["intent_id"]) if f else None,
                    "weight": weight})
    out.sort(key=lambda t: -t["weight"])
    r = [t["r"] for t in closed if t["r"] is not None and t["pnl_usd"] < 0]
    loss = -sum(t["pnl_usd"] for t in out)
    off = [t for t in out if t["unwatched_h"] > 0]
    on_r = [t["r"] for t in out if t["unwatched_h"] == 0 and t["r"] is not None]
    return {"status": "OK", "closed": len(closed), "losses": len(out), "lost_usd": loss,
            "overshoots": sum(t["overshoot"] for t in out), "mean_loss_r": sum(r) / len(r) if r else None,
            "unwatched": {"losses": len(off), "lost_usd": -sum(t["pnl_usd"] for t in off),
                          "watched_mean_r": sum(on_r) / len(on_r) if on_r else None},
            "top5_share": -sum(sorted(t["pnl_usd"] for t in out)[:5]) / loss if loss else None,
            "trades": out[:limit], "method": __doc__}
