"""24 Dec 2026, the owner: "when i stop the fleet sell everything holding and convert it into usdt". Stopping the fleet on
purpose sells every open trade at the current price first, books the real result, and only then ends the program."""
import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from types import SimpleNamespace

import psutil
import pytest

from cryptoscope.desk import sell_out
from cryptoscope.desk.fleet import FleetManager
from cryptoscope.orchestrator.bots.execution_bot import ExecutionBot
from cryptoscope.orchestrator.commands import CommandQueue
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import PositionClosed, RiskDecision, TradeIntent


class Prices:
    def __init__(self, **now):
        self.now = now

    def refresh(self, symbols, max_age=1.0):
        return {s: self.now[s] for s in symbols if s in self.now}


class Exchange:
    """Binance's testnet as far as a sale needs it: the protective stop is cancelled, then the coin is sold at `price`."""
    retry_after_monotonic = 0.0

    def __init__(self, price=1.02, refuse=()):
        self.price, self.refuse, self.orders, self.log = price, dict.fromkeys(refuse, 99) if not isinstance(refuse, dict) else dict(refuse), {}, []

    def get_symbol_info(self, symbol):
        base = symbol.removesuffix("USDT")
        return {"symbol": symbol, "status": "TRADING", "baseAsset": base, "quoteAsset": "USDT", "filters": [
            {"filterType": "PRICE_FILTER", "minPrice": "0.0001", "maxPrice": "100000", "tickSize": "0.0001"},
            {"filterType": "LOT_SIZE", "minQty": "0.01", "maxQty": "100000", "stepSize": "0.01"},
            {"filterType": "MARKET_LOT_SIZE", "minQty": "0.01", "maxQty": "100000", "stepSize": "0.01"},
            {"filterType": "MIN_NOTIONAL", "minNotional": "5", "applyToMarket": True}]}

    def _order(self, symbol, oid, **kw):
        return self.orders.setdefault(str(oid), {"symbol": symbol, "orderId": int(oid), "side": "SELL", "type": "STOP_LOSS",
                                                 "status": "NEW", "origQty": "10", "executedQty": "0",
                                                 "cummulativeQuoteQty": "0", "fills": [], **kw})

    def get_order(self, symbol, order_id=None, client_order_id=None):
        return dict(self._order(symbol, order_id if order_id is not None else client_order_id))

    def cancel_order(self, symbol, order_id=None, **kw):
        o = self._order(symbol, order_id)
        o["status"] = "CANCELED"
        self.log.append(("cancel", symbol))
        return dict(o)

    def get_open_orders(self, symbol=None):
        return []

    def get_ticker_price(self, symbol):
        return self.price

    def get_quote(self, symbol):
        return {"last": self.price, "bid": self.price, "ask": self.price}

    def get_my_trades(self, **kw):
        return []

    def create_order(self, symbol, side, order_type, quantity, client_order_id=None, stop_price=None, **kw):
        if order_type == "STOP_LOSS":
            self.log.append(("protect", symbol))
            oid = str(900 + len(self.orders))
            return dict(self._order(symbol, oid, origQty=str(quantity), clientOrderId=client_order_id))
        if self.refuse.get(symbol, 0) > 0:
            self.refuse[symbol] -= 1
            self.log.append(("refused", symbol))
            # the market order found no buyer: finished without a fill, so a second try is safe
            return {"symbol": symbol, "orderId": 700 + len(self.log), "status": "EXPIRED", "executedQty": "0", "cummulativeQuoteQty": "0", "fills": []}
        self.log.append(("sell", symbol))
        quote = float(quantity) * self.price
        return {"symbol": symbol, "orderId": 500 + len(self.log), "status": "FILLED", "executedQty": str(quantity),
                "cummulativeQuoteQty": str(quote),
                "fills": [{"price": str(self.price), "qty": str(quantity), "commission": "0", "commissionAsset": "USDT"}]}


def position(symbol, mode="PAPER", **more):
    return {"symbol": symbol, "side": "BUY", "quantity": 10.0, "entry_price": 1.0, "stop_price": 0.99, "target_price": 1.05,
            "stop_order_id": "11" if mode == "TESTNET" else "paper_stop_1", "created_at": time.time() - 60, "mode": mode, **more}


