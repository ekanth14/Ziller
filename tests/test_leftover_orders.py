"""22 Dec 23:01: every TESTNET start halted at once. Earlier that evening Binance had rejected the STRK stop order; the
position was sold seconds later, but the stop's own record stayed RECONCILE_REQUIRED and nothing ever looked at it
again. An exit order without a position is now settled at start, only on proof from the exchange. Anything the
exchange does not clearly confirm still halts, and a halt that is already set is never cleared."""
from __future__ import annotations

import time
from contextlib import closing
from unittest.mock import MagicMock

import pytest

from cryptoscope.execution.binance_testnet import (BinanceAuthError, BinanceClientError, BinanceInsufficientBalanceError,
                                                   BinanceNetworkError, BinanceRateLimitError)
from cryptoscope.orchestrator.bots import execution_bot
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import TradeIntent
from cryptoscope.security.halt_state import GovernorState
from cryptoscope.storage.sqlite import connect_database
from cryptoscope.tests.exchange_fixtures import symbol_info, with_fees

NEVER_EXISTED = BinanceClientError("Binance request failed", code=-2013, http_status=400)
SOLD = with_fees(dict(status="FILLED", executedQty="0.01", cummulativeQuoteQty="0.99", orderId=12))


@pytest.fixture
def start(tmp_path, monkeypatch):
    """start(get_order, mode=...) builds a fleet's execution bot on the same database, like a new fleet start."""
    def build(get_order=None, mode="TESTNET"):
        client = MagicMock()
        client.get_symbol_info.side_effect = symbol_info
        client.get_order.side_effect = get_order if isinstance(get_order, Exception) else None
        client.get_order.return_value = get_order
        monkeypatch.setattr(execution_bot, "BinanceTestnetClient", lambda **kw: client)
        return execution_bot.ExecutionBot(EventBus(), mode=mode, db_path=str(tmp_path / "execution.db"))
    return build


def sql(bot, query, *args):
    with closing(connect_database(str(bot.db_path))) as db:
        rows = [tuple(r) for r in db.execute(query, args).fetchall()]
        db.commit()
    return rows


def pending(bot):
    return [r[0] for r in sql(bot, "SELECT order_id FROM orders WHERE status='RECONCILE_REQUIRED'")]


def halted(bot):
    return bot.halt_state.snapshot()["halted"]


def user_presses_resume():
    GovernorState().resume_local_admin(admin_reauthenticated=True, actor="isolated-test-admin")


def rejected_stop(start):
    """The STRK trade up to the halt: the buy fills, Binance refuses the stop, and the stop is not on the exchange."""
    bot = start(NEVER_EXISTED)
    bot.binance_client.create_order.side_effect = [
        with_fees(dict(status="FILLED", executedQty="0.01", cummulativeQuoteQty="1.0", orderId=10)),
        BinanceInsufficientBalanceError("Insufficient funds", code=-2010, http_status=400)]
    bot._testnet_entry(TradeIntent(symbol="BTCUSDT", entry_price=100.0, stop_loss=99.0, take_profit=101.0), 0.01)
    assert halted(bot) and bot.active_positions["BTCUSDT"]["stop_order_id"] is None
    return bot


def sell(bot):
    bot.binance_client.create_order.side_effect = [SOLD]
    price = bot._confirmed_testnet_close("BTCUSDT", bot.active_positions["BTCUSDT"])
    assert price == pytest.approx(99.0)
    bot._finalize_closed_position("BTCUSDT", bot.active_positions["BTCUSDT"], "STOP_LOSS", price)
    assert sql(bot, "SELECT symbol FROM positions") == []


def age(bot, seconds=3600):
    sql(bot, "UPDATE orders SET created_at=?", time.time() - seconds)


@pytest.fixture
def leftover_stop(start):
    """Rejected stop, position sold, the user resumed: only the stop's record is left. Returns its order id."""
    bot = rejected_stop(start)
    sell(bot)
    age(bot)
    (reference,) = pending(bot)
    assert reference.startswith("stop_")
    user_presses_resume()
    return reference


def test_a_stop_the_exchange_never_had_no_longer_halts_the_next_start(start, leftover_stop):
    bot = start(NEVER_EXISTED)
    assert not halted(bot) and pending(bot) == [] and bot.active_orders == {}
    assert sql(bot, "SELECT status FROM orders WHERE order_id=?", leftover_stop) == [("REJECTED",)]
    bot.binance_client.get_order.assert_called_once_with(symbol="BTCUSDT", client_order_id=leftover_stop)
    bot.binance_client.create_order.assert_not_called()
    bot.binance_client.cancel_order.assert_not_called()


def on_exchange(reference, **kw):
    return {**dict(symbol="BTCUSDT", side="SELL", type="STOP_LOSS", clientOrderId=reference, orderId=11,
                   status="CANCELED", executedQty="0", cummulativeQuoteQty="0"), **kw}


