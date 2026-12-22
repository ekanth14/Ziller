"""TradingView webhook: secret (hash only), parsing, dedup, host check, and the signal going through debate + risk."""
import asyncio
import json
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from cryptoscope.desk import tradingview as tv
from cryptoscope.orchestrator.commands import CommandQueue
from cryptoscope.orchestrator.events import DebateResult, TradeIntent


@pytest.fixture(autouse=True)
def tv_file(tmp_path, monkeypatch):
    monkeypatch.setattr(tv, "FILE", tmp_path / "tradingview.json")
    tv._recent.clear()
    return tmp_path / "tradingview.json"


def test_secret_is_stored_only_as_a_hash_and_verified(tv_file):
    assert not tv.configured() and not tv.verify("anything")
    secret = tv.new_secret()
    stored = tv_file.read_text()
    assert secret not in stored and "secret_sha256" in stored
    assert tv.configured() and tv.verify(secret)
    assert not tv.verify(secret + "x") and not tv.verify("") and not tv.verify(None) and not tv.verify(123)
    tv.main(["--off"])
    assert not tv.verify(secret) and not tv.configured()


def test_hosts_cli_and_allowed_hosts():
    tv.main(["--host", "https://Abc.ngrok-free.app/"])
    assert tv.allowed_hosts(8920) == {"localhost:8920", "127.0.0.1:8920", "abc.ngrok-free.app"}
    with pytest.raises(SystemExit):
        tv.main(["--host", "bad host/../x"])
    tv.main(["--clear-hosts"])
    assert tv.allowed_hosts(1) == {"localhost:1", "127.0.0.1:1"}


def test_parse_validates_and_never_returns_the_secret():
    sig = tv.parse({"secret": "s", "action": "BUY", "symbol": "BINANCE:solusdt", "strategy": "My_RSI", "stop_pct": 1.5})
    assert sig == {"action": "buy", "symbol": "SOLUSDT", "strategy": "my_rsi", "stop_pct": 0.015, "target_pct": 0.04}
    assert tv.parse({"action": "close", "symbol": "XRPUSDT"}) == {"action": "close", "symbol": "XRPUSDT", "strategy": "alert"}
    for bad in ({"action": "sell", "symbol": "XRPUSDT"}, {"action": "buy", "symbol": "XRPBTC"},
                {"action": "buy", "symbol": "XRPUSDT", "stop_pct": 50}, {"action": "buy", "symbol": "XRPUSDT", "strategy": "a b"}):
        with pytest.raises(ValueError):
            tv.parse(bad)


def test_duplicates_within_a_minute_are_ignored():
    sig = {"action": "buy", "symbol": "XRPUSDT", "strategy": "x"}
    assert not tv.is_duplicate(sig, now=1000) and tv.is_duplicate(sig, now=1030)
    assert not tv.is_duplicate({**sig, "symbol": "ADAUSDT"}, now=1030)
    assert not tv.is_duplicate(sig, now=1100)


# ---------------------------------------------------------------- CommandBot handling
def _fleet(tmp_path):
    from tests.test_manual_trading import _fleet as manual_fleet
    return manual_fleet(tmp_path)


def test_tv_buy_becomes_an_ordinary_idea_that_the_debate_can_reject(tmp_path):
    bus, cmd, q, strat, risk, ex = _fleet(tmp_path)
    seen = []

    async def go():
        orig = cmd.emit

        async def spy(ev):
            seen.append(ev)
            await orig(ev)
        cmd.emit = spy
        cid = q.submit("TV_SIGNAL", {"action": "buy", "symbol": "ADAUSDT", "strategy": "rsi", "stop_pct": 0.02,
                                     "target_pct": 0.04}, "tradingview:rsi")
        await cmd.handle(q.get(cid))
        intent = next(e for e in seen if isinstance(e, TradeIntent))
        pending = q.get(cid)["status"]
        await cmd.on_event(DebateResult(intent_id=intent.intent_id, symbol="ADAUSDT", verdict="REJECT", conviction_score=0,
                                        bull_thesis="", bear_thesis="NEWS_RISK: hack", risk_summary=""))
        return intent, pending, q.get(cid)
    intent, pending, res = asyncio.run(go())
    assert intent.strategy_id == "tradingview:rsi" and not intent.metadata.get("manual")   # debate is NOT skipped
    assert not any(isinstance(e, DebateResult) for e in seen)                               # no self-approval
    assert intent.stop_loss == pytest.approx(0.49) and intent.take_profit == pytest.approx(0.52)
    assert pending == "RUNNING" and res["status"] == "FAILED" and "NEWS_RISK" in res["result"]
    assert not ex.active_positions


