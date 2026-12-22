"""Tests use independent governor databases; never clear production state."""
import os

import pytest
from cryptoscope.security.halt_state import GovernorState

# cryptoscope.research.settings copies .env into os.environ on import; blank the credentials first so no test can
# reach the owner's Telegram or an exchange account (28 Nov 23:54: a candle-replay test sent "POSITION CLOSED ·
# BTCUSDT +$1,123.85" to the owner). Blank, not unset: the loader only fills keys that are missing.
CREDENTIAL_KEYS = ('TELEGRAM_BOT_TOKEN', 'TELEGRAM_OWNER_CHAT_ID', 'TELEGRAM_OWNER_USER_ID', 'TELEGRAM_CHAT_ID',
                   'EXCHANGE_API_KEY', 'EXCHANGE_API_SECRET', 'BINANCE_TESTNET_API_KEY', 'BINANCE_TESTNET_API_SECRET',
                   'BINANCE_LIVE_API_KEY', 'BINANCE_LIVE_API_SECRET', 'NTFY_TOPIC',
                   # cloud LLM keys (cryptoscope/llm): blank, so the router never falls back to the real .env
                   'OPENROUTER_API_KEY', 'GROQ_API_KEY', 'GEMINI_API_KEY', 'CEREBRAS_API_KEY', 'NVIDIA_API_KEY',
                   'MISTRAL_API_KEY')
for _key in CREDENTIAL_KEYS:
    os.environ[_key] = ''


@pytest.fixture(autouse=True)
def isolated_governor_state(tmp_path, monkeypatch):
    path = tmp_path / 'governor.db'
    monkeypatch.setenv('GOVERNOR_STATE_DB', str(path))
    monkeypatch.delenv('TRADING_MODE', raising=False)
    monkeypatch.setenv('ZILLERS_ANALYSTS', '0')  # analysts make network calls; tests opt in
    monkeypatch.setenv('ZILLERS_ENTRY_MODE', 'taker')  # never the live paper account's maker / BNB settings
    monkeypatch.setenv('ZILLERS_BNB_FEES', '0')
    monkeypatch.setenv('ZILLERS_DELISTING_FILTER', '0')  # reads Binance's announcement list; tests opt in
    monkeypatch.setenv('ZILLERS_MEMES', '0')  # meme sleeve fetches live tickers; tests opt in
    monkeypatch.setenv('ZILLERS_CHART_DIGEST', '0')  # debate chart digest fetches live candles; tests opt in
    monkeypatch.setenv('ZILLERS_FACTOR_AGENT', '0')  # daily factor agent fetches 12 coins + asks Ollama
    monkeypatch.setenv('ZILLERS_ENTRY_WATCHDOG', '0')  # no background journal watcher in tests
    monkeypatch.setenv('ZILLERS_FUND_MARKET_REFRESH', '0')  # fund profile liquidity data is a network call
    monkeypatch.setenv('ZILLERS_NETPROBE', '0')  # tests fake Ollama / sidecar HTTP; no real port probe first
    monkeypatch.setenv('ZILLERS_FORECAST_BOARD', '0')  # no nightly model run from a test dashboard
    monkeypatch.setenv('ZILLERS_START_OLLAMA', '0')  # never launch the real Ollama from a test dashboard
    monkeypatch.setenv('ZILLERS_FINBERT', '0')  # no live headline scoring into work/runtime from a test dashboard
    monkeypatch.setenv('ZILLERS_LEARNING', '0')  # no learning agent on the live work/runtime from test dashboards
    monkeypatch.setenv('ZILLERS_LLM_USAGE_FILE', str(tmp_path / 'llm_usage.json'))  # never the live LLM ledger
    monkeypatch.setenv('ZILLERS_LLM_DOTENV', str(tmp_path / 'no-llm.env'))
    for key in CREDENTIAL_KEYS:  # no real Telegram messages or exchange calls from a test
        monkeypatch.setenv(key, '')
    # test dashboards: no paper bots / price alerts / discovery on the live work/runtime, and the notify sender
    # (which falls back to reading .env itself) and FleetManager.notify (a child process) never reach Telegram
    monkeypatch.setenv('ZILLERS_PAPER_BOTS', '0')
    monkeypatch.setenv('ZILLERS_PRICE_ALERTS', '0')
    monkeypatch.setenv('ZILLERS_DISCOVERY_SCHEDULER', '0')
    from cryptoscope.telegram import notify
    monkeypatch.setattr(notify.read_config, '__defaults__', (tmp_path / 'no-telegram.env',))
    monkeypatch.setattr(notify.configured, '__defaults__', (tmp_path / 'no-telegram.env',))
    from cryptoscope.desk.fleet import FleetManager
    monkeypatch.setattr(FleetManager, 'notify', lambda self, text: {'ok': False, 'error': 'Telegram is off in tests'})
    from cryptoscope.agents import decision_models
    monkeypatch.setattr(decision_models, 'RUNTIME_FILE', tmp_path / 'no_sidecar.json')  # never the live sidecar
    GovernorState(path).resume_local_admin(admin_reauthenticated=True, actor='isolated-test-admin')


