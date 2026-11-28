"""Feature 6: per-strategy controllers (Hummingbot V2 idea) - live settings, veto / shrink only."""
import asyncio

import pytest

from cryptoscope.execution.controllers import Controllers, known_strategies


def test_settings_validate_persist_and_reload(tmp_path):
    c = Controllers(tmp_path / "ctl.json")
    assert c.get("trend_structure")["enabled"] is True                       # defaults when not configured
    c.update("lab:ema_cross", {"enabled": False, "budget_pct": 0.3, "max_positions": 1, "symbols": ["btcusdt"]}, by="me")
    again = Controllers(tmp_path / "ctl.json").get("lab:ema_cross")
    assert again["enabled"] is False and again["symbols"] == ["BTCUSDT"] and again["by"] == "me"
    for bad in ({"budget_pct": 2}, {"max_positions": -1}, {"symbols": ["BT"]}, {"leverage": 10}):
        with pytest.raises(ValueError):
            c.update("x", bad)
    with pytest.raises(ValueError):
        c.update("bad id!", {})


def test_check_vetoes_and_shrinks(tmp_path):
    c = Controllers(tmp_path / "ctl.json")
    c.update("s", {"budget_pct": 0.2, "max_positions": 2, "symbols": ["AUSDT", "BUSDT", "CUSDT"]})
    assert c.check("s", "ZUSDT", 50, 1000, {})[0].startswith("CONTROLLER_SYMBOLS")
    why, cap = c.check("s", "AUSDT", 500, 1000, {"s": {"BUSDT": 150.0}})
    assert why is None and cap == pytest.approx(50.0)                      # only 200 - 150 left of the budget
    assert c.check("s", "AUSDT", 10, 1000, {"s": {"BUSDT": 10.0, "CUSDT": 10.0}})[0].startswith("CONTROLLER_MAX_POSITIONS")
    assert c.check("s", "AUSDT", 10, 1000, {"s": {"BUSDT": 200.0}})[0].startswith("CONTROLLER_BUDGET")
    c.update("s", {"enabled": False})
    assert c.check("s", "AUSDT", 10, 1000, {})[0].startswith("CONTROLLER_OFF")


def _decide(ctl, strategy):
    from cryptoscope.orchestrator.bots.risk_bot import RiskBot
    from cryptoscope.orchestrator.event_bus import EventBus
    from cryptoscope.orchestrator.events import DebateResult, RiskDecision, TradeIntent

    async def go():
        bot = RiskBot(EventBus(), initial_nav=10_000, controllers=ctl)
        it = TradeIntent(strategy_id=strategy, symbol="ADAUSDT", direction="BUY", entry_price=1.0, stop_loss=0.99, take_profit=1.01)
        bot.cached_intents[it.intent_id] = it
        out = []

        async def emit(ev):
            out.append(ev)
        bot.emit = emit
        await bot._evaluate_risk(DebateResult(intent_id=it.intent_id, symbol="ADAUSDT", verdict="APPROVE", conviction_score=8))
        return next(e for e in out if isinstance(e, RiskDecision))
    return asyncio.run(go())


def test_risk_bot_enforces_controllers(tmp_path):
    ctl = Controllers(tmp_path / "ctl.json")
    base = _decide(ctl, "trend_structure")
    ctl.update("trend_structure", {"budget_pct": 0.01})                     # 1 % of 10,000 = 100 USDT
    small = _decide(ctl, "trend_structure")
    assert base.decision == small.decision == "APPROVED" and small.position_size_usd <= 100.0 < base.position_size_usd
    ctl.update("trend_structure", {"enabled": False})
    off = _decide(ctl, "trend_structure")
    assert off.decision == "VETOED" and any(r.startswith("CONTROLLER_OFF") for r in off.veto_reasons)
    assert _decide(ctl, "lab:other").decision == "APPROVED"                 # other strategies unaffected


def test_known_strategies_lists_configured_ones(tmp_path):
    ctl = Controllers(tmp_path / "ctl.json")
    ctl.update("tradingview:alerts", {"budget_pct": 0.5})
    rows = known_strategies(tmp_path, ctl)
    assert [r["strategy"] for r in rows] == ["tradingview:alerts"] and rows[0]["budget_pct"] == 0.5
