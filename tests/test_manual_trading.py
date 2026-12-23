"""Manual trading + admin controls: command queue, CommandBot actions, coin settings, endpoint auth."""
import asyncio
import json
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from cryptoscope.orchestrator.commands import CommandQueue


def test_queue_submit_pending_expire_and_audit(tmp_path):
    q = CommandQueue(tmp_path / "c.db")
    a = q.submit("PAUSE", {}, "admin@x")
    assert [c["id"] for c in q.pending()] == [a]
    q.mark(a, "DONE", "ok")
    assert q.get(a)["status"] == "DONE" and q.pending() == []
    b = q.submit("RESUME", {}, "admin@x")
    assert q.pending(max_age=-1) == [] and q.get(b)["status"] == "EXPIRED"   # stale clicks never fire
    with pytest.raises(ValueError):
        q.submit("WITHDRAW_ALL", {}, "x")
    assert [c["kind"] for c in q.recent()] == ["RESUME", "PAUSE"]


class _Halt:
    def snapshot(self):
        return {"halted": False}

    def halt(self, *a):
        raise AssertionError("unexpected halt")


def _fleet(tmp_path):
    """Real Strategy/Risk/Execution bots on one bus, plus a stand-in DataBot."""
    from cryptoscope.orchestrator.bots.command_bot import CommandBot
    from cryptoscope.orchestrator.bots.execution_bot import ExecutionBot
    from cryptoscope.orchestrator.bots.risk_bot import RiskBot
    from cryptoscope.orchestrator.bots.strategy_bot import StrategyBot
    from cryptoscope.orchestrator.event_bus import EventBus
    from cryptoscope.orchestrator.events import MarketUpdate

    class Data:
        symbols = ["XRPUSDT"]
        latest_updates = {"XRPUSDT": MarketUpdate(symbol="XRPUSDT", price=1.0),
                          "ADAUSDT": MarketUpdate(symbol="ADAUSDT", price=0.5)}
    bus = EventBus()
    strat, risk = StrategyBot(bus), RiskBot(bus, initial_nav=10_000)
    ex = ExecutionBot(bus, mode="PAPER", db_path=str(tmp_path / "ex.db"))
    for b in (strat, risk, ex):
        b.halt_state = _Halt()
    q = CommandQueue(tmp_path / "c.db")
    cmd = CommandBot(bus, data_bot=Data(), strategy_bot=strat, execution_bot=ex, risk_bot=risk, queue=q,
                     control_file=tmp_path / "ctl.json")
    cmd.halt_state = _Halt()
    return bus, cmd, q, strat, risk, ex


async def _run(bots, coro):
    for b in bots:
        await b.start()
    try:
        return await coro
    finally:
        for b in bots:
            await b.stop()


def test_manual_buy_goes_through_risk_and_fills_then_close(tmp_path):
    bus, cmd, q, strat, risk, ex = _fleet(tmp_path)

    async def go():
        cid = q.submit("MANUAL_BUY", {"symbol": "ADAUSDT", "usd": 200, "stop_pct": 0.01, "target_pct": 0.02}, "admin@x")
        await cmd.handle(q.get(cid))
        for _ in range(50):
            await asyncio.sleep(0.02)
            if q.get(cid)["status"] != "PENDING":
                break
        buy = q.get(cid)
        pos = dict(ex.active_positions.get("ADAUSDT") or {})
        assert "ADAUSDT" in cmd.data_bot.symbols                     # now watched, so stop/target are enforced
        cid2 = q.submit("CLOSE", {"symbol": "ADAUSDT"}, "admin@x")
        await cmd.handle(q.get(cid2))
        return buy, pos, q.get(cid2)
    buy, pos, close = asyncio.run(_run([strat, risk, ex, cmd], go()))
    assert buy["status"] == "DONE" and "Bought" in buy["result"]
    assert abs(pos["quantity"] * pos["entry_price"] - 200) < 1e-6      # operator's size (under the caps)
    assert pos["stop_price"] == pytest.approx(0.495) and pos["target_price"] == pytest.approx(0.51)
    assert pos.get("expires_at") is None                              # manual trades have no time stop
    assert close["status"] == "DONE" and "ADAUSDT" not in ex.active_positions


def test_manual_buy_still_respects_risk_limits(tmp_path):
    bus, cmd, q, strat, risk, ex = _fleet(tmp_path)
    risk.daily_loss_circuit_breaker = True

    async def go():
        cid = q.submit("MANUAL_BUY", {"symbol": "XRPUSDT", "usd": 100, "stop_pct": 0.01, "target_pct": 0.02}, "a")
        await cmd.handle(q.get(cid))
        await asyncio.sleep(0.2)
        return q.get(cid)
    res = asyncio.run(_run([strat, risk, ex, cmd], go()))
    assert res["status"] == "FAILED" and "DAILY_LOSS_LIMIT" in res["result"] and not ex.active_positions