def test_tv_close_only_closes_its_own_position(tmp_path):
    bus, cmd, q, strat, risk, ex = _fleet(tmp_path)
    ex.active_positions["XRPUSDT"] = {"symbol": "XRPUSDT", "side": "BUY", "quantity": 10, "entry_price": 1.0,
                                      "stop_price": 0.99, "target_price": 1.02, "created_at": time.time(), "mode": "PAPER"}
    risk.position_strategy["XRPUSDT"] = "trend_structure"

    async def go():
        a = q.submit("TV_SIGNAL", {"action": "close", "symbol": "XRPUSDT", "strategy": "rsi"}, "tv")
        await cmd.handle(q.get(a))
        return q.get(a)
    res = asyncio.run(go())
    assert res["status"] == "FAILED" and "trend_structure" in res["result"] and "XRPUSDT" in ex.active_positions


# ---------------------------------------------------------------- dashboard endpoint
@pytest.fixture()
def server(monkeypatch, tmp_path):
    from cryptoscope.auth.security import AccountLockoutManager, RateLimiter
    from cryptoscope.auth.store import AuthStore
    from cryptoscope.dashboard.__main__ import handler_for
    from cryptoscope.dashboard.data import DashboardData
    from cryptoscope.market_data.aggregator import MarketDataAggregator
    from cryptoscope.orchestrator import commands
    monkeypatch.setattr(commands, "DEFAULT_PATH", tmp_path / "cmds.db")           # never the real fleet queue
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")
    monkeypatch.setenv("ADMIN_EMAIL", "admin@zillers.local")
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "AdminSuperSecurePass2026!#")
    store = AuthStore(tmp_path / "auth.db")
    store.bootstrap_admin("admin@zillers.local")
    data = DashboardData(Path(__file__).resolve().parents[1], {"symbols": ["BTCUSDT"], "interval": "15m", "model": "m",
                         "ollama_url": "http://127.0.0.1:9", "model_timeout_seconds": 1, "model_max_output_tokens": 10,
                         "model_thinking": False})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(data, store, RateLimiter(limit=50, window_sec=60),
                                                            AccountLockoutManager(), None, MarketDataAggregator(["BTCUSDT"])))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", srv.server_address[1], tmp_path
    srv.shutdown()
    srv.server_close()


def _hook(base, body, host=None):
    h = {"Content-Type": "text/plain"}                     # TradingView sends the message as text
    if host:
        h["Host"] = host
    try:
        with urlopen(Request(base + "/api/webhook/tradingview", data=json.dumps(body).encode(), headers=h), timeout=20) as r:
            return r.status, json.load(r)
    except HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def test_webhook_endpoint_auth_and_queueing(server, monkeypatch):
    base, port, tmp = server
    msg = {"action": "close", "symbol": "XRPUSDT", "strategy": "rsi"}
    assert _hook(base, msg)[0] == 404                                        # not set up yet
    secret = tv.new_secret()
    assert _hook(base, {**msg, "secret": "wrong"})[0] == 401
    assert _hook(base, {**msg, "secret": secret}, host="evil.example.com")[0] == 403
    code, out = _hook(base, {**msg, "secret": secret})
    assert code == 409 and "fleet" in out["error"]                           # fleet not running: nothing queued
    from cryptoscope.desk.fleet import FleetManager
    monkeypatch.setattr(FleetManager, "status", lambda self: {"running": True})
    code, out = _hook(base, {**msg, "secret": secret})
    assert code == 202 and secret not in json.dumps(out)
    row = CommandQueue(tmp / "cmds.db").get(out["command"])
    assert row["kind"] == "TV_SIGNAL" and row["payload"] == {"action": "close", "symbol": "XRPUSDT", "strategy": "rsi"}
    assert _hook(base, {**msg, "secret": secret}) == (200, {"status": "duplicate ignored"})
    tv.main(["--host", "abc.ngrok-free.app"])
    assert _hook(base, {**msg, "strategy": "other", "secret": secret}, host="abc.ngrok-free.app")[0] == 202
