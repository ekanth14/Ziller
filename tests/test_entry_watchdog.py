"""Entry watchdog: veto kinds on the Live page and the stuck-entries alert (6 Dec: CONTROLLER_OFF blocked every coin)."""
from __future__ import annotations

import sqlite3

import pytest

from cryptoscope.execution import entry_watchdog as ew


def _journal(path, rows):
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE risk_decisions (timestamp REAL, intent_id TEXT, symbol TEXT, decision TEXT, veto_reasons TEXT,"
               " approved_quantity REAL, position_size_usd REAL, stop_distance_pct REAL)")
    db.executemany("INSERT INTO risk_decisions VALUES (?,?,?,?,?,0,0,0)",
                   [(t, f"i{i}", "XUSDT", d, r) for i, (t, d, r) in enumerate(rows)])
    db.commit()
    db.close()
    return path


@pytest.mark.parametrize("reasons,kind,code", [
    ("CONTROLLER_OFF: strategy trend_structure is switched off", "blocked", "CONTROLLER_OFF"),
    ("EMERGENCY_HALT_ACTIVE: Trading halted (x)", "blocked", "EMERGENCY_HALT_ACTIVE"),
    ("PROTECTION_MAXDRAWDOWN: Closed-trade drawdown -20% in 48 h", "paused", "PROTECTION_MAXDRAWDOWN"),
    ("DAILY_LOSS_LIMIT: 5% hit", "paused", "DAILY_LOSS_LIMIT"),
    ("CONTROLLER_MAX_POSITIONS: trend_structure already holds 10 (max 10)", "full", "CONTROLLER_MAX_POSITIONS"),
    ("ALREADY_IN_POSITION: XUSDT is already held; one position per coin.", "full", "ALREADY_IN_POSITION"),
    ("FUND_COST: target 50 bp is under 2.5x the 25 bp round trip", "skipped", "FUND_COST"),
    ("BELOW_MIN_ORDER: $2.75 is below the exchange minimum of $5.00", "blocked", "BELOW_MIN_ORDER"),
    ("Debate layer verdict is REJECT (Conviction: 7.0)", "skipped", "DEBATE_REJECT"),
    ("LESSON: ACTIVE: btc_regime = BTC down; ACTIVE: decision model p 0.41 < 0.50", "skipped", "LESSON"),
])
def test_classify_kinds(reasons, kind, code):
    c = ew.classify(reasons)
    assert c["kind"] == kind and c["code"] == code and c["label"] == kind.upper()


def test_classify_takes_the_most_serious_reason():
    c = ew.classify("CONTROLLER_MAX_POSITIONS: full; FUND_COST: too dear; CONTROLLER_OFF: switched off")
    assert c["kind"] == "blocked" and c["code"] == "CONTROLLER_OFF"
    assert ew.classify(["FUND_COST: x", "MAX_POSITIONS: 23/23"])["kind"] == "full"
    assert ew.classify("") is None and ew.classify(None) is None


def test_watchdog_alerts_only_when_a_switch_blocks_everything(tmp_path):
    now = 10_000.0
    stuck = _journal(tmp_path / "a.db", [(now - 60 * i, "VETOED", "CONTROLLER_OFF: strategy s is switched off") for i in range(12)])
    r = ew.check(stuck, now)
    assert r["status"] == "ALERT" and "CONTROLLER_OFF x12" in r["text"] and r["kinds"]["blocked"] == 12
    full = _journal(tmp_path / "b.db", [(now - 60 * i, "VETOED", "CONTROLLER_MAX_POSITIONS: holds 10 (max 10)") for i in range(12)])
    assert ew.check(full, now)["status"] == "FULL"
    paused = _journal(tmp_path / "c.db", [(now - 60 * i, "VETOED", "PROTECTION_MAXDRAWDOWN: dd") for i in range(12)])
    assert ew.check(paused, now)["status"] == "PAUSED"
    trading = _journal(tmp_path / "d.db", [(now - 60, "APPROVED", "")] +
                       [(now - 60 * i, "VETOED", "CONTROLLER_OFF: s off") for i in range(2, 14)])
    assert ew.check(trading, now)["status"] == "OK"                    # something still trades: not stuck
    few = _journal(tmp_path / "e.db", [(now - 60 * i, "VETOED", "CONTROLLER_OFF: s off") for i in range(5)])
    assert ew.check(few, now)["status"] == "OK"                        # too few decisions to call it
    old = _journal(tmp_path / "f.db", [(now - 7200 - i, "VETOED", "CONTROLLER_OFF: s off") for i in range(20)])
    assert ew.check(old, now)["status"] == "OK"                        # outside the 30-minute window
    assert ew.check(stuck, now, since=now - 300)["decisions"] == 6     # a new fleet run starts the window
    assert ew.check(tmp_path / "missing.db", now)["status"] == "OK"