def test_pause_resume_modify_and_symbols(tmp_path):
    bus, cmd, q, strat, risk, ex = _fleet(tmp_path)
    ex.active_positions["XRPUSDT"] = {"symbol": "XRPUSDT", "side": "BUY", "quantity": 10, "entry_price": 1.0,
                                      "stop_price": 0.99, "target_price": 1.02, "created_at": time.time(), "mode": "PAPER"}

    async def go():
        out = {}
        for kind, p in (("PAUSE", {}), ("MODIFY", {"symbol": "XRPUSDT", "stop": 0.98, "target": 1.05}),
                        ("MODIFY", {"symbol": "XRPUSDT", "stop": 1.01, "target": 1.05}),
                        ("ADD_SYMBOLS", {"symbols": ["LINKUSDT", "XRPUSDT"]}),
                        ("REMOVE_SYMBOLS", {"symbols": ["XRPUSDT", "LINKUSDT"]}), ("RESUME", {})):
            cid = q.submit(kind, p, "a")
            await cmd.handle(q.get(cid))
            out.setdefault(kind, []).append(q.get(cid))
            if kind == "PAUSE":
                out["paused_after"] = strat.is_paused
        return out
    out = asyncio.run(go())
    assert out["paused_after"] is True and strat.is_paused is False
    assert out["MODIFY"][0]["status"] == "DONE" and ex.active_positions["XRPUSDT"]["stop_price"] == 0.98
    assert out["MODIFY"][1]["status"] == "FAILED"                     # stop above the current price
    assert cmd.data_bot.symbols == ["XRPUSDT"]                        # LINK removed; XRP kept (open position)
    assert "kept XRPUSDT" in out["REMOVE_SYMBOLS"][0]["result"]
    ctl = json.loads((tmp_path / "ctl.json").read_text())
    assert ctl["paused"] is False and ctl["symbols"] == ["XRPUSDT"]


def test_fleet_coin_settings(tmp_path):
    from cryptoscope.desk import fleet_coins as fc
    doc = fc.save(["xrpusdt", "LINKUSDT", "XRPUSDT"], 5, "a", path=tmp_path / "c.json")
    assert doc["pinned"] == ["XRPUSDT", "LINKUSDT"] and fc.load(tmp_path / "c.json")["scanner_picks"] == 5
    with pytest.raises(ValueError):
        fc.save(["BTC"], 5, "a", path=tmp_path / "c.json")
    with pytest.raises(ValueError):
        fc.save([], 101, "a", path=tmp_path / "c.json")
    assert fc.merge(["AUSDT"], ["BUSDT", "AUSDT", "CUSDT"], 2) == ["AUSDT", "BUSDT"]
    assert fc.load(tmp_path / "missing.json") == {"pinned": [], "scanner_picks": 10, "min_volume": 10_000_000.0,
                                                  "updated_by": None, "updated_at": None}


@pytest.fixture()
def server(monkeypatch, tmp_path):
    from cryptoscope.auth.security import AccountLockoutManager, RateLimiter
    from cryptoscope.auth.store import AuthStore
    from cryptoscope.dashboard.__main__ import handler_for
    from cryptoscope.dashboard.data import DashboardData
    from cryptoscope.desk import fleet_coins
    from cryptoscope.market_data.aggregator import MarketDataAggregator
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")
    monkeypatch.setenv("ADMIN_EMAIL", "admin@zillers.local")
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "AdminSuperSecurePass2026!#")
    monkeypatch.setattr(fleet_coins, "PATH", tmp_path / "fleet_coins.json")
    store = AuthStore(tmp_path / "auth.db")
    admin = store.bootstrap_admin("admin@zillers.local")
    root = Path(__file__).resolve().parents[1]
    data = DashboardData(root, {"symbols": ["BTCUSDT"], "interval": "15m", "model": "m", "ollama_url": "http://127.0.0.1:9",
                                "model_timeout_seconds": 1, "model_max_output_tokens": 10, "model_thinking": False})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(data, store, RateLimiter(limit=50, window_sec=60),
                                                            AccountLockoutManager(), None, MarketDataAggregator(["BTCUSDT"])))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    token, csrf = store.create_session(admin)
    yield f"http://127.0.0.1:{srv.server_address[1]}", token, csrf, tmp_path
    srv.shutdown()
    srv.server_close()


def _post(base, path, body, token=None, csrf=None):
    h = {"Content-Type": "application/json"}
    if token:
        h["Cookie"] = f"session_token={token}"
    if csrf:
        h["X-CSRF-Token"] = csrf
    try:
        with urlopen(Request(base + path, data=json.dumps(body).encode(), headers=h), timeout=20) as r:
            return r.status, json.load(r)
    except HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def test_live_controls_require_admin_csrf_and_password(server, monkeypatch):
    base, token, csrf, tmp = server
    body = {"symbol": "XRPUSDT", "usd": 50, "stop_pct": 1, "target_pct": 2}
    assert _post(base, "/api/live/manual", body)[0] == 401                                     # no session
    assert _post(base, "/api/live/manual", {**body, "password": "x"}, token)[0] == 403          # no CSRF
    code, out = _post(base, "/api/live/manual", {**body, "password": "wrong"}, token, csrf)
    assert code == 401 and "password" in out["error"].lower()
    code, out = _post(base, "/api/live/manual", {**body, "password": "AdminSuperSecurePass2026!#"}, token, csrf)
    assert code == 409                                    # right password, but halted or no fleet: nothing sent
    monkeypatch.setenv("ZILLERS_EXCLUDE_SYMBOLS", "BTCUSDT")
    code, out = _post(base, "/api/live/coins", {"pinned": ["BTCUSDT"], "scanner_picks": 5,
                                                "password": "AdminSuperSecurePass2026!#"}, token, csrf)
    assert code == 400 and "Excluded" in out["error"]                                          # a coin the operator keeps out


def test_a_command_is_never_executed_twice(tmp_path):
    q = CommandQueue(tmp_path / "c.db")
    cid = q.submit("MANUAL_BUY", {"symbol": "XRPUSDT", "usd": 10, "stop_pct": 0.01, "target_pct": 0.02}, "a")
    assert q.claim(cid) is True and q.claim(cid) is False
    assert q.pending() == [] and q.get(cid)["status"] == "RUNNING"
