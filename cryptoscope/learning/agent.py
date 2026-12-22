"""The learning agent: every hour it reviews the fleet's trade decisions and updates what it has learned.

1. Score: every TradeIntent whose time limit has passed - approved or vetoed - is replayed on the 1-minute
   candles that followed it (cryptoscope/learning/outcomes.py) and its context is recorded
   (cryptoscope/learning/features.py). Each decision is scored once and kept in work/runtime/learning.db.
2. Learn: contexts where taking the trade lost money are found with statistics that resist noise, and
   lessons that stopped being true are retired (cryptoscope/learning/lessons.py).
3. Apply: ACTIVE and CAUTION lessons are written to work/runtime/lessons.json, which RiskBot reads before
   every entry: ACTIVE vetoes the entry, CAUTION halves its size. Lessons only restrict trading.
4. Adapt (cryptoscope/learning/adapt.py): edge sizer, decay shut-off, market regime, scale-out choice and the daily
   scalper search, each written to a setting the fleet reads before its next entry.
5. Report: every change is journaled with its reason, shown on the P&L page and sent to Telegram.
Paper / testnet only, like the rest of the fleet. Lessons only veto or shrink; the one thing that can enlarge a
trade is the edge sizer the operator chose (a strategy with a statistically proven edge after fees, up to 33 % of NAV).
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from cryptoscope.learning import lessons as L
from cryptoscope.learning.features import closed_before, context, horizon_seconds, klines, resample
from cryptoscope.learning.outcomes import replay, replay_scale_out

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / "work" / "runtime"
LESSONS_FILE = RUNTIME / "lessons.json"
logger = logging.getLogger(__name__)

HISTORY_S = 26 * 3600          # 1m candles before a decision: 24 h move + EMA50 on 15m bars
MAX_PER_RUN = 400


class LearningAgent:
    def __init__(self, runtime: Path = RUNTIME, fetch: Callable = klines, notify: Optional[Callable[[str], Any]] = None,
                 every_s: float = 3600.0, lessons_file: Optional[Path] = None):
        self.runtime = Path(runtime)
        self.fetch, self.notify, self.every_s = fetch, notify, every_s
        try:                                 # the paper account's fee per side (0.1 %, 0.075 % with BNB)
            from cryptoscope.execution.fill_model import trading_costs
            self.fee = float(trading_costs()["fee"])
        except Exception:
            self.fee = 0.001
        self.lessons_file = Path(lessons_file) if lessons_file else self.runtime / "lessons.json"
        self.db_path = self.runtime / "learning.db"
        self.state_path = self.runtime / "learning_state.json"
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self.running = False
        self.last: Dict[str, Any] = {}
        self.next_run: Optional[float] = None
        with closing(self._db()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS decisions(intent_id TEXT PRIMARY KEY, ts REAL, symbol TEXT, decision TEXT,
                    vetoes TEXT, features TEXT, ret REAL, reason TEXT, minutes INTEGER, entry REAL, exit REAL, labeled_at REAL);
                CREATE TABLE IF NOT EXISTS changes(at REAL, lesson_id TEXT, text TEXT, from_status TEXT, to_status TEXT, why TEXT);
            """)
            cols = {r[1] for r in db.execute("PRAGMA table_info(decisions)")}
            for col, typ in (("strategy", "TEXT"), ("ret_so", "REAL")):
                if col not in cols:
                    db.execute(f"ALTER TABLE decisions ADD COLUMN {col} {typ}")
            db.commit()

    def _db(self) -> sqlite3.Connection:
        self.runtime.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.db_path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    # ------------------------------------------------------------------ 1. score
    def pending(self, now: float) -> List[Dict[str, Any]]:
        """Journal decisions whose time limit has passed and that are not scored yet."""
        jr = self.runtime / "trading_journal.db"
        if not jr.exists():
            return []
        with closing(sqlite3.connect(jr.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            rows = [dict(r) for r in db.execute("""
                SELECT i.timestamp, i.intent_id, i.symbol, i.direction, i.entry_price, i.stop_loss, i.take_profit,
                       i.strategy_id, d.verdict, d.conviction_score AS conviction, m.mean_p AS meta_p,
                       r.decision, r.veto_reasons AS vetoes
                FROM trade_intents i LEFT JOIN debates d USING(intent_id) LEFT JOIN meta_labels m USING(intent_id)
                LEFT JOIN risk_decisions r USING(intent_id) ORDER BY i.timestamp""")]
        with closing(self._db()) as db:
            done = {r[0] for r in db.execute("SELECT intent_id FROM decisions")}
        out = []
        for r in rows:
            if r["intent_id"] in done or str(r["direction"]).upper() not in ("BUY", "LONG"):
                continue
            if not (r["entry_price"] and r["stop_loss"] and r["take_profit"]) or r["stop_loss"] >= r["entry_price"]:
                continue
            if r["timestamp"] + horizon_seconds(r["entry_price"], r["stop_loss"], r["take_profit"]) + 120 <= now:
                out.append(r)
        return out[:MAX_PER_RUN]

    def score(self, now: float, progress: Callable[[str], None] = lambda _t: None) -> int:
        todo = self.pending(now)
        if not todo:
            return 0
        t0, t1 = min(r["timestamp"] for r in todo), max(r["timestamp"] for r in todo)
        btc = self.fetch("BTCUSDT", "1h", t0 - 60 * 3600, t1 + 3600)
        by_symbol: Dict[str, List[Dict[str, Any]]] = {}
        for r in todo:
            by_symbol.setdefault(r["symbol"], []).append(r)
        saved = 0
        for k, (sym, rs) in enumerate(sorted(by_symbol.items()), 1):
            progress(f"scoring {sym} ({k}/{len(by_symbol)})")
            for cluster in _clusters(rs, HISTORY_S):
                a = cluster[0]["timestamp"] - HISTORY_S
                b = cluster[-1]["timestamp"] + max(horizon_seconds(r["entry_price"], r["stop_loss"], r["take_profit"])
                                                   for r in cluster) + 120
                try:
                    c1m = self.fetch(sym, "1m", a, b)
                except Exception as exc:
                    logger.warning("learning: candles for %s unavailable (%s)", sym, type(exc).__name__)
                    continue
                c15 = resample(c1m, 900)
                rows = []
                for r in cluster:
                    t = r["timestamp"]
                    feats = context(r, closed_before(c15, t, 900), closed_before(btc, t, 3600))
                    hz = horizon_seconds(r["entry_price"], r["stop_loss"], r["take_profit"])
                    out = replay(c1m, t, r["stop_loss"], r["take_profit"], hz, fee=self.fee)
                    so = replay_scale_out(c1m, t, r["stop_loss"], r["take_profit"], hz, fee=self.fee)
                    rows.append((r["intent_id"], t, sym, r.get("decision") or "UNKNOWN", r.get("vetoes") or "",
                                 json.dumps(feats), out and out["ret"], out["reason"] if out else "NO_DATA",
                                 out and out["minutes"], out and out["entry"], out and out["exit"], now,
                                 r.get("strategy_id"), so and so["ret"]))
                with closing(self._db()) as db, db:
                    db.executemany("INSERT OR REPLACE INTO decisions(intent_id, ts, symbol, decision, vetoes, features, ret, "
                                   "reason, minutes, entry, exit, labeled_at, strategy, ret_so) "
                                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                saved += len(rows)
        return saved

    def rows(self) -> List[Dict[str, Any]]:
        with closing(self._db()) as db:
            return [{"intent_id": r["intent_id"], "ts": r["ts"], "symbol": r["symbol"], "decision": r["decision"],
                     "vetoes": r["vetoes"], "features": json.loads(r["features"]), "ret": r["ret"], "reason": r["reason"],
                     "strategy": r["strategy"], "ret_so": r["ret_so"]}
                    for r in db.execute("SELECT * FROM decisions ORDER BY ts")]

    # ------------------------------------------------------------------ 2-4. learn, apply, report
    def _state(self) -> Dict[str, Any]:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"book": {}}

    def _write(self, path: Path, data: Any) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=1, default=float), encoding="utf-8")
        os.replace(tmp, path)

    def run_once(self, now: Optional[float] = None, progress: Callable[[str], None] = lambda _t: None) -> Dict[str, Any]:
        if not self._lock.acquire(blocking=False):
            return {"status": "BUSY"}
        self.running = True
        try:
            now = time.time() if now is None else now
            scored = self.score(now, progress)
            progress("learning")
            rows = self.rows()
            state = self._state()
            book, changes = L.update(state.get("book", {}), rows, now)
            self._write(self.state_path, {"book": book, "updated_at": now})
            self._write(self.lessons_file, {"generated_at": now, "lessons": L.active_for(book)})
            try:                                       # 4. adapt: sizing, decay, regime, scale-out, scalper search
                from cryptoscope.learning import adapt
                progress("adapting")
                adapted = adapt.run(self, now, progress)
                changes = list(changes) + adapted["changes"]
            except Exception as exc:
                logger.exception("adapt step failed")
                adapted = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            if changes:
                with closing(self._db()) as db, db:
                    db.executemany("INSERT INTO changes VALUES(?,?,?,?,?,?)",
                                   [(c["at"], c["id"], c["text"], c["from"], c["to"], c["why"]) for c in changes])
                self._tell(changes)
            self.last = {"status": "OK", "at": now, "scored": scored, "changes": len(changes),
                         "decisions": len(rows), "active": sum(1 for b in book.values() if b["status"] == "ACTIVE"),
                         "caution": sum(1 for b in book.values() if b["status"] == "CAUTION")}
            return self.last
        except Exception as exc:                       # a failed run never touches the lessons in force
            logger.exception("learning run failed")
            self.last = {"status": "ERROR", "at": time.time(), "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            return self.last
        finally:
            self.running = False
            self._lock.release()

    def _tell(self, changes: List[Dict[str, Any]]) -> None:
        if not self.notify:
            return
        icon = {"ACTIVE": "⛔", "CAUTION": "⚠️", "RETIRED": "♻️", "OFF": "🛑", "PROMOTED": "🚀"}
        lines = [f"{icon.get(c['to'], '•')} <b>{c['to']}</b>: {c['text']}\n   {c['why']}" for c in changes[:8]]
        more = f"\n…and {len(changes) - 8} more" if len(changes) > 8 else ""
        try:
            self.notify("🧠 ZILLERS learning agent: what changed\n" + "\n".join(lines) + more +
                        "\nPaper only. Lessons veto or shrink; sizes grow only with a proven edge (max 33% of NAV).")
        except Exception:
            pass

    def status(self) -> Dict[str, Any]:
        rows = self.rows()
        state = self._state()
        book = state.get("book", {})
        order = {"ACTIVE": 0, "CAUTION": 1, "RETIRED": 2}
        last = self.last or ({"status": "OK", "at": state["updated_at"]} if state.get("updated_at") else {})
        with closing(self._db()) as db:
            changes = [dict(r) for r in db.execute("SELECT * FROM changes ORDER BY at DESC LIMIT 30")]
        now = time.time()
        near = sorted((c for c in L.evaluate(rows, now) if c["id"] not in book and c["mean"] < 0),
                      key=lambda c: c["q"])[:8]
        return {"status": "OK", "running": self.running, "last_run": last, "next_run": self.next_run,
                "every_min": round(self.every_s / 60), "summary": L.summarize(rows),
                "scored": sum(1 for r in rows if r["ret"] is not None),
                "no_data": sum(1 for r in rows if r["ret"] is None), "pending": len(self.pending(now)),
                "lessons": sorted(book.values(), key=lambda l: (order.get(l["status"], 3), l.get("q", 1))),
                "watching": near, "gate_audit": L.gate_audit(rows), "changes": changes,
                "adapt": self._adapt_state(),
                "thresholds": {"min_n": L.MIN_N, "q_active": L.Q_ACTIVE, "p_caution": L.P_CAUTION,
                               "retire_n": L.RETIRE_N, "lookback_days": L.LOOKBACK_DAYS},
                "method": __doc__.strip() + "\n\n" + L.__doc__.strip() + "\n\n" + _adapt_doc()}

    def _adapt_state(self) -> Dict[str, Any]:
        try:
            st = json.loads((self.runtime / "adapt_state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        from cryptoscope.execution.controllers import Controllers, known_strategies
        ctl = Controllers(self.runtime / "controllers.json")
        return {"last": st.get("last"), "scalp_search": st.get("scalp_search"), "strategy_search": st.get("strategy_search"),
                "regime": ctl.regime(),
                "controllers": [{k: c.get(k) for k in ("strategy", "enabled", "size_mult", "scale_out", "auto_note", "by")}
                                for c in known_strategies(self.runtime, ctl)]}

    def start(self, first_delay: float = 120.0) -> None:
        if self._thread and self._thread.is_alive():
            return

        def loop() -> None:
            self.next_run = time.time() + first_delay
            time.sleep(first_delay)
            while True:
                self.run_once()
                self.next_run = time.time() + self.every_s
                time.sleep(self.every_s)
        self._thread = threading.Thread(target=loop, name="learning-agent", daemon=True)
        self._thread.start()

    def start_now(self) -> bool:
        if self.running:
            return False
        threading.Thread(target=self.run_once, name="learning-run", daemon=True).start()
        return True


def _adapt_doc() -> str:
    from cryptoscope.learning import adapt
    return (adapt.__doc__ or "").strip()


def _clusters(rows: List[Dict[str, Any]], gap: float) -> List[List[Dict[str, Any]]]:
    """Group a symbol's decisions so each candle download covers decisions less than `gap` apart."""
    rows = sorted(rows, key=lambda r: r["timestamp"])
    out: List[List[Dict[str, Any]]] = [[rows[0]]]
    for r in rows[1:]:
        if r["timestamp"] - out[-1][-1]["timestamp"] > gap or len(out[-1]) >= 60:
            out.append([r])
        else:
            out[-1].append(r)
    return out
