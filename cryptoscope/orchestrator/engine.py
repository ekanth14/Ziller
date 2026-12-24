"""OrchestratorEngine: Master coordinator orchestrating the 10 micro-bots of ZILLERS."""

import asyncio
import os
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.bots import (
    SupervisorBot,
    DataBot,
    AnalystBot,
    QuantBot,
    StrategyBot,
    DebateBot,
    RiskBot,
    ExecutionBot,
    JournalBot,
    NotifierBot,
    LabSignalBot,
)
from cryptoscope.orchestrator.bots.command_bot import CommandBot
from cryptoscope.orchestrator.events import MarketUpdate
from cryptoscope.market_data.live_prices import LivePrices
from cryptoscope.telegram.gateway import TelegramGateway
from cryptoscope.execution.protections import ProtectionManager
from cryptoscope.security.config import validate_startup

logger = logging.getLogger("cryptoscope.orchestrator.engine")


class OrchestratorEngine:
    """Institutional coordinator orchestrating the 10 micro-bots over the EventBus."""

    EXIT_CHECK_S = 3.0          # how often the price of every held coin is checked against its stop, target and time limit
    SAME_IDEA_S = 120.0         # a strategy may propose the same coin again after this long

    def __init__(
        self,
        mode: str = "PAPER",  # 'OBSERVE', 'PAPER', 'TESTNET', 'LIVE'
        work_dir: Optional[str] = None,
        symbols: Optional[List[str]] = None,
        telegram_token: Optional[str] = None,
        telegram_owner_chat_id: Optional[int | str] = None,
    ):
        self.mode = mode.upper()
        self.work_dir = Path(work_dir or "work/runtime")
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.symbols = symbols or ["BTCUSDT", "ETHUSDT", "SOLUSDT"]

        self.bus = EventBus()
        self.supervisor = SupervisorBot(self.bus)

        # Micro-bots
        # Every 15 s: closed 15m bars for signals, and the current price of all coins from one request
        self.live_prices = LivePrices()
        self.data_bot = DataBot(self.bus, symbols=self.symbols, poll_interval=15.0, live=True, live_prices=self.live_prices)
        self.analyst_bot = AnalystBot(self.bus)
        self.quant_bot = QuantBot(self.bus)
        # Strategies promoted by the Strategy Lab gate (per symbol + interval) become live signals here.
        self.lab_signal_bot = LabSignalBot(self.bus, interval=self.data_bot.interval)
        # The same idea comes back when its price changed. That was about every two minutes while prices were that old; with
        # current prices it would be every round, and one rising coin would keep the AI busy.
        self.strategy_bot = StrategyBot(self.bus, same_idea_sec=self.SAME_IDEA_S)
        self.debate_bot = DebateBot(self.bus)
        self.risk_bot = RiskBot(
            self.bus,
            # paper account size (python -m cryptoscope.execution.paper_capital --inr 3000); 10,000 USDT by default
            initial_nav=__import__("cryptoscope.execution.paper_capital", fromlist=["capital_usdt"]).capital_usdt(),
            # per-order / per-coin limits (fractions of NAV); defaults 5 % / 15 %. Raising them is the operator's call.
            max_order_pct=__import__("cryptoscope.execution.paper_capital", fromlist=["limit"]).limit("max_order_pct", 0.05),
            max_per_coin_pct=__import__("cryptoscope.execution.paper_capital", fromlist=["limit"]).limit("max_per_coin_pct", 0.15),
            account_since=__import__("cryptoscope.execution.paper_capital", fromlist=["account_start"]).account_start(),
            # per-strategy controllers, editable live from the Bots page (Hummingbot V2 idea)
            controllers=__import__("cryptoscope.execution.controllers", fromlist=["Controllers"]).Controllers(
                self.work_dir / "controllers.json"),
            max_daily_loss_pct=0.03,
            max_drawdown_pct=0.10,
            # Breaker state survives restarts for exchange-connected modes only
            state_path=str(self.work_dir / "risk_state.json") if self.mode in {"TESTNET", "LIVE"} else None,
            protections=ProtectionManager(state_path=str(self.work_dir / "protections.json")),
            market_filters=__import__("cryptoscope.quant.market_filters", fromlist=["default_filters"]).default_filters(),
            # what the learning agent learned from past decisions (veto / shrink only); ZILLERS_LESSONS=0 turns it off
            lessons=None if os.environ.get("ZILLERS_LESSONS", "1") == "0" else
            __import__("cryptoscope.learning.guard", fromlist=["LessonGuard"]).LessonGuard(self.work_dir / "lessons.json"),
        )
        # The debate bot runs the risk bot's deterministic pre-checks (already held, max positions, loss breakers,
        # protections, market filters, fees) BEFORE the slow LLM debate. It was created first and never got the risk bot,
        # so every intent was debated (~8 s of CPU LLM each) and only then vetoed.
        self.debate_bot.risk_bot = self.risk_bot
        # TESTNET (test money): ACTIVE lessons halve the size instead of vetoing, so the fleet trades and the lessons
        # are tested against real fills. Operator's choice of 6 Dec; ZILLERS_TESTNET_LESSON_SHRINK=0 restores the veto.
        self.risk_bot.lessons_shrink_only = (self.mode == "TESTNET"
                                             and os.environ.get("ZILLERS_TESTNET_LESSON_SHRINK", "1") != "0")
        if self.risk_bot.lessons_shrink_only:
            logger.warning("TESTNET: ACTIVE lessons shrink entries x0.5 instead of vetoing them")
        # Paper test mode (python -m cryptoscope.execution.paper_capital --test-mode on): PAPER only, lifts entry caps
        # and filters (incl. loss breakers and debate vetoes) so strategies can be tested; each trade's stop, the kill
        # switch and the LIVE lock stay. See paper_test_mode.py.
        from cryptoscope.execution import paper_capital as _pc, paper_test_mode as _ptm
        self.paper_test_mode = _ptm.applies(self.mode, _pc.is_test_mode())
        if self.paper_test_mode:
            logger.warning("PAPER TEST MODE: %s", "; ".join(_ptm.relax(self.risk_bot, self.debate_bot, len(self.symbols))))
        # Fund-size profile (execution/fund_profile.py): fit positions, order size, liquidity and costs to the NAV.
        # ZILLERS_FUND_PROFILE=report shows it without applying it; =off leaves RiskBot exactly as before.
        if os.environ.get("ZILLERS_FUND_PROFILE", "apply").lower() not in ("off", "0"):
            try:
                from cryptoscope.execution.fund_profile import FundGate, apply_start
                gate = FundGate(self.work_dir / "fund_market.json")
                self.risk_bot.fund_gate = gate
                self.risk_bot.fund_test_mode = bool(self.paper_test_mode)
                self.risk_bot.fund_coins = list(self.symbols)
                if gate.mode == "apply":
                    prof = gate.profile(self.risk_bot.current_nav, True, self.symbols)
                    changes = apply_start(self.risk_bot, prof, bool(self.paper_test_mode))
                    logger.warning("FUND PROFILE %s ($%.0f): %s", prof["tier"], prof["nav"],
                                   "; ".join(changes + prof["notes"]) or "no change")
            except Exception as exc:          # the profile is an add-on: never stop the fleet over it
                logger.warning("fund profile unavailable: %s", exc)
        # After the fund profile, which sets its own number of trades (paper_capital --position-limit off; never LIVE).
        if _pc.no_position_limit(self.mode):
            self.risk_bot.lift_position_limit()
            logger.warning("NO POSITION LIMIT: any number of trades, up to the account's own $%.2f", self.risk_bot.current_nav)
        self.execution_bot = ExecutionBot(
            self.bus,
            mode=self.mode,
            db_path=str(self.work_dir / "orchestrator_execution.db"),
            fill_realism=True,     # bid/ask fills, gap-aware stops, spread guard (QuantConnect LEAN fill models)
        )
        self.execution_bot.live_prices = self.live_prices       # the last look at the price before a buy
        # same controllers as RiskBot: per-strategy scale-out switch set by the learning agent (learning/adapt.py)
        self.execution_bot.controllers = self.risk_bot.controllers
        # an approved order that still rests in the book keeps its place in RiskBot's limits
        self.risk_bot.entry_working = self.execution_bot.entry_is_working
        if self.mode == "TESTNET":
            self.risk_bot.venue_gap = self.execution_bot.testnet_gap_reason
        self.journal_bot = JournalBot(
            self.bus,
            db_path=str(self.work_dir / "trading_journal.db")
        )
        from cryptoscope.fx.rate_service import FxRateService
        self.notifier_bot = NotifierBot(
            self.bus,
            rate_limit_per_minute=30,
            mode=self.mode,
            fx_service=FxRateService(),
        )

        # Operator commands from the dashboard (admin + password): manual trades, close, edit, pause, coins
        from cryptoscope.orchestrator.commands import CommandQueue
        self.command_bot = CommandBot(self.bus, data_bot=self.data_bot, strategy_bot=self.strategy_bot,
                                      execution_bot=self.execution_bot, risk_bot=self.risk_bot,
                                      queue=CommandQueue(self.work_dir / "fleet_commands.db"),
                                      control_file=self.work_dir / "fleet_control.json")
        # Every bot's health goes to work/runtime/fleet_health.json (every 5 s) for the dashboard's LIVE page.
        self.command_bot.health_source = self.supervisor.get_system_health
        # Spot, one position per coin: a coin already held (or kept only to manage its exit) gets no new proposal,
        # so no debate is spent on an order the risk bot must refuse.
        self.strategy_bot.entry_block = self.entry_block

        # Register bots with supervisor watchdog
        for bot in [
            self.data_bot,
            self.analyst_bot,
            self.quant_bot,
            self.lab_signal_bot,
            self.strategy_bot,
            self.debate_bot,
            self.risk_bot,
            self.execution_bot,
            self.journal_bot,
            self.notifier_bot,
            self.command_bot,
        ]:
            self.supervisor.register_bot(bot)

        # Optional Telegram Gateway
        self.telegram = TelegramGateway(
            token=telegram_token,
            owner_chat_id=telegram_owner_chat_id,
            supervisor=self.supervisor,
            strategy_bot=self.strategy_bot,
            risk_bot=self.risk_bot,
            execution_bot=self.execution_bot,
            journal_bot=self.journal_bot,
            notifier_bot=self.notifier_bot
        )
        # Link notifier callback to telegram gateway if configured
        if self.telegram.token and self.telegram.owner_chat_id:
            self.notifier_bot.dispatch_callback = self.telegram.send_alert

        self._running = False
        self._exit_watch: Optional[asyncio.Task] = None

    async def start(self) -> None:
        """Launch the entire autonomous fleet."""
        if self._running:
            return
        validate_startup(self.mode)
        logger.info("[OrchestratorEngine] Starting autonomous fleet in %s mode...", self.mode)
        self._running = True
        # Positions restored from disk count toward the risk bot's open-position and per-coin limits.
        self.risk_bot.seed_open_positions(self.execution_bot.active_positions)
        self.watch_held_positions()

        # Start supervisor first
        await self.supervisor.start()

        # Start all registered bots. The journal and the notifier listen first: as it starts, the execution bot books
        # stops that filled while the fleet was off, and a bot ignores every event until it runs. (Starting a running
        # bot again does nothing.)
        for bot in [self.journal_bot, self.notifier_bot, *self.supervisor.bots.values()]:
            await bot.start()
        self._exit_watch = asyncio.create_task(self._watch_exits(), name="exit-watch")

        # Build telegram if token provided
        app = self.telegram.build_application()
        if app:
            try:
                await app.initialize()
                await app.start()
                logger.info("[OrchestratorEngine] Telegram Gateway active for owner %s", self.telegram.owner_chat_id)
            except Exception as exc:
                # alerts still go out once the network is back (send_alert retries; the notifier re-sends spooled ones)
                logger.warning("[OrchestratorEngine] Telegram could not connect: %s. Offline spool enabled.",
                               self.telegram.describe_error(exc))

        logger.info("[OrchestratorEngine] Autonomous fleet online (%d bots active).", len(self.supervisor.bots))
        await self.notifier_bot.announce(
            f"🤖 <b>Autotrader fleet online</b>\nMode: <b>{self.mode}</b> · Symbols: {', '.join(self.symbols)}\n"
            "You will get a message for every fill, every closed position and every halt.")

    async def _watch_exits(self) -> None:
        while self._running:
            began = time.monotonic()
            try:
                await self.check_exits()
            except Exception as exc:                  # the 15 s round still checks the same exits
                logger.warning("[OrchestratorEngine] Exit check failed: %s", exc)
            await asyncio.sleep(max(0.05, self.EXIT_CHECK_S - (time.monotonic() - began)))

    async def check_exits(self) -> None:
        """Give the execution bot, and only that bot, the current price of every held coin. A stop, target or time limit
        then waits neither for the 15 s round nor for an AI debate on that coin. Same selling rules, no work for the rest."""
        held = list(self.execution_bot.active_positions)
        if not held:
            return
        prices = await asyncio.to_thread(self.live_prices.refresh, held)
        for sym, price in prices.items():
            await self.execution_bot._safe_on_event(MarketUpdate(symbol=sym, price=price, source="exit_check"))
        if len(prices) == len(held):
            self.execution_bot.last_exit_check = time.time()

    def watch_held_positions(self) -> list:
        """Keep every coin this fleet holds on the data bot's list, so its stop, target and time limit are enforced.

        A restart (or the autopilot) starts the fleet with a fresh coin list. Positions restored from disk on coins
        outside that list used to get no price updates at all: their exits never fired (positions sat days past a
        0.8 % stop). Such coins are watched exit-only: no new entries, and the command bot drops them once flat."""
        added = []
        for sym in list(self.execution_bot.active_positions):
            if sym not in self.data_bot.symbols:
                self.data_bot.symbols.append(sym)
                self.data_bot.exit_only.add(sym)
                added.append(sym)
        if added:
            logger.warning("[OrchestratorEngine] Watching %d held coin(s) outside the coin list, exits only: %s",
                           len(added), ", ".join(added))
        return added

    def entry_block(self, symbol: str) -> Optional[str]:
        """Why a new long in `symbol` would be pointless now (None = allowed)."""
        if symbol in self.data_bot.exit_only:
            return "exit only (dropped from the coin list while held)"
        if symbol in self.execution_bot.active_positions:
            return "already held (one position per coin)"
        if self.debate_bot.is_busy:              # it would be refused as DEBATE_BUSY; the next price check proposes it again
            return "the AI is debating another coin"
        return None

    async def stop(self) -> None:
        """Clean shutdown of all bots, bus, and gateways."""
        if not self._running:
            return
        logger.info("[OrchestratorEngine] Stopping autonomous fleet...")
        self._running = False
        if self._exit_watch:
            self._exit_watch.cancel()

        if self.telegram.app:
            try:
                await self.telegram.app.stop()
                await self.telegram.app.shutdown()
            except Exception:
                pass

        for bot in list(self.supervisor.bots.values()):
            await bot.stop()

        await self.supervisor.stop()
        await self.bus.stop()
        logger.info("[OrchestratorEngine] Shutdown complete.")

    def health(self) -> Dict[str, Any]:
        """Aggregate health status across the entire fleet."""
        return {
            "mode": self.mode,
            "running": self._running,
            "supervisor": self.supervisor.health_report(),
            "positions": self.execution_bot.active_positions if self.execution_bot else {},
            "metrics": self.journal_bot.get_performance_metrics(window_days=1) if self.journal_bot else {}
        }