# --- Optional parquet engine guard -------------------------------------------
# Some research tests need a working pandas parquet engine (pyarrow or
# fastparquet). On machines where neither can be imported (e.g. blocked DLL or
# NumPy/pyarrow ABI mismatch) skip them with a clear reason instead of failing.
def _parquet_engine_available() -> bool:
    try:
        import io

        import pandas as pd

        pd.DataFrame({"a": [1]}).to_parquet(io.BytesIO())
        return True
    except Exception:
        return False


_PARQUET_TESTS = {
    "test_data_integrity_pass",
    "test_data_integrity_detects_gaps_and_anomalies",
    "test_duckdb_parquet_evaluation",
    "test_talib_precision_evaluation",
    "test_drex_license_and_evaluation",
}


# Tests that depend on gitignored local data (work/crypto_candles.db,
# data/parquet_klines), live exchange network access, or the Playwright browser
# cannot run on a clean CI runner. They are skipped when CI=true.
_CI_UNAVAILABLE_PREFIXES = (
    "test_binance_testnet_live_",
    "test_binance_testnet_auth_failure_semantics",
)
_CI_UNAVAILABLE_TESTS = {
    "test_01_real_market_candles_present",
    "test_03_monte_carlo_odds_simulation_with_real_candles",
    "test_04_multi_agent_deliberation_consensus",
    "test_09_listings_filter_unlisted_tokens",
    "test_10_stat_arb_and_volatility_quant_engine",
    "test_real_candle_replay_full_pipeline",
    "test_duckdb_parquet_evaluation",
    "test_talib_precision_evaluation",
    "test_drex_license_and_evaluation",
    "test_agents_deliberate_endpoint",
    "test_quant_orderflow_endpoint",
    "test_quant_pairs_endpoint",
    "test_quant_volatility_endpoint",
}


def pytest_collection_modifyitems(config, items):
    import os

    import pytest

    if os.environ.get("CI", "").lower() == "true":
        ci_skip = pytest.mark.skip(reason="Requires local market data, live exchange access or browsers unavailable on CI")
        for item in items:
            if item.name in _CI_UNAVAILABLE_TESTS or item.name.startswith(_CI_UNAVAILABLE_PREFIXES):
                item.add_marker(ci_skip)

    if not _parquet_engine_available():
        skip = pytest.mark.skip(reason="No usable parquet engine (pyarrow/fastparquet) in this environment")
        for item in items:
            if item.name in _PARQUET_TESTS:
                item.add_marker(skip)
    # These evaluations read downloaded Parquet candles; no bundled/offline data is shipped.
    from pathlib import Path

    klines = Path(__file__).resolve().parents[2] / "data" / "parquet_klines" / "1h"
    if not (klines.is_dir() and any(klines.glob("*.parquet"))):
        skip = pytest.mark.skip(reason="No downloaded Parquet klines (run research/multi_coin/kline_downloader)")
        for item in items:
            if item.name in {"test_duckdb_parquet_evaluation", "test_talib_precision_evaluation",
                             "test_drex_license_and_evaluation"}:
                item.add_marker(skip)
    if not _quantstats_available():
        skip = pytest.mark.skip(reason="quantstats not installed (requires numpy<2)")
        for item in items:
            if item.name == "test_quantstats_tearsheet_evaluation":
                item.add_marker(skip)


def _quantstats_available() -> bool:
    try:
        import quantstats  # noqa: F401

        return True
    except Exception:
        return False
