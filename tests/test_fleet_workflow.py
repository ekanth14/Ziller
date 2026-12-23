"""Fleet workflow wiring (2026-12-06): every coin the fleet holds is watched until it exits, no LLM debate is spent on
an entry the risk bot must refuse, the dashboard can tell the running fleet's state files apart, and each bot's
health reaches the LIVE page."""
import asyncio
import json
import sqlite3
import time
from contextlib import closing
from types import SimpleNamespace

import pytest

from cryptoscope.desk.fleet import FleetManager
from cryptoscope.orchestrator.base_bot import BotStatus
from cryptoscope.orchestrator.bots.debate_bot import DebateBot
from cryptoscope.orchestrator.bots.risk_bot import RiskBot
from cryptoscope.orchestrator.bots.strategy_bot import StrategyBot
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import DebateResult, RiskPreApproved, Signal, TradeIntent


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)                    # the paper broker's relative db path stays inside tmp_path
    from cryptoscope.orchestrator.engine import OrchestratorEngine
    return OrchestratorEngine(mode="PAPER", work_dir=str(tmp_path / "runtime"), symbols=["ADAUSDT", "XRPUSDT"])


def _pos(sym, created=None):
    return {"symbol": sym, "side": "BUY", "quantity": 10.0, "entry_price": 1.0, "stop_price": 0.99,
            "target_price": 1.01, "created_at": created or time.time(), "mode": "PAPER"}


def _capture(bot):
    out = []

    async def emit(ev):
        out.append(ev)
    bot.emit = emit
    return out


# ----------------------------------------------------------------------------------------------- engine wiring
def test_engine_wires_debate_prechecks_entry_block_and_health(engine):
    assert engine.debate_bot.risk_bot is engine.risk_bot              # was None: every intent got an LLM debate
    assert engine.strategy_bot.entry_block == engine.entry_block
    assert engine.command_bot.health_source == engine.supervisor.get_system_health


def test_a_sale_found_while_the_fleet_starts_is_recorded_and_announced(engine, tmp_path, monkeypatch):
    """23 Dec 2026: SOXSB hit its stop while ZILLERS was off. The trade bot booked the sale as it started, before the
    journal and the notifier were listening, so the trade never reached the journal or Telegram."""
    sent, trade_bot = [], engine.execution_bot
    trade_bot.active_positions["SOXSBUSDT"] = _pos("SOXSBUSDT")
    listening = {engine.journal_bot.name, engine.notifier_bot.name, trade_bot.name}

    async def quiet():
        pass
    for bot in [engine.supervisor, *engine.supervisor.bots.values()]:
        if bot.name not in listening:
            monkeypatch.setattr(bot, "start", quiet)           # no price feed, no models
    real_start, announce = trade_bot.start, engine.notifier_bot._handle_position_closed

    async def start_after_reading_the_exchange():
        trade_bot._loop = asyncio.get_running_loop()
        await asyncio.to_thread(trade_bot._finalize_closed_position, "SOXSBUSDT",
                                trade_bot.active_positions["SOXSBUSDT"], "STOP_LOSS", 0.99)
        await asyncio.sleep(0.05)                              # it goes on to check the other coins
        await real_start()

    async def announced(closed):
        sent.append(closed.symbol)
        await announce(closed)
    monkeypatch.setattr(trade_bot, "start", start_after_reading_the_exchange)
    monkeypatch.setattr(engine.notifier_bot, "_handle_position_closed", announced)

    async def run():
        await engine.start()
        await asyncio.sleep(0.05)
        await engine.stop()
    asyncio.run(run())
    with closing(sqlite3.connect(engine.journal_bot.db_path)) as db:
        assert db.execute("select symbol, exit_reason from positions_closed").fetchall() == [("SOXSBUSDT", "STOP_LOSS")]
    assert sent == ["SOXSBUSDT"]


def test_held_coins_outside_the_list_are_watched_exit_only(engine):
    engine.execution_bot.active_positions.update({"FETUSDT": _pos("FETUSDT"), "ADAUSDT": _pos("ADAUSDT")})
    assert engine.watch_held_positions() == ["FETUSDT"]
    assert "FETUSDT" in engine.data_bot.symbols and engine.data_bot.exit_only == {"FETUSDT"}
    assert engine.watch_held_positions() == []                         # idempotent
    assert "exit only" in engine.entry_block("FETUSDT")
    assert "already held" in engine.entry_block("ADAUSDT")
    assert engine.entry_block("XRPUSDT") is None