def make_bot(tmp_path, monkeypatch, mode="PAPER", held=(), prices=None, exchange=None):
    monkeypatch.chdir(tmp_path)
    first = ExecutionBot(EventBus(), mode="PAPER", db_path=str(tmp_path / "execution.db"))
    for pos in held:
        first._save_position_db(pos)
    bot = ExecutionBot(EventBus(), mode=mode, db_path=str(tmp_path / "execution.db"))
    bot.live_prices, bot.binance_client = prices or Prices(), exchange or Exchange()
    bot.sale_pause_s = 0.0
    bot.sold = []

    async def emit(event):
        bot.sold.append(event)
    bot.emit = emit
    return bot


def closes(bot):
    return {e.symbol: e for e in bot.sold if isinstance(e, PositionClosed)}


def rows(bot):
    with closing(sqlite3.connect(bot.db_path)) as db:
        return {r[0] for r in db.execute("SELECT symbol FROM positions")}


# ------------------------------------------------------------------------------------------------ the sale itself
def test_paper_trades_are_sold_at_the_current_price_with_fees(tmp_path, monkeypatch):
    bot = make_bot(tmp_path, monkeypatch, held=[position("ADAUSDT"), position("XRPUSDT")], prices=Prices(ADAUSDT=1.02, XRPUSDT=0.995))
    out = asyncio.run(bot.sell_everything())
    assert out == {"sold": 2, "left": []} and not bot.active_positions and rows(bot) == set()
    done = closes(bot)
    assert 0 < done["ADAUSDT"].pnl_usd < 0.2 and done["XRPUSDT"].pnl_usd < -0.05      # +2 % and -0.5 %, both minus fees
    assert done["ADAUSDT"].exit_price == pytest.approx(1.02, rel=0.002)


def test_a_sale_at_a_loss_is_no_stop_loss_for_the_protections(tmp_path, monkeypatch):
    """Three stop-losses in six hours pause all buying: turning ZILLERS off must not pause the next start."""
    bot = make_bot(tmp_path, monkeypatch, held=[position("XRPUSDT")], prices=Prices(XRPUSDT=0.97))
    asyncio.run(bot.sell_everything())
    sold = closes(bot)["XRPUSDT"]
    assert sold.pnl_pct < 0 and "STOP" not in sold.exit_reason.upper()


def test_testnet_trades_are_sold_at_the_exchange_after_their_stop_is_cancelled(tmp_path, monkeypatch):
    exchange = Exchange(price=1.02)
    bot = make_bot(tmp_path, monkeypatch, "TESTNET", [position("ADAUSDT", "TESTNET")], exchange=exchange)
    assert asyncio.run(bot.sell_everything()) == {"sold": 1, "left": []}
    assert exchange.log == [("cancel", "ADAUSDT"), ("sell", "ADAUSDT")]
    assert closes(bot)["ADAUSDT"].exit_price == pytest.approx(1.02) and rows(bot) == set()
    assert not bot.halt_state.snapshot()["halted"]


def test_a_halt_does_not_keep_the_trades(tmp_path, monkeypatch):
    bot = make_bot(tmp_path, monkeypatch, "TESTNET", [position("ADAUSDT", "TESTNET")])
    bot.halt_state.halt("test", "test")
    assert asyncio.run(bot.sell_everything())["sold"] == 1


def test_a_testnet_fleet_also_sells_the_paper_trades_left_from_before(tmp_path, monkeypatch):
    bot = make_bot(tmp_path, monkeypatch, "TESTNET", [position("ADAUSDT", "TESTNET"), position("DOGEUSDT")],
                   prices=Prices(DOGEUSDT=1.03))
    assert "DOGEUSDT" not in bot.active_positions
    assert asyncio.run(bot.sell_everything()) == {"sold": 2, "left": []}
    assert closes(bot)["DOGEUSDT"].pnl_usd > 0 and rows(bot) == set()
    assert ("sell", "DOGEUSDT") not in bot.binance_client.log                     # a paper trade never reaches the exchange


def test_a_paper_fleet_never_touches_testnet_trades_and_says_so(tmp_path, monkeypatch):
    bot = make_bot(tmp_path, monkeypatch, "PAPER", [position("ADAUSDT", "TESTNET"), position("DOGEUSDT")], prices=Prices(DOGEUSDT=1.0, ADAUSDT=1.0))
    assert asyncio.run(bot.sell_everything()) == {"sold": 1, "left": ["ADAUSDT"]}
    assert bot.binance_client.log == [] and rows(bot) == {"ADAUSDT"}


