"""As many coins as can pay their costs (operator, 2026-12-23): up to 100 instead of 25, with a saved minimum volume.

A wide list must not slow the fleet down. Coins used to be read one after another, and one AI debate (8-29 s) held up the
price check of every other coin: the longest gap that evening was 102 s, and a profit target waits as long as that."""
import asyncio
import json
import threading
import time

import pytest

from cryptoscope.desk import fleet_coins as fc
from cryptoscope.execution.controllers import Controllers
from cryptoscope.orchestrator.bots.data_bot import DataBot
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import MarketUpdate
from tests.test_scanner_autopilot import _Fleet, _klines, _ticker


# ------------------------------------------------------------------------------------------------------- the coin list
def test_the_fleet_takes_up_to_100_coins(monkeypatch):
    monkeypatch.delenv("ZILLERS_MAX_FLEET_SYMBOLS", raising=False)
    coins = [f"C{i}USDT" for i in range(130)]
    assert fc.max_fleet_symbols() == 100 and len(fc.merge([], coins, 100)) == 100
    monkeypatch.setenv("ZILLERS_MAX_FLEET_SYMBOLS", "12")
    assert len(fc.merge([], coins, 100)) == 12


def test_minimum_volume_is_saved_and_survives_a_change_on_the_live_page(tmp_path):
    path = tmp_path / "coins.json"
    assert fc.load(path)["min_volume"] == 10_000_000                       # unchanged unless the operator asks
    fc.set_min_volume(1_000_000, "owner", path=path)
    fc.save(["XRPUSDT"], 100, "owner", path=path)                          # the page sends only coins and picks
    doc = fc.load(path)
    assert doc["min_volume"] == 1_000_000 and doc["pinned"] == ["XRPUSDT"] and doc["scanner_picks"] == 100
    for bad in (999_999, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            fc.set_min_volume(bad, "owner", path=path)
    path.write_text(json.dumps({"min_volume": 5}))                         # a hand-edited file cannot go below the floor
    assert fc.load(path)["min_volume"] == 10_000_000


def test_the_autopilot_scans_with_the_saved_minimum_volume(tmp_path, monkeypatch):
    from cryptoscope.desk.scanner import Autopilot, MarketScanner
    monkeypatch.setattr(fc, "PATH", tmp_path / "coins.json")
    volumes = {"BIGUSDT": 50e6, "MIDUSDT": 2e6, "TINYUSDT": 2e5}
    scanner = MarketScanner(book_fetcher=None, tickers_fetcher=lambda: [_ticker(s, vol=v) for s, v in volumes.items()],
                            live_symbols=lambda: set(volumes),
                            klines_fetcher=lambda s, i, n: _klines(0.008, n=n, vol=0.03 if i == "1d" else 0.004, seed=len(s)))
    fleet = _Fleet()
    pilot = Autopilot(scanner, fleet, lambda: 0)
    pilot._cycle("admin")
    assert fleet.symbols == ["BIGUSDT"]
    fc.set_min_volume(1_000_000, "owner")
    pilot._cycle("admin")
    assert sorted(fleet.symbols) == ["BIGUSDT", "MIDUSDT"]                 # below the minimum stays out


def test_one_strategy_may_hold_every_coin_of_the_list(tmp_path):
    c = Controllers(tmp_path / "c.json", tmp_path / "regime.json")
    c.update("trend_structure", {"max_positions": 100}, by="owner")
    held = {"trend_structure": {f"C{i}USDT": 1.0 for i in range(99)}}
    assert c.check("trend_structure", "NEWUSDT", 5.0, 10_000.0, held) == (None, 5.0)
    held["trend_structure"]["C99USDT"] = 1.0
    assert "CONTROLLER_MAX_POSITIONS" in c.check("trend_structure", "NEWUSDT", 5.0, 10_000.0, held)[0]
    with pytest.raises(ValueError):
        c.update("trend_structure", {"max_positions": 101}, by="owner")


def test_a_coin_with_an_unusual_name_does_not_stop_start_all(tmp_path, monkeypatch):
    """23 Dec 21:40: Binance lists two coins with Chinese names. The lower minimum volume let one in and the fleet refused
    the whole list ("Provide valid USDT symbols"). The scanner's list has to pass the real FleetManager."""
    from unittest.mock import MagicMock
    from cryptoscope.desk import fleet as fleet_module
    from cryptoscope.desk.scanner import Autopilot, MarketScanner
    monkeypatch.setattr(fc, "PATH", tmp_path / "coins.json")
    started = []

    def popen(args, **_):
        started.append(args[args.index("--symbols") + 1:])
        return MagicMock(pid=1, poll=lambda: None)
    monkeypatch.setattr(fleet_module.subprocess, "Popen", popen)
    coins = ["ADAUSDT", "\u725b\u6765USDT", "1000SATSUSDT", "SUSDT"]
    prices = {s: {"last": 10.0, "bid": 10.0, "ask": 10.0} for s in coins}
    scanner = MarketScanner(book_fetcher=None, tickers_fetcher=lambda: [_ticker(s) for s in coins],
                            live_symbols=lambda: set(coins), testnet_symbols=lambda: set(coins), testnet_quotes=lambda: prices,
                            klines_fetcher=lambda s, i, n: _klines(0.008, n=n, vol=0.03 if i == "1d" else 0.004, seed=len(s)))
    pilot = Autopilot(scanner, fleet_module.FleetManager(tmp_path), lambda: 0)
    pilot.mode = "TESTNET"
    pilot._cycle("admin")
    assert [sorted(s) for s in started] == [["1000SATSUSDT", "ADAUSDT", "SUSDT"]]
    row = next(r for r in scanner.scan("TESTNET")["all"] if r["symbol"] == "\u725b\u6765USDT")
    assert row["excluded"] == "unsupported_name"                           # the Scanner page says why


def test_the_fleet_names_the_coin_it_cannot_trade(tmp_path):
    from cryptoscope.desk.fleet import FleetManager
    with pytest.raises(ValueError, match="BTC/USDT"):
        FleetManager(tmp_path).start("PAPER", ["ADAUSDT", "BTC/USDT"], "admin")


# --------------------------------------------------------------------------------------- prices while the AI is thinking
class _Store:
    """Candles that take `delay` seconds to read, counting how many are read at the same time."""

    def __init__(self, delay=0.0, broken=()):
        self.delay, self.broken, self.now, self.most, self.lock = delay, broken, 0, 0, threading.Lock()

    def get_fresh_candles(self, sym, interval, limit=0, max_age_multiplier=1.0):
        if sym in self.broken:
            raise OSError("no answer")
        with self.lock:
            self.now += 1
            self.most = max(self.most, self.now)
        time.sleep(self.delay)
        with self.lock:
            self.now -= 1
        return [{"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0}]


def _bot(symbols, store, poll=0.05):
    return DataBot(EventBus(), symbols=symbols, poll_interval=poll, candle_store=store, live=True)


def test_an_ai_debate_on_one_coin_does_not_hold_up_the_others():
    seen, open_now, overlaps = [], set(), []

    async def listener(update: MarketUpdate):
        overlaps.append(update.symbol in open_now)
        open_now.add(update.symbol)
        seen.append(update.symbol)
        try:
            if update.symbol == "SLOWUSDT":
                await asyncio.sleep(30)                                    # the debate
        finally:
            open_now.discard(update.symbol)

    async def run():
        bot = _bot(["SLOWUSDT", "AUSDT", "BUSDT"], _Store())
        bot.SLOW_S = 0.05
        bot.bus.subscribe(MarketUpdate, listener)
        await bot.start()
        await asyncio.sleep(1.0)
        waiting = bot.get_health_details()["working_on"]
        await bot.stop()
        for _ in range(5):
            await asyncio.sleep(0)
        return waiting, set(open_now)                                      # before asyncio.run ends leftover tasks itself
    waiting, still_open = asyncio.run(run())
    assert waiting == ["SLOWUSDT"]
    assert seen.count("AUSDT") >= 3 and seen.count("BUSDT") >= 3
    assert seen.count("SLOWUSDT") == 1 and not any(overlaps)               # never two updates of one coin at once
    assert not still_open                                                  # stopping the bot ends the debate too


def test_coins_are_read_eight_at_a_time_and_one_that_fails_is_skipped():
    seen = []

    async def listener(update: MarketUpdate):
        seen.append(update.symbol)

    async def run(store, coins):
        bot = _bot(coins, store)
        bot.bus.subscribe(MarketUpdate, listener)
        bot._running = True
        began = time.perf_counter()
        await bot._round()
        return time.perf_counter() - began
    coins = [f"C{i}USDT" for i in range(40)]
    store = _Store(delay=0.02, broken={"C7USDT"})
    took = asyncio.run(run(store, coins))
    assert sorted(seen) == sorted(c for c in coins if c != "C7USDT")
    assert 2 <= store.most <= 8 and took < 40 * 2 * 0.02                   # one after another would need 1.6 s


def test_no_new_idea_is_proposed_while_the_ai_is_debating(tmp_path, monkeypatch):
    """It would be refused as DEBATE_BUSY and journaled as a rejection; unproposed, it comes back 15 s later."""
    monkeypatch.chdir(tmp_path)
    from cryptoscope.orchestrator.engine import OrchestratorEngine
    engine = OrchestratorEngine(mode="PAPER", work_dir=str(tmp_path / "runtime"), symbols=["ADAUSDT", "XRPUSDT"])

    async def run():
        assert engine.entry_block("XRPUSDT") is None
        async with engine.debate_bot._busy:
            assert "debating" in engine.entry_block("XRPUSDT")
        assert engine.entry_block("XRPUSDT") is None
    asyncio.run(run())