def test_exit_only_coin_leaves_the_list_once_its_position_closes(engine):
    engine.execution_bot.active_positions["FETUSDT"] = _pos("FETUSDT")
    engine.watch_held_positions()
    assert engine.command_bot.drop_closed_exit_only() == []           # still held: still watched
    engine.execution_bot.active_positions.pop("FETUSDT")
    assert engine.command_bot.drop_closed_exit_only() == ["FETUSDT"]
    assert "FETUSDT" not in engine.data_bot.symbols and not engine.data_bot.exit_only


def test_removing_a_held_coin_keeps_it_exit_only_and_adding_it_back_restores_entries(engine):
    engine.execution_bot.active_positions["ADAUSDT"] = _pos("ADAUSDT")
    cb = engine.command_bot
    msg = asyncio.run(cb._remove_symbols({"symbols": ["ADAUSDT", "XRPUSDT"]}, {}))
    assert "kept ADAUSDT" in msg and "XRPUSDT" not in engine.data_bot.symbols
    assert engine.data_bot.exit_only == {"ADAUSDT"}
    asyncio.run(cb._add_symbols({"symbols": ["ADAUSDT"]}, {}))
    assert not engine.data_bot.exit_only and "ADAUSDT" in engine.data_bot.symbols


def test_control_file_lists_exit_only_coins_and_run_id(engine, monkeypatch):
    monkeypatch.setenv("ZILLERS_FLEET_RUN_ID", "run-123")
    engine.execution_bot.active_positions["FETUSDT"] = _pos("FETUSDT")
    engine.watch_held_positions()
    engine.command_bot._write_control()
    ctl = json.loads(engine.command_bot.control_file.read_text(encoding="utf-8"))
    assert ctl["exit_only"] == ["FETUSDT"] and ctl["run_id"] == "run-123" and "FETUSDT" in ctl["symbols"]


# ----------------------------------------------------------------------------------------------- no wasted debates
def test_strategy_bot_proposes_nothing_for_a_coin_it_cannot_buy():
    bot = StrategyBot(EventBus())
    out = _capture(bot)
    bot.entry_block = lambda s: "already held" if s == "ADAUSDT" else None
    sig = dict(direction="BUY", confidence=0.8, indicators={"price": 1.0, "atr": 0.01})
    asyncio.run(bot._evaluate_signal(Signal(symbol="ADAUSDT", **sig)))
    assert out == [] and bot.suppressed_held == 1
    asyncio.run(bot._evaluate_signal(Signal(symbol="XRPUSDT", **sig)))
    assert len(out) == 1 and isinstance(out[0], TradeIntent) and out[0].symbol == "XRPUSDT"
    assert bot.get_health_details()["suppressed_held"] == 1


def test_debate_bot_runs_risk_prechecks_before_the_llm():
    risk = RiskBot(EventBus(), max_open_positions=30)
    risk.seed_open_positions({"ADAUSDT": _pos("ADAUSDT")})
    bot = DebateBot(EventBus(), risk_bot=risk)
    out = _capture(bot)
    debated = []

    async def llm(pre):                                     # stands in for the LLM debate
        debated.append(pre)
    bot._deliberate_pre_approved = llm
    intent = TradeIntent(symbol="ADAUSDT", direction="BUY", entry_price=1.0, stop_loss=0.99, take_profit=1.01)
    asyncio.run(bot._deliberate_intent(intent))
    assert len(out) == 1 and isinstance(out[0], DebateResult) and out[0].verdict == "REJECT"
    assert "ALREADY_IN_POSITION" in out[0].bear_thesis and out[0].latency_ms == 0.0 and debated == []
    fresh = TradeIntent(symbol="XRPUSDT", direction="BUY", entry_price=1.0, stop_loss=0.99, take_profit=1.01)
    asyncio.run(bot._deliberate_intent(fresh))
    assert len(debated) == 1 and isinstance(debated[0], RiskPreApproved)   # a coin it can buy goes on to the debate


