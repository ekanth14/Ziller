"""Fifth open-source pass: finBERT news sentiment, TA-Lib-style candlestick patterns, the read-only MCP server."""
import io
import json
import random

import pytest

from cryptoscope.agents import news_sentiment as ns
from cryptoscope.agents.analyst_team import NewsAnalyst, mentions
from cryptoscope.desk import candle_patterns as cp
from cryptoscope.mcp import server as mcp

NOW = 1_800_000_000.0


# ------------------------------------------------------------------ finBERT
def _fake_run(calls):
    def run(engine, worker, payload, timeout=0):
        calls.append((engine, worker, list(payload["texts"])))
        out = []
        for t in payload["texts"]:
            neg = "hack" in t.lower()
            out.append({"label": "negative" if neg else "positive", "score": -0.9 if neg else 0.8,
                        "positive": 0.05 if neg else 0.85, "negative": 0.95 if neg else 0.05, "neutral": 0.0})
        return {"status": "OK", "scores": out}
    return run


def test_finbert_scores_each_headline_once_and_drops_old_ones(tmp_path):
    heads = [{"title": "Bitcoin rallies to record", "time": NOW - 600, "source": "a"},
             {"title": "Exchange hack drains Ethereum wallets", "time": NOW - 300, "source": "b"}]
    calls = []
    store = tmp_path / "news.json"
    store.write_text(json.dumps({"headlines": {"ancient": {"time": NOW - 30 * 86400, "score": 0.1}}}), encoding="utf-8")
    f = ns.FinbertNews(headlines=lambda: heads, path=store, run=_fake_run(calls))
    assert f.refresh(now=NOW) == {"status": "OK", "scored": 2, "stored": 2, "alerts": []}   # 30-day-old row dropped
    assert calls == [("chronos", "finbert_sentiment.py", [h["title"] for h in heads])]
    assert f.refresh(now=NOW)["scored"] == 0 and len(calls) == 1                    # nothing new: model not run
    data = ns.load(store)
    assert data["headlines"]["Exchange hack drains Ethereum wallets"]["label"] == "negative"
    eth = ns.coin_view("ETHUSDT", data=data, now=NOW)
    assert eth["headlines"] == 1 and eth["tone"] == "negative" and eth["negative"] == 1
    m = ns.market_view(data=data, now=NOW)
    assert m["headlines"] == 2 and abs(m["mean_score"] - (-0.05)) < 1e-9 and m["rows"][0]["title"].startswith("Exchange")


def test_finbert_failure_is_reported_not_raised(tmp_path):
    def boom(*a, **k):
        raise RuntimeError("no torch")
    f = ns.FinbertNews(headlines=lambda: [{"title": "x", "time": NOW}], path=tmp_path / "n.json", run=boom)
    r = f.refresh(now=NOW)
    assert r["status"] == "ERROR" and "no torch" in r["error"] and not f.state["running"]


def test_news_analyst_attaches_finbert_context_without_new_veto(tmp_path, monkeypatch):
    store = tmp_path / "news.json"
    title = "Solana falls as traders brace for unlock"
    store.write_text(json.dumps({"model": ns.MODEL, "headlines": {title: {"time": NOW - 60, "label": "negative",
                                                                          "score": -0.95}}}), encoding="utf-8")
    monkeypatch.setattr(ns, "STORE", store)
    analyst = NewsAnalyst(get=lambda url: b"", feeds=())
    analyst.headlines = lambda: [{"title": title, "time": NOW - 60, "source": "x"}]
    r = analyst.assess("SOLUSDT", now=NOW)
    assert r["finbert"]["headlines"] == 1 and r["finbert"]["tone"] == "negative"
    assert r["veto"] is None                     # finBERT is context only: one negative headline vetoes nothing
    assert mentions("SOLUSDT", title) and not mentions("SOLUSDT", "Solar stocks rise")


# ------------------------------------------------------------------ candlestick patterns
def _bar(o, h, l, c, t=0):
    return {"open_time": t, "open": o, "high": h, "low": l, "close": c, "volume": 1.0}


