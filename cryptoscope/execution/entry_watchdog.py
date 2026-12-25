"""Why are entries not happening? Veto kinds for the Live page, and a watchdog that alerts when entries are stuck.

On 6 Dec 17:15 the learning agent switched off the fleet's only strategy and every coin showed BLOCKED for an hour
before anyone noticed. The same BLOCKED label was also shown for normal outcomes (the book is full, a trade too small
to pay its costs), so a real fault looked like every other veto. Every RiskBot veto now has one of four kinds:

  blocked   a switch or fault stops entries and needs the operator (strategy switched off, emergency halt,
            strategy not allowed on the coin, orders sized below the exchange minimum)
  paused    a safety pause that ends by itself (daily loss limit, drawdown protections, loss cool-down, trade count)
  full      the book is full: a position / exposure / correlation / budget cap is reached; a slot frees when a
            position closes
  skipped   this one trade was not worth taking (costs, learned lesson, decision model, debate, stop, size)

A fifth state, LESSONS, is shown when the learning agent's ACTIVE lessons veto every entry: no single lesson may
cover more than half of the decisions, but together they can switch a losing strategy off (they did on 6 Dec).

PRICES is shown when a TESTNET fleet refuses its coins because Binance testnet prices them too far from the real market.

An emergency halt is always an ALERT (`with_halt`): a halted fleet makes no decisions at all, so on 22 Dec the journal
alone read OK for 24 minutes.

The watchdog reads the trading journal every few minutes while the fleet runs. If, over the last 30 minutes, there
were at least 10 entry decisions, none approved, and at least half were stopped by a `blocked` reason, it raises an
ALERT: logged, shown on the Live page and the startup report, and pushed to Telegram / ntfy (at most once every 2 h
for the same cause). It never changes a gate or a controller itself: it only makes a stall impossible to miss.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Union

logger = logging.getLogger(__name__)

KINDS = ("blocked", "paused", "full", "skipped")          # most serious first
SIZE_RESULTS = ("BELOW_MIN_ORDER", "INVALID_SIZE")   # sizing that can never clear the exchange minimum is a block too
BLOCKED = ("CONTROLLER_OFF", "EMERGENCY_HALT", "CONTROLLER_SYMBOLS", "KILL_SWITCH", "TRADING_HALTED",
           "FUND_TOO_SMALL") + SIZE_RESULTS
PAUSED = ("DAILY_LOSS_LIMIT", "MAX_DRAWDOWN", "PROTECTION_", "LOSS_COOLDOWN", "MAX_DAILY_TRADES")
FULL = ("CONTROLLER_MAX_POSITIONS", "MAX_POSITIONS", "MAX_OPEN_POSITIONS", "FUND_MAX_POSITIONS", "FUND_SPENT", "OPEN_RISK_CAP",
        "EXPOSURE_CAP", "CORRELATION_CAP", "CONTROLLER_BUDGET", "ALREADY_IN_POSITION")
LABEL = {"blocked": "BLOCKED", "paused": "PAUSED", "full": "FULL", "skipped": "SKIPPED"}


def code_of(reason: str) -> str:
    r = (reason or "").strip()
    if r.startswith("Debate"):
        return "DEBATE_REJECT"
    if r.startswith("ACTIVE: decision model"):
        return "DECISION_MODEL"
    head = r.split(":", 1)[0].strip()
    return head.split(" ")[0] if head else ""


def kind_of(code: str) -> str:
    if any(code == c or code.startswith(c) for c in BLOCKED):
        return "blocked"
    if any(code == c or code.startswith(c) for c in PAUSED):
        return "paused"
    if code in FULL:
        return "full"
    return "skipped"


def _parts(reasons: Union[str, Iterable[str], None]) -> List[str]:
    if not reasons:
        return []
    if isinstance(reasons, str):
        return [p.strip() for p in reasons.split(";") if p.strip()]
    return [str(p).strip() for p in reasons if str(p).strip()]


def classify(reasons: Union[str, Iterable[str], None]) -> Optional[Dict[str, str]]:
    """The most serious reason of one veto: {kind, label, code, text}; None when there is no reason.

    A cap that is used up cuts the order to nothing, so RiskBot also writes that it is below the exchange minimum. That
    second reason is only the result: the veto takes the label of the full book or the pause that caused it."""
    best = None
    # fragments of a longer message ("one position per coin.") start in lower case and are not reasons
    found = [(code, part) for code, part in ((code_of(p), p) for p in _parts(reasons)) if code[:1].isupper()]
    if any(kind_of(code) in ("full", "paused") for code, _ in found):
        found = [(code, part) for code, part in found if code not in SIZE_RESULTS]
    for code, part in found:
        k = kind_of(code)
        if best is None or KINDS.index(k) < KINDS.index(best["kind"]):
            best = {"kind": k, "label": LABEL[k], "code": code, "text": part[:200]}
    return best


def check(journal: Path, now: Optional[float] = None, window_s: float = 1800.0, since: Optional[float] = None,
          min_decisions: int = 10) -> Dict[str, Any]:
    """Entry decisions of the last `window_s` seconds: counts by kind and a status (OK / FULL / PAUSED / ALERT)."""
    now = time.time() if now is None else now
    start = max(now - window_s, float(since or 0))
    out: Dict[str, Any] = {"status": "OK", "at": now, "window_s": window_s, "decisions": 0, "approved": 0,
                           "kinds": {k: 0 for k in KINDS}, "codes": {}, "text": ""}
    if not Path(journal).exists():
        out["text"] = "no trading journal yet"
        return out
    try:
        with closing(sqlite3.connect(Path(journal).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
            rows = db.execute("SELECT decision, veto_reasons FROM risk_decisions WHERE timestamp >= ? AND timestamp <= ?",
                              (start, now)).fetchall()
    except sqlite3.Error as err:
        out.update(status="UNKNOWN", text=f"journal unreadable: {type(err).__name__}")
        return out
    codes: Dict[str, Counter] = {k: Counter() for k in KINDS}
    for decision, reasons in rows:
        out["decisions"] += 1
        if decision == "APPROVED":
            out["approved"] += 1
            continue
        c = classify(reasons)
        if c:
            out["kinds"][c["kind"]] += 1
            codes[c["kind"]][c["code"]] += 1
    out["codes"] = {k: dict(v.most_common(5)) for k, v in codes.items() if v}
    n, mins = out["decisions"], int(window_s // 60)
    if n >= min_decisions and out["approved"] == 0:
        for kind, status in (("blocked", "ALERT"), ("paused", "PAUSED"), ("full", "FULL")):
            if out["kinds"][kind] >= n / 2:
                top = ", ".join(f"{c} x{k}" for c, k in codes[kind].most_common(3))
                out["status"] = status
                out["text"] = {
                    "ALERT": f"entries stuck: 0 of {n} entry decisions approved in {mins} min, "
                             f"{out['kinds'][kind]} stopped by {top}. Bots page -> STRATEGY CONTROLLERS / System page.",
                    "PAUSED": f"safety pause: 0 of {n} approved in {mins} min ({top}); it ends by itself",
                    "FULL": f"book full: 0 of {n} approved in {mins} min ({top}); a slot frees when a position closes",
                }[status]
                break
    lesson_n = codes["skipped"].get("LESSON", 0)
    if out["status"] == "OK" and n >= min_decisions and out["approved"] == 0 and lesson_n >= n / 2:
        # 6 Dec 19:36: 43 ACTIVE lessons together vetoed 96 % of trend_structure's signals (each one alone covers at
        # most half): the strategy was switched off piecemeal and every coin only read SKIPPED.
        cov = lessons_coverage()
        out["status"] = "LESSONS"
        out["lessons"] = cov
        out["text"] = (f"sitting out: learned lessons vetoed {lesson_n} of {n} entry decisions in {mins} min"
                       + (f"; {cov['active']} active lessons together veto {cov['share']:.0%} of the last "
                          f"{cov['decisions']} signals" if cov.get("decisions") else "")
                       + ". The strategy has no edge in these conditions; P&L page -> LEARNING AGENT")
    gap_n = codes["skipped"].get("TESTNET_PRICE_GAP", 0)
    if out["status"] == "OK" and n >= min_decisions and out["approved"] == 0 and gap_n >= n / 2:
        out["status"] = "PRICES"
        out["text"] = (f"{gap_n} of {n} entries skipped in {mins} min: Binance testnet prices these coins too far from the "
                       "real market. PAPER trades at real prices")
    if out["status"] == "OK":
        out["text"] = (f"{out['approved']} of {n} entry decisions approved in {mins} min" if n
                       else f"no entry decisions in {mins} min")
    return out


def with_halt(res: Dict[str, Any], snap: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """`res`, turned into an ALERT while the emergency halt is set."""
    if snap is None:
        from cryptoscope.security.halt_state import GovernorState
        snap = GovernorState().snapshot()
    if not snap.get("halted"):
        return res
    at = snap.get("changed_at")
    when = f" since {time.strftime('%H:%M', time.localtime(float(at)))}" if at else ""
    return {**res, "status": "ALERT", "halted": True,
            "text": f"all trading is halted{when}: {snap.get('reason')}. System page -> RESUME (admin password)"}


def lessons_coverage(last: int = 300, runtime: Optional[Path] = None) -> Dict[str, Any]:
    """How many of the last `last` scored decisions the ACTIVE lessons, taken together, would veto."""
    import json
    rt = Path(runtime) if runtime else Path(__file__).resolve().parents[2] / "work" / "runtime"
    try:
        from cryptoscope.learning.lessons import matches
        doc = json.loads((rt / "lessons.json").read_text(encoding="utf-8"))
        rules = doc.get("lessons", doc) if isinstance(doc, dict) else doc
        active = [tuple(tuple(c) for c in r["conditions"]) for r in rules if r.get("status") == "ACTIVE"]
        with closing(sqlite3.connect((rt / "learning.db").resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
            rows = db.execute("SELECT features FROM decisions WHERE features IS NOT NULL ORDER BY ts DESC LIMIT ?",
                              (last,)).fetchall()
        feats = [json.loads(f) for (f,) in rows]
        hit = sum(1 for f in feats if any(matches(c, f) for c in active))
        return {"active": len(active), "decisions": len(feats), "vetoed": hit,
                "share": round(hit / len(feats), 4) if feats else None}
    except Exception as err:                              # report only: never let this break the watchdog
        return {"error": type(err).__name__}


class EntryWatchdog:
    """Background check every `every_s` while the fleet runs; notifies on a new ALERT (once per `cooldown_s` per cause)."""

    def __init__(self, journal: Path, fleet_status: Callable[[], Dict[str, Any]],
                 notify: Optional[Callable[[str], Any]] = None, every_s: float = 300.0, cooldown_s: float = 7200.0,
                 since: Callable[[], Optional[float]] = lambda: None,
                 halt: Callable[[], Optional[Dict[str, Any]]] = lambda: None):
        self.journal, self.fleet_status, self.notify = Path(journal), fleet_status, notify
        self.every_s, self.cooldown_s, self.since, self.halt = every_s, cooldown_s, since, halt
        self.last: Dict[str, Any] = {"status": "OK", "text": "not checked yet", "decisions": 0}
        self._sent: Dict[str, float] = {}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def current(self) -> Dict[str, Any]:
        """The last check, with the halt state of this moment (no 5-minute delay). The halt sends its own alert."""
        return with_halt(self.last, self.halt()) if (self.fleet_status() or {}).get("running") else self.last

    def tick(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = time.time() if now is None else now
        st = self.fleet_status() or {}
        if not st.get("running"):
            self.last = {"status": "IDLE", "text": "fleet not running", "decisions": 0, "at": now}
            return self.last
        started = st.get("started_at")
        res = check(self.journal, now, since=max(float(started or 0), float(self.since() or 0)) or None)
        self.last = res
        if res["status"] == "ALERT":
            cause = ",".join(sorted(res["codes"].get("blocked", {})))
            if now - self._sent.get(cause, 0) >= self.cooldown_s:
                self._sent[cause] = now
                logger.error("ENTRY WATCHDOG: %s", res["text"])
                if self.notify:
                    try:
                        self.notify(f"<b>ZILLERS: entries stuck</b>\n{res['text']}")
                    except Exception as exc:                  # an alert channel must never break the watchdog
                        logger.warning("entry watchdog notify failed: %s", exc)
        return self.current()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return

        def loop():
            while not self._stop.wait(self.every_s):
                try:
                    self.tick()
                except Exception as exc:
                    logger.warning("entry watchdog check failed: %s", exc)
        self._thread = threading.Thread(target=loop, name="entry-watchdog", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