# ----------------------------------------------------------------------------------------------- health + run id
def test_health_file_is_small_and_read_back_only_for_this_fleet(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("ZILLERS_FLEET_RUN_ID", "run-abc")
    now = time.time()
    engine.command_bot.health_source = lambda: {
        "status": "HEALTHY", "uptime_seconds": 12.0, "restarts": {},
        "bots": {"data_bot": {"status": BotStatus.HEALTHY, "last_heartbeat": now - 2, "events_processed": 7,
                              "error_count": 0, "details": {"symbols": ["A", "B"], "latest_prices": {"A": 1.0},
                                                            "note": "x" * 200, "halted": False}}}}
    engine.command_bot._write_health()
    h = json.loads(engine.command_bot.health_file.read_text(encoding="utf-8"))
    d = h["bots"]["data_bot"]
    assert h["run_id"] == "run-abc" and d["status"] == "HEALTHY" and d["events"] == 7 and d["heartbeat_age_s"] >= 2
    assert d["details"] == {"symbols": ["A", "B"], "latest_prices": 1, "note": "x" * 80, "halted": False}

    root = tmp_path / "root"
    (root / "work" / "runtime").mkdir(parents=True)
    (root / "work" / "runtime" / "fleet_health.json").write_text(json.dumps(h), encoding="utf-8")
    (root / "work" / "runtime" / "fleet_control.json").write_text(json.dumps(
        {"pid": 999, "run_id": "run-abc", "symbols": ["ADAUSDT", "FETUSDT"], "exit_only": ["FETUSDT"], "paused": True,
         "pause_reason": "operator"}), encoding="utf-8")
    fm = FleetManager(root)
    fm._proc = SimpleNamespace(pid=111, poll=lambda: None, returncode=None)   # the launcher's pid, not the fleet's
    fm._meta = {"mode": "PAPER", "symbols": ["ADAUSDT"], "started_at": now, "run_id": "run-abc"}
    st = fm.status()
    assert st["paused"] is True and st["exit_only"] == ["FETUSDT"] and st["symbols"] == ["ADAUSDT", "FETUSDT"]
    assert fm.health()["bots"]["data_bot"]["events"] == 7
    fm._meta["run_id"] = "another-run"                                         # an older fleet's files: ignored
    assert fm.health() is None and "exit_only" not in fm.status()


# ----------------------------------------------------------------------------------------------- QuantBot repair
def _quant(monkeypatch, regime, divergence, trade):
    from cryptoscope.orchestrator.bots import quant_bot as qb
    monkeypatch.setattr(qb, "volatility_regime_analysis",
                        lambda c: {"regime": regime, "compression_ratio": 0.5, "breakout_readiness_pct": 85.0})
    monkeypatch.setattr(qb, "analyze_order_flow", lambda c: {"divergence": {"divergence": divergence}})
    bot = qb.QuantBot(EventBus(), trade=trade)
    out = _capture(bot)
    from cryptoscope.orchestrator.events import MarketUpdate
    bar = {"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0}
    asyncio.run(bot._compute_quant_metrics(MarketUpdate(symbol="ADAUSDT", price=1.0, candles=[bar] * 30)))
    return bot, out


def test_quant_bot_reads_the_fields_the_analysers_really_return(monkeypatch):
    bot, out = _quant(monkeypatch, "COMPRESSION_SQUEEZE", "BULLISH_ABSORPTION", trade=False)
    assert len(out) == 1 and out[0].direction == "BUY" and out[0].confidence == 0.8     # was never emitted
    assert out[0].indicators["divergence"] == "BULLISH_ABSORPTION" and out[0].indicators["shadow"] is True
    assert bot.get_health_details()["trading"] is False and bot.signals_emitted == 1
    _, out = _quant(monkeypatch, "NORMAL_FLOW", "BEARISH_ABSORPTION", trade=False)
    assert out[0].direction == "SELL" and out[0].confidence == 0.7
    _, out = _quant(monkeypatch, "NORMAL_FLOW", "CONCURRENT_BULLISH", trade=False)
    assert out == []


def test_shadow_signals_are_not_traded_unless_switched_on(monkeypatch):
    _, out = _quant(monkeypatch, "NORMAL_FLOW", "BULLISH_ABSORPTION", trade=False)
    sb = StrategyBot(EventBus())
    proposed = _capture(sb)
    asyncio.run(sb._evaluate_signal(out[0]))
    assert proposed == [] and sb.shadow_signals == 1 and sb.get_health_details()["shadow_signals"] == 1
    _, out = _quant(monkeypatch, "NORMAL_FLOW", "BULLISH_ABSORPTION", trade=True)
    out[0].indicators.update(price=1.0, atr=0.01)
    asyncio.run(sb._evaluate_signal(out[0]))
    assert len(proposed) == 1 and proposed[0].strategy_id == "quant_alpha"