def _decline(n=12, start=120.0):
    out, p = [], start
    for i in range(n):
        out.append(_bar(p, p + 0.6, p - 1.6, p - 1.0, i)); p -= 1.0
    return out


def test_hammer_and_engulfing_after_a_decline():
    c = _decline()
    p = c[-1]["close"]
    c.append(_bar(p, p + 0.45, p - 3.0, p + 0.4, 99))                 # small body on top, long lower wick
    assert "hammer" in cp.detect(c, len(c) - 1)
    c2 = _decline()
    p = c2[-1]["close"]
    c2.append(_bar(p, p + 2.6, p - 0.1, p + 2.5, 99))                  # bullish body swallowing the last red body
    assert "bull_engulfing" in cp.detect(c2, len(c2) - 1)


def test_detect_uses_no_future_bars():
    rnd = random.Random(7)
    c, p = [], 100.0
    for i in range(300):
        o = p; p *= 1 + rnd.gauss(0, 0.01)
        c.append(_bar(o, max(o, p) * (1 + abs(rnd.gauss(0, 0.004))), min(o, p) * (1 - abs(rnd.gauss(0, 0.004))), p, i))
    for t in range(20, 300, 17):
        assert cp.detect(c, t) == cp.detect(c[:t + 1], t)


def test_edge_on_random_walk_finds_nothing_and_counts_fees():
    rnd = random.Random(1)
    c, p = [], 100.0
    for i in range(1500):
        o = p; p *= 1 + rnd.gauss(0, 0.01)
        c.append(_bar(o, max(o, p) * 1.003, min(o, p) * 0.997, p, i))
    d = cp.edge(c, horizon=5, fee_bps=10)
    assert d["status"] == "OK" and d["tested"] == 16 and abs(d["bonferroni_p"] - 0.05 / 16) < 1e-12
    assert d["edges"] == []                                             # a random walk has no pattern edge
    rows = {r["key"]: r for r in d["rows"]}
    assert rows["doji"]["verdict"].startswith("indecision")
    assert all(r["base_bps"] < 0 for r in d["rows"] if r["direction"])  # the base trade pays 2 x 10 bp
    assert cp.edge(c[:20])["status"] == "TOO_SHORT"


# ------------------------------------------------------------------ MCP server
def _fake_get(log):
    def get(path, params=None, timeout=30.0):
        log.append((path, params))
        if path == "/api/pnl":
            return {"totals": {"net": -5}, "stats": {}, "periods": {}, "open_positions": [{"symbol": "BTCUSDT", "upnl": 1,
                                                                                         "secret_field": 1}],
                    "recent_trades": list(range(30))}
        return {"ok": path}
    return get


def test_mcp_handshake_list_and_read_only_tools():
    log = []
    init = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
    assert init["result"]["serverInfo"]["name"] == "zillers" and "tools" in init["result"]["capabilities"]
    assert mcp.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    tools = mcp.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"pnl_summary", "daily_pnl", "news_sentiment", "candle_patterns", "forecast"} <= names
    assert all(t["annotations"]["readOnlyHint"] for t in tools)
    assert not any(w in n for n in names for w in ("order", "buy", "sell", "trade_", "cancel", "set_"))
    r = mcp.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                    "params": {"name": "pnl_summary", "arguments": {}}}, get=_fake_get(log))["result"]
    body = json.loads(r["content"][0]["text"])
    assert not r["isError"] and body["totals"]["net"] == -5 and len(body["recent_trades"]) == 10
    assert "secret_field" not in body["open_positions"][0]
    bad = mcp.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                      "params": {"name": "candle_patterns", "arguments": {"symbol": "BTC/USDT"}}}, get=_fake_get(log))
    assert bad["result"]["isError"]
    extra = mcp.call_tool("fleet_status", {"symbol": "BTCUSDT"}, get=_fake_get(log))
    assert extra["isError"] and "Unknown argument" in extra["content"][0]["text"]
    assert mcp.handle({"jsonrpc": "2.0", "id": 5, "method": "nope"})["error"]["code"] == -32601