def test_one_coin_that_cannot_be_sold_does_not_keep_the_others_and_gets_its_stop_back(tmp_path, monkeypatch):
    exchange = Exchange(refuse=["ADAUSDT"])
    bot = make_bot(tmp_path, monkeypatch, "TESTNET", [position("ADAUSDT", "TESTNET"), position("XRPUSDT", "TESTNET", stop_order_id="12")],
                   exchange=exchange)
    assert asyncio.run(bot.sell_everything()) == {"sold": 1, "left": ["ADAUSDT"]}
    assert exchange.log[-1] == ("protect", "ADAUSDT") and str(bot.active_positions["ADAUSDT"]["stop_order_id"]).isdigit()


def test_a_sale_that_found_no_buyer_is_tried_again(tmp_path, monkeypatch):
    bot = make_bot(tmp_path, monkeypatch, "TESTNET", [position("ADAUSDT", "TESTNET")], exchange=Exchange(refuse={"ADAUSDT": 1}))
    assert asyncio.run(bot.sell_everything()) == {"sold": 1, "left": []}


def test_a_paper_trade_without_a_price_stays_open(tmp_path, monkeypatch):
    bot = make_bot(tmp_path, monkeypatch, held=[position("ADAUSDT")])
    assert asyncio.run(bot.sell_everything()) == {"sold": 0, "left": ["ADAUSDT"]}
    assert rows(bot) == {"ADAUSDT"} and not bot.sold


@pytest.mark.parametrize("mode", ["PAPER", "TESTNET"])
def test_nothing_is_bought_once_the_sale_has_begun(tmp_path, monkeypatch, mode):
    bot = make_bot(tmp_path, monkeypatch, mode)
    asyncio.run(bot.sell_everything())
    intent = TradeIntent(symbol="ADAUSDT", direction="BUY", entry_price=1.0, stop_loss=0.98, take_profit=1.04)
    bot.cached_intents[intent.intent_id] = intent
    asyncio.run(bot._execute_approved_trade(RiskDecision(intent_id=intent.intent_id, symbol="ADAUSDT", decision="APPROVED", approved_quantity=10.0)))
    assert not bot.active_positions and not bot.sold and not bot.binance_client.log


def test_a_buy_that_is_already_under_way_does_not_slip_in_after_the_sale(tmp_path, monkeypatch):
    bot = make_bot(tmp_path, monkeypatch, prices=Prices(ADAUSDT=1.0))
    intent = TradeIntent(symbol="ADAUSDT", direction="BUY", entry_price=1.0, stop_loss=0.98, take_profit=1.04)
    bot.cached_intents[intent.intent_id] = intent
    plain = bot.emit

    async def emit(event):                                  # the sale begins while the order is being announced
        await plain(event)
        if type(event).__name__ == "OrderRequest":
            await bot.sell_everything()
    bot.emit = emit
    asyncio.run(bot._execute_approved_trade(RiskDecision(intent_id=intent.intent_id, symbol="ADAUSDT", decision="APPROVED", approved_quantity=10.0)))
    assert not bot.active_positions and rows(bot) == set()


