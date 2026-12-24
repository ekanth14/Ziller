"""Prices were up to two minutes old, so stops, targets and ideas came late (measured 23 Dec 2026).

Each coin's "live" price was its last closed one-minute candle, fetched again about every 123 s. Of 39 stop-loss sales
the median came 198 s after the real price had reached the stop. Now one request brings every coin's current price,
held coins are checked every 3 s, and a buy is skipped when the price has left the idea while the AI was thinking."""
import asyncio
import time
from urllib.error import HTTPError

import pytest

from cryptoscope.market_data.live_prices import LivePrices
from cryptoscope.orchestrator.bots.data_bot import DataBot
from cryptoscope.orchestrator.bots.execution_bot import ExecutionBot
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import MarketUpdate, PositionClosed, RiskDecision, Signal, TradeIntent


class Binance:
    """Answers like GET /api/v3/ticker/price: one unknown coin refuses the whole list."""

    def __init__(self, **prices):
        self.prices, self.asked, self.fail = dict(prices), [], None

    def __call__(self, path):
        self.asked.append(path)
        if self.fail:
            raise self.fail
        if "symbols=" in path:
            import json
            from urllib.parse import unquote
            coins = json.loads(unquote(path.split("symbols=")[1]))
            if any(c not in self.prices for c in coins):
                raise HTTPError(path, 400, "Bad Request", {}, None)
        else:
            coins = list(self.prices)
        return [{"symbol": c, "price": str(self.prices[c])} for c in coins]


# ---------------------------------------------------------------------------------------------- one request, all coins
def test_one_request_brings_every_price():
    net = Binance(AUSDT=1.5, BUSDT=20.0, CUSDT=0.003)
    live = LivePrices(fetch=net)
    assert live.refresh(["AUSDT", "BUSDT", "CUSDT"]) == {"AUSDT": 1.5, "BUSDT": 20.0, "CUSDT": 0.003}
    assert live.refresh(["BUSDT"]) == {"BUSDT": 20.0} and len(net.asked) == 1      # a second later it is still current
    assert live.age("BUSDT") < 1 and live.age("ZUSDT") is None


def test_one_unknown_coin_does_not_cost_the_others_their_price():
    now, net = [100.0], Binance(AUSDT=1.5, BUSDT=20.0)
    live = LivePrices(fetch=net, clock=lambda: now[0])
    assert live.refresh(["AUSDT", "GONEUSDT", "BUSDT"]) == {"AUSDT": 1.5, "BUSDT": 20.0}
    before, now[0] = len(net.asked), 103.0
    assert live.refresh(["AUSDT", "GONEUSDT", "BUSDT"]) == {"AUSDT": 1.5, "BUSDT": 20.0}
    assert len(net.asked) == before + 1 and "GONEUSDT" not in net.asked[-1]        # left out from now on, one small request


def test_an_old_price_is_never_passed_off_as_current():
    now = [100.0]
    net = Binance(AUSDT=1.5)
    live = LivePrices(fetch=net, clock=lambda: now[0])
    assert live.refresh(["AUSDT"]) == {"AUSDT": 1.5}
    now[0], net.fail = 103.0, OSError("no network")
    assert live.refresh(["AUSDT"]) == {} and live.error == "OSError"
    net.fail, net.prices["AUSDT"] = None, float("nan")
    assert live.refresh(["AUSDT"]) == {}
    net.prices["AUSDT"] = 1.6
    assert live.refresh(["AUSDT"]) == {"AUSDT": 1.6} and live.error is None


def test_one_request_keeps_every_coin_of_the_last_minute_current():
    """Binance charges the same for one coin and for a hundred, so nobody has to ask for the rest a moment later."""
    now, net = [100.0], Binance(AUSDT=1.5, BUSDT=20.0, CUSDT=3.0)
    live = LivePrices(fetch=net, clock=lambda: now[0])
    live.refresh(["AUSDT", "BUSDT"])
    now[0] = 103.0
    live.refresh(["AUSDT"])
    assert live.refresh(["BUSDT"]) == {"BUSDT": 20.0} and len(net.asked) == 2
    now[0] = 170.0
    live.refresh(["AUSDT"])
    assert "BUSDT" not in net.asked[-1]                                            # nobody needed it for a minute


