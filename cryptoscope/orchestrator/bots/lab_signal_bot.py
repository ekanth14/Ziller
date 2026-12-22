"""LabSignalBot: turns Strategy Lab strategies that PASSED the promotion gate into live fleet signals.

The Lab (desk/strategy_lab.py) backtests every candidate strategy and promotes one only if it clears
>= 100 out-of-sample trades, Deflated Sharpe p < 0.05, PBO < 0.3 and positive expectancy after fees.
Promotions are recorded per (symbol, interval) in work/runtime/promoted_strategies.json.

This bot reads that file (re-reading when it changes) and, for each fleet symbol, runs only the
strategies promoted for that exact symbol AND the fleet's candle interval: a strategy validated on BTC
daily bars says nothing about ADA on 15m bars. When a promoted strategy's position flips from flat to
long on the latest closed bar, it emits a BUY Signal. Everything downstream still applies: StrategyBot
bracket, debate, THX-02/Laya meta-label, RiskBot gates and sizing, ExecutionBot. Spot only, long only.

With nothing promoted (today's state), the bot stays idle and says so in its health report.

Short-term strategies promoted on faster bars than the fleet's (1m / 5m scalpers, searched daily by the learning
agent) are evaluated by this bot's own loop: after each such bar closes it fetches the last 300 closed bars from
Binance and emits the same kind of BUY Signal (timeframe = that interval). They still pass every downstream gate.
Strategies promoted on slower bars (30m / 1h / 4h / 1d, found by the interval scout, desk/interval_scout.py) are
evaluated the same way, once per closed bar of their own interval.
"""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from cryptoscope.orchestrator.base_bot import BaseBot
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import BaseEvent, MarketUpdate, Signal

logger = logging.getLogger(__name__)


