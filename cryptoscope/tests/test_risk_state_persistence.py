"""RiskBot breaker state must survive restarts and roll over at the UTC day boundary."""
import json

import pytest

from cryptoscope.orchestrator.bots.risk_bot import RiskBot
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import PositionClosed


def _bot(path, **kw):
    return RiskBot(EventBus(), initial_nav=10000.0, max_daily_loss_pct=0.03, state_path=str(path), **kw)


def test_daily_loss_breaker_survives_restart(tmp_path):
    path = tmp_path / "risk_state.json"
    bot = _bot(path)
    bot._handle_position_closed(PositionClosed(symbol="BTCUSDT", pnl_usd=-400.0))  # > 3% of 10k
    assert bot.daily_loss_circuit_breaker
    # restart
    again = _bot(path)
    assert again.daily_loss_circuit_breaker
    assert again.daily_realized_pnl == -400.0
    assert again.current_nav == 9600.0 and again.peak_nav == 10000.0


def test_drawdown_latch_and_peak_survive_restart(tmp_path):
    path = tmp_path / "risk_state.json"
    bot = _bot(path)
    bot.observe_portfolio_nav(11000.0)
    bot.observe_portfolio_nav(9800.0)  # > 10% below the 11000 peak
    assert bot.drawdown_circuit_breaker
    again = _bot(path)
    assert again.drawdown_circuit_breaker and again.peak_nav == 11000.0


def test_daily_figures_reset_on_new_utc_day_but_drawdown_latch_stays(tmp_path):
    path = tmp_path / "risk_state.json"
    bot = _bot(path)
    bot._handle_position_closed(PositionClosed(symbol="BTCUSDT", pnl_usd=-400.0))
    bot.observe_portfolio_nav(8000.0)
    data = json.loads(path.read_text())
    data["day"] = "2000-01-01"
    path.write_text(json.dumps(data))
    again = _bot(path)
    assert again.daily_realized_pnl == 0.0 and not again.daily_loss_circuit_breaker
    assert again.drawdown_circuit_breaker  # never silently reset by a day roll


def test_running_bot_rolls_the_day(tmp_path):
    bot = _bot(tmp_path / "risk_state.json")
    bot._handle_position_closed(PositionClosed(symbol="BTCUSDT", pnl_usd=-400.0))
    bot._day = "2000-01-01"  # simulate the process outliving a UTC midnight
    bot._roll_day()
    assert bot.daily_realized_pnl == 0.0 and not bot.daily_loss_circuit_breaker


def test_unreadable_state_fails_closed(tmp_path):
    path = tmp_path / "risk_state.json"
    path.write_text("{not json")
    assert _bot(path).drawdown_circuit_breaker


def test_no_state_path_keeps_previous_in_memory_behaviour(tmp_path):
    bot = RiskBot(EventBus(), initial_nav=10000.0)
    bot._handle_position_closed(PositionClosed(symbol="BTCUSDT", pnl_usd=-400.0))
    assert bot.daily_loss_circuit_breaker
    assert not (tmp_path / "risk_state.json").exists()


# 23 Dec 2026: the TESTNET fund was $65, but its daily limit was 3 % of the 10,000 USDT paper account: $300, never reached.
def _saved(path, nav, pnl=0.0, day=None):
    path.write_text(json.dumps({"day": day or RiskBot._utc_day(), "daily_realized_pnl": pnl, "daily_entries": 0,
                                "current_nav": nav, "peak_nav": max(nav, nav - pnl)}), encoding="utf-8")


def _limit(bot):
    return bot.get_health_details()["max_daily_loss_usd"]


def test_daily_limit_is_a_share_of_the_restored_fund(tmp_path):
    path = tmp_path / "risk_state.json"
    _saved(path, 65.0)
    bot = _bot(path)
    assert _limit(bot) == pytest.approx(1.95)
    bot._handle_position_closed(PositionClosed(symbol="ADAUSDT", pnl_usd=-1.0))
    assert not bot.daily_loss_circuit_breaker
    bot._handle_position_closed(PositionClosed(symbol="XRPUSDT", pnl_usd=-1.0))
    assert bot.daily_loss_circuit_breaker and "$1.95" in bot._daily_loss_reason()


def test_a_restart_during_the_day_keeps_that_days_limit(tmp_path):
    """The limit is a share of what the fund was worth when the day began, so a restart after a loss does not move it."""
    path = tmp_path / "risk_state.json"
    _saved(path, 64.0, pnl=-1.0)
    assert _limit(_bot(path)) == pytest.approx(1.95)
    _saved(path, 64.0, pnl=-1.0, day="2000-01-01")                  # yesterday's loss: today began at 64
    assert _limit(_bot(path)) == pytest.approx(1.92)


def test_a_loss_beyond_the_limit_before_the_restart_blocks_at_once(tmp_path):
    path = tmp_path / "risk_state.json"
    _saved(path, 63.0, pnl=-2.0)                                    # saved while the limit was still $300, so no breaker
    assert _bot(path)._daily_loss_reason().startswith("DAILY_LOSS_LIMIT")


def test_the_restored_fund_never_raises_the_limit(tmp_path):
    path = tmp_path / "risk_state.json"
    _saved(path, 20000.0)
    assert _limit(_bot(path)) == pytest.approx(300.0)
