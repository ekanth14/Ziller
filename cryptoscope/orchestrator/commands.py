"""Operator command queue between the dashboard and the running fleet (separate processes).

The dashboard (after admin session + CSRF + password re-entry) writes a command row; the fleet's
CommandBot polls, executes it and writes the result back. The table doubles as an audit log of every
manual intervention: who, what, when, outcome.

Kinds: MANUAL_BUY, CLOSE, MODIFY, PAUSE, RESUME, ADD_SYMBOLS, REMOVE_SYMBOLS, TV_SIGNAL (TradingView alert),
SELL_ALL (desk/sell_out.py, before the fleet is stopped).
"""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional

KINDS = {"MANUAL_BUY", "CLOSE", "MODIFY", "PAUSE", "RESUME", "ADD_SYMBOLS", "REMOVE_SYMBOLS", "TV_SIGNAL", "SELL_ALL"}
DEFAULT_PATH = Path(__file__).resolve().parents[2] / "work" / "runtime" / "fleet_commands.db"


class CommandQueue:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path or DEFAULT_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._conn()) as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("""CREATE TABLE IF NOT EXISTS commands(
                id INTEGER PRIMARY KEY AUTOINCREMENT, created_at REAL NOT NULL, kind TEXT NOT NULL,
                payload TEXT NOT NULL, actor TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'PENDING',
                result TEXT, done_at REAL)""")
            c.commit()

    def _conn(self):
        return sqlite3.connect(str(self.path), timeout=10)

    def submit(self, kind: str, payload: Dict[str, Any], actor: str) -> int:
        if kind not in KINDS:
            raise ValueError(f"unknown command {kind}")
        with closing(self._conn()) as c:
            cur = c.execute("INSERT INTO commands(created_at, kind, payload, actor) VALUES(?,?,?,?)",
                            (time.time(), kind, json.dumps(payload), actor))
            c.commit()
            return int(cur.lastrowid)

    def pending(self, max_age: float = 120.0) -> List[Dict[str, Any]]:
        """Pending commands; anything older than `max_age` s is expired instead (a stale click never fires)."""
        now = time.time()
        with closing(self._conn()) as c:
            c.execute("UPDATE commands SET status='EXPIRED', result='not picked up in time (fleet not running?)', "
                      "done_at=? WHERE status='PENDING' AND created_at < ?", (now, now - max_age))
            c.commit()
            rows = c.execute("SELECT id, created_at, kind, payload, actor FROM commands WHERE status='PENDING' "
                             "ORDER BY id").fetchall()
        return [{"id": r[0], "created_at": r[1], "kind": r[2], "payload": json.loads(r[3]), "actor": r[4]} for r in rows]

    def claim(self, cid: int) -> bool:
        """PENDING -> RUNNING atomically. Only the caller that wins the claim may execute the command, so a
        command whose result arrives later (a manual buy waits for its fill) is never picked up twice."""
        with closing(self._conn()) as c:
            cur = c.execute("UPDATE commands SET status='RUNNING' WHERE id=? AND status='PENDING'", (cid,))
            c.commit()
            return cur.rowcount == 1

    def progress(self, cid: int, text: str) -> None:
        """How far a running command is."""
        with closing(self._conn()) as c:
            c.execute("UPDATE commands SET result=? WHERE id=? AND status='RUNNING'", (text[:500], cid))
            c.commit()

    def mark(self, cid: int, status: str, result: str) -> None:
        with closing(self._conn()) as c:
            c.execute("UPDATE commands SET status=?, result=?, done_at=? WHERE id=?", (status, result[:500], time.time(), cid))
            c.commit()

    def get(self, cid: int) -> Optional[Dict[str, Any]]:
        with closing(self._conn()) as c:
            r = c.execute("SELECT id, created_at, kind, payload, actor, status, result, done_at FROM commands WHERE id=?",
                          (cid,)).fetchone()
        if not r:
            return None
        return {"id": r[0], "created_at": r[1], "kind": r[2], "payload": json.loads(r[3]), "actor": r[4],
                "status": r[5], "result": r[6], "done_at": r[7]}

    def recent(self, limit: int = 20) -> List[Dict[str, Any]]:
        with closing(self._conn()) as c:
            rows = c.execute("SELECT id FROM commands ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [self.get(r[0]) for r in rows]
