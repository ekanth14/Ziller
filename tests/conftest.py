"""Root tests get the same isolation as cryptoscope/tests: never touch production governor state."""
import os

import pytest

from cryptoscope.security.halt_state import GovernorState

# Importing cryptoscope.research.settings copies every .env key that is not already set into os.environ, so a test
# that builds an OrchestratorEngine found the real Telegram token and sent its replayed trades to the owner
# (28 Nov 23:54: "POSITION CLOSED · BTCUSDT (TAKE_PROFIT) +$1,123.85, hold 1s", a candle replay, never a trade).
# Blank (not unset) so that loader leaves them alone; set before any test module is imported, and again per test.
CREDENTIAL_KEYS = ("TELEGRAM_BOT_TOKEN", "TELEGRAM_OWNER_CHAT_ID", "TELEGRAM_OWNER_USER_ID", "TELEGRAM_CHAT_ID",
                   "EXCHANGE_API_KEY", "EXCHANGE_API_SECRET", "BINANCE_TESTNET_API_KEY", "BINANCE_TESTNET_API_SECRET",
                   "BINANCE_LIVE_API_KEY", "BINANCE_LIVE_API_SECRET", "NTFY_TOPIC",
                   # cloud LLM keys (cryptoscope/llm): blank, so the router never falls back to the real .env
                   "OPENROUTER_API_KEY", "GROQ_API_KEY", "GEMINI_API_KEY", "CEREBRAS_API_KEY", "NVIDIA_API_KEY",
                   "MISTRAL_API_KEY")
for _key in CREDENTIAL_KEYS:
    os.environ[_key] = ""


@pytest.fixture(autouse=True)
def isolated_governor_state(tmp_path, monkeypatch):
    path = tmp_path / "governor.db"
    monkeypatch.setenv("GOVERNOR_STATE_DB", str(path))
    monkeypatch.delenv("TRADING_MODE", raising=False)
    monkeypatch.setenv("ZILLERS_ANALYSTS", "0")        # news / market-data analysts make network calls; tests opt in
    monkeypatch.setenv("ZILLERS_ENTRY_MODE", "taker")  # never the live paper account's maker / BNB settings
    monkeypatch.setenv("ZILLERS_BNB_FEES", "0")
    monkeypatch.setenv("ZILLERS_DELISTING_FILTER", "0")  # reads Binance's announcement list; tests opt in
    monkeypatch.setenv("ZILLERS_MEMES", "0")  # meme sleeve fetches live tickers; tests opt in
    monkeypatch.setenv("ZILLERS_CHART_DIGEST", "0")  # debate chart digest fetches live candles; tests opt in
    monkeypatch.setenv("ZILLERS_FACTOR_AGENT", "0")  # daily factor agent fetches 12 coins + asks Ollama
    monkeypatch.setenv("ZILLERS_ENTRY_WATCHDOG", "0")  # no background journal watcher in tests
    monkeypatch.setenv("ZILLERS_FUND_MARKET_REFRESH", "0")  # fund profile liquidity data is a network call
    # every test dashboard (handler_for) would start a learning agent on the live work/runtime; several of them
    # reviewing at once corrupted adapt_state.json (28 Nov 23:39) and wrote lessons from inside a test run
    monkeypatch.setenv("ZILLERS_LEARNING", "0")
    monkeypatch.setenv("ZILLERS_NETPROBE", "0")  # tests fake Ollama / sidecar HTTP; no real port probe first
    monkeypatch.setenv("ZILLERS_FORECAST_BOARD", "0")  # no nightly model run from a test dashboard
    monkeypatch.setenv("ZILLERS_START_OLLAMA", "0")  # never launch the real Ollama from a test dashboard
    monkeypatch.setenv("ZILLERS_FINBERT", "0")  # no live headline scoring into work/runtime from a test dashboard
    monkeypatch.setenv("ZILLERS_LLM_USAGE_FILE", str(tmp_path / "llm_usage.json"))  # never the live LLM ledger
    monkeypatch.setenv("ZILLERS_LLM_DOTENV", str(tmp_path / "no-llm.env"))
    for key in CREDENTIAL_KEYS:              # no real Telegram messages or exchange calls from a test
        monkeypatch.setenv(key, "")
    _no_live_side_effects(monkeypatch, tmp_path)
    from cryptoscope.agents import decision_models
    monkeypatch.setattr(decision_models, "RUNTIME_FILE", tmp_path / "no_sidecar.json")   # never the live sidecar
    GovernorState(path).resume_local_admin(admin_reauthenticated=True, actor="isolated-test-admin")


def _no_live_side_effects(monkeypatch, tmp_path):
    """A test dashboard (handler_for) must not run the live background loops or message the owner.

    - paper grid/DCA bots and price alerts would run on work/runtime/paperbots.db and price_alerts.json;
    - telegram/notify.py falls back to reading .env itself when the environment is blank, and the dashboard and
      FleetManager.notify (a child process no monkeypatch reaches) send through it."""
    monkeypatch.setenv("ZILLERS_PAPER_BOTS", "0")
    monkeypatch.setenv("ZILLERS_PRICE_ALERTS", "0")
    monkeypatch.setenv("ZILLERS_DISCOVERY_SCHEDULER", "0")
    from cryptoscope.telegram import notify
    monkeypatch.setattr(notify.read_config, "__defaults__", (tmp_path / "no-telegram.env",))
    monkeypatch.setattr(notify.configured, "__defaults__", (tmp_path / "no-telegram.env",))
    from cryptoscope.desk.fleet import FleetManager
    monkeypatch.setattr(FleetManager, "notify", lambda self, text: {"ok": False, "error": "Telegram is off in tests"})
