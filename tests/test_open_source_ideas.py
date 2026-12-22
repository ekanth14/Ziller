"""Features adapted from open-source trading projects (independent implementations, no code copied):
freqtrade (lookahead / recursive analysis), backtesting.py + vectorbt (parameter heatmap, vectorised sweep),
trader-skill (tax lots, price alerts), nautilus_trader (L2 order-book fills), QuantConnect LEAN (cross-check)."""
import asyncio
import json
import math
import random
import time
import zipfile
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from cryptoscope.desk import bias_check as bc
from cryptoscope.desk import india_tax as tax
from cryptoscope.desk import lean_crosscheck as lc
from cryptoscope.desk import param_map as pm
from cryptoscope.desk import strategy_lab as lab
from cryptoscope.desk.lab_jobs import LabJobs
from cryptoscope.desk.price_alerts import PriceAlerts
from cryptoscope.execution import fill_model as fm


def candles(n=600, seed=3, step=86400.0, start=1_700_000_000.0):
    rnd, p, out = random.Random(seed), 100.0, []
    for i in range(n):
        o = p
        p = max(1.0, p * math.exp(rnd.gauss(0.0004, 0.02)))
        hi, lo = max(o, p) * (1 + abs(rnd.gauss(0, 0.004))), min(o, p) * (1 - abs(rnd.gauss(0, 0.004)))
        out.append({"open_time": start + i * step, "open": o, "high": hi, "low": lo, "close": p,
                    "volume": 1000 + rnd.random() * 500})
    return out


# --------------------------------------------------------------------------- freqtrade: bias checks
def peeking(c):
    """Long when the NEXT bar closes higher: a textbook lookahead bug."""
    return [1 if i + 1 < len(c) and c[i + 1]["close"] > c[i]["close"] else 0 for i in range(len(c))]


