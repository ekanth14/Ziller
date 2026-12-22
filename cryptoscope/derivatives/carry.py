"""Paper funding-carry trades: long one venue's perpetual, short another's, same number of coins on both.

Everything is simulated from public data; there is no code here that can send an order. What is modelled:
  entry / exit   each leg walks that venue's live order book for the size and pays its taker fee. The books are read
                 one after the other, so a price that moves between the two legs shows up as leg risk
  funding        booked once per real settlement of each venue, from the rate it actually settled at
  margin         isolated per leg (size / leverage). A leg whose loss reaches its liquidation price is gone with its
                 margin, and the other leg is closed at the mark: the usual way a "risk-free" carry loses money
  alerts         a leg that has used 70% of the way to its liquidation; a spread whose settled funding turned negative
Prices are checked once a minute while the dashboard runs, so a spike between two checks, or while it is off, is missed.
"""
from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from cryptoscope.derivatives import funding as F
from cryptoscope.derivatives import venues as V

SCHEMA = """CREATE TABLE IF NOT EXISTS carry (id TEXT PRIMARY KEY, base TEXT NOT NULL, status TEXT NOT NULL,
  notional REAL NOT NULL, leverage REAL NOT NULL, qty REAL NOT NULL,
  long_venue TEXT NOT NULL, long_symbol TEXT NOT NULL, long_entry REAL NOT NULL, long_mark REAL NOT NULL, long_paid REAL NOT NULL,
  short_venue TEXT NOT NULL, short_symbol TEXT NOT NULL, short_entry REAL NOT NULL, short_mark REAL NOT NULL, short_paid REAL NOT NULL,
  price_pnl REAL NOT NULL, funding REAL NOT NULL, fees REAL NOT NULL, settlements INTEGER NOT NULL,
  net_hourly_at_open REAL NOT NULL, alerted TEXT NOT NULL, note TEXT NOT NULL,
  opened_at REAL NOT NULL, closed_at REAL, updated_at REAL NOT NULL, opened_by TEXT)"""
MAX_OPEN = 20
SETTLED_EVERY_S = 600.0     # ask for new settlements at most this often per trade


