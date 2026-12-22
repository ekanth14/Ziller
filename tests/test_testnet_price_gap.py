"""22 Dec 22:18: STRK was priced 6.6 % lower on Binance testnet than on the real market the signals come from. The buy
filled below its own stop, Binance rejected the stop order and the whole TESTNET fleet halted 50 s after its start.
A coin whose testnet price is too far from the signal's price is now refused, before any order is sent."""
from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import pytest

from cryptoscope.execution import entry_watchdog as ew
from cryptoscope.orchestrator.bots.debate_bot import DebateBot
from cryptoscope.orchestrator.bots.execution_bot import ExecutionBot
from cryptoscope.orchestrator.bots.risk_bot import RiskBot
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import DebateResult, RiskDecision, TradeIntent
from cryptoscope.tests.exchange_fixtures import symbol_info, with_fees


def quote(last, bid=None, ask=None):
    return {"last": last, "bid": last if bid is None else bid, "ask": last if ask is None else ask}


def strk(**kw):
    base = dict(symbol="STRKUSDT", direction="BUY", entry_price=0.04973, stop_loss=0.0492327, take_profit=0.0502273)
    return TradeIntent(**{**base, **kw})


def make_bot(tmp_path, q, mode="TESTNET"):
    bot = ExecutionBot(EventBus(), mode=mode, db_path=str(tmp_path / "execution.db"))
    bot.binance_client = MagicMock()
    bot.binance_client.get_symbol_info.side_effect = symbol_info
    if isinstance(q, Exception):
        bot.binance_client.get_quote.side_effect = q
    else:
        bot.binance_client.get_quote.return_value = q
    return bot


def execute(bot, intent, qty=100.0):
    bot.cached_intents[intent.intent_id] = intent
    asyncio.run(bot._execute_approved_trade(RiskDecision(intent_id=intent.intent_id, symbol=intent.symbol,
                                                         decision="APPROVED", approved_quantity=qty)))


@pytest.mark.parametrize("q", [
    quote(0.04646),                               # the STRK case: already below the stop
    quote(0.0533),                                # far above: stop and target no longer fit the fill
    quote(0.04973, ask=0.0510),                   # last trade fine, but a buy would fill at the ask
    quote(0.04973, bid=0.0460),                   # ... or could only be sold far below
    quote(0.04973, bid=0.0),                      # nobody is buying
    quote(float("nan")),
    ConnectionError("fixture"),                   # no price at all: no order
])
def test_a_wrong_or_missing_testnet_price_sends_no_order_and_does_not_halt(tmp_path, q):
    bot = make_bot(tmp_path, q)
    execute(bot, strk())
    bot.binance_client.create_order.assert_not_called()
    assert bot.active_positions == {} and not bot.halt_state.snapshot()["halted"]
    assert bot.price_gap_skips == 1


def test_a_matching_testnet_price_still_trades_with_its_stop(tmp_path):
    bot = make_bot(tmp_path, quote(100.2, bid=100.1, ask=100.3))
    bot.binance_client.create_order.side_effect = [
        with_fees(dict(status="FILLED", executedQty="0.01", cummulativeQuoteQty="1.003", orderId=10)),
        dict(status="NEW", orderId=11, executedQty="0")]
    execute(bot, TradeIntent(symbol="BTCUSDT", entry_price=100.0, stop_loss=99.0, take_profit=101.0), qty=0.01)
    assert bot.active_positions["BTCUSDT"]["stop_order_id"] == "11"
    assert not bot.halt_state.snapshot()["halted"] and bot.price_gap_skips == 0


def test_the_limit_is_half_the_stop_distance(tmp_path):
    intent = TradeIntent(symbol="BTCUSDT", entry_price=100.0, stop_loss=98.0, take_profit=104.0)      # limit 1 %
    assert make_bot(tmp_path, quote(99.1)).testnet_gap_reason(intent) is None
    why = make_bot(tmp_path, quote(98.9)).testnet_gap_reason(intent)
    assert why.startswith("TESTNET_PRICE_GAP: ") and "1.10%" in why and "1.00%" in why


def test_paper_never_asks_the_testnet(tmp_path):
    bot = make_bot(tmp_path, quote(1.0), mode="PAPER")
    execute(bot, strk())
    bot.binance_client.get_quote.assert_not_called()


def risk_bot(gap):
    bot = RiskBot(EventBus(), initial_nav=1000.0, max_open_positions=5)
    bot.venue_gap = gap
    return bot


def capture(bot):
    out = []

    async def emit(ev):
        out.append(ev)
    bot.emit = emit
    return out


def test_risk_bot_vetoes_with_a_visible_reason():
    bot, it = risk_bot(lambda i: f"TESTNET_PRICE_GAP: {i.symbol} is off"), strk()
    bot.cached_intents[it.intent_id] = it
    out = capture(bot)
    asyncio.run(bot._evaluate_risk(DebateResult(intent_id=it.intent_id, symbol=it.symbol, verdict="REJECT", conviction_score=0)))
    d = next(e for e in out if isinstance(e, RiskDecision))
    assert d.decision == "VETOED" and "TESTNET_PRICE_GAP: STRKUSDT is off" in d.veto_reasons
    assert ew.classify(d.veto_reasons)["code"] == "TESTNET_PRICE_GAP"


def test_no_ai_debate_for_a_coin_that_cannot_trade():
    risk = risk_bot(lambda i: "TESTNET_PRICE_GAP: off")
    debate = DebateBot(EventBus(), risk_bot=risk)
    out = capture(debate)
    asyncio.run(debate._deliberate_intent(strk()))
    assert [type(e).__name__ for e in out] == ["DebateResult"]        # no RiskPreApproved, so no model call
    assert out[0].verdict == "REJECT" and "TESTNET_PRICE_GAP" in out[0].bear_thesis


@pytest.mark.parametrize("mode,wired", [("TESTNET", True), ("PAPER", False)])
def test_only_the_testnet_fleet_has_the_check(tmp_path, monkeypatch, mode, wired):
    from cryptoscope.orchestrator.engine import OrchestratorEngine
    engine = OrchestratorEngine(symbols=["STRKUSDT"], mode=mode, work_dir=str(tmp_path))
    assert (engine.risk_bot.venue_gap is not None) is wired


def test_client_quote_reads_last_bid_and_ask():
    from cryptoscope.execution.binance_testnet import BinanceTestnetClient
    c = BinanceTestnetClient(api_key="", api_secret="")
    asked = []

    def request(method, path, params=None, **kw):
        asked.append((method, path, params, kw))
        return {"lastPrice": "0.04642", "bidPrice": "0.04641", "askPrice": "0.04646"}
    c._request = request
    assert c.get_quote("strkusdt") == {"last": 0.04642, "bid": 0.04641, "ask": 0.04646}
    assert asked == [("GET", "/api/v3/ticker/24hr", {"symbol": "STRKUSDT"}, {})]       # public data, never signed