def test_watchdog_thread_notifies_once_per_cause(tmp_path):
    now = 10_000.0
    # vetoes every minute from 12 minutes before `now` to an hour after it
    j = _journal(tmp_path / "a.db", [(now + 3700 - 60 * i, "VETOED", "CONTROLLER_OFF: s off") for i in range(75)])
    sent = []
    running = {"running": True, "started_at": 0}
    w = ew.EntryWatchdog(j, lambda: running, notify=sent.append, cooldown_s=3600)
    assert w.tick(now)["status"] == "ALERT" and len(sent) == 1 and "entries stuck" in sent[0]
    w.tick(now + 60)
    assert len(sent) == 1                                             # same cause inside the cool-down: no repeat
    w.tick(now + 3700)
    assert len(sent) == 2
    running["running"] = False
    assert w.tick(now)["status"] == "IDLE"

    def boom(_text):
        raise RuntimeError("telegram down")
    w2 = ew.EntryWatchdog(j, lambda: {"running": True}, notify=boom)
    assert w2.tick(now)["status"] == "ALERT"                          # a broken channel never breaks the watchdog


def test_live_status_uses_the_kinds():
    from cryptoscope.desk.live_view import _status
    book = {"position": None, "last": {"risk": {"timestamp": 100.0, "decision": "VETOED",
                                                "veto_reasons": "CONTROLLER_MAX_POSITIONS: holds 10 (max 10)"}}}
    assert _status(book) == "FULL: CONTROLLER_MAX_POSITIONS"
    book["last"]["risk"]["veto_reasons"] = "FUND_COST: too dear; CONTROLLER_OFF: off"
    assert _status(book) == "BLOCKED: CONTROLLER_OFF"
    book["last"]["risk"]["veto_reasons"] = "FUND_COST: target 50 bp"
    assert _status(book) == "SKIPPED: FUND_COST"


def test_startup_entries_check(tmp_path, monkeypatch):
    from cryptoscope.desk import startup
    now_rows = [(__import__("time").time() - 30 * i, "VETOED", "CONTROLLER_OFF: s off") for i in range(12)]
    monkeypatch.setattr(startup, "_ew_journal", lambda: _journal(tmp_path / "j.db", now_rows))
    monkeypatch.setattr("cryptoscope.execution.paper_capital.account_start", lambda: None)

    class Panel:
        host = "http://127.0.0.1:9"

        def models(self):
            return []
    checks = {c.key: c for c in startup.build_default_checks(
        "PAPER", kill_switch=None, risk_governor=None, fleet=None, autopilot=None, scanner=None, paper_bots=None,
        llm_panel=Panel(), laya_evaluator=None, klines=None, telegram_status=lambda: {})}
    status, detail = checks["entries"].fn()
    assert status == "warn" and "entries stuck" in detail


