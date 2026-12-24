"""A buy or a sale and the exchange check of every minute never work on the same coin at once.

On 23 Dec 2026 at 23:15:16 ARBUSDT was sold at its target while that check was going through the open trades. The check
reached the coin 0.4 s later, found no stop order and no coins, and halted the whole fleet. The check has a thread of its
own, so these tests let it in at exact moments of a buy or a sale."""
from __future__ import annotations

import asyncio
import logging
import threading
from concurrent.futures import wait

import pytest

from cryptoscope.execution.binance_testnet import BinanceClientError, BinanceInsufficientBalanceError
from cryptoscope.orchestrator.bots.execution_bot import ExecutionBot
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import MarketUpdate, PositionClosed, RiskDecision, TradeIntent
from cryptoscope.tests.exchange_fixtures import symbol_info, with_fees

A_MOMENT = 0.4             # seconds; the other side needs far less, unless something holds it back


class Exchange:
    """A small Binance. It sells only coins that are there and not promised to a stop order.
    `meanwhile[moment]` is called once, in the middle of that request."""

    def __init__(self):
        self.orders, self.coins, self.meanwhile, self.price = [], {}, {}, 100.0

    def _moment(self, name):
        self.meanwhile.pop(name, lambda: None)()

    def get_symbol_info(self, symbol):
        self._moment("rules")
        return symbol_info(symbol)

    def get_ticker_price(self, symbol):
        return self.price

    def get_quote(self, symbol):
        return {"last": self.price, "bid": self.price, "ask": self.price}

    def get_open_orders(self, symbol):
        return [dict(o) for o in self.orders if o["symbol"] == symbol and o["status"] == "NEW"]

    def _find(self, symbol, order_id, client_order_id):
        for o in self.orders:
            if o["symbol"] == symbol and (o["orderId"] == order_id or (client_order_id and o["clientOrderId"] == client_order_id)):
                return o
        raise BinanceClientError("Order does not exist.")

    def get_order(self, symbol, order_id=None, client_order_id=None):
        self._moment("look at " + symbol)
        return with_fees(self._find(symbol, order_id, client_order_id))

    def cancel_order(self, symbol, order_id=None, client_order_id=None):
        order = self._find(symbol, order_id, client_order_id)
        order["status"] = "CANCELED"
        return with_fees(order)

    def create_order(self, symbol, side, order_type, quantity, stop_price=None, client_order_id=None):
        self._moment("buy" if side == "BUY" else "stop" if order_type == "STOP_LOSS" else "sell")
        promised = sum(float(o["origQty"]) for o in self.get_open_orders(symbol))
        if side == "SELL" and quantity > self.coins.get(symbol, 0.0) - promised + 1e-9:
            raise BinanceInsufficientBalanceError("not enough coins")
        self.orders.append(dict(orderId=len(self.orders) + 1, clientOrderId=client_order_id, symbol=symbol, side=side,
                                type=order_type, status="NEW", origQty=str(quantity), executedQty="0", cummulativeQuoteQty="0"))
        if order_type == "MARKET":
            self.fill(self.orders[-1])
        return with_fees(self.orders[-1])

    def fill(self, order):
        qty = float(order["origQty"])
        self.coins[order["symbol"]] = self.coins.get(order["symbol"], 0.0) + (qty if order["side"] == "BUY" else -qty)
        order.update(status="FILLED", executedQty=str(qty), cummulativeQuoteQty=str(qty * self.price))


class Aside:
    """Work in a thread of its own. It gets a moment to finish; if something holds it back, the rest goes on without it."""

    def __init__(self):
        self.threads, self.held_back = [], []

    def __call__(self, work, *args, moment=A_MOMENT):
        def begin():
            self.threads.append(threading.Thread(target=work, args=args, daemon=True))
            self.threads[-1].start()
            self.threads[-1].join(moment)
            self.held_back.append(self.threads[-1].is_alive())
        return begin

    def finish(self):
        assert self.threads, "the moment never came"
        for t in self.threads:
            t.join(10)
            assert not t.is_alive(), "the two sides wait for each other"


@pytest.fixture
def aside():
    return Aside()


@pytest.fixture
def bot(tmp_path):
    bot = ExecutionBot(EventBus(), mode="TESTNET", db_path=str(tmp_path / "execution.db"))
    bot.binance_client = Exchange()
    return bot


def buy(bot, symbol="AAAUSDT"):
    it = TradeIntent(symbol=symbol, direction="BUY", entry_price=100.0, stop_loss=95.0, take_profit=110.0)
    bot.cached_intents[it.intent_id] = it
    asyncio.run(bot._execute_approved_trade(RiskDecision(intent_id=it.intent_id, symbol=symbol, decision="APPROVED",
                                                         approved_quantity=0.01)))


def at_target(bot, symbol="AAAUSDT", price=111.0):
    return bot._check_position_exits(MarketUpdate(symbol=symbol, price=price))


def by_hand(bot):
    return bot.close_position_now("AAAUSDT", 100.0)


def everything(bot):
    return bot.flatten_all_positions("test")