def test_mcp_refuses_a_remote_dashboard(monkeypatch):
    monkeypatch.setenv("ZILLERS_URL", "http://example.com:8900")
    with pytest.raises(ValueError):
        mcp.base_url()
    monkeypatch.setenv("ZILLERS_URL", "http://127.0.0.1:8921/")
    assert mcp.base_url() == "http://127.0.0.1:8921"


def test_mcp_stdio_loop():
    log = []
    inp = io.StringIO('{"jsonrpc":"2.0","id":1,"method":"ping"}\n\nnot json\n'
                      '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"news_sentiment","arguments":{"symbol":"ethusdt"}}}\n')
    out = io.StringIO()
    mcp.serve(inp, out, get=_fake_get(log))
    lines = [json.loads(x) for x in out.getvalue().splitlines()]
    assert lines[0] == {"jsonrpc": "2.0", "id": 1, "result": {}}
    assert lines[1]["error"]["code"] == -32700
    assert lines[2]["id"] == 2 and log[-1] == ("/api/news/sentiment", {"symbol": "ETHUSDT"})


# ------------------------------------------------------------------ fast local-service probe
def test_local_probe_fails_fast_and_skips_remote_hosts(monkeypatch):
    import socket
    import time
    from cryptoscope.netprobe import local_down
    monkeypatch.setenv("ZILLERS_NETPROBE", "1")
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    try:
        assert local_down(f"http://127.0.0.1:{port}") is False             # something listens: go ahead
    finally:
        srv.close()
    t = time.perf_counter()
    assert local_down(f"http://127.0.0.1:{port}", timeout=0.2) is True      # nothing listens now
    assert time.perf_counter() - t < 1.5                                   # not Windows' 2 s refusal
    assert local_down("https://api.binance.com") is False                  # never probes remote hosts
    monkeypatch.setenv("ZILLERS_NETPROBE", "0")
    assert local_down(f"http://127.0.0.1:{port}") is False


