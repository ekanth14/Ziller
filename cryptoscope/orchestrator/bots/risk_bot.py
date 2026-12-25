"""RiskBot: Deterministic risk controls, multi-limit gating, and fractional Kelly sizing."""

import asyncio
import json
import logging
import math
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from cryptoscope.orchestrator.base_bot import BaseBot
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import (
    BaseEvent,
    DebateResult,
    Fill,
    PositionClosed,
    RiskDecision,
    RiskPreApproved,
    SystemAlert,
    TradeIntent,
)
from cryptoscope.quant.sizing import optimal_trade_sizing

logger = logging.getLogger("cryptoscope.orchestrator.risk_bot")


NO_LIMIT = 1_000_000          # more trades than any fund can pay for


def _min_order() -> float:
    """The smallest order the exchange takes."""
    return float(os.environ.get("ZILLERS_MIN_ORDER_USDT", "5"))


def _min_order_floor() -> float:
    """The smallest order worth sending: the exchange minimum plus 2 % for rounding the quantity down."""
    return _min_order() * 1.02


class RiskBot(BaseBot):
    """Deterministic, mathematical risk guardian for all autonomous trades.

    Applies hard limits without LLM control:
    1. Debate verdict verification
    2. Daily loss limit cap
    3. Portfolio maximum drawdown cap
    4. Maximum concurrent open positions
    5. Per-coin capital exposure cap
    6. Maximum single order size
    7. Asset correlation cap
    8. Minimum 24h market liquidity
    9. Fractional Kelly position sizing with stop-distance floor
    """

    def __init__(
        self,
        bus: EventBus,
        name: str = "risk_bot",
        initial_nav: float = 10000.0,
        max_daily_loss_pct: float = 0.03,      # 3% daily loss limit
        max_drawdown_pct: float = 0.10,        # 10% max portfolio drawdown
        max_open_positions: int = 3,           # Max 3 open positions
        max_per_coin_pct: float = 0.15,        # Max 15% NAV per symbol
        max_order_pct: float = 0.05,           # Max 5% single order size
        correlation_cap: float = 0.85,         # Veto if corr > 0.85 with open pos
        min_liquidity_usd: float = 100000.0,   # Min $100k 24h volume
        kelly_fraction: float = 0.5,           # Half-Kelly sizing
        fixed_risk_fraction: float = 0.005,    # 0.5% default fixed fractional risk
        enable_kelly_sizing: bool = False,     # Gated: requires >= 300 closed trades
        state_path: Optional[str] = None,      # persist breakers/NAV across restarts when set
        protections: Any = None,               # cryptoscope.execution.protections.ProtectionManager
        max_entries_per_day: Optional[int] = None,  # new positions per UTC day; env ZILLERS_MAX_TRADES_PER_DAY
        market_filters: Optional[Dict[str, Any]] = None,  # {"btc": BtcTrendGate, "funding": FundingFilter}
        lessons: Any = None,                   # cryptoscope.learning.guard.LessonGuard (veto / shrink only)
        account_since: Optional[float] = None,  # start of the current paper account (execution/paper_capital.py)
        controllers: Any = None,               # cryptoscope.execution.controllers.Controllers (veto / shrink only)
        fund_gate: Any = None,                 # cryptoscope.execution.fund_profile.FundGate (veto / shrink only)
    ):
        super().__init__(name, bus)
        self.lessons = lessons
        # TESTNET only (set by the engine): an ACTIVE lesson halves the size (lessons.CAUTION_SIZE) instead of vetoing,
        # so the fleet still trades with test money and the lessons can be checked against real fills. PAPER and LIVE
        # keep the veto. It never enlarges a trade and never lifts any other gate.
        self.lessons_shrink_only = False
        # Positions opened before the current paper account started belong to the previous account: the execution
        # layer still manages them to their exit, but their P&L, slots and stop-outs never touch this account.
        self.account_since = account_since
        self.previous_account_symbols: Set[str] = set()
        self.controllers = controllers
        # Fund-size profile (execution/fund_profile.py): positions, order size, liquidity and cost fitted to the NAV.
        self.fund_gate = fund_gate
        self.fund_test_mode = False            # paper test mode keeps its own position count and 1/N sizing
        self.fund_coins: Optional[List[str]] = None
        self.position_strategy: Dict[str, str] = {}      # open symbol -> strategy that opened it
        self._approved_strategy: Dict[str, str] = {}
        self._approved_stop: Dict[str, float] = {}
        # Portfolio heat: the most of NAV that may be lost if every open position hits its stop at once.
        self.max_open_risk_pct = float(os.environ.get("ZILLERS_MAX_OPEN_RISK_PCT", "0.02"))
        # Edge sizing ceiling: a strategy with a proven edge (learning/adapt.py) may grow up to this share of NAV
        self.edge_max_order_pct = float(os.environ.get("ZILLERS_EDGE_MAX_ORDER_PCT", "0.33"))
        self.initial_nav = initial_nav
        self.current_nav = initial_nav
        self.peak_nav = initial_nav

        self.max_daily_loss_pct = max_daily_loss_pct
        self.max_drawdown_pct = max_drawdown_pct
        self.max_open_positions = max_open_positions
        self.position_limit_lifted = False           # set by lift_position_limit(), the operator's choice
        self.max_per_coin_pct = max_per_coin_pct
        self.max_order_pct = max_order_pct
        # Switches that paper test mode turns off (cryptoscope/execution/paper_test_mode.py); defaults keep them on.
        self.enforce_debate_verdict: bool = True     # a debate REJECT / meta-label skip vetoes the trade
        self.min_stop_fraction: float = 0.005        # stops closer than 0.5 % of the entry are vetoed
        self.correlation_cap = correlation_cap
        self.min_liquidity_usd = min_liquidity_usd
        self.kelly_fraction = kelly_fraction
        self.fixed_risk_fraction = fixed_risk_fraction
        self.enable_kelly_sizing = enable_kelly_sizing
        # Fewer, better trades: every round trip costs ~0.2% in fees, so cap new entries per day.
        if max_entries_per_day is None:
            try:
                max_entries_per_day = int(os.environ.get("ZILLERS_MAX_TRADES_PER_DAY", "12"))
            except ValueError:
                max_entries_per_day = 12
        self.max_entries_per_day = max(0, max_entries_per_day)
        # Veto-only market filters (BTC trend gate, funding crowding). None in tests/replays: offline.
        self.market_filters: Dict[str, Any] = dict(market_filters or {})
        # TESTNET only (engine): ExecutionBot.testnet_gap_reason, a veto when the testnet price does not fit the trade
        self.venue_gap: Optional[Callable[[TradeIntent], Optional[str]]] = None

        # State tracking
        self.daily_entries: int = 0
        self.daily_realized_pnl: float = 0.0
        self.daily_loss_circuit_breaker: bool = False
        self.drawdown_circuit_breaker: bool = False
        self.closed_trades_count: int = 0
        self.open_positions: Dict[str, Dict[str, Any]] = {}
        # Approved buys that have not filled yet, by symbol. They take a place, a daily entry, budget and open risk like
        # a position, so two trades decided at the same time cannot both use the last of a limit.
        self.pending: Dict[str, Dict[str, Any]] = {}
        # set by the engine: ExecutionBot.entry_is_working(intent_id), True while an approved order can still fill
        self.entry_working: Optional[Callable[[str], bool]] = None
        self.cached_intents: Dict[str, TradeIntent] = {}

        # High-correlation matrix for major crypto assets
        self.correlation_matrix: Dict[str, Dict[str, float]] = {
            "BTCUSDT": {"ETHUSDT": 0.88, "SOLUSDT": 0.82},
            "ETHUSDT": {"BTCUSDT": 0.88, "SOLUSDT": 0.84},
            "SOLUSDT": {"BTCUSDT": 0.82, "ETHUSDT": 0.84}
        }

        self._state_path: Optional[Path] = Path(state_path) if state_path else None
        self.protections = protections
        self._day = self._utc_day()
        self._load_state()

        self.subscribe(TradeIntent)
        self.subscribe(DebateResult)
        self.subscribe(Fill)
        self.subscribe(PositionClosed)

    def lift_position_limit(self) -> None:
        """The operator's choice (execution/paper_capital.py, never LIVE): no limit on how many trades are open or opened
        in a day. What still limits them is the fund's own money (FUND_SPENT), the open-risk cap and the loss breakers."""
        self.position_limit_lifted = True
        self.max_open_positions = self.max_entries_per_day = NO_LIMIT

    # -- durable breaker state ------------------------------------------------
    @staticmethod
    def _utc_day() -> str:
        return time.strftime("%Y-%m-%d", time.gmtime())

    def _load_state(self) -> None:
        """Restore NAV/peak/breakers. Daily figures survive only within the same UTC day."""
        if self._state_path is None or not self._state_path.is_file():
            return
        try:
            data = json.loads(self._state_path.read_text(encoding="utf-8"))
            self.current_nav = float(data["current_nav"])
            self.peak_nav = float(data["peak_nav"])
            self.drawdown_circuit_breaker = bool(data.get("drawdown_circuit_breaker", False))
            self.closed_trades_count = int(data.get("closed_trades_count", 0))
            if data.get("day") == self._day:
                self.daily_realized_pnl = float(data.get("daily_realized_pnl", 0.0))
                self.daily_entries = int(data.get("daily_entries", 0))
                self.daily_loss_circuit_breaker = bool(data.get("daily_loss_circuit_breaker", False))
            # The daily limit is a share of the fund that is really traded, as it was when the day began. initial_nav
            # is the PAPER account's size: 3 % of its 10,000 USDT is a limit that a $65 TESTNET fund can never reach.
            self.initial_nav = min(self.initial_nav, self.current_nav - self.daily_realized_pnl)
        except (OSError, ValueError, KeyError, TypeError):
            # Unreadable risk state must fail closed rather than silently reset the breakers.
            logger.error("[%s] Risk state unreadable; latching drawdown breaker", self.name)
            self.drawdown_circuit_breaker = True

    def _save_state(self) -> None:
        if self._state_path is None:
            return
        data = {
            "day": self._day,
            "daily_realized_pnl": self.daily_realized_pnl,
            "daily_entries": self.daily_entries,
            "daily_loss_circuit_breaker": self.daily_loss_circuit_breaker,
            "drawdown_circuit_breaker": self.drawdown_circuit_breaker,
            "current_nav": self.current_nav,
            "peak_nav": self.peak_nav,
            "closed_trades_count": self.closed_trades_count,
        }
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, self._state_path)
        except OSError:
            logger.exception("[%s] Failed to persist risk state", self.name)

    def _roll_day(self) -> None:
        """Reset the daily-loss figures at the UTC day boundary (drawdown latch is never reset)."""
        today = self._utc_day()
        if today != self._day:
            self._day = today
            self.daily_realized_pnl = 0.0
            self.daily_entries = 0
            self.daily_loss_circuit_breaker = False
            self._save_state()

    async def on_event(self, event: BaseEvent) -> None:
        if isinstance(event, TradeIntent):
            self.cached_intents[event.intent_id] = event
        elif isinstance(event, DebateResult):
            await self._evaluate_risk(event)
        elif isinstance(event, Fill):
            self._handle_fill(event)
        elif isinstance(event, PositionClosed):
            self._handle_position_closed(event)

    async def pre_trade_risk(self, intent: TradeIntent) -> Tuple[bool, List[str]]:
        """check_pre_trade_risk for the trading loop. The market filters ask Binance (2-3 s on a bad day), so they answer
        in a thread; stops and price checks go on. Every other rule is read after that wait, from what is true then."""
        market = await asyncio.to_thread(self._market_filter_reasons, intent)
        return self.check_pre_trade_risk(intent, market)

    def check_pre_trade_risk(self, intent: TradeIntent, market_reasons: Optional[List[str]] = None) -> Tuple[bool, List[str]]:
        """Deterministic pre-trade risk gating before expensive LLM deliberation. Without `market_reasons` it asks the
        market filters itself, which can take seconds: the trading loop uses pre_trade_risk."""
        veto_reasons = []
        self._roll_day()
        if not self._valid_prices(intent):
            return False, ['INVALID_PRICES: Finite positive prices and a protective stop are required.']

        lost = self._daily_loss_reason()
        if lost:
            veto_reasons.append(lost)

        cap = self._entry_cap_reason(intent)
        if cap:
            veto_reasons.append(cap)
        held = self._already_held_reason(intent)
        if held:
            veto_reasons.append(held)
        veto_reasons.extend(self._market_filter_reasons(intent) if market_reasons is None else market_reasons)

        if self.protections is not None:
            locked, reasons = self.protections.is_locked(intent.symbol)
            if locked:
                veto_reasons.extend(reasons)

        current_drawdown_pct = (self.peak_nav - self.current_nav) / self.peak_nav if self.peak_nav > 0 else 0.0
        if current_drawdown_pct >= self.max_drawdown_pct:
            self.drawdown_circuit_breaker = True
        if self.drawdown_circuit_breaker:
            veto_reasons.append(f"MAX_DRAWDOWN: Drawdown ({current_drawdown_pct*100:.1f}%) exceeds limit.")

        taken = self._taken()
        if len(taken) >= self.max_open_positions and intent.symbol not in taken:
            veto_reasons.append(f"MAX_OPEN_POSITIONS: Already holding {len(taken)} positions (orders waiting to fill included).")
        spent = self._fund_spent_reason(intent, taken)
        if spent:
            veto_reasons.append(spent)

        for open_sym in taken:
            corr = self.correlation_matrix.get(intent.symbol, {}).get(open_sym, 0.0)
            if corr >= self.correlation_cap:
                veto_reasons.append(f"CORRELATION_CAP: Correlation {corr:.2f} with {open_sym} exceeds {self.correlation_cap}.")
                break

        stop_dist = abs(intent.entry_price - intent.stop_loss) / (intent.entry_price or 1.0)
        if stop_dist < self.min_stop_fraction:
            veto_reasons.append(f"STOP_TOO_TIGHT: Stop distance ({stop_dist*100:.2f}%) below minimum {self.min_stop_fraction*100:.2f}%.")

        # The fund rule for the smallest order the exchange takes. Costs only grow with the size, so a target too close
        # to them even here is refused in the end anyway: say so now, not after a slow debate. The number of positions
        # (0 here) can change during the debate, so only the final decision counts them.
        fund = self._fund_check(intent, _min_order(), 0, stop_dist)[0]
        if fund:
            veto_reasons.append(fund)

        return len(veto_reasons) == 0, veto_reasons

    def _fund_check(self, intent, usd: float, open_positions: int, stop_distance: float) -> Tuple[Optional[str], float, List[str]]:
        """The fund-size profile's answer to an order of `usd`: (veto reason or None, the largest size allowed, notes).
        It has no say when the operator chose the amount."""
        if self.fund_gate is None or (intent.metadata or {}).get("manual_size_usd"):
            return None, usd, []
        try:
            scale_out = True
            if self.controllers is not None:
                scale_out = bool(self.controllers.get(str(intent.strategy_id or "unknown")).get("scale_out", False))
            return self.fund_gate.check(self.current_nav, intent.symbol, intent.entry_price, intent.take_profit, usd,
                                        open_positions, stop_distance, self.fixed_risk_fraction, self.fund_test_mode,
                                        scale_out, self.fund_coins)
        except Exception as exc:                              # never let the profile itself block trading
            logger.warning("[%s] fund profile check failed: %s", self.name, exc)
            return None, usd, []

    async def venue_gap_reason(self, intent) -> Optional[str]:
        """Network call, so it runs in a thread. Applies to operator orders too: they would trip the same halt."""
        if self.venue_gap is None or intent.direction != "BUY":
            return None
        return await asyncio.to_thread(self.venue_gap, intent)

    def _market_filter_reasons(self, intent) -> List[str]:
        """Vetoes from market-wide filters for a NEW long. Any filter error means no opinion."""
        if intent.direction != "BUY" or intent.symbol in self.open_positions or (intent.metadata or {}).get("manual"):
            return []       # optional market filters do not override an explicit operator order
        out = []
        for name, f in self.market_filters.items():
            try:
                why = f.veto() if name == "btc" else f.veto(intent.symbol)
            except Exception:
                why = None
            if why:
                out.append(why)
        return out

    def _already_held_reason(self, intent) -> Optional[str]:
        if intent.direction == "BUY" and intent.symbol in self._taken():
            state = "is already held" if intent.symbol in self.open_positions else "has an order waiting to fill"
            return f"ALREADY_IN_POSITION: {intent.symbol} {state}; one position per coin."
        return None

    def _taken(self) -> Dict[str, Dict[str, Any]]:
        """Every coin that takes a place: open positions and approved buys that can still fill."""
        for sym, order in list(self.pending.items()):
            if not order["sending"] and not (self.entry_working and self.entry_working(order["intent_id"])):
                del self.pending[sym]            # it ended without a fill: refused, failed or expired
        return {**self.pending, **self.open_positions}

    def _money_left(self, taken: Dict[str, Dict[str, Any]]) -> float:
        """The part of the account that is in no trade and no waiting order."""
        return self.current_nav - sum(float(p.get("usd_value", 0.0)) for p in taken.values())

    def _fund_spent_reason(self, intent, taken: Dict[str, Dict[str, Any]]) -> Optional[str]:
        """The exchange account can hold far more than the fund (the TESTNET one does), so it would accept orders that the
        fund has no money for. Operator orders too: it is the same money."""
        left = self._money_left(taken)
        if intent.direction == "BUY" and not left >= _min_order_floor():          # an unknown (NaN) amount blocks
            if not taken and math.isfinite(left):          # nothing to wait for: no sale will ever free enough money
                return (f"FUND_TOO_SMALL: the ${self.current_nav:.2f} fund is under the smallest order "
                        f"(${_min_order_floor():.2f})")
            return (f"FUND_SPENT: ${self.current_nav - left:.2f} of the ${self.current_nav:.2f} fund is in trades and waiting "
                    f"orders; the rest is too little for an order")
        return None

    def _daily_loss_reason(self) -> Optional[str]:
        """The breaker stays on until the next UTC day, also when a later profit brings the day back above the limit."""
        limit = self.initial_nav * self.max_daily_loss_pct
        if self.daily_loss_circuit_breaker or not self.daily_realized_pnl > -limit:      # an unknown (NaN) result blocks
            return (f"DAILY_LOSS_LIMIT: The daily loss limit (${limit:.2f}) was reached; realized today "
                    f"${self.daily_realized_pnl:.2f}. No new trades until 00:00 UTC")
        return None

    def seed_open_positions(self, positions: Dict[str, Dict[str, Any]]) -> None:
        """Tell the risk bot about positions the execution layer restored on startup (exposure + counts)."""
        for sym, p in (positions or {}).items():
            try:
                qty, entry = float(p["quantity"]), float(p["entry_price"])
            except (KeyError, TypeError, ValueError):
                continue
            if qty > 0 and str(p.get("side", "BUY")).upper() == "BUY":
                opened = p.get("created_at")
                if self.account_since is not None and opened is not None and float(opened) < self.account_since:
                    self.previous_account_symbols.add(sym)
                    logger.info("[%s] %s belongs to the previous paper account; managed to exit, not counted", self.name, sym)
                    continue
                self.open_positions[sym] = {"quantity": qty, "entry": entry, "usd_value": qty * entry}

    def _entry_cap_reason(self, intent) -> Optional[str]:
        """Veto a NEW position once today's entry cap is used (adding to an open one is not an entry)."""
        self._roll_day()
        taken = self._taken()
        entries = self.daily_entries + sum(1 for sym in self.pending if sym not in self.open_positions)
        if intent.direction == "BUY" and intent.symbol not in taken and entries >= self.max_entries_per_day:
            return (f"MAX_DAILY_TRADES: {entries} new positions today "
                    f"(cap {self.max_entries_per_day}, ZILLERS_MAX_TRADES_PER_DAY).")
        return None

    @staticmethod
    def _valid_prices(intent):
        values = (intent.entry_price,intent.stop_loss,intent.take_profit)
        if not all(type(v) in (int,float) and math.isfinite(v) and v > 0 for v in values):
            return False
        return ((intent.direction == 'BUY' and intent.stop_loss < intent.entry_price < intent.take_profit)
                or (intent.direction == 'SELL' and intent.take_profit < intent.entry_price < intent.stop_loss))

    def observe_portfolio_nav(self, nav):
        """Mark total portfolio equity and latch a drawdown breach on observation."""
        if not math.isfinite(nav):
            self.drawdown_circuit_breaker = True
            return
        self.current_nav = nav
        self.peak_nav = max(self.peak_nav,nav)
        if self.peak_nav <= 0 or (self.peak_nav-nav)/self.peak_nav >= self.max_drawdown_pct:
            self.drawdown_circuit_breaker = True
        self._save_state()

    def _handle_fill(self, fill: Fill) -> None:
        """Track open position exposure."""
        sym = fill.symbol
        if fill.side == "BUY":
            self.pending.pop(sym, None)          # from here on it counts as an open position
            if sym not in self.open_positions:
                self._roll_day()
                self.daily_entries += 1
                self._save_state()
                self.position_strategy[sym] = self._approved_strategy.pop(sym, "unknown")
            pos = self.open_positions.get(sym, {"quantity": 0.0, "entry": fill.executed_price, "usd_value": 0.0})
            pos["quantity"] += fill.quantity
            pos["entry"] = fill.executed_price
            pos["usd_value"] = pos["quantity"] * fill.executed_price
            if sym in self._approved_stop:
                pos["stop"] = self._approved_stop.pop(sym)
            self.open_positions[sym] = pos
        elif fill.side == "SELL":
            if sym in self.open_positions:
                pos = self.open_positions[sym]
                pos["quantity"] -= fill.quantity
                if pos["quantity"] <= 1e-6:
                    self.open_positions.pop(sym, None)
                else:
                    pos['usd_value'] = pos['quantity'] * pos['entry']

    def _handle_position_closed(self, closed: PositionClosed) -> None:
        """Update daily PnL and NAV tracking."""
        self._roll_day()
        if closed.symbol in self.previous_account_symbols:
            self.previous_account_symbols.discard(closed.symbol)
            logger.info("[%s] Previous-account position %s closed (PnL $%.2f): not charged to this account",
                        self.name, closed.symbol, closed.pnl_usd)
            return
        if self.protections is not None:
            new_locks = self.protections.record_close(closed.symbol, closed.pnl_pct / 100.0, closed.pnl_usd, closed.exit_reason)
            for lk in new_locks:
                if lk.guard == "CooldownPeriod":
                    continue  # routine; not worth a Telegram message
                note = SystemAlert(severity="WARNING", source=self.name, title=f"Protection: {lk.guard}",
                                   message=f"{'ALL pairs' if lk.pair == '*' else lk.pair} locked: {lk.reason}")
                try:
                    asyncio.get_running_loop().create_task(self.emit(note))
                except RuntimeError:
                    logger.warning("[%s] %s", self.name, note.message)
        self.position_strategy.pop(closed.symbol, None)
        self.daily_realized_pnl += closed.pnl_usd
        self.current_nav += closed.pnl_usd
        self.peak_nav = max(self.peak_nav, self.current_nav)
        self.closed_trades_count += 1
        self.open_positions.pop(closed.symbol, None)

        max_daily_loss_usd = self.initial_nav * self.max_daily_loss_pct
        if self.daily_realized_pnl <= -max_daily_loss_usd:
            self.daily_loss_circuit_breaker = True
            alert = SystemAlert(
                severity="CRITICAL",
                source=self.name,
                title="Daily Loss Limit Breached",
                message=f"Daily realized loss of ${abs(self.daily_realized_pnl):.2f} exceeds limit ${max_daily_loss_usd:.2f}."
            )
            try:
                asyncio.get_running_loop().create_task(self.emit(alert))
            except RuntimeError:
                logger.critical("[%s] %s (no event loop to publish alert)", self.name, alert.message)

        self._save_state()
        logger.info(
            "[%s] Position %s closed. PnL: $%.2f. Daily PnL: $%.2f. NAV: $%.2f",
            self.name, closed.symbol, closed.pnl_usd, self.daily_realized_pnl, self.current_nav
        )

    async def _evaluate_risk(self, debate: DebateResult) -> None:
        if self.halt_state.snapshot()['halted']:
            return
        intent = self.cached_intents.get(debate.intent_id)
        if not intent:
            logger.warning("[%s] Missing cached TradeIntent for debate %s", self.name, debate.debate_id)
            return

        if not self._valid_prices(intent):
            await self.emit(RiskDecision(intent_id=intent.intent_id,symbol=intent.symbol,
                decision='VETOED',veto_reasons=['INVALID_PRICES: Invalid trade bracket.']))
            return

        veto_reasons: List[str] = []

        # Gate 1: Debate verdict
        if debate.verdict != "APPROVE" and not self.enforce_debate_verdict:
            logger.info("[%s] %s debate %s ignored (paper test mode)", self.name, intent.symbol, debate.verdict)
        if debate.verdict != "APPROVE" and self.enforce_debate_verdict:
            veto_reasons.append(f"Debate layer verdict is {debate.verdict} (Conviction: {debate.conviction_score:.1f})")

        # Gate 1m: THX-02 / Laya meta-label filter. Veto-only, and only when the operator enforces it.
        from cryptoscope.agents.decision_models import veto_reason
        meta_veto = veto_reason(getattr(debate, "meta", None)) if self.enforce_debate_verdict else None
        if meta_veto:
            veto_reasons.append(meta_veto)

        # Gate 1v: the exchange this fleet trades on must price the coin like the market the signal came from
        gap = await self.venue_gap_reason(intent)
        if gap:
            veto_reasons.insert(0, gap)      # first: the Live page shows it instead of the debate it skipped

        lv: Dict[str, Any] = {"veto": False, "size_mult": 1.0, "matched": []}
        if self.lessons is not None:
            try:
                lv = await asyncio.to_thread(self.lessons.check, intent, debate)
            except Exception as exc:
                logger.warning("[%s] lesson check failed (%s); no lesson applied", self.name, type(exc).__name__)

        # Nothing below may wait (no await) until the approved order has its place in self.pending. Otherwise another
        # trade could be decided in between, and both would see the same free place.
        # Gate 1a: daily entry cap (re-checked here: fills may have landed during the debate)
        cap = self._entry_cap_reason(intent)
        if cap:
            veto_reasons.append(cap)

        # Gate 1b: Protections (cooldown, stop-loss guard, low-profit pair, closed-trade drawdown)
        if self.protections is not None:
            locked, reasons = self.protections.is_locked(intent.symbol)
            if locked:
                veto_reasons.extend(reasons)

        # Gate 1c: lessons the learning agent drew from past decisions (cryptoscope/learning). ACTIVE lessons veto,
        # CAUTION lessons shrink the size below; nothing here can add or enlarge a trade. Unavailable -> no change.
        lesson_mult = 1.0
        if self.lessons is not None:
            lesson_mult = min(1.0, max(0.0, float(lv.get("size_mult", 1.0))))
            if lv["veto"] and self.lessons_shrink_only:
                from cryptoscope.learning.lessons import CAUTION_SIZE
                lesson_mult = min(lesson_mult if lesson_mult > 0 else 1.0, CAUTION_SIZE)
                logger.info("[%s] %s TESTNET: lesson would veto; size x%.2f instead (%s)", self.name, intent.symbol,
                            lesson_mult, "; ".join(m for m in lv["matched"] if m.startswith("ACTIVE"))[:300])
            elif lv["veto"]:
                veto_reasons.append("LESSON: " + "; ".join(m for m in lv["matched"] if m.startswith("ACTIVE"))[:300])
            elif lesson_mult < 1.0:
                logger.info("[%s] %s size x%.2f (lessons: %s)", self.name, intent.symbol, lesson_mult, "; ".join(lv["matched"])[:300])

        # Gate 2: Daily Loss Limit
        lost = self._daily_loss_reason()
        if lost:
            veto_reasons.append(lost)

        # Gate 3: Max Portfolio Drawdown
        current_drawdown_pct = (self.peak_nav - self.current_nav) / self.peak_nav
        if current_drawdown_pct >= self.max_drawdown_pct:
            self.drawdown_circuit_breaker = True
        if self.drawdown_circuit_breaker:
            veto_reasons.append(
                f"MAX_DRAWDOWN: Current drawdown ({current_drawdown_pct*100:.1f}%) exceeds max allowed ({self.max_drawdown_pct*100:.1f}%)"
            )

        # Gate 3b: one position per coin. Each trade has its own bracket; adding to a held coin stacked
        # $500 + $250 + ... fills that the execution layer could not track as one position.
        held = self._already_held_reason(intent)
        if held:
            veto_reasons.append(held)

        # Gate 4: Max Open Positions
        taken = self._taken()
        if intent.symbol not in taken and len(taken) >= self.max_open_positions:
            veto_reasons.append(
                f"MAX_POSITIONS: Positions and orders waiting to fill ({len(taken)}) reach maximum ({self.max_open_positions})"
            )

        # Gate 5: Correlation Cap
        for open_sym in taken:
            if open_sym != intent.symbol:
                corr = self.correlation_matrix.get(intent.symbol, {}).get(open_sym, 0.0)
                if corr >= self.correlation_cap:
                    veto_reasons.append(
                        f"CORRELATION_CAP: Symbol {intent.symbol} has high correlation ({corr:.2f}) with open position {open_sym}"
                    )
                    break

        # Stop distance check
        entry = intent.entry_price
        stop = intent.stop_loss
        stop_distance_pct = abs(entry - stop) / entry
        if stop_distance_pct < self.min_stop_fraction:
            veto_reasons.append(f"STOP_TOO_TIGHT: Stop distance ({stop_distance_pct*100:.2f}%) below minimum {self.min_stop_fraction*100:.2f}%")

        # Sizing via Default Fixed Fractional Risk (Kelly gated behind flag & 300+ closed trades)
        sizing_res = optimal_trade_sizing(
            account_balance=self.current_nav,
            entry_price=entry,
            stop_loss=stop,
            win_rate=0.55,
            win_loss_ratio=2.0,
            kelly_fraction=self.kelly_fraction,
            max_account_risk_pct=self.max_order_pct * 100.0,
            sizing_mode="KELLY" if self.enable_kelly_sizing else "FIXED_FRACTIONAL",
            fixed_risk_fraction=self.fixed_risk_fraction,
            enable_kelly_sizing=self.enable_kelly_sizing,
            closed_trades_count=self.closed_trades_count,
        )
        approved_usd = sizing_res.get("position_size_usd", 0.0)
        approved_qty = sizing_res.get("position_qty", 0.0)
        risk_usd = sizing_res.get("risk_usd", 0.0)
        manual_usd = (intent.metadata or {}).get("manual_size_usd")
        if manual_usd:      # operator chose the amount; the caps below still apply
            approved_usd = float(manual_usd)
            approved_qty = approved_usd / entry

        # Gate 6: Per-Coin Exposure Cap
        existing_exposure = taken.get(intent.symbol, {}).get("usd_value", 0.0)
        max_coin_usd = self.current_nav * self.max_per_coin_pct
        if existing_exposure + approved_usd > max_coin_usd:
            # Scale down if possible, or veto if already at cap
            remaining_room = max(0.0, max_coin_usd - existing_exposure)
            if not remaining_room > 0:       # dollars: what is too little for an order is BELOW_MIN_ORDER's job
                veto_reasons.append(
                    f"EXPOSURE_CAP: Symbol {intent.symbol} exposure (${existing_exposure:.2f}) at maximum (${max_coin_usd:.2f})"
                )
            else:
                approved_usd = remaining_room
                approved_qty = min(approved_qty,approved_usd / entry)

        # Edge sizer (learning/adapt.py, the operator's choice "grow with proven edge"): a strategy whose live trades
        # after fees show a statistically positive expectancy may grow up to edge_max_order_pct of NAV per order;
        # a losing one is cut back. Unproven strategies keep size_mult 1.0 and the normal caps below.
        order_cap_pct, coin_cap_usd = self.max_order_pct, max_coin_usd
        edge_cut = 1.0
        if self.controllers is not None and not manual_usd:
            try:
                edge = float(self.controllers.get(str(intent.strategy_id or "unknown")).get("size_mult", 1.0))
            except Exception:
                edge = 1.0
            edge = min(2.0, max(0.25, edge))
            if edge > 1.0:
                order_cap_pct = min(self.edge_max_order_pct, self.max_order_pct * edge)
                coin_cap_usd = max(max_coin_usd, self.current_nav * order_cap_pct)
                logger.info("[%s] %s edge size x%.2f (cap %.0f%% of NAV)", self.name, intent.strategy_id, edge, order_cap_pct * 100)
            if edge > 1.0:
                approved_usd *= edge
                approved_qty = approved_usd / entry      # the final caps below bound it
            # A cut-back (edge < 1) is applied with the other risk multipliers AFTER every cap, where the
            # exchange-minimum floor sees it: on 6 Dec a pinned x0.25 strategy turned the 43 USDT testnet account's
            # $11 orders into $2.75 and every entry was vetoed BELOW_MIN_ORDER. Applied late it is still shrink-only
            # (mult x min(size, cap) <= min(mult x size, cap)).
            edge_cut = edge if edge < 1.0 else 1.0

        # Strategy controller (Hummingbot V2 idea): per-strategy switch, coin list, position count and budget.
        # After the edge sizer, so a proven edge can never grow a trade past its strategy's budget.
        if self.controllers is not None:
            by_strategy: Dict[str, Dict[str, float]] = {}
            for s, p in taken.items():
                owner = self.position_strategy.get(s, "unknown") if s in self.open_positions else p["strategy"]
                by_strategy.setdefault(owner, {})[s] = float(p.get("usd_value", 0.0))
            why, cap = self.controllers.check(str(intent.strategy_id or "unknown"), intent.symbol, approved_usd,
                                              self.current_nav, by_strategy)
            if why:
                veto_reasons.append(why)
            elif (cap < min(approved_usd, _min_order()) and by_strategy.get(str(intent.strategy_id or "unknown"))
                  and self._money_left(taken) >= _min_order_floor()):     # else FUND_SPENT says it below
                veto_reasons.append(f"CONTROLLER_BUDGET: {intent.strategy_id} has used its budget; ${cap:.2f} left "
                                    f"is too little for an order")
            approved_usd = min(approved_usd, cap) if not why else approved_usd

        # Fund-size profile: the same trade is fitted to how much money the fleet trades (fewer, larger positions for a
        # small account; liquidity caps, lower risk per trade and no trades whose target is too close to their costs
        # for a large one). Veto / shrink only; the operator's limits below still apply.
        f_why, f_cap, f_notes = self._fund_check(
            intent, approved_usd, 0 if self.position_limit_lifted else sum(1 for s in taken if s != intent.symbol),
            stop_distance_pct)
        if f_why:
            veto_reasons.insert(1 if gap else 0, f_why)      # before the debate it may have skipped, like the gap above
        elif f_cap < approved_usd:
            logger.info("[%s] %s fund profile: $%.2f -> $%.2f (%s)", self.name, intent.symbol, approved_usd, f_cap,
                        "; ".join(f_notes) or "order share")
            approved_usd = f_cap
            approved_qty = min(approved_qty, approved_usd / entry)

        # Enforce advertised notional limits in fixed-fractional mode too.
        # Round down so precision handling never increases approved exposure.
        approved_usd = min(approved_usd,self.current_nav * order_cap_pct,
                           max(0.0,coin_cap_usd-existing_exposure))
        # The account's own money: together, trades and waiting orders never cost more than the account is worth.
        spent = self._fund_spent_reason(intent, taken)
        if spent:
            veto_reasons.append(spent)
        elif intent.direction == "BUY":
            approved_usd = min(approved_usd, self._money_left(taken))

        # Portfolio heat: total loss if every open position and this one hit their stops stays <= max_open_risk_pct.
        if self.max_open_risk_pct > 0 and entry > 0:
            open_risk = sum(float(p.get("usd_value", 0.0)) * max(0.0, (float(p.get("entry") or 0) - float(p["stop"])) / float(p["entry"]))
                            if p.get("stop") and p.get("entry") else float(p.get("usd_value", 0.0)) * 0.02
                            for s, p in taken.items() if s != intent.symbol)
            room = self.current_nav * self.max_open_risk_pct - open_risk
            if room <= 0:
                veto_reasons.append(f"OPEN_RISK_CAP: open positions already risk ${open_risk:.2f} to their stops "
                                    f"(cap {self.max_open_risk_pct:.1%} of NAV, ZILLERS_MAX_OPEN_RISK_PCT)")
            elif approved_usd * stop_distance_pct > room and stop_distance_pct > 0:
                approved_usd = room / stop_distance_pct
                if approved_usd < _min_order() and any(s != intent.symbol for s in taken):
                    veto_reasons.append(f"OPEN_RISK_CAP: open positions already risk ${open_risk:.2f} to their stops; "
                                        f"the rest is too little for an order")
        # Risk-only scaling AFTER every cap: toxic order flow (bar VPIN) or a high-volatility regime shrink
        # the final trade. Clamped to [0, 1], so it can never enlarge a position.
        from cryptoscope.quant.flow_risk import size_multiplier
        from cryptoscope.desk.meme_coins import size_mult as meme_size_mult
        scale = size_multiplier((intent.metadata or {}).get("features"))
        meme = meme_size_mult(intent.symbol)          # meme coins: half size (ZILLERS_MEME_SIZE_MULT)
        if meme < 1.0:
            scale = {**scale, "reasons": list(scale.get("reasons", [])) + [f"meme coin x{meme:g}"]}
        if edge_cut < 1.0:
            scale = {**scale, "reasons": list(scale.get("reasons", [])) + [f"{intent.strategy_id} size x{edge_cut:g}"]}
        mult = min(1.0, max(0.0, float(scale["multiplier"]))) * lesson_mult * meme * edge_cut
        if mult < 1.0:
            pre_scale_usd = approved_usd
            approved_usd *= mult
            logger.info("[%s] %s size x%.2f (%s)", self.name, intent.symbol, mult, "; ".join(scale["reasons"]))
            # Small accounts: stacked risk multipliers can push a valid order under the exchange minimum, which
            # vetoed every trade. Floor it at the minimum order (+2% margin for qty rounding) instead - but only
            # when that still fits inside every hard cap applied above (per-order, per-coin, portfolio heat).
            min_floor = _min_order_floor()
            if approved_usd < min_floor <= pre_scale_usd and os.environ.get("ZILLERS_MIN_ORDER_FLOOR", "1") != "0":
                approved_usd = min_floor
                approved_qty = approved_usd / entry
                logger.info("[%s] %s scaled size floored to the $%.2f exchange minimum", self.name, intent.symbol, min_floor)
        approved_qty = math.floor(min(approved_qty,approved_usd/entry)*100_000_000)/100_000_000
        approved_usd = approved_qty * entry
        risk_usd = approved_qty * abs(entry-stop)
        if not math.isfinite(approved_qty) or approved_qty <= 0:
            veto_reasons.append('INVALID_SIZE: No positive size within limits.')
        elif approved_usd < (min_order := _min_order()):
            # Binance spot refuses orders below its NOTIONAL minimum (5 USDT on most pairs); a paper fill the
            # exchange would never accept is not simulated either.
            veto_reasons.append(f"BELOW_MIN_ORDER: ${approved_usd:.2f} is below the exchange minimum of ${min_order:.2f} "
                                f"(NAV ${self.current_nav:,.2f}, max {self.max_order_pct:.0%} per order)")

        decision_status = "VETOED" if veto_reasons else "APPROVED"
        if decision_status == "APPROVED":
            self._approved_strategy[intent.symbol] = str(intent.strategy_id or "unknown")
            self._approved_stop[intent.symbol] = float(stop)
            if intent.direction == "BUY":
                self.pending[intent.symbol] = {
                    "intent_id": intent.intent_id, "strategy": self._approved_strategy[intent.symbol], "sending": True,
                    "quantity": approved_qty, "entry": entry, "usd_value": approved_usd, "stop": float(stop)}

        decision = RiskDecision(
            intent_id=intent.intent_id,
            symbol=intent.symbol,
            decision=decision_status,
            approved_quantity=approved_qty if decision_status == "APPROVED" else 0.0,
            position_size_usd=round(approved_usd, 2) if decision_status == "APPROVED" else 0.0,
            risk_usd=round(risk_usd, 2) if decision_status == "APPROVED" else 0.0,
            kelly_fraction_used=self.kelly_fraction,
            stop_distance_pct=round(stop_distance_pct * 100, 2),
            veto_reasons=veto_reasons,
            limits_snapshot={
                "nav": round(self.current_nav, 2),
                "daily_pnl": round(self.daily_realized_pnl, 2),
                "open_positions": len(self.open_positions),
                "drawdown_pct": round(current_drawdown_pct * 100, 2)
            }
        )

        logger.info(
            "[%s] Intent %s (%s) Risk Decision: %s (Size: $%.2f, Reasons: %s)",
            self.name, intent.intent_id, intent.symbol, decision_status, approved_usd, veto_reasons
        )
        try:
            await self.emit(decision)            # returns once ExecutionBot has filled, refused or placed the order
        finally:
            order = self.pending.get(intent.symbol)
            if order is not None and order["intent_id"] == intent.intent_id:
                order["sending"] = False
            self._taken()                        # frees the place now, unless the order still rests in the book

    def get_health_details(self) -> Dict[str, Any]:
        return {
            "current_nav": self.current_nav,
            "daily_realized_pnl": self.daily_realized_pnl,
            "open_positions": list(self.open_positions.keys()),
            "max_daily_loss_usd": self.initial_nav * self.max_daily_loss_pct,
            "daily_entries": self.daily_entries,
            "max_entries_per_day": self.max_entries_per_day,
            "drawdown_halted": self.drawdown_circuit_breaker
        }
