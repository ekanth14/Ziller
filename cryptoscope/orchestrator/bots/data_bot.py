"""DataBot: Ingests market feeds and dispatches normalized MarketUpdate events."""

import asyncio
import logging
import time
from typing import Any, Dict, List, Optional, Set

from cryptoscope.orchestrator.base_bot import BaseBot
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import BaseEvent, MarketUpdate
from cryptoscope.market_data.candle_store import CandleStore

logger = logging.getLogger("cryptoscope.orchestrator.data_bot")


class DataBot(BaseBot):
    """Responsible for feeding continuous, truthful market data into the event bus.

    Supports live polling from CandleStore / exchange feeds and manual candle replay for testing.
    """

    READERS = 8         # coins read at the same time
    SLOW_S = 1.0        # seconds the bots may work on one coin's update before the round goes on without them

    def __init__(
        self,
        bus: EventBus,
        symbols: Optional[List[str]] = None,
        poll_interval: float = 1.0,
        candle_store: Optional[CandleStore] = None,
        name: str = "data_bot",
        live: bool = False,
        interval: str = "15m",
    ):
        super().__init__(name, bus)
        self.symbols = ["BTCUSDT", "ETHUSDT", "SOLUSDT"] if symbols is None else list(symbols)
        self.poll_interval = poll_interval
        self.candle_store = candle_store or CandleStore()
        self.live = live
        self.interval = interval
        # 250 closed bars (~2.6 days of 15m): enough for 200-bar Lab strategies, 24h returns and VPIN history.
        self.history_bars = 250
        # symbol -> last emitted MarketUpdate
        self.latest_updates: Dict[str, MarketUpdate] = {}
        # Held coins outside the coin list: watched only so their exits fire (engine.watch_held_positions).
        self.exit_only: Set[str] = set()
        # symbol -> its last update, while the bots are still working on it (an AI debate takes 8-30 s)
        self._working: Dict[str, asyncio.Task] = {}

    async def on_event(self, event: BaseEvent) -> None:
        """DataBot produces market updates; no inbound trade events to consume."""
        pass

    async def run(self) -> None:
        """Check every coin once per `poll_interval` seconds."""
        while self._running:
            began = time.monotonic()
            self._last_heartbeat = time.time()
            await self._round()
            await asyncio.sleep(max(min(1.0, self.poll_interval), self.poll_interval - (time.monotonic() - began)))

    async def stop(self) -> None:
        await super().stop()
        for task in list(self._working.values()):
            task.cancel()

    async def _round(self) -> None:
        """One price check of every coin: read READERS coins at a time, hand them to the bots one by one."""
        readers = asyncio.Semaphore(self.READERS)

        async def read(sym: str):
            async with readers:
                try:
                    return sym, await asyncio.to_thread(self._read, sym)
                except Exception as exc:
                    logger.warning("[%s] Failed to fetch data for %s: %s", self.name, sym, exc)
                    return sym, None

        reads = [asyncio.create_task(read(sym)) for sym in list(self.symbols) if sym not in self._working]
        try:
            for ready in asyncio.as_completed(reads):
                sym, update = await ready
                if update is not None:
                    self.latest_updates[sym] = update
                    await self._hand_over(sym, update)
        finally:
            for task in reads:
                task.cancel()

    async def _hand_over(self, sym: str, update: MarketUpdate) -> None:
        """Give the update to the bots, but do not let one coin's AI debate hold up the exits of the others: after
        SLOW_S the round goes on, and this coin gets its next update once the bots are done with this one."""
        task = asyncio.create_task(self.emit(update))
        try:
            done, _ = await asyncio.wait({task}, timeout=self.SLOW_S)
        except asyncio.CancelledError:
            task.cancel()
            raise
        if not done:
            self._working[sym] = task
            task.add_done_callback(lambda _: self._working.pop(sym, None))

    def _read(self, sym: str) -> Optional[MarketUpdate]:
        live_price = None
        if self.live:
            candles, live_price = self._fetch_live(sym)
        else:
            candles = self.candle_store.load_candles(sym, "15m", limit=50) or self.candle_store.load_candles(sym, "5m", limit=50)
        if not candles:
            return None
        latest = candles[-1]
        price = float(live_price if live_price else latest["close"])
        spread = 0.0002  # ~2 bps typical
        return MarketUpdate(
            symbol=sym,
            price=price,
            bid=round(price * (1.0 - spread / 2), 4),
            ask=round(price * (1.0 + spread / 2), 4),
            high_24h=float(latest["high"]),
            low_24h=float(latest["low"]),
            volume_24h=float(latest.get("volume", 0.0)),
            spread_pct=spread * 100,
            candles=candles,
            source="binance_live" if self.live else "candle_store"
        )

    def _fetch_live(self, sym: str):
        """Closed klines for signals plus the latest 1-minute close as the live price.

        Goes through CandleStore.get_fresh_candles (public market data, cached in SQLite), so this
        bot never imports an exchange client; only ExecutionBot does.
        """
        candles = self.candle_store.get_fresh_candles(sym, self.interval, limit=self.history_bars, max_age_multiplier=1.0)
        minute = self.candle_store.get_fresh_candles(sym, "1m", limit=3, max_age_multiplier=1.0)
        price = float(minute[-1]["close"]) if minute else None
        return candles, price

    async def feed_candle(self, symbol: str, candle: Dict[str, Any], history: Optional[List[Dict[str, Any]]] = None) -> MarketUpdate:
        """Manual injection method for historical backtesting and unit test replays."""
        price = float(candle["close"])
        high = float(candle.get("high", price))
        low = float(candle.get("low", price))
        vol = float(candle.get("volume", 0.0))
        candles = (history or []) + [candle]

        mu = MarketUpdate(
            symbol=symbol,
            price=price,
            bid=round(price * 0.9999, 4),
            ask=round(price * 1.0001, 4),
            high_24h=high,
            low_24h=low,
            volume_24h=vol,
            spread_pct=0.02,
            candles=candles,
            source="replay"
        )
        self.latest_updates[symbol] = mu
        self.events_processed += 1
        await self.emit(mu)
        return mu

    def get_health_details(self) -> Dict[str, Any]:
        return {
            "symbols": self.symbols,
            "exit_only": sorted(self.exit_only),
            "working_on": sorted(self._working),
            "latest_prices": {s: u.price for s, u in self.latest_updates.items()}
        }