def test_tiny_account_with_a_cut_back_strategy_still_trades_at_the_minimum(tmp_path):
    """6 Dec: 4,000 INR (43 USDT) account, trend_structure pinned at x0.25 -> $11 orders became $2.75 and every entry
    was vetoed BELOW_MIN_ORDER. The cut-back now runs after the caps, where the exchange-minimum floor applies."""
    import asyncio
    from cryptoscope.execution.controllers import Controllers
    from cryptoscope.orchestrator.bots.risk_bot import RiskBot
    from cryptoscope.orchestrator.event_bus import EventBus
    from cryptoscope.orchestrator.events import DebateResult, RiskDecision, TradeIntent
    ctl = Controllers(tmp_path / "c.json")
    ctl.update("trend_structure", {"size_mult": 0.25, "pinned": True}, "admin")

    def decide(nav, max_order_pct):
        async def go():
            bot = RiskBot(EventBus(), initial_nav=nav, max_order_pct=max_order_pct, max_per_coin_pct=max_order_pct,
                          controllers=ctl, max_open_positions=5)
            bot.correlation_cap = 2.0
            it = TradeIntent(strategy_id="trend_structure", symbol="XRPUSDT", direction="BUY", entry_price=1.0,
                             stop_loss=0.98, take_profit=1.04)
            bot.cached_intents[it.intent_id] = it
            out = []

            async def emit(ev):
                out.append(ev)
            bot.emit = emit
            await bot._evaluate_risk(DebateResult(intent_id=it.intent_id, symbol="XRPUSDT", verdict="APPROVE", conviction_score=8))
            return next(e for e in out if isinstance(e, RiskDecision))
        return asyncio.run(go())
    small = decide(43.0, 0.256)
    assert small.decision == "APPROVED" and 5.0 <= small.position_size_usd <= 5.2
    big = decide(25_000.0, 0.17)                     # a large account still gets the full x0.25 cut
    assert big.decision == "APPROVED" and big.position_size_usd <= 25_000 * 0.17 * 0.25 + 1


def test_lessons_vetoing_everything_is_reported(tmp_path, monkeypatch):
    now = 10_000.0
    j = _journal(tmp_path / "a.db", [(now - 60 * i, "VETOED", "LESSON: ACTIVE: weekend = weekend") for i in range(12)])
    monkeypatch.setattr(ew, "lessons_coverage", lambda: {"active": 43, "decisions": 300, "vetoed": 290, "share": 0.967})
    r = ew.check(j, now)
    assert r["status"] == "LESSONS" and "43 active lessons together veto 97%" in r["text"]
    mixed = _journal(tmp_path / "b.db", [(now - 60, "APPROVED", "")] +
                     [(now - 60 * i, "VETOED", "LESSON: ACTIVE: x") for i in range(2, 14)])
    assert ew.check(mixed, now)["status"] == "OK"


def test_lessons_coverage_counts_the_union(tmp_path):
    import json
    (tmp_path / "lessons.json").write_text(json.dumps({"lessons": [
        {"conditions": [["weekend", "weekend"]], "status": "ACTIVE"},
        {"conditions": [["vol", "high"]], "status": "ACTIVE"},
        {"conditions": [["hour_utc", "06-11"]], "status": "RETIRED"}]}), encoding="utf-8")
    db = sqlite3.connect(tmp_path / "learning.db")
    db.execute("CREATE TABLE decisions (ts REAL, features TEXT)")
    feats = [{"weekend": "weekend", "vol": "low"}, {"weekend": "weekday", "vol": "high"},
             {"weekend": "weekday", "vol": "low", "hour_utc": "06-11"}, {"weekend": "weekday", "vol": "low"}]
    db.executemany("INSERT INTO decisions VALUES (?,?)", [(i, json.dumps(f)) for i, f in enumerate(feats)])
    db.commit()
    db.close()
    cov = ew.lessons_coverage(runtime=tmp_path)
    assert cov == {"active": 2, "decisions": 4, "vetoed": 2, "share": 0.5}


