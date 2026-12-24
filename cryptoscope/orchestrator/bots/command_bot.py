"""CommandBot: executes admin commands from the dashboard inside the running fleet.

Commands arrive through CommandQueue (written by the dashboard only after admin session + CSRF +
password re-entry). Every command is audited in the queue table with its outcome.

- MANUAL_BUY {symbol, usd, stop_pct, target_pct}: a manual long. It skips the LLM debate (the operator
  decided) but still goes through RiskBot's hard limits (halt, daily loss, drawdown, max positions, one
  position per coin, exposure caps, entry cap) and the normal execution path with stop and target.
- CLOSE {symbol}: close the position at market now.
- MODIFY {symbol, stop, target}: move a PAPER position's stop / target (TESTNET stops live on the exchange).
- PAUSE / RESUME: stop / restart NEW bot entries; exits keep running.
- ADD_SYMBOLS / REMOVE_SYMBOLS {symbols}: change the coins the fleet watches and trades, live. A removed coin that is
  still held stays watched, exit-only (no new entries), and leaves the list once its position is closed.
- SELL_ALL: buy nothing more and sell every open trade at the current price; the fleet is stopped right after.
- TV_SIGNAL {action, symbol, strategy, stop_pct, target_pct}: a TradingView alert (desk/tradingview.py). A buy becomes
  an ordinary trade idea "tradingview:<strategy>" that goes through the debate, analysts, controller and risk limits
  like any bot idea (it is NOT marked manual); a close only closes a position the same TradingView strategy opened.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from cryptoscope.orchestrator.base_bot import BaseBot
from cryptoscope.orchestrator.commands import CommandQueue
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import BaseEvent, DebateResult, Fill, RiskDecision, TradeIntent

logger = logging.getLogger(__name__)
CONTROL_FILE = Path(__file__).resolve().parents[3] / "work" / "runtime" / "fleet_control.json"


class CommandBot(BaseBot):
    def __init__(self, bus: EventBus, *, data_bot, strategy_bot, execution_bot, risk_bot,
                 queue: Optional[CommandQueue] = None, control_file: Path = CONTROL_FILE,
                 poll_seconds: float = 1.0, name: str = "command_bot"):
        super().__init__(name, bus)
        self.data_bot, self.strategy_bot = data_bot, strategy_bot
        self.execution_bot, self.risk_bot = execution_bot, risk_bot
        self.queue = queue or CommandQueue()
        self.control_file = Path(control_file)
        self.poll_seconds = poll_seconds
        self.awaiting: Dict[str, tuple] = {}            # intent_id -> (command id, submitted_at)
        self.awaiting_timeout: Dict[str, float] = {}     # intent_id -> seconds to wait (TV ideas wait for the debate)
        self.handled = 0
        # supervisor.get_system_health (set by the engine): written to fleet_health.json for the dashboard
        self.health_source: Optional[Callable[[], Dict[str, Any]]] = None
        self.health_file = self.control_file.with_name("fleet_health.json")
        self.health_every = 5.0
        self._health_at = 0.0
        self.subscribe(RiskDecision)
        self.subscribe(Fill)
        self.subscribe(DebateResult)

    # ------------------------------------------------------------------ loop
    async def run(self) -> None:
        self._write_control()
        while self._running:
            self._last_heartbeat = time.time()
            try:
                for cmd in await asyncio.to_thread(self.queue.pending):
                    await self.handle(cmd)
                self._expire_waiting()
                if self.drop_closed_exit_only():
                    self._write_control()
                if time.time() - self._health_at >= self.health_every:
                    self._health_at = time.time()
                    self._write_health()
            except Exception as exc:
                logger.error("[%s] command loop error: %s", self.name, exc)
            await asyncio.sleep(self.poll_seconds)

    async def on_event(self, event: BaseEvent) -> None:
        if isinstance(event, DebateResult) and event.intent_id in self.awaiting and event.verdict != "APPROVE":
            cid, _ = self.awaiting.pop(event.intent_id)
            self.awaiting_timeout.pop(event.intent_id, None)
            self.queue.mark(cid, "FAILED", f"Debate rejected the idea: {(event.bear_thesis or event.risk_summary)[:300]}")
        elif isinstance(event, RiskDecision) and event.intent_id in self.awaiting:
            if event.decision != "APPROVED":
                cid, _ = self.awaiting.pop(event.intent_id)
                reasons = "; ".join(event.veto_reasons) if isinstance(event.veto_reasons, list) else str(event.veto_reasons)
                self.queue.mark(cid, "FAILED", f"Risk limits refused the order: {reasons}")
        elif isinstance(event, Fill):
            iid = (event.client_order_id or "").removeprefix("cli_")
            if iid in self.awaiting and event.side == "BUY":
                cid, _ = self.awaiting.pop(iid)
                self.queue.mark(cid, "DONE", f"Bought {event.quantity:.8g} {event.symbol} @ {event.executed_price:.8g} ({event.mode})")

    def _expire_waiting(self, timeout: float = 45.0) -> None:
        now = time.time()
        for iid, (cid, at) in list(self.awaiting.items()):
            if now - at > self.awaiting_timeout.get(iid, timeout):
                self.awaiting.pop(iid)
                self.awaiting_timeout.pop(iid, None)
                self.queue.mark(cid, "FAILED", "Approved by risk but not filled (spread above the limit, position "
                                               "already open, or halted) - see the fleet log")

    # ------------------------------------------------------------------ commands
    async def handle(self, cmd: Dict[str, Any]) -> None:
        kind, p, cid = cmd["kind"], cmd["payload"], cmd["id"]
        if not self.queue.claim(cid):                    # already being executed (or finished): never run twice
            return
        self.handled += 1
        try:
            msg = await getattr(self, "_" + kind.lower())(p, cmd)
            if msg is not None:                           # None = result arrives later (manual buy)
                self.queue.mark(cid, "DONE", msg)
        except CommandError as err:
            self.queue.mark(cid, "FAILED", str(err))
        except Exception as exc:
            logger.exception("[%s] command %s failed", self.name, kind)
            self.queue.mark(cid, "FAILED", f"{type(exc).__name__}: {exc}")
        logger.info("[%s] %s by %s: %s", self.name, kind, cmd.get("actor"), self.queue.get(cid)["status"])
        self._write_control()

    def _price(self, symbol: str) -> float:
        upd = self.data_bot.latest_updates.get(symbol)
        if upd and upd.price > 0:
            return float(upd.price)
        from cryptoscope.execution.fill_model import BookSource
        q = BookSource().quote(symbol)
        if not q:
            raise CommandError(f"No live price for {symbol}")
        return (q[0] + q[1]) / 2

    async def _manual_buy(self, p, cmd):
        sym, usd = str(p["symbol"]).upper(), float(p["usd"])
        stop_pct, target_pct = float(p["stop_pct"]), float(p["target_pct"])
        if usd <= 0 or not 0.005 <= stop_pct <= 0.2 or not 0.002 <= target_pct <= 1.0:
            raise CommandError("Invalid size, stop or target")
        if sym not in self.data_bot.symbols:             # watch it so its stop / target are enforced
            self.data_bot.symbols.append(sym)
        price = await asyncio.to_thread(self._price, sym)
        intent = TradeIntent(strategy_id="manual", symbol=sym, direction="BUY", entry_price=price,
                             stop_loss=float(f"{price * (1 - stop_pct):.8g}"),
                             take_profit=float(f"{price * (1 + target_pct):.8g}"), horizon_bars=0,
                             reasons=[f"Manual order by {cmd.get('actor')}"],
                             metadata={"manual": True, "manual_size_usd": usd, "features": {}})
        # The same pre-trade checks the DebateBot runs for bot trades (daily-loss breaker, drawdown, protections,
        # max positions, one per coin, entry cap, stop distance); manual orders bypass only the LLM debate.
        ok, reasons = self.risk_bot.check_pre_trade_risk(intent)
        if not ok:
            raise CommandError("Risk limits refused the order: " + "; ".join(reasons))
        self.awaiting[intent.intent_id] = (cmd["id"], time.time())
        await self.emit(intent)                          # cached by risk + execution, journalled
        await self.emit(DebateResult(intent_id=intent.intent_id, symbol=sym, verdict="APPROVE", conviction_score=10.0,
                                     bull_thesis="Manual operator order", bear_thesis="",
                                     risk_summary="MANUAL: LLM debate skipped by the operator", fallback_used=False))
        return None

    async def _tv_signal(self, p, cmd):
        sym, sid = str(p["symbol"]).upper(), "tradingview:" + str(p["strategy"])
        if p["action"] == "close":
            if sym not in self.execution_bot.active_positions:
                raise CommandError(f"No open position in {sym}")
            opener = getattr(self.risk_bot, "position_strategy", {}).get(sym)
            if opener != sid:
                raise CommandError(f"{sym} was opened by {opener or 'another strategy'}, not {sid}; not closed")
            price = await asyncio.to_thread(self._price, sym)
            if not await self.execution_bot.close_position_now(sym, price, "TV_CLOSE"):
                raise CommandError(f"Could not close {sym} (see the fleet log)")
            return f"Closed {sym} at market ({sid})"
        stop_pct, target_pct = float(p["stop_pct"]), float(p["target_pct"])
        if not 0.005 <= stop_pct <= 0.2 or not 0.002 <= target_pct <= 1.0:
            raise CommandError("Invalid stop or target")
        if sym in self.execution_bot.active_positions:
            raise CommandError(f"{sym} position already open")
        if self.strategy_bot.is_paused:
            raise CommandError("Bot entries are paused")
        if sym not in self.data_bot.symbols:             # watch it so its stop / target are enforced
            self.data_bot.symbols.append(sym)
        price = await asyncio.to_thread(self._price, sym)
        intent = TradeIntent(strategy_id=sid, symbol=sym, direction="BUY", entry_price=price,
                             stop_loss=float(f"{price * (1 - stop_pct):.8g}"),
                             take_profit=float(f"{price * (1 + target_pct):.8g}"), horizon_bars=0,
                             reasons=[f"TradingView alert {p['strategy']}"],
                             metadata={"source": "tradingview", "features": {}})
        self.awaiting[intent.intent_id] = (cmd["id"], time.time())
        self.awaiting_timeout[intent.intent_id] = 300.0   # the LLM debate can take 60-180 s on CPU
        await self.emit(intent)          # DebateBot runs its pre-checks + debate; RiskBot applies every limit
        return None

    async def _close(self, p, cmd):
        sym = str(p["symbol"]).upper()
        if sym not in self.execution_bot.active_positions:
            raise CommandError(f"No open position in {sym}")
        price = await asyncio.to_thread(self._price, sym)
        closed = await self.execution_bot.close_position_now(sym, price, "MANUAL_CLOSE")
        if not closed:
            raise CommandError(f"Could not close {sym} (see the fleet log)")
        return f"Closed {sym} at market"

    async def _sell_all(self, p, cmd):
        def told(text: str) -> None:
            self._last_heartbeat = time.time()           # a long sale is no hanging bot
            self.queue.progress(cmd["id"], text)
        self.strategy_bot.pause("Selling everything before the stop")
        out = await self.execution_bot.sell_everything(told=told)
        text = f"Sold {out['sold']} trade{'' if out['sold'] == 1 else 's'}"
        if out["left"]:
            raise CommandError(f"{text}. Not sold: {', '.join(out['left'])}")
        return text

    async def _modify(self, p, cmd):
        sym = str(p["symbol"]).upper()
        pos = self.execution_bot.active_positions.get(sym)
        if not pos:
            raise CommandError(f"No open position in {sym}")
        if self.execution_bot.mode != "PAPER":
            raise CommandError("Editing stop / target is PAPER-only: TESTNET stops are exchange orders")
        stop, target = float(p["stop"]), float(p["target"])
        price = await asyncio.to_thread(self._price, sym)
        if not 0 < stop < price < target:
            raise CommandError(f"Need stop < current price ({price:.8g}) < target")
        pos["stop_price"], pos["target_price"] = stop, target
        self.execution_bot._save_position_db(pos)
        return f"{sym}: stop {stop:.8g}, target {target:.8g}"

    async def _pause(self, p, cmd):
        self.strategy_bot.pause(f"Paused by {cmd.get('actor')}")
        return "New bot entries paused (open positions still managed)"

    async def _resume(self, p, cmd):
        self.strategy_bot.resume()
        return "Bot entries resumed"

    async def _add_symbols(self, p, cmd):
        added = [s for s in p["symbols"] if s not in self.data_bot.symbols]
        self.data_bot.symbols.extend(added)
        for s in p["symbols"]:                           # re-added: tradable again, not just exit-managed
            self._exit_only().discard(s)
        return f"Now trading {len(self.data_bot.symbols)} coins" + (f" (+{', '.join(added)})" if added else "")

    async def _remove_symbols(self, p, cmd):
        held = [s for s in p["symbols"] if s in self.execution_bot.active_positions]
        for s in p["symbols"]:
            if s in self.data_bot.symbols and s not in held:
                self.data_bot.symbols.remove(s)
        self._exit_only().update(held)                   # watched for its exit only, dropped once flat
        return (f"Now trading {len(self.data_bot.symbols)} coins" +
                (f"; kept {', '.join(held)} until its open position closes" if held else ""))

    def _exit_only(self) -> set:
        if not isinstance(getattr(self.data_bot, "exit_only", None), set):
            self.data_bot.exit_only = set()
        return self.data_bot.exit_only

    def drop_closed_exit_only(self) -> list:
        """Exit-only coins whose position has closed leave the watch list (they were dropped from the coin list)."""
        gone = [s for s in list(self._exit_only()) if s not in self.execution_bot.active_positions]
        for s in gone:
            self._exit_only().discard(s)
            if s in self.data_bot.symbols:
                self.data_bot.symbols.remove(s)
        if gone:
            logger.info("[%s] %s closed; no longer watched (exit-only coin)", self.name, ", ".join(gone))
        return gone

    # ------------------------------------------------------------------ state for the dashboard
    def _write_control(self) -> None:
        state = {"paused": bool(self.strategy_bot.is_paused), "pause_reason": getattr(self.strategy_bot, "pause_reason", ""),
                 "symbols": list(self.data_bot.symbols), "exit_only": sorted(self._exit_only()),
                 "mode": self.execution_bot.mode, "updated_at": time.time(), "pid": os.getpid(),
                 "run_id": os.environ.get("ZILLERS_FLEET_RUN_ID", "")}
        try:
            self.control_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.control_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(state), encoding="utf-8")
            os.replace(tmp, self.control_file)
        except OSError:
            pass

    def _write_health(self) -> None:
        """Every bot's status, heartbeat age, events and errors, for the LIVE page's workflow strip (no secrets: only
        counters and short state labels; nothing from .env is in any bot's health details)."""
        if self.health_source is None:
            return
        try:
            report = self.health_source()
            now = time.time()
            bots = {}
            for name, h in (report.get("bots") or {}).items():
                status = h.get("status")
                bots[name] = {"status": getattr(status, "value", str(status)),
                              "heartbeat_age_s": round(now - float(h.get("last_heartbeat") or now), 1),
                              "events": h.get("events_processed", 0), "errors": h.get("error_count", 0),
                              "details": _small(h.get("details") or {})}
            state = {"pid": os.getpid(), "run_id": os.environ.get("ZILLERS_FLEET_RUN_ID", ""),
                     "mode": self.execution_bot.mode, "updated_at": now,
                     "status": report.get("status"), "uptime_s": report.get("uptime_seconds"), "bots": bots,
                     "restarts": report.get("restarts") or {}, "loop_lag": report.get("loop_lag") or {}}
            tmp = self.health_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(state, default=str), encoding="utf-8")
            os.replace(tmp, self.health_file)
        except Exception as exc:                          # health reporting never disturbs trading
            logger.debug("[%s] health export failed: %s", self.name, exc)

    def get_health_details(self) -> Dict[str, Any]:
        return {"handled": self.handled, "awaiting": len(self.awaiting)}


def _small(details: Dict[str, Any]) -> Dict[str, Any]:
    """Numbers, booleans, short strings and short lists only (per-symbol maps are summarised by their size)."""
    out: Dict[str, Any] = {}
    for k, v in details.items():
        if isinstance(v, (bool, int, float)):
            out[k] = v
        elif isinstance(v, str):
            out[k] = v[:80]
        elif isinstance(v, (list, tuple, set)):
            out[k] = [str(x)[:24] for x in list(v)[:40]] if len(v) <= 40 else len(v)
        elif isinstance(v, dict):
            out[k] = len(v)
    return out


class CommandError(Exception):
    """A command that was understood but cannot be carried out (message shown to the operator)."""