class CarryBook:
    def __init__(self, path: Path, rows: Callable[[str], Sequence[Dict[str, Any]]] = V.SNAPSHOT.coin,
                 book: Callable[[Dict[str, Any]], Dict[str, Any]] = V.book,
                 settled: Callable[[Dict[str, Any], float], List[Tuple[float, float]]] = V.settled,
                 clock: Callable[[], float] = time.time, gate: Callable[[], bool] = lambda: True,
                 notify: Optional[Callable[[str], Any]] = None, period: float = 60.0):
        self.path, self.rows, self.book, self.settled = Path(path), rows, book, settled
        self.clock, self.gate, self.notify, self.period = clock, gate, notify, period
        self._lock = threading.RLock()
        self._asked: Dict[str, float] = {}
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._db()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(SCHEMA)
            db.commit()

    def _db(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    # ------------------------------------------------------------------ actions
    def open(self, base: str, notional: float, leverage: float, actor: str) -> Dict[str, Any]:
        if not self.gate():
            raise ValueError("the emergency halt is engaged; paper trades are paused too")
        if not 10 <= notional <= 1e6 or not 1 <= leverage <= 10:
            raise ValueError("size must be 10 to 1,000,000 USD and leverage 1 to 10")
        with closing(self._db()) as db:
            if db.execute("SELECT COUNT(*) FROM carry WHERE status='OPEN'").fetchone()[0] >= MAX_OPEN:
                raise ValueError(f"at most {MAX_OPEN} open carry trades")
        pair = F.best_pair(self.rows(base))
        if not pair:
            raise ValueError(f"no funding spread for {base} on two venues with enough volume")
        lo, hi = pair["long"], pair["short"]
        fills = []
        for r, side in ((lo, "asks"), (hi, "bids")):
            price, filled = F.walk(self.book(r)[side], notional)
            if not price or filled < 0.999:
                raise ValueError(f"the order book on {r['venue']} is too thin for ${notional:,.0f}")
            fills.append(price)
        qty, now = notional / ((fills[0] + fills[1]) / 2), self.clock()
        fees = qty * (fills[0] * V.TAKER[lo["venue"]] + fills[1] * V.TAKER[hi["venue"]])
        tid = uuid.uuid4().hex[:12]
        with self._lock, closing(self._db()) as db:
            db.execute("INSERT INTO carry VALUES (" + ",".join("?" * 27) + ")",
                       (tid, base, "OPEN", notional, leverage, qty,
                        lo["venue"], lo["symbol"], fills[0], lo["mark"], now, hi["venue"], hi["symbol"], fills[1], hi["mark"], now,
                        qty * (lo["mark"] - fills[0]) + qty * (fills[1] - hi["mark"]), 0.0, fees, 0,
                        pair["net_hourly"], "", "", now, None, now, actor))
            db.commit()
        self.ensure_running()
        return self.get(tid)

    def close(self, tid: str) -> Dict[str, Any]:
        with self._lock:
            t = self.get(tid)
            if t["status"] != "OPEN":
                raise ValueError("this trade is already closed")
            legs = self._legs(t)
            if not legs:
                raise ValueError("no price from one of the exchanges right now; try again")
            self._funding(t, legs)
            out = []
            for r, side in ((legs[0], "bids"), (legs[1], "asks")):
                price, _ = F.walk(self.book(r)[side], t["qty"] * r["mark"])
                out.append(price or r["mark"])
            t["long_mark"], t["short_mark"] = out
            t["price_pnl"] = t["qty"] * (out[0] - t["long_entry"]) + t["qty"] * (t["short_entry"] - out[1])
            t["fees"] += t["qty"] * (out[0] * V.TAKER[t["long_venue"]] + out[1] * V.TAKER[t["short_venue"]])
            t.update(status="CLOSED", closed_at=self.clock())
            self._save(t)
        return self.get(tid)

    def delete(self, tid: str) -> None:
        if self.get(tid)["status"] == "OPEN":
            raise ValueError("close the trade first")
        with self._lock, closing(self._db()) as db:
            db.execute("DELETE FROM carry WHERE id=?", (tid,))
            db.commit()

    # ------------------------------------------------------------------ marking
    def _legs(self, t: Dict[str, Any]) -> Optional[Tuple[Dict[str, Any], Dict[str, Any]]]:
        by = {(r["venue"], r["symbol"]): r for r in self.rows(t["base"])}
        lo, hi = by.get((t["long_venue"], t["long_symbol"])), by.get((t["short_venue"], t["short_symbol"]))
        return (lo, hi) if lo and hi else None

    def _funding(self, t: Dict[str, Any], legs: Tuple[Dict[str, Any], Dict[str, Any]]) -> None:
        """Longs pay a positive rate, shorts receive it. A venue that does not answer is caught up next time."""
        for side, r, sign in (("long", legs[0], -1), ("short", legs[1], 1)):
            try:
                paid = self.settled(r, t[side + "_paid"])
            except Exception:
                continue
            for at, rate in paid:
                if at > t[side + "_paid"]:
                    t["funding"] += sign * rate * t["qty"] * r["mark"]
                    t["settlements"] += 1
                    t[side + "_paid"] = at

    def tick(self) -> int:
        """Mark every open trade, book the funding that settled, and liquidate a leg that ran out of margin."""
        with closing(self._db()) as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM carry WHERE status='OPEN'")]
        for t in rows:
            try:
                legs = self._legs(t)
            except Exception:
                legs = None
            if not legs:
                continue
            with self._lock:
                if self.get(t["id"])["status"] != "OPEN":      # closed from the page meanwhile
                    continue
                if self.clock() - self._asked.get(t["id"], 0.0) >= SETTLED_EVERY_S:
                    self._asked[t["id"]] = self.clock()
                    self._funding(t, legs)
                self._mark(t, legs)
                self._save(t)
        return len(rows)

    def _mark(self, t: Dict[str, Any], legs: Tuple[Dict[str, Any], Dict[str, Any]]) -> None:
        q, lm, sm = t["qty"], legs[0]["mark"], legs[1]["mark"]
        long_pnl, short_pnl = q * (lm - t["long_entry"]), q * (t["short_entry"] - sm)
        t.update(long_mark=lm, short_mark=sm, price_pnl=long_pnl + short_pnl)
        used = self._used(t)
        side = "long" if used["long"] >= used["short"] else "short"
        venue, margin = t[side + "_venue"], t["notional"] / t["leverage"]
        if used[side] >= 1:
            other = "short" if side == "long" else "long"
            kept = short_pnl if side == "long" else long_pnl
            t["fees"] += q * (sm if other == "short" else lm) * V.TAKER[t[other + "_venue"]]
            t.update(status="LIQUIDATED", closed_at=self.clock(), price_pnl=kept - margin,
                     note=f"{side} leg on {venue} liquidated; its ${margin:,.0f} margin is lost, the other leg closed at the mark")
            self._tell(f"Paper carry {t['base']}: {t['note']}. Result ${t['price_pnl'] + t['funding'] - t['fees']:+,.2f}")
        elif used[side] >= 0.7 and "liq" not in t["alerted"]:
            t["alerted"] += "liq,"
            self._tell(f"Paper carry {t['base']}: the {side} leg on {venue} is {used[side]:.0%} of the way to its liquidation "
                       f"price. The other venue's profit cannot cover it.")
        elif t["settlements"] >= 4 and t["funding"] < 0 and "neg" not in t["alerted"]:
            t["alerted"] += "neg,"
            self._tell(f"Paper carry {t['base']}: the spread has turned; settled funding so far is ${t['funding']:+,.2f}.")

    @staticmethod
    def _used(t: Dict[str, Any]) -> Dict[str, float]:
        """How far each leg's price has gone towards its own liquidation (1 = liquidated)."""
        liq = F.liquidation_moves(t["leverage"])
        return {"long": max(0.0, (t["long_mark"] / t["long_entry"] - 1) / liq["long"]),
                "short": max(0.0, (t["short_mark"] / t["short_entry"] - 1) / liq["short"])}

    def _tell(self, text: str) -> None:
        if self.notify:
            try:
                self.notify(text)
            except Exception:
                pass

    def _save(self, t: Dict[str, Any]) -> None:
        cols = ("status", "long_mark", "long_paid", "short_mark", "short_paid", "price_pnl", "funding", "fees", "settlements",
                "alerted", "note", "closed_at")
        with closing(self._db()) as db:
            db.execute(f"UPDATE carry SET {', '.join(c + '=?' for c in cols)}, updated_at=? WHERE id=?",
                       (*[t[c] for c in cols], self.clock(), t["id"]))
            db.commit()

    # ------------------------------------------------------------------ reading
    def _view(self, r: sqlite3.Row) -> Dict[str, Any]:
        t = dict(r)
        hours = ((t["closed_at"] or self.clock()) - t["opened_at"]) / 3600
        t.update(net=t["price_pnl"] + t["funding"] - t["fees"], hours=hours, used=self._used(t))
        return t

    def get(self, tid: str) -> Dict[str, Any]:
        with closing(self._db()) as db:
            r = db.execute("SELECT * FROM carry WHERE id=?", (tid,)).fetchone()
        if not r:
            raise KeyError(tid)
        return self._view(r)

    def list(self) -> List[Dict[str, Any]]:
        with closing(self._db()) as db:
            return [self._view(r) for r in db.execute("SELECT * FROM carry ORDER BY opened_at DESC LIMIT 100")]

    # ------------------------------------------------------------------ loop
    def ensure_running(self) -> None:
        if self.period and (self._thread is None or not self._thread.is_alive()):
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="paper-carry", daemon=True)
            self._thread.start()

    def _loop(self) -> None:
        while not self._stop.wait(self.period):
            try:
                self.tick()                     # with nothing open this is one small local query
            except Exception:
                pass

    def stop_loop(self) -> None:
        self._stop.set()