def sell(bot, way=at_target, *args):
    asyncio.run(way(bot, *args))


def minute_check(bot):                                                 # what ExecutionBot.run does once a minute
    bot.reconcile_uncertain_entries()
    bot.reconcile_testnet_positions()


def why_halted(bot):
    state = bot.halt_state.snapshot()
    return state["reason"] if state["halted"] else None


def sold(bot, symbol="AAAUSDT"):
    return [o["type"] for o in bot.binance_client.orders if o["symbol"] == symbol and o["side"] == "SELL" and o["status"] == "FILLED"]


# ------------------------------------------------------------------------------------------------ the check meets a sale
def test_a_coin_sold_while_the_check_is_at_another_coin_is_no_mismatch(bot, aside):
    buy(bot, "AAAUSDT")
    buy(bot, "BBBUSDT")
    bot.binance_client.meanwhile["look at AAAUSDT"] = aside(sell, bot, at_target, "BBBUSDT", moment=10)
    minute_check(bot)
    aside.finish()
    assert why_halted(bot) is None
    assert list(bot.active_positions) == ["AAAUSDT"] and sold(bot, "BBBUSDT") == ["MARKET"]
    assert aside.held_back == [False]                                  # only the same coin has to wait


@pytest.mark.parametrize("way", [at_target, by_hand, everything])
def test_the_check_waits_until_a_sale_is_finished(bot, aside, way):
    buy(bot)
    bot.binance_client.meanwhile["sell"] = aside(minute_check, bot)
    sell(bot, way)
    aside.finish()
    assert why_halted(bot) is None
    assert bot.active_positions == {} and sold(bot) == ["MARKET"]
    assert bot.binance_client.get_open_orders("AAAUSDT") == []         # no stop order for coins that are gone


def test_a_sale_waits_until_a_missing_stop_is_back(bot, aside):
    buy(bot)
    bot.binance_client.orders[-1]["status"] = "CANCELED"               # the stop order vanished at the exchange
    bot.binance_client.meanwhile["stop"] = aside(sell, bot)
    minute_check(bot)
    aside.finish()
    assert why_halted(bot) is None
    assert bot.active_positions == {} and sold(bot) == ["MARKET"]
    assert bot.binance_client.get_open_orders("AAAUSDT") == []


def test_selling_everything_passes_over_a_coin_that_was_sold_meanwhile(bot):
    buy(bot, "AAAUSDT")
    buy(bot, "BBBUSDT")
    closed = []

    async def note(event):
        closed.append((event.symbol, event.exit_reason))
        if event.symbol == "AAAUSDT":
            await at_target(bot, "BBBUSDT")

    async def run():
        bot.bus.subscribe(PositionClosed, note)
        return await everything(bot)
    assert asyncio.run(run()) == 1
    assert sorted(closed) == [("AAAUSDT", "MANUAL_FLATTEN"), ("BBBUSDT", "TAKE_PROFIT")]
    assert why_halted(bot) is None and bot.active_positions == {}


def test_a_stop_that_the_exchange_filled_is_booked_once(bot):
    buy(bot)
    bot.binance_client.fill(bot.binance_client.orders[-1])
    closed = []

    async def note(event):
        closed.append(event.exit_reason)

    async def run():
        bot._loop = asyncio.get_running_loop()
        bot.bus.subscribe(PositionClosed, note)
        bot.binance_client.meanwhile["rules"] = lambda: wait(
            [asyncio.run_coroutine_threadsafe(at_target(bot, price=94.0), bot._loop)], A_MOMENT)
        await asyncio.to_thread(minute_check, bot)
        for _ in range(100):
            if closed:
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.05)                                      # a second booking would arrive now
    asyncio.run(run())
    assert closed == ["STOP_LOSS"] and bot.active_positions == {}
    assert why_halted(bot) is None and sold(bot) == ["STOP_LOSS"]


# ------------------------------------------------------------------------------------------------- the check meets a buy
@pytest.mark.parametrize("moment", ["buy", "stop"])                    # on its way to the exchange / bought, stop on its way
def test_the_check_waits_until_a_buy_has_its_stop(bot, aside, moment):
    bot.binance_client.meanwhile[moment] = aside(minute_check, bot)
    buy(bot)
    aside.finish()
    assert why_halted(bot) is None
    stops = bot.binance_client.get_open_orders("AAAUSDT")
    assert [str(o["orderId"]) for o in stops] == [bot.active_positions["AAAUSDT"]["stop_order_id"]]
    assert bot.active_positions["AAAUSDT"]["quantity"] == pytest.approx(0.01) and sold(bot) == []


# ------------------------------------------------------------------------------------------------------ a real mismatch
def test_a_real_mismatch_still_halts_and_the_log_names_the_coin(bot, caplog):
    buy(bot)
    bot.binance_client.orders[-1]["origQty"] = "0.004"                 # the stop order covers less than half of the coins
    with caplog.at_level(logging.WARNING):
        minute_check(bot)
    assert why_halted(bot) == "Exchange protection mismatch; reconciliation required"
    assert "AAAUSDT" in caplog.text and "AAAUSDT" in bot.active_positions