class LabSignalBot(BaseBot):
    FAST = {"1m": 60, "5m": 300}
    SLOW = {"30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400}
    OWN_LOOP = {**FAST, **SLOW}                  # intervals evaluated by this bot's loop, not by MarketUpdate

    def __init__(self, bus: EventBus, name: str = "lab_signal_bot", interval: str = "15m",
                 promoted_path: Optional[Path] = None, min_bars: int = 60, fetch=None, poll_s: float = 5.0):
        super().__init__(name, bus)
        self.fetch = fetch                       # (symbol, interval, start, end) -> candles; default Binance klines
        self.poll_s = poll_s
        self._fast_checked: Dict[tuple, float] = {}
        from cryptoscope.desk.strategy_lab import PROMOTED_PATH
        self.interval = interval
        self.promoted_path = Path(promoted_path or PROMOTED_PATH)
        self.min_bars = min_bars
        self._mtime: Optional[float] = None
        self._promoted: List[Dict[str, Any]] = []
        self._last_bar: Dict[tuple, Any] = {}     # (symbol, strategy) -> open_time of the last bar evaluated
        self.signals_emitted = 0
        self.errors = 0
        self.subscribe(MarketUpdate)

    def _reload(self) -> None:
        try:
            mtime = self.promoted_path.stat().st_mtime
        except OSError:
            self._promoted, self._mtime = [], None
            return
        if mtime == self._mtime:
            return
        from cryptoscope.desk.strategy_lab import load_promoted_strategies
        self._promoted, self._mtime = load_promoted_strategies(self.promoted_path), mtime
        logger.info("[%s] %d promoted strategies loaded", self.name, len(self._promoted))

    def active_for(self, symbol: str) -> List[Dict[str, Any]]:
        self._reload()
        return [p for p in self._promoted if p.get("symbol") == symbol and p.get("interval") == self.interval]

    async def on_event(self, event: BaseEvent) -> None:
        if isinstance(event, MarketUpdate):
            await self._evaluate(event)

    async def run(self) -> None:
        while self._running:
            self._last_heartbeat = time.time()
            try:
                await self.poll_fast()
            except Exception as exc:
                self.errors += 1
                logger.warning("[%s] fast-bar poll failed: %s", self.name, exc)
            await asyncio.sleep(self.poll_s)

    async def poll_fast(self, now: Optional[float] = None) -> int:
        """Evaluate strategies promoted on 1m / 5m / 30m / 1h / 4h / 1d bars once per closed bar. Returns signals emitted."""
        self._reload()
        now = time.time() if now is None else now
        before = self.signals_emitted
        groups: Dict[tuple, List[Dict[str, Any]]] = {}
        for p in self._promoted:
            if p.get("interval") in self.OWN_LOOP and p.get("interval") != self.interval:
                groups.setdefault((p["symbol"], p["interval"]), []).append(p)
        for (sym, iv), promos in groups.items():
            step = self.OWN_LOOP[iv]
            closed_at = int(now // step) * step
            if self._fast_checked.get((sym, iv), 0) >= closed_at or now - closed_at < 2:
                continue
            self._fast_checked[(sym, iv)] = closed_at
            fetch = self.fetch
            if fetch is None:
                from cryptoscope.learning.features import klines as fetch
            candles = await asyncio.to_thread(fetch, sym, iv, closed_at - 300 * step, closed_at)
            if len(candles) >= self.min_bars:
                await self._signals(sym, iv, candles, float(candles[-1]["close"]), promos)
        return self.signals_emitted - before

    async def _evaluate(self, update: MarketUpdate) -> None:
        active = self.active_for(update.symbol)
        candles = update.candles or []
        if not active or len(candles) < self.min_bars:
            return
        await self._signals(update.symbol, self.interval, candles, update.price, active)

    async def _signals(self, symbol: str, interval: str, candles, price: float, active: List[Dict[str, Any]]) -> None:
        from cryptoscope.desk.strategy_lab import all_strategies
        strategies = all_strategies()       # built-in + discovery survivors
        bar_id = candles[-1].get("open_time", len(candles))
        for promo in active:
            key = promo["strategy"]
            if self._last_bar.get((symbol, interval, key)) == bar_id:
                continue                                  # this closed bar was already evaluated
            self._last_bar[(symbol, interval, key)] = bar_id
            try:
                pos = list(strategies[key][2](candles))
            except Exception as exc:
                self.errors += 1
                logger.warning("[%s] %s on %s failed: %s", self.name, key, symbol, exc)
                continue
            if len(pos) < 2 or not (pos[-1] > 0 and pos[-2] <= 0):
                continue                                  # only a fresh flat -> long entry is a signal
            self.signals_emitted += 1
            await self.emit(Signal(
                strategy_id=f"lab:{key}", symbol=symbol, timeframe=interval, direction="BUY",
                confidence=0.7,
                indicators={"price": price, "lab_strategy": key, "lab_interval": interval, "lab_oos_trades": promo.get("oos_trades"),
                            "lab_dsr_p": promo.get("dsr_p"), "lab_pbo": promo.get("pbo")},
                reasons=[f"Promoted Lab strategy {promo.get('label', key)} entered long "
                         f"(OOS {promo.get('oos_trades')} trades, DSR p {promo.get('dsr_p')}, PBO {promo.get('pbo')})"],
            ))

    def get_health_details(self) -> Dict[str, Any]:
        self._reload()
        mine = [p for p in self._promoted if p.get("interval") == self.interval or p.get("interval") in self.OWN_LOOP]
        return {"interval": self.interval, "fast_intervals": list(self.FAST), "slow_intervals": list(self.SLOW),
                "promoted_total": len(self._promoted),
                "promoted_for_interval": [f"{p['symbol']}:{p['strategy']}" if p.get('interval') == self.interval
                                          else f"{p['symbol']}:{p['interval']}:{p['strategy']}" for p in mine],
                "signals_emitted": self.signals_emitted, "errors": self.errors,
                "state": "active" if mine else "idle (no strategy has passed the Lab gate for this interval)"}
