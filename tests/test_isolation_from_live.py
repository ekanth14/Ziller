"""Tests never reach the owner's Telegram or exchange accounts.

Regression for 28 Nov 23:54: cryptoscope/tests/test_multi_bot_e2e.py replays stored BTCUSDT candles through a full
PAPER OrchestratorEngine. Importing cryptoscope.research.settings had copied the real TELEGRAM_BOT_TOKEN and owner
chat id from .env into the test process, so the replay's simulated close ("POSITION CLOSED · BTCUSDT (TAKE_PROFIT)
+$1,123.85, hold 1s") was sent to the owner's phone. It was never a trade, so it was never on the P&L page.
"""
import os


def test_the_env_loader_cannot_bring_real_credentials_into_a_test():
    from cryptoscope.research import settings
    settings.load_env_file(settings.ROOT / ".env")       # what importing it does
    for key in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_OWNER_CHAT_ID", "BINANCE_TESTNET_API_KEY", "BINANCE_TESTNET_API_SECRET",
                "BINANCE_LIVE_API_KEY", "BINANCE_LIVE_API_SECRET"):
        assert os.environ.get(key) == "", key


def test_a_full_engine_in_a_test_sends_nothing_to_telegram(tmp_path):
    from cryptoscope.research import settings
    settings.load_env_file(settings.ROOT / ".env")
    from cryptoscope.orchestrator.engine import OrchestratorEngine
    engine = OrchestratorEngine(mode="PAPER", work_dir=str(tmp_path), symbols=["BTCUSDT"])
    assert not engine.telegram.token and engine.telegram.owner_chat_id is None
    assert engine.notifier_bot.dispatch_callback != engine.telegram.send_alert


def test_the_dashboard_sender_and_fleet_notify_cannot_reach_telegram():
    """notify.py reads .env itself when the environment is blank; FleetManager.notify runs it as a child process."""
    from pathlib import Path
    from cryptoscope.desk.fleet import FleetManager
    from cryptoscope.telegram import notify
    assert notify.send("from a test")["ok"] is False and "not configured" in notify.send("x")["error"]
    assert notify.configured()["configured"] is False
    assert FleetManager(Path(".")).notify("from a test")["ok"] is False
    assert os.environ.get("ZILLERS_PAPER_BOTS") == "0" and os.environ.get("ZILLERS_PRICE_ALERTS") == "0"
