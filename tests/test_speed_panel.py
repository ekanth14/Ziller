"""System page, Speed panel: how old the prices are and how long a trade idea takes to become an order."""
import asyncio
import json
import sqlite3
import threading
from http.server import ThreadingHTTPServer
from urllib.request import urlopen

import pytest

from cryptoscope.desk.speed import speed_report

NOW = 1_000_000.0


def _journal(path, ideas):
    """ideas: (seconds ago, AI answer after s, order after another s or None)"""
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE trade_intents (timestamp REAL, intent_id TEXT)")
        db.execute("CREATE TABLE debates (timestamp REAL, intent_id TEXT, risk_summary TEXT)")
        db.execute("CREATE TABLE orders (timestamp REAL, intent_id TEXT, side TEXT)")
        for i, (ago, ai, order) in enumerate(ideas):
            t = NOW - ago
            db.execute("INSERT INTO trade_intents VALUES (?,?)", (t, str(i)))
            if ai is not None:
                why = "Risk pre-checks failed: ['FUND_SPENT']" if ai < 1 else "Trend intact"
                db.execute("INSERT INTO debates VALUES (?,?,?)", (t + ai, str(i), why))
            if order is not None:
                db.execute("INSERT INTO orders VALUES (?,?,'BUY')", (t + ai + order, str(i)))
    db.close()
    return path


HEALTH = {"bots": {"data_bot": {"details": {"price_age": {"coins": 65, "without": 1, "oldest_s": 14.2}}},
                   "execution_bot": {"details": {"active_positions_count": 9, "seconds_since_exit_check": 1.4,
                                                 "price_moved_skips": 2}}}}


def test_it_measures_the_ai_and_the_order_from_the_trade_records(tmp_path):
    ideas = [(3600, s, 0.1) for s in (10, 12, 14, 16, 18, 20, 22, 24, 26, 40)] + [(3600, None, None)]
    r = speed_report(_journal(tmp_path / "j.db", ideas), HEALTH, NOW)
    assert r["ai"] == {"n": 10, "typical_s": 20.0, "slow_s": 26.0}                 # 9 of 10 within 26 s
    assert r["order"]["n"] == 10 and r["order"]["typical_s"] == 0.1
    assert r["prices"] == {"coins": 65, "without": 1, "oldest_s": 14.2}
    assert r["exits"] == {"every_s": 3.0, "last_s": 1.4, "open": 9} and r["price_moved_skips"] == 2


def test_ideas_the_risk_checks_refuse_are_not_ai_answers(tmp_path):
    """They are refused in a fraction of a second without asking the AI: counting them made it look 28 times faster."""
    r = speed_report(_journal(tmp_path / "j.db", [(60, 0.03, None)] * 9 + [(60, 14, 0.2)]), HEALTH, NOW)
    assert r["ai"] == {"n": 1, "typical_s": 14.0, "slow_s": 14.0}


def test_only_the_last_24_hours_count(tmp_path):
    r = speed_report(_journal(tmp_path / "j.db", [(90_000, 500, 1), (60, 14, 0.2)]), HEALTH, NOW)
    assert r["ai"] == {"n": 1, "typical_s": 14.0, "slow_s": 14.0}


@pytest.mark.parametrize("health", [None, {}, {"bots": {"data_bot": {"details": {}}}}])
def test_without_a_fleet_or_records_it_says_nothing_instead_of_guessing(tmp_path, health):
    r = speed_report(tmp_path / "missing.db", health, NOW)
    assert r["ai"]["n"] == 0 and r["ai"]["typical_s"] is None
    assert r["prices"] is None and r["exits"] is None
    assert not (tmp_path / "missing.db").exists()


def test_the_fleet_reports_when_it_last_checked_the_open_trades(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from cryptoscope.orchestrator.engine import OrchestratorEngine
    from tests.test_live_prices import Binance, _hold
    eng = OrchestratorEngine(mode="PAPER", work_dir=str(tmp_path / "runtime"), symbols=["ADAUSDT"])
    eng.live_prices.fetch = Binance(ADAUSDT=1.001)
    last = lambda: eng.execution_bot.get_health_details()["seconds_since_exit_check"]  # noqa: E731
    assert last() is None
    _hold(eng)
    eng.live_prices.fetch.fail = OSError("no network")
    asyncio.run(eng.check_exits())
    assert last() is None                                                          # no price, so nothing was checked
    eng.live_prices.fetch.fail = None
    asyncio.run(eng.check_exits())
    assert 0 <= last() < 5


def test_the_system_page_shows_it(tmp_path, monkeypatch):
    from pathlib import Path
    from cryptoscope.auth.security import AccountLockoutManager, RateLimiter
    from cryptoscope.auth.store import AuthStore
    from cryptoscope.dashboard.__main__ import handler_for
    from cryptoscope.dashboard.data import DashboardData
    from cryptoscope.market_data.aggregator import MarketDataAggregator
    from cryptoscope.orchestrator.engine import OrchestratorEngine
    from cryptoscope.desk import speed
    assert speed.EXIT_CHECK_S == OrchestratorEngine.EXIT_CHECK_S
    for name, value in (("OLLAMA_HOST", "http://127.0.0.1:9"), ("ZILLERS_START_OLLAMA", "0"), ("ZILLERS_DISCOVERY_SCHEDULER", "0"),
                        ("ZILLERS_PRICE_ALERTS", "0")):
        monkeypatch.setenv(name, value)
    data = DashboardData(Path(__file__).resolve().parents[1], {"symbols": ["BTCUSDT"], "interval": "15m", "model": "m",
                         "ollama_url": "http://127.0.0.1:9", "model_timeout_seconds": 1, "model_max_output_tokens": 10,
                         "model_thinking": False})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(data, AuthStore(tmp_path / "auth.db"), RateLimiter(limit=50, window_sec=60),
                                                            AccountLockoutManager(), None, MarketDataAggregator(["BTCUSDT"])))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        with urlopen(base + "/api/system/speed", timeout=30) as r:
            assert set(json.load(r)) == {"prices", "exits", "ai", "order", "price_moved_skips", "hours"}
        with urlopen(base + "/system", timeout=30) as r:
            assert 'id="speed"' in r.read().decode()
    finally:
        srv.shutdown()
        srv.server_close()