@pytest.mark.parametrize("code", [429, 418])
def test_it_stops_asking_when_binance_says_so(code):
    now = [100.0]
    net = Binance(AUSDT=1.5)
    net.fail = HTTPError("x", code, "Too many", {"Retry-After": "30"}, None)
    live = LivePrices(fetch=net, clock=lambda: now[0])
    assert live.refresh(["AUSDT"]) == {}
    net.fail, now[0] = None, 129.0
    assert live.refresh(["AUSDT"]) == {} and len(net.asked) == 1                   # asking again would prolong the ban
    now[0] = 131.0
    assert live.refresh(["AUSDT"]) == {"AUSDT": 1.5}


# ------------------------------------------------------------------------------------------------------ the 15 s round
class Candles:
    def __init__(self):
        self.asked = []

    def get_fresh_candles(self, sym, interval, limit=0, max_age_multiplier=1.0):
        self.asked.append((sym, interval))
        return [{"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0}]


def _round(net, coins, store=None):
    seen = {}

    async def listener(update):
        seen[update.symbol] = update

    async def run():
        bot = DataBot(EventBus(), symbols=coins, candle_store=store or Candles(), live=True,
                      live_prices=LivePrices(fetch=net))
        bot.bus.subscribe(MarketUpdate, listener)
        bot._running = True
        await bot._round()
        return bot
    return asyncio.run(run()), seen


def test_the_bots_get_the_current_price_and_the_closed_candles():
    net, store = Binance(AUSDT=1.07, BUSDT=0.93), Candles()
    bot, seen = _round(net, ["AUSDT", "BUSDT"], store)
    assert {s: u.price for s, u in seen.items()} == {"AUSDT": 1.07, "BUSDT": 0.93}
    assert seen["AUSDT"].candles[-1]["close"] == 1.0                               # signals still use closed candles
    assert len(net.asked) == 1 and {i for _, i in store.asked} == {"15m"}          # no one-minute candles any more
    health = bot.get_health_details()["price_age"]
    assert health["coins"] == 2 and health["without"] == 0 and 0 <= health["oldest_s"] < 5


def test_a_slow_round_still_hands_over_current_prices():
    """The first round loads 250 candles for every coin; its last prices were 17.5 s old when the bots got them."""
    now, net, ages = [100.0], Binance(**{f"C{i}USDT": 1.0 for i in range(30)}), []

    class Slow(Candles):
        def get_fresh_candles(self, *a, **k):
            now[0] += 0.5
            return super().get_fresh_candles(*a, **k)

    async def run():
        live = LivePrices(fetch=net, clock=lambda: now[0])
        bot = DataBot(EventBus(), symbols=list(net.prices), candle_store=Slow(), live=True, live_prices=live)

        async def listener(update):
            ages.append(live.age(update.symbol))
        bot.bus.subscribe(MarketUpdate, listener)
        bot._running = True
        await bot._round()
    asyncio.run(run())
    assert len(ages) == 30 and max(ages) < 8 and len(net.asked) < 10               # without it: up to 15 s


def test_a_coin_without_a_current_price_falls_back_to_the_last_minute():
    net, store = Binance(AUSDT=1.07), Candles()
    bot, seen = _round(net, ["AUSDT", "GONEUSDT"], store)
    assert seen["AUSDT"].price == 1.07 and seen["GONEUSDT"].price == 1.0
    assert ("GONEUSDT", "1m") in store.asked and ("AUSDT", "1m") not in store.asked
    assert bot.get_health_details()["price_age"]["without"] == 1


# ---------------------------------------------------------------------------------------------------- the whole engine
@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from cryptoscope.orchestrator.engine import OrchestratorEngine
    eng = OrchestratorEngine(mode="PAPER", work_dir=str(tmp_path / "runtime"), symbols=["ADAUSDT", "XRPUSDT"])
    eng.live_prices.fetch = Binance(ADAUSDT=1.0, XRPUSDT=2.0)
    return eng


def _hold(engine, symbol="ADAUSDT", entry=1.0, stop=0.99, target=1.02, **more):
    engine.execution_bot.active_positions[symbol] = {
        "symbol": symbol, "side": "BUY", "quantity": 10.0, "entry_price": entry, "stop_price": stop, "target_price": target,
        "stop_order_id": None, "created_at": time.time(), "mode": "PAPER", "peak": entry, "strategy_id": "", **more}


def _propose(engine, price, strategy="trend_structure"):
    """One BUY signal for ADAUSDT; True when it became a trade idea (each idea costs an AI debate)."""
    ideas = []

    async def run():
        engine.bus.subscribe(TradeIntent, _into(ideas))
        await engine.strategy_bot._evaluate_signal(Signal(strategy_id=strategy, symbol="ADAUSDT", direction="BUY",
                                                          confidence=0.7, indicators={"price": price, "atr": 0.01}))
    engine.strategy_bot.last_signal_time.clear()                                   # skip the general 5 s pause
    asyncio.run(run())
    return bool(ideas)


def test_changing_prices_do_not_make_the_ai_debate_the_same_coin_all_the_time(engine, monkeypatch):
    """The same idea used to come back when the price changed, about every two minutes. The price now changes every round."""
    from cryptoscope.orchestrator.bots import strategy_bot
    now = [1_000_000.0]
    monkeypatch.setattr(strategy_bot.time, "time", lambda: now[0])
    proposed = []
    for i in range(17):                                                            # four minutes of 15 s rounds
        proposed.append(_propose(engine, 1.0 + i / 1000))
        now[0] += 15
    assert [i for i, yes in enumerate(proposed) if yes] == [0, 8, 16]


def test_another_strategy_keeps_its_own_idea(engine):
    assert _propose(engine, 1.0) and not _propose(engine, 1.001)
    assert _propose(engine, 1.001, strategy="lab:breakout")                        # it looks at each closed candle only once


def _into(box):
    async def listener(event):
        box.append(event)
    return listener


@pytest.mark.parametrize("price, reason", [(0.985, "STOP_LOSS"), (1.03, "TAKE_PROFIT"), (1.001, None)])
def test_a_held_coin_is_sold_even_while_the_ai_debates_it(engine, price, reason):
    _hold(engine)
    engine.live_prices.fetch.prices["ADAUSDT"] = price
    closed, updates = [], []

    async def run():
        engine.bus.subscribe(PositionClosed, _into(closed))
        engine.bus.subscribe(MarketUpdate, _into(updates))
        engine.data_bot._working["ADAUSDT"] = None                                 # the round skips a coin under debate
        engine.execution_bot._running = True
        await engine.check_exits()
    asyncio.run(run())
    assert [c.exit_reason for c in closed] == ([reason] if reason else [])
    assert ("ADAUSDT" in engine.execution_bot.active_positions) == (reason is None)
    assert updates == []                                                           # no extra work for the other bots


def test_the_time_limit_is_checked_too(engine):
    _hold(engine, expires_at=time.time() - 1)

    async def run():
        engine.execution_bot._running = True
        await engine.check_exits()
    asyncio.run(run())
    assert engine.execution_bot.active_positions == {}


def test_two_checks_at_once_sell_only_once(engine):
    _hold(engine)
    engine.live_prices.fetch.prices["ADAUSDT"] = 0.98
    closed = []

    async def run():
        engine.bus.subscribe(PositionClosed, _into(closed))
        engine.execution_bot._running = True
        low = MarketUpdate(symbol="ADAUSDT", price=0.98)
        await asyncio.gather(engine.check_exits(), engine.execution_bot.on_event(low), engine.check_exits(),
                             engine.execution_bot.on_event(low))
    asyncio.run(run())
    assert len(closed) == 1


def test_without_a_price_nothing_is_sold_and_the_watch_goes_on(engine):
    _hold(engine)
    engine.EXIT_CHECK_S = 0.05
    engine.live_prices.fetch.fail = OSError("no network")

    async def run():
        engine.execution_bot._running = engine._running = True
        watch = asyncio.ensure_future(engine._watch_exits())
        await asyncio.sleep(0.4)
        still_there = "ADAUSDT" in engine.execution_bot.active_positions
        engine.live_prices.fetch.fail = None
        engine.live_prices.fetch.prices["ADAUSDT"] = 0.98
        for _ in range(60):
            await asyncio.sleep(0.05)
            if not engine.execution_bot.active_positions:
                break
        engine._running = False
        watch.cancel()
        return still_there
    assert asyncio.run(run())
    assert engine.execution_bot.active_positions == {}


def test_nothing_is_asked_while_no_trade_is_open(engine):
    asyncio.run(engine.check_exits())
    assert engine.live_prices.fetch.asked == []


# ----------------------------------------------------------------------------------------- the last check before buying
def _intent(**kw):
    return TradeIntent(**{**dict(symbol="ADAUSDT", direction="BUY", entry_price=1.0, stop_loss=0.99, take_profit=1.01), **kw})


@pytest.mark.parametrize("price, skipped", [
    (1.0, False), (1.0029, False), (0.9971, False),                                # up to 30 % of the 1 % stop distance
    (1.0031, True), (0.9969, True), (0.98, True), (float("nan"), True)])
def test_a_buy_is_skipped_once_the_price_has_left_the_idea(tmp_path, price, skipped):
    bot = ExecutionBot(EventBus(), mode="PAPER", db_path=str(tmp_path / "ex.db"))
    bot.live_prices = LivePrices(fetch=Binance(ADAUSDT=price))
    it = _intent()
    bot.cached_intents[it.intent_id] = it
    asyncio.run(bot._execute_approved_trade(RiskDecision(intent_id=it.intent_id, symbol="ADAUSDT", decision="APPROVED",
                                                         approved_quantity=10.0)))
    assert ("ADAUSDT" not in bot.active_positions) == skipped
    assert bot.price_moved_skips == int(skipped) and not bot.halt_state.snapshot()["halted"]


def test_no_current_price_means_no_buy(tmp_path):
    bot = ExecutionBot(EventBus(), mode="PAPER", db_path=str(tmp_path / "ex.db"))
    bot.live_prices = LivePrices(fetch=Binance())
    assert bot.price_moved_reason(_intent()).startswith("NO_CURRENT_PRICE")
    bot.live_prices = LivePrices(fetch=Binance(ADAUSDT=1.004))
    why = bot.price_moved_reason(_intent())
    assert why.startswith("PRICE_MOVED") and "0.40%" in why and "0.30%" in why


def test_the_testnet_fleet_sends_no_order_for_a_price_that_moved(tmp_path):
    from tests.test_testnet_price_gap import execute, make_bot, quote
    bot = make_bot(tmp_path, quote(1.0))
    bot.live_prices = LivePrices(fetch=Binance(ADAUSDT=1.01))
    execute(bot, _intent())
    bot.binance_client.create_order.assert_not_called()
    assert bot.price_moved_skips == 1 and not bot.halt_state.snapshot()["halted"]


def test_a_paper_order_that_already_filled_in_the_book_is_kept(tmp_path):
    bot = ExecutionBot(EventBus(), mode="PAPER", db_path=str(tmp_path / "ex.db"))
    bot.live_prices = LivePrices(fetch=Binance(ADAUSDT=0.95))                      # the fall that filled the resting buy
    it = _intent()
    bot.cached_intents[it.intent_id], bot._maker_filled[it.intent_id] = it, 0.999
    asyncio.run(bot._execute_approved_trade(RiskDecision(intent_id=it.intent_id, symbol="ADAUSDT", decision="APPROVED",
                                                         approved_quantity=10.0)))
    assert bot.active_positions["ADAUSDT"]["entry_price"] == 0.999


def test_the_fleet_uses_one_price_source_everywhere(engine):
    assert engine.data_bot.live_prices is engine.live_prices is engine.execution_bot.live_prices
    assert engine.EXIT_CHECK_S == 3.0