@pytest.mark.parametrize("status", ["CANCELED", "EXPIRED", "REJECTED"])
def test_a_stop_that_ended_without_selling_is_settled(start, leftover_stop, status):
    bot = start(on_exchange(leftover_stop, status=status))
    assert not halted(bot) and pending(bot) == []
    assert sql(bot, "SELECT status FROM orders WHERE order_id=?", leftover_stop) == [(status,)]


@pytest.mark.parametrize("answer", [
    BinanceNetworkError("Network error connecting to Binance"),
    BinanceRateLimitError("Exchange cooldown active", http_status=429),
    BinanceAuthError("Authentication failed", code=-2015, http_status=401),
    BinanceClientError("Binance request failed", code=-1000, http_status=500),
    TimeoutError(),
    {}, None, "maintenance",
], ids=lambda a: type(a).__name__)
def test_an_unclear_answer_keeps_the_record_and_halts(start, leftover_stop, answer):
    bot = start(answer)
    assert halted(bot) and pending(bot) == [leftover_stop]


@pytest.mark.parametrize("wrong", [
    dict(status="NEW"),                                               # still resting: it could sell later
    dict(status="PARTIALLY_FILLED", executedQty="0.004"),
    dict(status="FILLED", executedQty="0.01"),                        # sold coins that no record accounts for
    dict(status="CANCELED", executedQty="0.004"),
    dict(status="FILLED", executedQty="0"),                           # contradicts itself
    dict(status="CANCELED", executedQty="nan"),
    dict(status="CANCELED", executedQty=None),
    dict(side="BUY"), dict(symbol="ETHUSDT"), dict(clientOrderId="stop_other"),
], ids=str)
def test_a_live_or_mismatched_order_keeps_the_halt(start, leftover_stop, wrong):
    bot = start(on_exchange(leftover_stop, **wrong))
    assert halted(bot) and pending(bot) == [leftover_stop]


def test_a_very_recent_order_is_not_called_missing(start, leftover_stop):
    age(start(mode="PAPER"), seconds=5)                               # the request may still be on its way
    bot = start(NEVER_EXISTED)
    assert halted(bot) and pending(bot) == [leftover_stop]


def test_an_open_position_still_halts_without_asking(start):
    bot = rejected_stop(start)                                        # not sold: the coins are really unprotected
    age(bot)
    user_presses_resume()
    bot = start(NEVER_EXISTED)
    assert halted(bot) and "BTCUSDT" in bot.active_positions and len(pending(bot)) == 1
    bot.binance_client.get_order.assert_not_called()


def test_an_unresolved_entry_still_halts(start, leftover_stop):
    sql(start(mode="PAPER"), "INSERT INTO orders SELECT 'entry_lost',intent_id,'ETHUSDT','BUY','MARKET',quantity,NULL,"
                             "NULL,status,mode,created_at FROM orders WHERE order_id=?", leftover_stop)
    bot = start(NEVER_EXISTED)
    assert halted(bot) and "entry_lost" in pending(bot)


def test_a_halt_that_is_already_set_is_never_cleared(start, leftover_stop):
    GovernorState().halt("operator pressed STOP", "user")
    bot = start(NEVER_EXISTED)
    assert pending(bot) == [] and halted(bot)
    assert bot.halt_state.snapshot()["reason"] == "operator pressed STOP"


def test_paper_never_asks_the_exchange(start, leftover_stop):
    bot = start(NEVER_EXISTED, mode="PAPER")
    bot.binance_client.get_order.assert_not_called()
    assert pending(bot) == [leftover_stop] and not halted(bot)


@pytest.fixture
def leftover_close(start):
    """The reply to the sell was lost, so the first try halts. The second finds it filled, books it and closes the
    position, but never updates the order's record."""
    bot = rejected_stop(start)
    sql(bot, "UPDATE orders SET status='REJECTED' WHERE order_id LIKE 'stop_%'")
    pos = bot.active_positions["BTCUSDT"]
    bot.binance_client.create_order.side_effect = BinanceNetworkError("fixture lost response")
    assert bot._confirmed_testnet_close("BTCUSDT", pos) is None
    bot.binance_client.get_order.side_effect = None
    bot.binance_client.get_order.return_value = SOLD
    price = bot._confirmed_testnet_close("BTCUSDT", pos)
    assert price == pytest.approx(99.0)
    bot._finalize_closed_position("BTCUSDT", pos, "STOP_LOSS", price)
    age(bot)
    (reference,) = pending(bot)
    assert reference.startswith("close_")
    user_presses_resume()
    return reference


def test_a_close_whose_fill_was_booked_is_settled(start, leftover_close):
    bot = start(on_exchange(leftover_close, type="MARKET", status="FILLED", executedQty="0.01", orderId=12))
    assert not halted(bot) and pending(bot) == []
    assert sql(bot, "SELECT status FROM orders WHERE order_id=?", leftover_close) == [("FILLED",)]


def test_a_close_that_sold_more_than_was_booked_halts(start, leftover_close):
    bot = start(on_exchange(leftover_close, type="MARKET", status="FILLED", executedQty="0.02", orderId=12))
    assert halted(bot) and pending(bot) == [leftover_close]
