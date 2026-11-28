"""Paper test mode lifts caps, filters, loss breakers and debate vetoes in PAPER only; each trade's stop, the kill
switch and the LIVE lock stay."""
import pytest

from cryptoscope.execution import paper_capital as pc
from cryptoscope.execution import paper_test_mode as ptm
from cryptoscope.orchestrator.bots.risk_bot import RiskBot
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import TradeIntent


class _Veto:
    def veto(self, symbol=""):
        return "FILTER: always"


class _Locked:
    def is_locked(self, symbol):
        return True, ["COOLDOWN: locked"]


def _intent(sym="NEWUSDT", entry=100.0):
    return TradeIntent(strategy_id="t", symbol=sym, direction="BUY", entry_price=entry,
                       stop_loss=entry * 0.99, take_profit=entry * 1.02, reasons=[])


def _crowded_bot():
    bot = RiskBot(EventBus(), initial_nav=10_000, max_entries_per_day=2, market_filters={"funding": _Veto()},
                  protections=_Locked())
    bot.daily_entries = 2
    bot.open_positions = {s: {"qty": 1.0, "entry": 1.0, "stop": 0.99} for s in ("AUSDT", "BUSDT", "CUSDT")}
    return bot


def test_default_limits_veto_and_test_mode_lifts_them():
    bot = _crowded_bot()
    ok, reasons = bot.check_pre_trade_risk(_intent())
    assert not ok and any("MAX_DAILY_TRADES" in r for r in reasons) and any("FILTER" in r for r in reasons)

    class Debate:
        analysts = object()
    debate = Debate()
    changed = ptm.relax(bot, debate, coins=10)
    assert bot.max_open_positions == 10 and bot.max_order_pct == 0.10 and bot.max_per_coin_pct == 0.10
    assert bot.max_open_risk_pct == 0.0 and bot.protections is None and bot.market_filters == {} and debate.analysts is None
    assert any("analyst" in c for c in changed)
    ok, reasons = bot.check_pre_trade_risk(_intent())
    assert ok, reasons


def test_loss_breakers_debate_and_tight_stops_lifted_but_a_real_stop_is_still_required():
    bot = RiskBot(EventBus(), initial_nav=10_000)
    bot.daily_loss_circuit_breaker = bot.drawdown_circuit_breaker = True
    changed = ptm.relax(bot, coins=13)
    assert not bot.daily_loss_circuit_breaker and not bot.drawdown_circuit_breaker and any("cleared" in c for c in changed)
    assert bot.max_daily_loss_pct == 1.0 and bot.max_drawdown_pct == 1.0 and bot.enforce_debate_verdict is False
    bot.peak_nav, bot.current_nav = 10_000, 7_500                          # a 25 % drawdown no longer halts paper testing
    tight = TradeIntent(strategy_id="t", symbol="TUSDT", direction="BUY", entry_price=100.0, stop_loss=99.8,
                        take_profit=100.6, reasons=[])                        # 0.2 % stop: vetoed by default, fine in test mode
    assert bot.check_pre_trade_risk(tight)[0], bot.check_pre_trade_risk(tight)[1]
    default = RiskBot(EventBus(), initial_nav=10_000)
    assert any("STOP_TOO_TIGHT" in r for r in default.check_pre_trade_risk(tight)[1])
    no_stop = TradeIntent(strategy_id="t", symbol="XUSDT", direction="BUY", entry_price=100.0, stop_loss=101.0,
                          take_profit=102.0, reasons=[])
    assert not bot.check_pre_trade_risk(no_stop)[0]                       # a stop on the wrong side is still refused


def test_every_coin_can_be_held_at_once_with_the_accounts_cash():
    lim = ptm.limits(13)
    assert lim["max_open_positions"] == 13 and lim["max_order_pct"] * 13 <= 1.0 + 1e-9
    assert lim["max_per_coin_pct"] == lim["max_order_pct"] == lim["edge_max_order_pct"]
    bot = RiskBot(EventBus(), initial_nav=25_000)
    ptm.relax(bot, coins=25)
    assert bot.max_open_positions == 25 and round(25_000 * bot.max_order_pct) == 1_000


def test_defaults_outside_test_mode_are_unchanged():
    bot = RiskBot(EventBus(), initial_nav=10_000)
    assert bot.enforce_debate_verdict is True and bot.min_stop_fraction == 0.005
    assert bot.max_daily_loss_pct == 0.03 and bot.max_drawdown_pct == 0.10


def test_applies_to_paper_only():
    assert ptm.applies("PAPER", True) and ptm.applies("paper", True)
    assert not ptm.applies("TESTNET", True) and not ptm.applies("LIVE", True) and not ptm.applies("PAPER", False)


def test_usdt_account_and_test_mode_switch(tmp_path, monkeypatch):
    monkeypatch.delenv("ZILLERS_PAPER_TEST_MODE", raising=False)
    f = tmp_path / "cap.json"
    pc.set_inr(6000, 92.75, f, now=1.0)
    pc.set_limits(f, max_order_pct=0.17)
    d = pc.set_usdt(10_000, 92.75, f, now=2.0)
    assert pc.capital_usdt(f) == 10_000 and d["inr"] == pytest.approx(927_500) and pc.account_start(f) == 2.0
    assert pc.load(f)["max_order_pct"] == 0.17                              # operator limits carried over
    assert not pc.is_test_mode(f)
    pc.set_test_mode(True, f)
    assert pc.is_test_mode(f)
    pc.set_usdt(5_000, 92.75, f)
    assert pc.is_test_mode(f)                                               # survives a new account
    monkeypatch.setenv("ZILLERS_PAPER_TEST_MODE", "0")
    assert not pc.is_test_mode(f)
    with pytest.raises(ValueError):
        pc.set_test_mode(True, tmp_path / "none.json")


def _approve_step(bot, verdict):
    import asyncio
    from cryptoscope.orchestrator.events import DebateResult, RiskDecision

    async def go():
        it = TradeIntent(strategy_id="t", symbol="ADAUSDT", direction="BUY", entry_price=1.0, stop_loss=0.98, take_profit=1.04)
        bot.cached_intents[it.intent_id] = it
        out = []

        async def emit(ev):
            out.append(ev)
        bot.emit = emit
        await bot._evaluate_risk(DebateResult(intent_id=it.intent_id, symbol="ADAUSDT", verdict=verdict, conviction_score=7))
        return next(e for e in out if isinstance(e, RiskDecision))
    return asyncio.run(go())


def test_debate_reject_vetoes_by_default_but_not_in_paper_test_mode():
    default = _approve_step(RiskBot(EventBus(), initial_nav=10_000), "REJECT")
    assert default.decision == "VETOED" and any("Debate layer verdict" in r for r in default.veto_reasons)
    bot = RiskBot(EventBus(), initial_nav=25_000)
    ptm.relax(bot, coins=13)
    relaxed = _approve_step(bot, "REJECT")
    assert relaxed.decision == "APPROVED", relaxed.veto_reasons
    assert relaxed.position_size_usd <= 25_000 / 13 + 1                      # still within one coin's share of the account