# ------------------------------------------------------------------ nightly forecast scoreboard
def _fb_candles(now, n=50):
    return [{"open_time": now - 3600 * (n - i), "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}
            for i in range(n)] + [{"open_time": now - 600, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}]


def test_forecast_board_gives_every_model_the_same_candles_and_windows():
    from cryptoscope.research import forecast_board as fb
    calls = []

    def run(engine, worker, payload, timeout=0):
        calls.append((engine, payload["model"], len(payload["candles"]), payload["max_origins"], payload["horizon"]))
        return {"status": "OK", "hit_rate": 0.5, "n_effective": 10, "up_share": 0.5, "rank_ic": 0.0,
                "mae_skill": -0.1, "coverage_80": 0.6, "rule": {"return": 0.01}}
    rec = fb.run_board(lambda s, i, n: _fb_candles(NOW), run=run, installed=lambda e: e == "chronos",
                       coins=("BTCUSDT", "ETHUSDT"), now=NOW)
    assert rec["models"] == [fb.CHRONOS, fb.TIMESFM]               # Kronos engine not installed: left out
    assert {c[2:] for c in calls} == {(50, fb.MAX_ORIGINS, fb.HORIZON)}   # the forming bar dropped, same windows
    assert len(calls) == 4 and {c[0] for c in calls} == {"chronos"}


def test_forecast_board_verdicts_against_the_best_constant_call():
    from cryptoscope.research import forecast_board as fb
    rows = []
    for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
        rows.append({"model": "good", "symbol": sym, "status": "OK", "hit_rate": 0.75, "n_effective": 40, "up_share": 0.5})
        rows.append({"model": "trend", "symbol": sym, "status": "OK", "hit_rate": 0.6, "n_effective": 40, "up_share": 0.4})
    rows.append({"model": "broken", "symbol": "BTCUSDT", "status": "ERROR", "error": "x"})
    board = {d["model"]: d for d in fb.leaderboard({"models": ["good", "trend", "broken"], "results": rows})}
    assert board["good"]["verdict"] == "beats the best constant call" and board["good"]["bonferroni_alpha"] == 0.05 / 3
    assert board["trend"]["verdict"] == "no better than a constant call"   # 60 % = always-down's 60 %
    assert board["broken"]["verdict"] == "no result" and board["broken"]["failed"] == 1


def test_forecast_board_runs_once_a_night_and_keeps_history(tmp_path):
    from cryptoscope.research import forecast_board as fb
    day = 1_797_000_000 - (1_797_000_000 + fb.IST) % 86400            # an IST midnight, in UTC seconds
    slot = day + fb.RUN_AT_IST_HOUR * 3600
    assert not fb.due(None, slot - 60) and fb.due(None, slot + 60)
    assert not fb.due(slot + 30, slot + 3600) and fb.due(slot - 86400 + 30, slot + 3600)
    board = fb.ForecastBoard(klines=lambda s, i, n: _fb_candles(NOW), path=tmp_path / "fb.json",
                             run=lambda *a, **k: {"status": "ERROR", "error": "no torch"}, installed=lambda e: True)
    assert board.refresh(now=NOW)["status"] == "OK"
    v = board.view()
    assert len(v["latest"]["results"]) == len(fb.COINS) * len(fb.MODELS)
    assert all(r["status"] == "ERROR" for r in v["latest"]["results"]) and not v["state"]["running"]
    assert all(b["verdict"] == "no result" for b in v["board"])


# ------------------------------------------------------------------ 14 Dec: alerts, learning inputs, cache, gzip, prompts
def _store(tmp_path, rows, first=NOW - 3 * 86400, upd=NOW):
    p = tmp_path / "news.json"
    p.write_text(json.dumps({"model": ns.MODEL, "first_run_at": first, "updated_at": upd, "headlines": {
        t: {"time": tm, "score": sc, "label": "negative" if sc < 0 else "positive", "scored_at": tm} for t, tm, sc in rows}}),
        encoding="utf-8")
    return p


def test_negative_news_alert_for_held_coins_once_per_12h(tmp_path):
    bad = [(f"Solana outage {i} halts network", NOW - 600 * (i + 1), -0.9) for i in range(3)]
    sent = []
    f = ns.FinbertNews(headlines=lambda: [], path=_store(tmp_path, bad + [("Bitcoin calm", NOW - 60, 0.1)]),
                       run=lambda *a, **k: {"scores": []}, held=lambda: ["SOLUSDT", "BTCUSDT"], notify=sent.append)
    assert f.refresh(now=NOW)["alerts"] == ["SOLUSDT"]
    assert len(sent) == 1 and "SOLUSDT" in sent[0] and "Heads-up only" in sent[0]
    assert f.refresh(now=NOW + 3600)["alerts"] == [] and len(sent) == 1        # not again within 12 h
    f2 = ns.FinbertNews(headlines=lambda: [], path=_store(tmp_path, bad[:2]), run=lambda *a, **k: {"scores": []},
                        held=lambda: ["SOLUSDT"], notify=sent.append)
    assert f2.refresh(now=NOW)["alerts"] == []                                 # 2 headlines: below the bar


def test_news_tone_bucket_uses_only_headlines_published_before_the_decision(tmp_path):
    data = json.loads(_store(tmp_path, [("Ethereum slumps on hack", NOW - 3600, -0.9),
                                        ("Ethereum soars", NOW + 600, 0.9)]).read_text())
    assert ns.tone_bucket("ETHUSDT", NOW, data) == "negative"                  # the later headline is not seen
    assert ns.tone_bucket("SOLUSDT", NOW, data) == "no news"
    assert ns.tone_bucket("ETHUSDT", NOW - 4 * 86400, data) == "n/a"           # before the scorer's first run
    assert ns.tone_bucket("ETHUSDT", NOW + 2 * 3600, data) == "n/a"            # store stale by > 1 h


def test_learning_context_has_candle_and_news_buckets_and_na_never_becomes_a_lesson():
    from cryptoscope.learning import lessons as L
    from cryptoscope.learning.features import FEATURES, context
    assert {"candle15", "news"} <= set(FEATURES)
    c = _decline(20)
    p = c[-1]["close"]
    c.append(_bar(p, p + 0.45, p - 3.0, p + 0.4, 99))                         # a hammer on the last closed bar
    btc = [_bar(1, 1, 1, 1, i) for i in range(60)]
    f = context({"timestamp": NOW, "symbol": "SOLUSDT", "entry_price": 100, "stop_loss": 99, "take_profit": 102},
                c, btc, news="negative")
    assert f["candle15"] == "bull pattern" and f["news"] == "negative"
    rows = [{"features": {"news": "n/a", "candle15": "n/a"}}] * 50
    assert not [c for c in L.candidate_conditions(rows) if c and c[0][0] in ("news", "candle15")]


def test_forecast_cache_serves_an_hour_old_result_and_survives_restarts(tmp_path):
    from cryptoscope.research import forecast_board as fb
    path = tmp_path / "cache.json"
    key = fb.cache_key("BTCUSDT", "1h", 10, 6, fb.KRONOS)
    assert key == fb.cache_key("BTCUSDT", "1h", 10.0, 6, fb.KRONOS)
    fb.cache_put(key, {"status": "ERROR"}, now=NOW, path=path)
    assert fb.cache_get(key, now=NOW, path=path) is None                       # failures are not cached
    fb.cache_put(key, {"status": "OK", "hit_rate": 0.5, "job": "DONE"}, now=NOW, path=path)
    hit = fb.cache_get(key, now=NOW + 1800, path=path)
    assert hit["hit_rate"] == 0.5 and hit["job"] == "DONE" and hit["cached"] == "disk" and hit["finished_at"] == NOW
    assert fb.cache_get(key, now=NOW + 3601, path=path) is None


def test_mcp_prompts_list_and_get():
    names = {p["name"] for p in mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "prompts/list"})["result"]["prompts"]}
    assert names == {"morning_brief", "loss_review"}
    r = mcp.handle({"jsonrpc": "2.0", "id": 2, "method": "prompts/get",
                    "params": {"name": "loss_review", "arguments": {"tz": "utc"}}})["result"]
    text = r["messages"][0]["content"]["text"]
    assert "UTC day" in text and "never claim" in text
    assert mcp.handle({"jsonrpc": "2.0", "id": 3, "method": "prompts/get", "params": {"name": "x"}})["error"]["code"] == -32602
    init = mcp.handle({"jsonrpc": "2.0", "id": 4, "method": "initialize", "params": {}})["result"]
    assert "prompts" in init["capabilities"] and "forecast_board" in {t["name"] for t in mcp.tool_list()}


