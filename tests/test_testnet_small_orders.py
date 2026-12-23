"""Binance sells an amount only in whole steps and only above 5 USDT. One step of BTC is about 0.47 USDT, so a 5.10 USDT order
rounds down to 4.66. That used to raise inside the entry, and any error there halts the whole TESTNET fleet. An order that
cannot be bought, or could not be protected by its stop afterwards, is now skipped before anything is sent."""
from __future__ import annotations

import copy

import pytest

from cryptoscope.orchestrator.events import TradeIntent
from cryptoscope.tests.exchange_fixtures import symbol_info, with_fees
from tests.test_testnet_price_gap import execute, make_bot, quote

PRICE = 46_600.0


def btc_info(symbol):
    info = copy.deepcopy(symbol_info(symbol))
    for f in info["filters"]:
        if f["filterType"] in ("LOT_SIZE", "MARKET_LOT_SIZE"):
            f.update(stepSize="0.00001", minQty="0.00001")
        elif f["filterType"] in ("NOTIONAL", "MIN_NOTIONAL"):
            f["minNotional"] = "5"
    return info


def buy(tmp_path, usd, stop=0.99):
    bot = make_bot(tmp_path, quote(PRICE))
    bot.binance_client.get_symbol_info.side_effect = btc_info
    bot.binance_client.create_order.side_effect = [
        with_fees(dict(status="FILLED", executedQty="0.00011", cummulativeQuoteQty=str(0.00011 * PRICE), orderId=10)),
        dict(status="NEW", orderId=11, executedQty="0")]
    intent = TradeIntent(symbol="BTCUSDT", direction="BUY", entry_price=PRICE, stop_loss=PRICE * stop, take_profit=PRICE * 1.01)
    execute(bot, intent, qty=usd / PRICE)
    return bot


@pytest.mark.parametrize("usd, stop", [
    (5.10, 0.99),              # 0.00010 BTC = 4.66: below the minimum already when buying
    (5.50, 0.97),              # 0.00011 BTC = 5.13: can be bought, but is worth 4.97 at its stop
])
def test_an_order_too_small_to_buy_or_protect_is_skipped_without_a_halt(tmp_path, usd, stop, caplog):
    bot = buy(tmp_path, usd, stop)
    bot.binance_client.create_order.assert_not_called()
    assert bot.active_positions == {} and not bot.halt_state.snapshot()["halted"]
    assert "TOO_SMALL_TO_PROTECT" in caplog.text


def test_an_order_that_stays_above_the_minimum_trades_with_its_stop(tmp_path):
    bot = buy(tmp_path, 5.50)
    assert bot.active_positions["BTCUSDT"]["stop_order_id"] == "11"
    assert not bot.halt_state.snapshot()["halted"]


def test_a_coin_the_exchange_does_not_trade_still_halts(tmp_path):
    """Only the size is skipped quietly; every other entry error keeps halting for a review."""
    bot = make_bot(tmp_path, quote(PRICE))
    bot.binance_client.get_symbol_info.side_effect = lambda s: {**btc_info(s), "status": "BREAK"}
    execute(bot, TradeIntent(symbol="BTCUSDT", direction="BUY", entry_price=PRICE, stop_loss=PRICE * 0.99,
                             take_profit=PRICE * 1.01), qty=5.5 / PRICE)
    bot.binance_client.create_order.assert_not_called()
    assert bot.halt_state.snapshot()["halted"]
