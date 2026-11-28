"""PAPER and TESTNET fleets share orchestrator_execution.db: each takes over only its own positions.

Regression for 28 Nov 2026 14:38: a TESTNET fleet loaded two PAPER positions (stop ids "paper_stop_..."), could not
match their stops on Binance and halted with "Exchange protection mismatch; reconciliation required"."""
import asyncio
import sqlite3
import time

from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import RiskDecision, TradeIntent


def _seed(db, rows):
    from cryptoscope.orchestrator.bots.execution_bot import ExecutionBot
    ExecutionBot(EventBus(), mode="PAPER", db_path=str(db))         # creates the schema
    with sqlite3.connect(db) as c:
        for sym, mode, stop_id in rows:
            c.execute("INSERT INTO positions (symbol, side, quantity, entry_price, stop_price, target_price, stop_order_id,"
                      " created_at, updated_at, mode) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (sym, "BUY", 10.0, 36.0, 35.9, 36.5, stop_id, time.time(), time.time(), mode))


def _halts(monkeypatch, tmp_path):
    monkeypatch.setenv("GOVERNOR_STATE_DB", str(tmp_path / "governor.db"))
    from cryptoscope.security.halt_state import GovernorState
    return GovernorState()


def test_testnet_fleet_leaves_paper_positions_alone_and_does_not_halt(monkeypatch, tmp_path):
    from cryptoscope.orchestrator.bots.execution_bot import ExecutionBot
    state = _halts(monkeypatch, tmp_path)
    db = tmp_path / "ex.db"
    _seed(db, [("SOXLBUSDT", "PAPER", "paper_stop_1"), ("SKHYBUSDT", "PAPER", "paper_stop_2")])
    bot = ExecutionBot(EventBus(), mode="TESTNET", db_path=str(db))
    assert bot.active_positions == {}
    assert bot.parked_symbols == {"SOXLBUSDT": "PAPER", "SKHYBUSDT": "PAPER"}
    assert not state.snapshot()["halted"]
    bot.reconcile_testnet_positions()                                # the per-minute check that used to halt
    assert not state.snapshot()["halted"]
    with sqlite3.connect(db) as c:                                   # the PAPER rows are still there for their fleet
        assert c.execute("SELECT count(*) FROM positions WHERE mode='PAPER'").fetchone()[0] == 2
    paper = ExecutionBot(EventBus(), mode="PAPER", db_path=str(db))
    assert set(paper.active_positions) == {"SOXLBUSDT", "SKHYBUSDT"} and paper.parked_symbols == {}


def test_testnet_still_halts_on_unknown_exposure(monkeypatch, tmp_path):
    from cryptoscope.orchestrator.bots.execution_bot import ExecutionBot
    state = _halts(monkeypatch, tmp_path)
    db = tmp_path / "ex.db"
    _seed(db, [("NEARUSDT", "UNKNOWN", "not-a-binance-id")])
    bot = ExecutionBot(EventBus(), mode="TESTNET", db_path=str(db))
    assert "NEARUSDT" in bot.active_positions and state.snapshot()["halted"]


def test_paper_fleet_never_takes_over_testnet_positions(monkeypatch, tmp_path):
    from cryptoscope.orchestrator.bots.execution_bot import ExecutionBot
    _halts(monkeypatch, tmp_path)
    db = tmp_path / "ex.db"
    _seed(db, [("UNIUSDT", "TESTNET", "2650098")])
    bot = ExecutionBot(EventBus(), mode="PAPER", db_path=str(db))
    assert bot.active_positions == {} and bot.parked_symbols == {"UNIUSDT": "TESTNET"}


def test_no_entry_on_a_coin_the_other_fleet_holds(monkeypatch, tmp_path):
    from cryptoscope.orchestrator.bots.execution_bot import ExecutionBot
    _halts(monkeypatch, tmp_path)
    db = tmp_path / "ex.db"
    _seed(db, [("UNIUSDT", "TESTNET", "2650098")])
    bot = ExecutionBot(EventBus(), mode="PAPER", db_path=str(db))
    it = TradeIntent(symbol="UNIUSDT", direction="BUY", entry_price=1.0, stop_loss=0.99, take_profit=1.01)
    bot.cached_intents[it.intent_id] = it

    async def go():
        await bot._execute_approved_trade(RiskDecision(intent_id=it.intent_id, symbol="UNIUSDT", decision="APPROVED",
                                                       approved_quantity=5, position_size_usd=5))
    asyncio.run(go())
    assert bot.active_positions == {}
    with sqlite3.connect(db) as c:
        assert c.execute("SELECT mode FROM positions WHERE symbol='UNIUSDT'").fetchone()[0] == "TESTNET"


def test_ownership_rule_is_shared_by_the_bot_and_the_dashboard():
    from cryptoscope.orchestrator.fleet_modes import fleet_owns
    assert fleet_owns("TESTNET", "TESTNET") and fleet_owns("TESTNET", None) and not fleet_owns("TESTNET", "PAPER")
    assert fleet_owns("PAPER", "PAPER") and fleet_owns("PAPER", "unknown") and not fleet_owns("PAPER", "TESTNET")


def test_a_halt_re_raised_every_minute_alerts_once_then_hourly(monkeypatch, tmp_path):
    """28 Nov 16:04: the per-minute exchange check re-halted for the same reason and paged Telegram every minute."""
    from cryptoscope.orchestrator.bots.execution_bot import ExecutionBot
    from cryptoscope.orchestrator.events import SystemAlert
    _halts(monkeypatch, tmp_path)
    monkeypatch.delenv("ZILLERS_HALT_REMINDER_S", raising=False)

    async def scenario():
        bus = EventBus()
        bot = ExecutionBot(bus, mode="PAPER", db_path=str(tmp_path / "ex.db"))
        alerts = []

        async def on_alert(e):
            alerts.append(e)
        bus.subscribe(SystemAlert, on_alert)
        await bot.start()
        reason = "Exchange protection mismatch; reconciliation required"
        bot.halt_state.halt(reason, "execution_bot")            # first halt: alert
        for _ in range(3):                                      # the next minutes: latched, same reason, quiet
            bot._last_halt_alert[reason] -= 61
            bot.halt_state.halt(reason, "execution_bot")
        bot._last_halt_alert[reason] -= 3600                    # an hour later: one reminder
        bot.halt_state.halt(reason, "execution_bot")
        await asyncio.sleep(0.2)
        await bot.stop()
        await bus.stop()
        return [a for a in alerts if a.title == "Trading halted"]

    assert len(asyncio.run(scenario())) == 2