def test_dashboard_gzips_when_asked_and_explains_ollama(monkeypatch, tmp_path):
    import gzip
    import threading
    from http.server import ThreadingHTTPServer
    from pathlib import Path
    from urllib.request import Request, urlopen
    from cryptoscope.auth.security import AccountLockoutManager, RateLimiter
    from cryptoscope.auth.store import AuthStore
    from cryptoscope.dashboard.__main__ import handler_for
    from cryptoscope.dashboard.data import DashboardData
    from cryptoscope.market_data.aggregator import MarketDataAggregator
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")
    data = DashboardData(Path(__file__).resolve().parents[1], {"symbols": ["BTCUSDT"], "interval": "15m", "model": "m",
                         "ollama_url": "http://127.0.0.1:9", "model_timeout_seconds": 1, "model_max_output_tokens": 10,
                         "model_thinking": False})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(data, AuthStore(tmp_path / "auth.db"),
                                                            RateLimiter(limit=100, window_sec=60), AccountLockoutManager(),
                                                            None, MarketDataAggregator(["BTCUSDT"])))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        with urlopen(Request(base + "/lab-signals.js", headers={"Accept-Encoding": "gzip"}), timeout=10) as r:
            assert r.headers["Content-Encoding"] == "gzip" and b"forecast-board" in gzip.decompress(r.read())
        with urlopen(base + "/lab-signals.js", timeout=10) as r:                 # no Accept-Encoding: plain
            assert r.headers["Content-Encoding"] is None and b"use strict" in r.read()
        with urlopen(base + "/api/system/metrics", timeout=30) as r:
            ai = json.load(r)["ai"]
        assert ai["status"] == "unavailable" and "ZILLERS_START_OLLAMA=0" in ai["why"]   # conftest switches it off
        with urlopen(base + "/api/lab/forecast-board", timeout=10) as r:
            assert {"board", "state", "schedule"} <= set(json.load(r))
    finally:
        srv.shutdown()
