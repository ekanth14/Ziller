"""Telegram Autonomous Trading Gateway.

Provides secure, whitelisted remote control and institutional alert dispatching
for the ZILLERS multi-bot autonomous trading fleet.
"""

import asyncio
import logging
import os
import time
from typing import Any, Dict, List, Optional

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest, Forbidden, InvalidToken, RetryAfter
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

logger = logging.getLogger("cryptoscope.telegram.gateway")


class TelegramGateway:
    """Institutional Telegram gateway interface for ZILLERS.

    Security Policies:
    - Whitelist strict check: Only TELEGRAM_OWNER_CHAT_ID is processed; all other users are silently ignored.
    - Safety invariant: Risk limits and autonomy modes CANNOT be elevated or switched to LIVE via Telegram.
    - Destructive actions (/flatten, /resume) require explicit two-step confirmation.
    - Offline tolerance: If Telegram API is unreachable, trading proceeds unaffected and alerts buffer locally.
    """

    # Sentinel so we can distinguish 'not passed' from explicitly passing None
    _UNSET = object()

    def __init__(
        self,
        token: Optional[str] = None,
        owner_chat_id: Optional[int | str] = None,
        owner_user_id=_UNSET,
        supervisor=None,
        strategy_bot=None,
        risk_bot=None,
        execution_bot=None,
        journal_bot=None,
        notifier_bot=None,
    ):
        self.token = token or os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        raw_owner = owner_chat_id or os.environ.get("TELEGRAM_OWNER_CHAT_ID", "").strip()
        try:
            self.owner_chat_id: Optional[int] = int(raw_owner) if raw_owner else None
        except ValueError:
            self.owner_chat_id = None

        # owner_user_id: use explicit constructor arg when provided; fall back to env
        if owner_user_id is not TelegramGateway._UNSET:
            self.owner_user_id: Optional[int] = owner_user_id
        else:
            raw_owner_user = os.environ.get("TELEGRAM_OWNER_USER_ID", "").strip()
            try:
                self.owner_user_id = int(raw_owner_user) if raw_owner_user else None
            except ValueError:
                self.owner_user_id = None

        self.supervisor = supervisor
        self.strategy_bot = strategy_bot
        self.risk_bot = risk_bot
        self.execution_bot = execution_bot
        self.journal_bot = journal_bot
        self.notifier_bot = notifier_bot

        self.app: Optional[Application] = None
        self._running = False
        from cryptoscope.security.halt_state import GovernorState
        self.halt_state = GovernorState()


    def is_authorized(self, update: Update) -> bool:
        """Check if message originated from the whitelisted owner, verifying BOTH chat ID and user ID.

        Security policy: both TELEGRAM_OWNER_CHAT_ID and TELEGRAM_OWNER_USER_ID must match
        when both are configured. This prevents a group-chat member who shares the same
        chat_id from impersonating the owner.
        """
        if not self.owner_chat_id or self.owner_user_id is None:
            logger.warning("[TelegramGateway] OWNER_CHAT_ID not configured. Denying all requests.")
            return False
        if not update.effective_chat or update.effective_chat.id != self.owner_chat_id:
            user = update.effective_user.username if update.effective_user else "unknown"
            cid = update.effective_chat.id if update.effective_chat else "unknown"
            logger.warning("[TelegramGateway] Unauthorized access attempt by %s (chat_id=%s). Silently dropped.", user, cid)
            return False
        # Additionally verify user ID when configured (prevents group-member impersonation)
        if self.owner_user_id is not None:
            effective_uid = update.effective_user.id if update.effective_user else None
            if effective_uid != self.owner_user_id:
                user = update.effective_user.username if update.effective_user else "unknown"
                logger.warning(
                    "[TelegramGateway] Unauthorized user ID %s (%s) in owner chat. Silently dropped.",
                    effective_uid, user
                )
                return False
        return True

    @property
    def kill_switch_active(self):
        return self.halt_state.snapshot()['halted']

    @kill_switch_active.setter
    def kill_switch_active(self, value):
        if value is not True:
            raise PermissionError('Telegram cannot clear an emergency halt')
        self.halt_state.halt('Owner Telegram emergency halt', 'telegram-owner')

    def build_application(self) -> Optional[Application]:
        """Construct python-telegram-bot Application instance with command handlers."""
        if not self.token:
            logger.warning("[TelegramGateway] TELEGRAM_BOT_TOKEN missing. Gateway running in disabled mode.")
            return None

        if not self.owner_chat_id or self.owner_user_id is None:
            raise ValueError('Both Telegram owner settings are required')

        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)
        builder = Application.builder().token(self.token)
        from cryptoscope.telegram import net
        if net.prefer_ipv4():   # the IPv6 route to api.telegram.org drops ~1 connection in 3 here (telegram/net.py)
            builder = builder.request(net.ptb_request()).get_updates_request(net.ptb_request(pool_size=1))
        app = builder.build()

        app.add_handler(CommandHandler("start", self.cmd_start))
        app.add_handler(CommandHandler("status", self.cmd_status))
        app.add_handler(CommandHandler("positions", self.cmd_positions))
        app.add_handler(CommandHandler("pnl", self.cmd_pnl))
        app.add_handler(CommandHandler("pause", self.cmd_pause))
        app.add_handler(CommandHandler("resume", self.cmd_resume))
        app.add_handler(CommandHandler("kill", self.cmd_kill))
        app.add_handler(CommandHandler("flatten", self.cmd_flatten))
        app.add_handler(CommandHandler("mode", self.cmd_prohibited_security_action))
        app.add_handler(CommandHandler("risk", self.cmd_prohibited_security_action))
        app.add_handler(CallbackQueryHandler(self.handle_callback_query))

        self.app = app
        return app

    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self.is_authorized(update):
            return
        msg = (
            "🤖 <b>ZILLERS AUTONOMOUS TRADING TERMINAL</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "Owner authenticated.\n\n"
            "<b>Available Commands:</b>\n"
            "/status - Inspect micro-bot health & state\n"
            "/positions - View active working positions\n"
            "/pnl - View performance analytics & metrics\n"
            "/pause - Pause strategy signal generation\n"
            "/flatten - Liquidate all open positions\n"
            "/kill - Trigger emergency order cancellation\n"
            "━━━━━━━━━━━━━━━━━━━"
        )
        keyboard = [
            [
                InlineKeyboardButton("⏸️ Pause Strategy", callback_data="action_pause"),
                InlineKeyboardButton("🛑 Emergency Flatten", callback_data="req_flatten")
            ],
            [
                InlineKeyboardButton("📊 Status", callback_data="action_status"),
                InlineKeyboardButton("📈 PnL", callback_data="action_pnl")
            ]
        ]
        await update.message.reply_html(msg, reply_markup=InlineKeyboardMarkup(keyboard))

    async def cmd_status(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self.is_authorized(update):
            return
        status_text = self._format_status_text()
        await update.message.reply_html(status_text)

    def _format_status_text(self) -> str:
        lines = [
            "⚡ <b>ZILLERS FLEET HEALTH & STATUS</b>",
            "━━━━━━━━━━━━━━━━━━━"
        ]
        mode = getattr(self.execution_bot, "mode", "PAPER") if self.execution_bot else "UNKNOWN"
        lines.append(f"🌐 <b>Autonomy Mode:</b> <code>{mode}</code>")
        
        paused = getattr(self.strategy_bot, "paused", False) if self.strategy_bot else False
        lines.append(f"🚦 <b>Trading State:</b> {'⏸️ PAUSED' if paused else '▶️ RUNNING'}")

        if self.supervisor:
            report = self.supervisor.health_report()
            lines.append(f"🤖 <b>Fleet Health:</b> {report.get('healthy_bots_count', 0)}/{report.get('total_bots_count', 0)} Healthy")
            lines.append("━━━━━━━━━━━━━━━━━━━")
            for name, details in report.get("bots", {}).items():
                icon = "🟢" if details.get("status") == "HEALTHY" else "🔴"
                lines.append(f"{icon} <b>{name}</b>: {details.get('status')} (err: {details.get('error_count', 0)})")
        else:
            lines.append("⚠️ Supervisor not linked.")

        lines.append("━━━━━━━━━━━━━━━━━━━")
        return "\n".join(lines)

    async def cmd_positions(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self.is_authorized(update):
            return
        if not self.execution_bot:
            await update.message.reply_html("⚠️ ExecutionBot not attached.")
            return

        positions = self.execution_bot.active_positions
        if not positions:
            await update.message.reply_html("📭 <b>No active positions open.</b>")
            return

        lines = [
            f"💼 <b>OPEN POSITIONS ({len(positions)})</b>",
            "━━━━━━━━━━━━━━━━━━━"
        ]
        for sym, pos in positions.items():
            side_emoji = "🟢" if pos.get("side") == "BUY" else "🔴"
            lines.append(
                f"{side_emoji} <b>{sym} ({pos.get('side')})</b>\n"
                f"  • Qty: {pos.get('quantity')}\n"
                f"  • Entry: ${pos.get('entry_price', 0.0):,.4f}\n"
                f"  • Stop: ${pos.get('stop_price', 0.0):,.4f} [Exchange Gated]\n"
                f"  • Target: ${pos.get('target_price', 0.0):,.4f}"
            )
        lines.append("━━━━━━━━━━━━━━━━━━━")
        await update.message.reply_html("\n".join(lines))

    async def cmd_pnl(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self.is_authorized(update):
            return
        if not self.journal_bot:
            await update.message.reply_html("⚠️ JournalBot not attached.")
            return

        report = self.journal_bot.generate_report(period="daily")
        await update.message.reply_html(report)

    async def cmd_pause(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self.is_authorized(update):
            return
        if self.strategy_bot:
            self.strategy_bot.pause("Paused by owner via Telegram")
            keyboard = [[InlineKeyboardButton("▶️ Resume Trading", callback_data="req_resume")]]
            await update.message.reply_html(
                "⏸️ <b>Strategy signal generation PAUSED.</b>\nActive positions remain protected with existing stops.",
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
        else:
            await update.message.reply_html("⚠️ StrategyBot not linked.")

    async def cmd_resume(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self.is_authorized(update):
            return
        args = context.args or []

        # SECURITY INVARIANT: After /kill, Telegram can NEVER lift the halt.
        # Resumption requires local dashboard admin re-authentication only.
        if self.kill_switch_active:
            logger.warning("[TelegramGateway] Telegram resume attempt while kill switch active. BLOCKED.")
            await update.message.reply_html(
                "⛔ <b>KILL SWITCH LOCKED — TELEGRAM CANNOT RESUME:</b>\n"
                "The emergency halt can only be lifted via the local dashboard\n"
                "with admin re-authentication. This channel cannot clear a kill."
            )
            return

        if "confirm" in [a.lower() for a in args]:
            if self.strategy_bot:
                self.strategy_bot.resume()
                await update.message.reply_html("▶️ <b>Strategy execution RESUMED successfully.</b>")
            else:
                await update.message.reply_html("⚠️ StrategyBot not linked.")
        else:
            keyboard = [
                [
                    InlineKeyboardButton("✅ Confirm Resume", callback_data="confirm_resume"),
                    InlineKeyboardButton("❌ Cancel", callback_data="cancel_action")
                ]
            ]
            await update.message.reply_html(
                "⚠️ <b>Confirm Resume:</b> Re-enabling autonomous signal submission.\n"
                "Type <code>/resume confirm</code> or tap below:",
                reply_markup=InlineKeyboardMarkup(keyboard)
            )

    async def cmd_flatten(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self.is_authorized(update):
            return
        args = context.args or []
        if "confirm" in [a.lower() for a in args]:
            if self.execution_bot:
                count = await self.execution_bot.flatten_all_positions(reason="Owner Telegram /flatten confirm")
                await update.message.reply_html(f"🛑 <b>FLATTEN COMPLETE:</b> Closed {count} positions immediately.")
            else:
                await update.message.reply_html("⚠️ ExecutionBot not linked.")
        else:
            keyboard = [
                [
                    InlineKeyboardButton("🛑 Confirm FLATTEN ALL", callback_data="confirm_flatten"),
                    InlineKeyboardButton("❌ Cancel", callback_data="cancel_action")
                ]
            ]
            await update.message.reply_html(
                "🚨 <b>WARNING: IMMEDIATE LIQUIDATION REQUESTED</b>\n"
                "This will market-close all active positions across the portfolio.\n"
                "Type <code>/flatten confirm</code> or tap below to proceed:",
                reply_markup=InlineKeyboardMarkup(keyboard)
            )

    async def cmd_kill(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self.is_authorized(update):
            return
        self.kill_switch_active = True
        if self.strategy_bot:
            self.strategy_bot.pause("Emergency KILL by owner via Telegram")
        if self.execution_bot:
            await self.execution_bot.emergency_protect_positions("Emergency KILL triggered via Telegram")
        await update.message.reply_html(
            "🚨 <b>EMERGENCY KILL ACTIVATED:</b>\n"
            "• All autonomous trading is hard halted.\n"
            "• StrategyBot paused.\n"
            "• Open positions stops tightened to break-even/entry.\n"
            "• Pending entries vetoed.\n\n"
            "🔒 <b>SECURITY LOCK:</b> Resumption requires local dashboard admin re-authentication.\n"
            "Telegram cannot lift this halt."
        )

    async def cmd_prohibited_security_action(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Reject any attempt to change mode or raise risk limits via Telegram."""
        if not self.is_authorized(update):
            return
        await update.message.reply_html(
            "⛔ <b>SECURITY INVARIANT VIOLATION:</b>\n"
            "Telegram commands are strictly prohibited from altering Autonomy Modes (e.g. switching to LIVE) "
            "or elevating Risk Limits. Live trading activation requires local terminal re-authentication "
            "and completion of all 5 institutional safety gates."
        )

    async def handle_callback_query(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle inline button actions."""
        if not self.is_authorized(update):
            return
        query = update.callback_query
        await query.answer()

        data = query.data
        if data == "action_pause":
            if self.strategy_bot:
                self.strategy_bot.pause("Paused via inline Telegram button")
                await query.edit_message_text("⏸️ Strategy signal generation PAUSED.")
        elif data == "req_resume":
            keyboard = [
                [
                    InlineKeyboardButton("✅ Confirm Resume", callback_data="confirm_resume"),
                    InlineKeyboardButton("❌ Cancel", callback_data="cancel_action")
                ]
            ]
            await query.edit_message_text(
                "⚠️ Confirm resumption of autonomous signal execution:",
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
        elif data == "confirm_resume":
            if self.kill_switch_active:
                await query.edit_message_text(
                    "⛔ RESUME BLOCKED: Emergency kill switch is engaged.\n"
                    "Use the local dashboard admin re-authentication to lift this halt.\n"
                    "Telegram cannot resume after /kill."
                )
            elif self.strategy_bot:
                self.strategy_bot.resume()
                await query.edit_message_text("▶️ Strategy execution RESUMED successfully.")
        elif data == "req_flatten":
            keyboard = [
                [
                    InlineKeyboardButton("🛑 Confirm FLATTEN ALL", callback_data="confirm_flatten"),
                    InlineKeyboardButton("❌ Cancel", callback_data="cancel_action")
                ]
            ]
            await query.edit_message_text(
                "🚨 <b>WARNING: Immediate Position Liquidation</b>\nMarket-close all active positions?",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
        elif data == "confirm_flatten":
            if self.execution_bot:
                count = await self.execution_bot.flatten_all_positions(reason="Owner Telegram inline button confirm")
                await query.edit_message_text(f"🛑 FLATTEN COMPLETE: Market closed {count} positions.")
        elif data == "action_status":
            await query.message.reply_html(self._format_status_text())
        elif data == "action_pnl":
            if self.journal_bot:
                await query.message.reply_html(self.journal_bot.generate_report(period="daily"))
        elif data == "cancel_action":
            await query.edit_message_text("❌ Action cancelled.")

    async def send_alert(self, text: str) -> bool:
        """Deliver alert to owner chat. Raises ConnectionError if Telegram API fails."""
        if not self.app or not self.token or not self.owner_chat_id:
            # Cannot deliver via network
            raise ConnectionError("Telegram bot application is not active or unconfigured.")

        # A connection to api.telegram.org fails now and then on this network (seen at fleet start and on single
        # alerts, with the same message going through a second later), so a network error is retried twice before
        # the notifier spools the message. Telegram refusing the message (bad HTML, blocked bot) is not retried.
        last: Optional[BaseException] = None
        for attempt, pause in enumerate((0.0, 2.0, 5.0)):
            if pause:
                await asyncio.sleep(pause)
            try:
                await self.app.bot.send_message(
                    chat_id=self.owner_chat_id,
                    text=text,
                    parse_mode="HTML"
                )
                if attempt:
                    logger.info('[TelegramGateway] Delivered on retry %d after: %s', attempt, self.describe_error(last))
                return True
            except RetryAfter as exc:
                last = exc
                if float(getattr(exc, "retry_after", 60) or 60) > 10:
                    break
                await asyncio.sleep(float(exc.retry_after))
            except (BadRequest, Forbidden, InvalidToken) as exc:
                last = exc
                break
            except Exception as exc:  # network: retry
                last = exc
        logger.warning('[TelegramGateway] Network delivery failed: %s', self.describe_error(last))
        raise ConnectionError(f'Telegram network delivery failed ({type(last).__name__})') from None

    @staticmethod
    def describe_error(exc: Optional[BaseException]) -> str:
        """Error TYPES only (e.g. "NetworkError <- ConnectError"): enough to tell a dropped connection from a timeout
        or a refused message, without echoing transport text, which can carry the token URL or message content."""
        if exc is None:
            return "unknown error"
        chain, e = [], exc
        while e is not None and len(chain) < 4:
            chain.append(type(e).__name__)
            e = e.__cause__ or e.__context__
        return " <- ".join(chain)