def start_dependent(c):
    """Toggles every 7 bars counted from the first bar: depends on where the data starts, forever."""
    return [(i // 7) % 2 for i in range(len(c))]


def test_lookahead_catches_peeking_and_passes_causal_rules():
    c = candles()
    assert bc.lookahead(peeking, c)["status"] == "FAIL"
    for key in ("ema_cross", "donchian", "supertrend", "rsi2", "heikin_ashi"):
        assert bc.lookahead(lab.STRATEGIES[key][2], c)["status"] == "PASS", key


def test_startup_sensitivity():
    c = candles()
    ema = bc.startup(lab.STRATEGIES["ema_cross"][2], c)
    assert ema["status"] == "OK" and ema["startup_bars"] <= bc.SETTLE_LIMIT
    bad = bc.startup(start_dependent, c)
    assert bad["status"] == "UNSTABLE" and bad["mismatch_after_limit"] > 0.3


def test_check_all_and_errors_are_reported():
    def broken(c):
        raise RuntimeError("boom")
    r = bc.check_all(candles(400), {"peek": ("Peek", "x", peeking), "ema": ("EMA", "trend", lab.s_ema_cross),
                                     "broken": ("Broken", "x", broken)}, progress=lambda t: None)
    assert r["lookahead_failures"] == ["peek"] and r["checked"] == 3
    assert next(x for x in r["rows"] if x["key"] == "broken")["error"] == "RuntimeError"


def test_promotion_gate_refuses_lookahead():
    gate = {"passed": True, "reasons": []}
    lab._refuse_lookahead(gate, peeking, candles(400))
    assert gate["passed"] is False and gate["lookahead"] == "FAIL" and "lookahead" in gate["reasons"][0]
    ok = {"passed": True, "reasons": []}
    lab._refuse_lookahead(ok, lab.s_ema_cross, candles(400))
    assert ok["passed"] is True and ok["lookahead"] == "PASS"


# --------------------------------------------------------------------------- backtesting.py / vectorbt: parameter map
def test_vector_backtest_matches_lab_backtest():
    c = candles(500)
    rnd = random.Random(7)
    rows = [[1 if rnd.random() < 0.4 else 0 for _ in c] for _ in range(4)] + [lab.s_ema_cross(c), lab.s_donchian(c)]
    v = pm.vector_backtest(c, np.array(rows), 10, 365)
    for i, pos in enumerate(rows):
        b = lab.backtest(c, pos, 10, 365)
        assert v["total_return"][i] == pytest.approx(b["total_return"], abs=1e-12)
        assert v["sharpe"][i] == pytest.approx(b["sharpe"], abs=1e-9)
        assert v["max_drawdown"][i] == pytest.approx(b["max_drawdown"], abs=1e-12)


def test_parameterised_strategies_keep_their_defaults():
    c = candles(500)
    assert lab.s_ema_cross(c) == lab.s_ema_cross(c, 12, 26)
    assert lab.s_donchian(c) == lab.s_donchian(c, entry=20, exit=10)
    assert lab.s_golden_cross(c) == lab.s_golden_cross(c, fast=50, slow=200)


def test_parameter_map():
    c = candles(700)
    r = pm.run_map(c, "ema_cross", "1d", 10)
    assert r["status"] == "OK" and r["default"] == {"fast": 12, "slow": 26}
    assert r["default_cell"]["fast"] == 12 and r["default_cell"]["slow"] == 26
    assert all(not x["valid"] for x in r["cells"] if x["fast"] >= x["slow"])       # impossible combinations skipped
    assert r["verdict"] in {"ROBUST", "FRAGILE", "NO EDGE", "DEFAULT WEAK"} and 0 <= r["best_dsr_p"] <= 1
    assert r["trials"] == sum(1 for x in r["cells"] if x["valid"])
    with pytest.raises(ValueError):
        pm.run_map(c, "heikin_ashi")
    assert pm.run_map(c[:100], "ema_cross")["status"] == "INSUFFICIENT_DATA"


# --------------------------------------------------------------------------- trader-skill: India tax view, price alerts
def ist(y, m, d, h=12):
    return datetime(y, m, d, h, tzinfo=tax.IST).timestamp()


def trade(ts, entry, exit_, qty=1.0, pnl=None):
    return {"timestamp": ts, "side": "BUY", "entry_price": entry, "exit_price": exit_, "quantity": qty,
            "pnl_usd": (exit_ - entry) * qty if pnl is None else pnl}


def test_financial_year_boundary_in_ist():
    assert tax.financial_year(ist(2026, 3, 31, 23)) == "FY 2025-26"
    assert tax.financial_year(ist(2026, 4, 1, 0)) == "FY 2026-27"


def test_no_set_off_tds_and_fees_not_deductible():
    s = tax.summary([trade(ist(2026, 5, 1), 100, 110, 10, pnl=99.0),        # +100 gain (fees of 1 not deductible)
                     trade(ist(2026, 6, 1), 100, 90, 10, pnl=-101.0)])      # -100 loss: lost, not set off
    y = s["years"][0]
    assert y["gains"] == pytest.approx(100) and y["losses_disallowed"] == pytest.approx(-100)
    assert y["tax"] == pytest.approx(100 * 0.312)                           # taxed although the net result is negative
    assert y["net_pnl"] == pytest.approx(-2) and y["after_tax_pnl"] == pytest.approx(-2 - 31.2)
    assert y["tds"] == pytest.approx((1100 + 900) * 0.01) and y["tds_refund_due"] == pytest.approx(0)
    assert y["tax_on_net"] is None and y["transfers"] == 2 and y["winning"] == 1


def test_alerts_fire_once_persist_and_notify(tmp_path):
    prices, sent = {"BTCUSDT": 100.0, "ETHUSDT": 50.0}, []
    a = PriceAlerts(tmp_path / "alerts.json", price=lambda s: prices[s], notify=lambda t: sent.append(t) or {"ok": True})
    up = a.add("btcusdt", "above", 105, "breakout")
    a.add("ETHUSDT", "below", 45)
    for bad in (("BTC", "above", 1), ("BTCUSDT", "sideways", 1), ("BTCUSDT", "above", -5)):
        with pytest.raises(ValueError):
            a.add(*bad)
    assert a.check() == [] and len(a.list()["active"]) == 2
    prices["BTCUSDT"] = 106.0
    fired = a.check()
    assert [f["id"] for f in fired] == [up["id"]] and fired[0]["sent"] is True and "no order was placed" in sent[0]
    assert a.check() == []                                                    # once only
    again = PriceAlerts(tmp_path / "alerts.json", price=lambda s: prices[s])  # survives a restart
    assert [x["symbol"] for x in again.list()["active"]] == ["ETHUSDT"] and again.list()["fired"][0]["id"] == up["id"]
    assert again.remove(again.list()["active"][0]["id"]) and not again.list()["active"]


def test_alert_with_unavailable_price_waits(tmp_path):
    def down(_s):
        raise OSError("offline")
    a = PriceAlerts(tmp_path / "a.json", price=down)
    a.add("BTCUSDT", "below", 1e6)
    assert a.check() == [] and len(a.list()["active"]) == 1


# --------------------------------------------------------------------------- nautilus_trader: L2 order-book fills
BOOK = {"bids": [(99.9, 5.0), (99.8, 5.0)], "asks": [(100.1, 2.0), (100.2, 3.0), (100.5, 5.0)]}


def test_walk_book_vwap_and_beyond_book():
    w = fm.walk_book(BOOK["asks"], 4.0)
    assert w["price"] == pytest.approx((2 * 100.1 + 2 * 100.2) / 4) and w["levels"] == 2 and w["beyond_book"] == 0
    big = fm.walk_book(BOOK["asks"], 20.0, slippage=0.001)
    assert big["beyond_book"] == pytest.approx(0.5)
    assert big["price"] == pytest.approx((2 * 100.1 + 3 * 100.2 + 5 * 100.5 + 10 * 100.5 * 1.001) / 20)
    s = fm.depth_fill("SELL", 6.0, BOOK, 100.0)
    assert s["price"] == pytest.approx((5 * 99.9 + 99.8) / 6) and s["impact"] > 0
    assert fm.depth_fill("BUY", 1.0, None, 100.0, 0.001)["price"] == pytest.approx(100.1)
    with pytest.raises(ValueError):
        fm.walk_book([], 1.0)


def _paper_bot(tmp_path, book):
    from cryptoscope.orchestrator.bots.execution_bot import ExecutionBot
    from cryptoscope.orchestrator.event_bus import EventBus

    class NotHalted:
        def snapshot(self):
            return {"halted": False}

        def halt(self, *a):
            raise AssertionError("must not halt")
    bot = ExecutionBot(EventBus(), mode="PAPER", db_path=str(tmp_path / "ex.db"), fill_realism=True)
    bot.halt_state = NotHalted()
    bot.depth = fm.DepthSource(fetch=lambda s: book, ttl=0)
    bot.book = fm.BookSource(fetch=lambda s: None, ttl=0)

    async def emit(ev):
        pass
    bot.emit = emit
    return bot


def _buy(bot, qty):
    from cryptoscope.orchestrator.events import RiskDecision, TradeIntent
    it = TradeIntent(symbol="XRPUSDT", direction="BUY", entry_price=100.0, stop_loss=99.0, take_profit=102.0, horizon_bars=16)
    bot.cached_intents[it.intent_id] = it
    asyncio.run(bot._execute_approved_trade(RiskDecision(intent_id=it.intent_id, symbol="XRPUSDT", decision="APPROVED",
                                                         approved_quantity=qty, position_size_usd=qty * 100)))


def test_paper_entry_walks_the_book_and_skips_thin_books(tmp_path):
    bot = _paper_bot(tmp_path / "a", BOOK)
    _buy(bot, 4.0)
    assert bot.active_positions["XRPUSDT"]["entry_price"] == pytest.approx((2 * 100.1 + 2 * 100.2) / 4)
    thin = {"bids": [(99.9, 1.0)], "asks": [(100.1, 0.1), (101.5, 0.1)]}       # 50 units would cost ~1.5 % over mid
    bot2 = _paper_bot(tmp_path / "b", thin)
    _buy(bot2, 50.0)
    assert "XRPUSDT" not in bot2.active_positions and bot2.thin_book_skips == 1


# --------------------------------------------------------------------------- QuantConnect LEAN cross-check
def test_lean_plan_matches_the_lab_backtest():
    c = candles(500, step=3600.0)
    p = lc.plan(c, "ema_cross", "1h", 10)
    bt = lab.backtest(c, lab.s_ema_cross(c), 10, 8760)
    assert len(p["trades"]) + (1 if p["open_trade"] else 0) == bt["trades"]
    assert len(p["enter"]) == len(p["trades"]) + (1 if p["open_trade"] else 0) and len(p["exit"]) == len(p["trades"])
    closed = math.prod(1 + t["net"] for t in p["trades"])
    if not p["open_trade"]:
        assert closed - 1 == pytest.approx(bt["total_return"], rel=1e-9)
    with pytest.raises(ValueError):
        lc.plan(c, "ema_cross", "4h")


def test_lean_export_format(tmp_path):
    c = candles(3, step=3600.0)
    z = lc.export_bars("BTCUSDT", c, "1h", tmp_path)
    assert z == tmp_path / "crypto" / "binance" / "hour" / "btcusdt_trade.zip"
    lines = zipfile.ZipFile(z).read("btcusdt.csv").decode().splitlines()
    first = datetime.fromtimestamp(c[0]["open_time"], timezone.utc).strftime("%Y%m%d %H:%M")
    assert lines[0].startswith(first + ",") and len(lines[0].split(",")) == 6


def test_lean_run_with_a_stub_engine(tmp_path, monkeypatch):
    monkeypatch.setattr(lc, "RUN", tmp_path)
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    c = candles(400, step=3600.0, start=(now - timedelta(hours=399)).timestamp())     # last bar = this hour

    def engine(job_dir, job):
        p = lc.plan([b for b in c if b["open_time"] < now.replace(hour=0).timestamp()], "ema_cross", "1h", 10)
        trades = [{**t, "net": t["net"] + 0.0001, "fees": 2.0} for t in p["trades"]]
        (job_dir / "lean-trades.json").write_text(json.dumps({"trades": trades, "open_trade": p["open_trade"]}))
        return "Sharpe Ratio 0.5\nTotal Orders 12\n"          # run_lean.sh strips the STATISTICS:: prefix
    r = lc.run(c, "BTCUSDT", "ema_cross", "1h", 10, runner=engine)
    m = r["comparison"]
    assert r["status"] == "OK" and m["trades"]["lab"] == m["trades"]["lean"] == m["trades"]["matched"] > 0
    assert m["mean_gap"] == pytest.approx(0.0001) and r["lean_statistics"]["Sharpe Ratio"] == "0.5"
    assert r["excluded_today"] > 0                                          # LEAN backtests end yesterday
    job = json.loads(next(tmp_path.glob("jobs/*/job.json")).read_text())
    assert job["resolution"] == "hour" and job["enter"] and job["notional"] == lc.NOTIONAL


# --------------------------------------------------------------------------- background jobs
def test_lab_jobs_run_cache_and_errors():
    jobs = LabJobs(ttl=60)
    first = jobs.get("x", ("a",), lambda progress: (progress("half"), time.sleep(0.2), {"status": "OK", "v": 1})[2])
    assert first["job"] == "RUNNING"
    busy = jobs.get("x", ("b",), lambda progress: {"status": "OK"})
    assert busy["job"] == "RUNNING" and busy["same_request"] is False
    for _ in range(50):
        done = jobs.get("x", ("a",), lambda progress: {"status": "OK", "v": 2})
        if done["job"] == "DONE":
            break
        time.sleep(0.05)
    assert done["v"] == 1                                                   # cached, not re-run
    jobs.get("y", (), lambda progress: (_ for _ in ()).throw(ValueError("bad input")))
    for _ in range(50):
        err = jobs.get("y", (), lambda progress: {})
        if err["job"] == "DONE":
            break
        time.sleep(0.05)
    assert err["status"] == "ERROR" and err["error"] == "bad input"


def test_alert_endpoints_need_admin_and_csrf(monkeypatch, tmp_path):
    import threading
    from http.server import ThreadingHTTPServer
    from pathlib import Path
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen
    from cryptoscope.auth.security import AccountLockoutManager, RateLimiter
    from cryptoscope.auth.store import AuthStore
    from cryptoscope.dashboard.__main__ import handler_for
    from cryptoscope.dashboard.data import DashboardData
    from cryptoscope.market_data.aggregator import MarketDataAggregator
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")
    monkeypatch.setenv("ZILLERS_DISCOVERY_SCHEDULER", "0")
    monkeypatch.setenv("ZILLERS_PRICE_ALERTS", "0")
    monkeypatch.setenv("ZILLERS_PRICE_ALERTS_FILE", str(tmp_path / "alerts.json"))
    store = AuthStore(tmp_path / "auth.db")
    monkeypatch.setenv("INVITE_CODE", "test-invite")
    store.create_user("admin@example.com", "correct horse battery 9", role="admin", invite_code="test-invite")
    data = DashboardData(Path(__file__).resolve().parents[1], {"symbols": ["BTCUSDT"], "interval": "15m", "model": "m",
                         "ollama_url": "http://127.0.0.1:9", "model_timeout_seconds": 1, "model_max_output_tokens": 10,
                         "model_thinking": False})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(data, store, RateLimiter(limit=50, window_sec=60),
                                                            AccountLockoutManager(), None, MarketDataAggregator(["BTCUSDT"])))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(path, body=None, headers=None):
        req = Request(base + path, data=None if body is None else json.dumps(body).encode(),
                      headers={"Content-Type": "application/json", **(headers or {})})
        with urlopen(req, timeout=20) as r:
            return json.load(r), r.headers
    try:
        assert call("/api/alerts")[0] == {"admin": False, "active": [], "fired": []}      # signed out: nothing shown
        with pytest.raises(HTTPError) as e:
            call("/api/alerts/add", {"symbol": "BTCUSDT", "direction": "above", "level": 1})
        assert e.value.code == 401
        me, h = call("/api/auth/login", {"email": "admin@example.com", "password": "correct horse battery 9"})
        cookie = {"Cookie": h["Set-Cookie"].split(";", 1)[0]}
        with pytest.raises(HTTPError) as e:                                               # no CSRF token
            call("/api/alerts/add", {"symbol": "BTCUSDT", "direction": "above", "level": 1}, cookie)
        assert e.value.code == 403
        auth = {**cookie, "X-CSRF-Token": me["csrf_token"]}
        a, _ = call("/api/alerts/add", {"symbol": "btcusdt", "direction": "below", "level": 1234.5, "note": "dip"}, auth)
        assert a["symbol"] == "BTCUSDT" and a["by"] == "admin@example.com"
        with pytest.raises(HTTPError) as e:
            call("/api/alerts/add", {"symbol": "BTCUSDT", "direction": "up", "level": 1}, auth)
        assert e.value.code == 400
        listed, _ = call("/api/alerts", headers=cookie)
        assert listed["admin"] is True and [x["id"] for x in listed["active"]] == [a["id"]]
        assert call("/api/alerts/remove", {"id": a["id"]}, auth)[0] == {"removed": a["id"]}
        assert json.loads((tmp_path / "alerts.json").read_text())["active"] == []
    finally:
        srv.shutdown()
        srv.server_close()


def test_lean_logs_are_scrubbed_of_secret_fragments(tmp_path, monkeypatch):
    from cryptoscope.desk import lean_crosscheck as lc
    (tmp_path / ".env").write_text("SOME_API_KEY=abcd-fictional-wxyz\n", encoding="utf-8")
    monkeypatch.setattr(lc, "ROOT", tmp_path)
    log = tmp_path / "job" / "results" / "lean.log"
    log.parent.mkdir(parents=True)
    log.write_text("engine start abcd ... wxyz done\n", encoding="utf-8")
    assert lc.scrub_logs(tmp_path / "job") == 1
    assert "abcd" not in log.read_text() and "wxyz" not in log.read_text()