# ------------------------------------------------------------------------------------------------ the command and the fleet program
def test_the_fleet_sells_on_command_records_it_and_reports_progress(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from cryptoscope.orchestrator.engine import OrchestratorEngine
    engine = OrchestratorEngine(mode="PAPER", work_dir=str(tmp_path / "runtime"), symbols=["ADAUSDT"])
    bot, queue, seen = engine.execution_bot, engine.command_bot.queue, []
    bot.active_positions.update({s: position(s) for s in ("ADAUSDT", "XRPUSDT")})
    bot.live_prices, bot.sale_pause_s = Prices(ADAUSDT=1.02, XRPUSDT=1.02), 0.0
    mark = queue.progress
    monkeypatch.setattr(queue, "progress", lambda cid, text: (seen.append(text), mark(cid, text)))

    async def run():
        for b in (engine.journal_bot, bot):
            b._running = True
        cid = queue.submit("SELL_ALL", {}, "test")
        await engine.command_bot.handle(queue.pending()[0])
        return queue.get(cid)
    done = asyncio.run(run())
    assert (done["status"], done["result"]) == ("DONE", "Sold 2 trades") and len(seen) >= 2
    assert engine.strategy_bot.is_paused
    with closing(sqlite3.connect(engine.journal_bot.db_path)) as db:
        assert db.execute("select count(*) from positions_closed").fetchone() == (2,)


def test_what_could_not_be_sold_is_named(tmp_path):
    queue = CommandQueue(tmp_path / "c.db")
    from cryptoscope.orchestrator.bots.command_bot import CommandBot

    async def sell(told=None):
        return {"sold": 3, "left": ["ADAUSDT"]}
    bot = CommandBot(EventBus(), data_bot=SimpleNamespace(symbols=[], latest_updates={}),
                     strategy_bot=SimpleNamespace(pause=lambda why: None, is_paused=True), risk_bot=None,
                     execution_bot=SimpleNamespace(sell_everything=sell, active_positions={}, mode="PAPER"), queue=queue, control_file=tmp_path / "ctl.json")
    cid = queue.submit("SELL_ALL", {}, "test")
    asyncio.run(bot.handle(queue.pending()[0]))
    assert queue.get(cid)["status"] == "FAILED" and queue.get(cid)["result"] == "Sold 3 trades. Not sold: ADAUSDT"


class Program:
    """A running fleet program that may answer the command."""
    pid, returncode = 4242, None

    def __init__(self, log):
        self.log = log

    def poll(self):
        return self.returncode

    def send_signal(self, sig):
        self.log.append("ended")
        self.returncode = 0
    terminate = kill = lambda self: self.send_signal(None)

    def wait(self, timeout=None):
        return self.returncode


@pytest.fixture
def fleet(tmp_path, monkeypatch):
    f = FleetManager(tmp_path)
    f.log = []
    f._proc, f._meta = Program(f.log), {"mode": "PAPER", "symbols": ["ADAUSDT"], "started_at": time.time()}
    f.messages = []
    monkeypatch.setattr(f, "notify", lambda text: f.messages.append(text))
    f.queue = CommandQueue(tmp_path / "work" / "runtime" / "fleet_commands.db")
    return f


def answer(fleet, status, text, after=0.0):
    def work():
        for _ in range(400):
            todo = fleet.queue.pending()
            if todo and fleet.queue.claim(todo[0]["id"]):
                fleet.log.append(todo[0]["kind"])
                time.sleep(after)
                return fleet.queue.mark(todo[0]["id"], status, text)
            time.sleep(0.01)
    t = threading.Thread(target=work, daemon=True)
    t.start()
    return t


def test_stopping_sells_first_and_ends_the_program_afterwards(fleet):
    answer(fleet, "DONE", "Sold 2 trades", after=0.3)
    seen = []
    t = threading.Thread(target=lambda: fleet.stop(sell=True))
    t.start()
    for _ in range(100):
        if fleet.status().get("selling"):
            seen.append(True)
            break
        time.sleep(0.01)
    t.join(10)
    assert seen and fleet.log == ["SELL_ALL", "ended"]
    s = fleet.status()
    assert not s["running"] and not s.get("selling") and s["sold"] == {"ok": True, "message": "Sold 2 trades"}


def test_a_failed_sale_still_stops_the_fleet_and_says_what_is_left(fleet):
    answer(fleet, "FAILED", "Sold 1 trade. Not sold: ADAUSDT")
    s = fleet.stop(sell=True)
    assert not s["running"] and s["sold"] == {"ok": False, "message": "Sold 1 trade. Not sold: ADAUSDT"}


def test_a_stop_that_is_not_the_owners_sells_nothing(fleet):
    fleet.stop(reason="autopilot rotation to new top performers")
    assert fleet.log == ["ended"] and fleet.queue.recent() == []


def test_an_order_to_sell_nobody_took_never_reaches_the_next_fleet(fleet, monkeypatch):
    monkeypatch.setattr(sell_out, "QUIET_S", 0.2)
    s = fleet.stop(sell=True)
    assert not s["running"] and not s["sold"]["ok"]
    assert fleet.queue.pending() == [] and not fleet.queue.claim(fleet.queue.recent()[0]["id"])


def test_a_long_sale_is_waited_for_while_it_moves_on(fleet, monkeypatch):
    monkeypatch.setattr(sell_out, "QUIET_S", 2.0)

    def work():
        while not (todo := fleet.queue.pending()):
            time.sleep(0.01)
        cid = todo[0]["id"]
        fleet.queue.claim(cid)
        for n in range(6):
            time.sleep(0.5)
            fleet.queue.progress(cid, f"{6 - n} left")
        fleet.queue.mark(cid, "DONE", "Sold 6 trades")
    threading.Thread(target=work, daemon=True).start()
    assert fleet.stop(sell=True)["sold"]["message"] == "Sold 6 trades"


def test_the_kill_switch_does_not_wait_for_a_sale(fleet):
    t = threading.Thread(target=lambda: fleet.stop(sell=True))
    t.start()
    while not fleet.status().get("selling"):
        time.sleep(0.01)
    began = time.monotonic()
    fleet.stop(reason="master kill switch")
    t.join(5)
    assert time.monotonic() - began < 3 and not t.is_alive() and not fleet.status()["running"]


def test_two_stops_at_once_sell_once(fleet):
    answer(fleet, "DONE", "Sold 2 trades", after=0.3)
    both = [threading.Thread(target=lambda: fleet.stop(sell=True)) for _ in range(2)]
    [t.start() for t in both]
    [t.join(10) for t in both]
    assert [c["kind"] for c in fleet.queue.recent()] == ["SELL_ALL"] and fleet.status()["sold"]["ok"]


def test_stop_zillers_sells_only_when_a_fleet_is_there(tmp_path):
    """scripts/zillers_stop.ps1 runs this before it ends everything."""
    assert sell_out.main(["--root", str(tmp_path)]) == 0
    assert not (tmp_path / "work" / "runtime" / "fleet_commands.db").exists()
    text = open("scripts/zillers_stop.ps1", encoding="utf-8").read()
    assert text.index("cryptoscope.desk.sell_out") < text.index("Stop-Tree ([int](Get-Content $child")


def test_an_unclear_answer_from_the_exchange_halts_and_the_other_coins_are_still_sold(tmp_path, monkeypatch):
    class Unclear(Exchange):
        def create_order(self, symbol, side, order_type, quantity, **kw):
            if symbol == "ADAUSDT" and order_type != "STOP_LOSS":
                raise TimeoutError("no answer")             # sold or not? nobody knows, so a person has to look
            return super().create_order(symbol, side, order_type, quantity, **kw)
    bot = make_bot(tmp_path, monkeypatch, "TESTNET", [position("ADAUSDT", "TESTNET"), position("XRPUSDT", "TESTNET", stop_order_id="12")],
                   exchange=Unclear())
    assert asyncio.run(bot.sell_everything()) == {"sold": 1, "left": ["ADAUSDT"]}
    assert bot.halt_state.snapshot()["halted"] and rows(bot) == {"ADAUSDT"}


def fleet_files(root, pid):
    runtime = root / "work" / "runtime"
    runtime.mkdir(parents=True)
    (runtime / "fleet_health.json").write_text(json.dumps({"updated_at": time.time()}), encoding="utf-8")
    (runtime / "fleet_control.json").write_text(json.dumps({"pid": pid}), encoding="utf-8")
    return CommandQueue(runtime / "fleet_commands.db")


def test_stop_zillers_does_not_wait_for_a_fleet_that_has_just_ended(tmp_path):
    """24 Dec 10:19: the fleet had been stopped seconds before, its files were still fresh, and Stop ZILLERS waited 90 s."""
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    queue, began = fleet_files(tmp_path, gone.pid), time.monotonic()
    assert sell_out.main(["--root", str(tmp_path)]) == 0
    assert time.monotonic() - began < 5 and queue.recent() == []


def test_a_fleet_that_has_ended_but_is_not_yet_collected_counts_as_ended(tmp_path, monkeypatch):
    """On Linux an ended program keeps its number until its parent collects it, and Stop ZILLERS waited 90 s for it."""
    ended = SimpleNamespace(status=lambda: psutil.STATUS_ZOMBIE)
    monkeypatch.setattr(sell_out.psutil, "Process", lambda pid: ended)
    monkeypatch.setattr(sell_out, "QUIET_S", 3.0)
    queue, began = fleet_files(tmp_path, os.getpid()), time.monotonic()
    assert sell_out.main(["--root", str(tmp_path)]) == 0
    assert time.monotonic() - began < 2 and queue.recent() == []


def test_stop_zillers_notices_a_fleet_that_ends_during_the_sale(tmp_path):
    fleet = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1.5)"])
    queue, began = fleet_files(tmp_path, fleet.pid), time.monotonic()
    assert sell_out.main(["--root", str(tmp_path)]) == 1
    fleet.wait()
    assert time.monotonic() - began < 15 and queue.pending() == []


def test_stop_zillers_lets_a_running_fleet_sell(tmp_path, capsys):
    fleet = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
    queue = fleet_files(tmp_path, fleet.pid)
    answer(SimpleNamespace(queue=queue, log=[]), "DONE", "Sold 2 trades")
    assert sell_out.main(["--root", str(tmp_path)]) == 0
    fleet.kill()
    fleet.wait()
    assert "Sold 2 trades" in capsys.readouterr().out