def test_testnet_lessons_shrink_instead_of_veto():
    """6 Dec: 43 ACTIVE lessons vetoed every testnet entry. On TESTNET only (operator's choice) an ACTIVE lesson halves
    the size instead; PAPER / LIVE (lessons_shrink_only False) still veto. Never enlarges, never lifts other gates."""
    import asyncio
    from cryptoscope.orchestrator.bots.risk_bot import RiskBot
    from cryptoscope.orchestrator.event_bus import EventBus
    from cryptoscope.orchestrator.events import DebateResult, RiskDecision, TradeIntent

    class Veto:
        def check(self, intent, debate):
            return {"veto": True, "size_mult": 0.0, "matched": ["ACTIVE: weekend = weekend"]}

    def decide(nav, shrink, lessons=True, max_order_pct=0.05):
        async def go():
            bot = RiskBot(EventBus(), initial_nav=nav, max_order_pct=max_order_pct, max_per_coin_pct=max_order_pct,
                          lessons=Veto() if lessons else None, max_open_positions=5)
            bot.lessons_shrink_only = shrink
            bot.correlation_cap = 2.0
            it = TradeIntent(symbol="ADAUSDT", direction="BUY", entry_price=1.0, stop_loss=0.98, take_profit=1.04)
            bot.cached_intents[it.intent_id] = it
            out = []

            async def emit(ev):
                out.append(ev)
            bot.emit = emit
            await bot._evaluate_risk(DebateResult(intent_id=it.intent_id, symbol="ADAUSDT", verdict="APPROVE", conviction_score=8))
            return next(e for e in out if isinstance(e, RiskDecision))
        return asyncio.run(go())

    paper = decide(10_000, shrink=False)
    assert paper.decision == "VETOED" and any(r.startswith("LESSON: ACTIVE") for r in paper.veto_reasons)
    base, testnet = decide(10_000, shrink=True, lessons=False), decide(10_000, shrink=True)
    assert testnet.decision == "APPROVED"
    assert testnet.position_size_usd == pytest.approx(base.position_size_usd * 0.5, abs=0.02)
    tiny = decide(43.0, shrink=True, max_order_pct=0.256)       # the 4,000 INR testnet account still clears $5
    assert tiny.decision == "APPROVED" and 5.0 <= tiny.position_size_usd <= 11.1


def test_engine_sets_lesson_shrink_on_testnet_only():
    import inspect
    from cryptoscope.orchestrator import engine
    src = inspect.getsource(engine)
    assert 'self.risk_bot.lessons_shrink_only = (self.mode == "TESTNET"' in src


def test_startup_entries_check_ignores_the_previous_run(tmp_path, monkeypatch):
    """6 Dec 20:08: START ALL warned about the stopped run's lesson vetoes, and about lesson coverage of PAST signals,
    while the new run was approving entries. Only the current run's decisions count; coverage is a note."""
    import time as _t
    from cryptoscope.desk import startup
    now = _t.time()
    old = [(now - 600 - 30 * i, "VETOED", "LESSON: ACTIVE: x") for i in range(12)]      # previous run
    new = [(now - 30, "APPROVED", "")]                                                   # current run
    jpath = _journal(tmp_path / "j.db", old + new)
    monkeypatch.setattr(startup, "_ew_journal", lambda: jpath)
    monkeypatch.setattr("cryptoscope.execution.paper_capital.account_start", lambda: None)
    monkeypatch.setattr(ew, "lessons_coverage", lambda: {"active": 43, "decisions": 300, "vetoed": 300, "share": 1.0})

    class Panel:
        host = "http://127.0.0.1:9"

        def models(self):
            return []

    class Fleet:
        def __init__(self, st):
            self.st = st

        def status(self):
            return self.st

    def run(fleet, mode="PAPER"):
        checks = {c.key: c for c in startup.build_default_checks(
            mode, kill_switch=None, risk_governor=None, fleet=fleet, autopilot=None, scanner=None, paper_bots=None,
            llm_panel=Panel(), laya_evaluator=None, klines=None, telegram_status=lambda: {})}
        return checks["entries"].fn()

    status, detail = run(Fleet({"running": False}))
    assert status == "ok" and "not started yet" in detail and "would veto 100%" in detail
    status, detail = run(Fleet({"running": True, "started_at": now - 120}))
    assert status == "ok" and "1 of 1 entry decisions approved" in detail
    status, detail = run(Fleet({"running": True, "started_at": now - 120}), "TESTNET")
    assert "halve the size instead" in detail
    stalled = _journal(tmp_path / "k.db", old)                                           # a real stall still warns
    monkeypatch.setattr(startup, "_ew_journal", lambda: stalled)
    status, _ = run(Fleet({"running": True, "started_at": now - 3600}))
    assert status == "warn"


HALT = {"halted": True, "action": "HALT", "reason": "Exchange protection unavailable; exposure retained",
        "actor": "execution_bot", "changed_at": 9_000.0}
RELEASED = {"halted": False, "action": "ACTIVE", "reason": "", "actor": "admin", "changed_at": 9_500.0}


def test_a_halted_fleet_is_never_ok(tmp_path):
    """22 Dec 22:18-22:42: the emergency halt was set, so no entry decision was made at all, and the entry check said
    OK "1 of 2 entry decisions approved" for 24 minutes."""
    now = 10_000.0
    j = _journal(tmp_path / "a.db", [(now - 60, "APPROVED", ""), (now - 90, "VETOED", "Debate layer verdict is REJECT")])
    state, running = dict(HALT), {"running": True}
    sent = []
    w = ew.EntryWatchdog(j, lambda: running, notify=sent.append, halt=lambda: state)
    r = w.tick(now)
    assert r["status"] == "ALERT" and "halted" in r["text"] and "Exchange protection unavailable" in r["text"]
    assert "RESUME" in r["text"] and w.current()["status"] == "ALERT"
    assert sent == []                                  # the halt itself already alerts; no second message
    state = RELEASED
    assert w.current()["status"] == "OK"               # clears at once, not at the next 5-minute check
    state = HALT
    assert w.current()["status"] == "ALERT"            # and shows at once
    running["running"] = False
    assert w.tick(now)["status"] == "IDLE"             # nothing is stuck when nothing runs


def test_testnet_prices_blocking_every_coin_is_reported(tmp_path):
    now = 10_000.0
    j = _journal(tmp_path / "a.db", [(now - 60 * i, "VETOED", "TESTNET_PRICE_GAP: STRKUSDT on testnet is 6.58% below; "
                                      "Debate layer verdict is REJECT (Conviction: 0.0)") for i in range(12)])
    r = ew.check(j, now)
    assert r["status"] == "PRICES" and "12 of 12" in r["text"] and "PAPER" in r["text"]


def test_startup_entries_check_reports_a_halt(tmp_path, monkeypatch):
    from cryptoscope.desk import startup
    from cryptoscope.security.halt_state import GovernorState
    j = _journal(tmp_path / "j.db", [])
    monkeypatch.setattr(startup, "_ew_journal", lambda: j)
    monkeypatch.setattr("cryptoscope.execution.paper_capital.account_start", lambda: None)

    class Panel:
        host = "http://127.0.0.1:9"

        def models(self):
            return []

    class Fleet:
        def status(self):
            return {"running": True, "started_at": 1.0}
    checks = {c.key: c for c in startup.build_default_checks(
        "TESTNET", kill_switch=None, risk_governor=None, fleet=Fleet(), autopilot=None, scanner=None, paper_bots=None,
        llm_panel=Panel(), laya_evaluator=None, klines=None, telegram_status=lambda: {})}
    assert checks["entries"].fn()[0] == "ok"
    GovernorState().halt("fixture halt", "test")
    status, detail = checks["entries"].fn()
    assert status == "warn" and "fixture halt" in detail
