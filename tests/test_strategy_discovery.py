"""Strategy discovery: rule whitelist, no lookahead, research parsing, LLM output handling, runs, schedule, endpoints."""
import json
import math
import random
import time

import pytest

from cryptoscope.desk import strategy_discovery as D


def _candles(n=1000, seed=1):
    rng, p, out = random.Random(seed), 100.0, []
    for i in range(n):
        o = p
        p *= math.exp(rng.gauss(0.0002, 0.01))
        out.append({"open_time": 1.7e12 + i * 3.6e6, "open": o, "close": p, "volume": rng.uniform(50, 150),
                    "high": max(o, p) * (1 + abs(rng.gauss(0, .003))), "low": min(o, p) * (1 - abs(rng.gauss(0, .003)))})
    return out


RSI_SPEC = {"name": "RSI dip", "family": "mean reversion",
            "entry": [{"left": {"ind": "rsi", "n": 3}, "op": "<", "right": 25}],
            "exit": [{"left": {"ind": "rsi", "n": 3}, "op": ">", "right": 60}], "max_hold": 24}


def test_spec_whitelist_rejects_anything_outside_it():
    ok = D.validate_spec({**RSI_SPEC, "code": "import os", "name": "x<script>"})
    assert "code" not in ok and ok["name"] == "xscript" and ok["max_hold"] == 24
    bad = [
        {**RSI_SPEC, "entry": [{"left": {"ind": "__import__"}, "op": ">", "right": 1}]},
        {**RSI_SPEC, "entry": [{"left": {"ind": "rsi", "n": 3}, "op": "eval", "right": 1}]},
        {**RSI_SPEC, "entry": [{"left": {"ind": "rsi", "n": 5000}, "op": ">", "right": 1}]},
        {**RSI_SPEC, "entry": [{"left": 1, "op": ">", "right": 2}]},
        {**RSI_SPEC, "entry": []},
        {**RSI_SPEC, "exit": [], "max_hold": 0},
        {**RSI_SPEC, "entry": [{"left": {"ind": "sma", "n": 5, "mult": 50}, "op": ">", "right": 1}]},
        {**RSI_SPEC, "entry": [{"left": {"ind": "close"}, "op": ">", "right": {"ind": "close", "mult": 0.995}}]},
        "not a dict",
    ]
    for b in bad:
        with pytest.raises(D.SpecError):
            D.validate_spec(b)
    flipped = D.validate_spec({**RSI_SPEC, "entry": [{"left": 30, "op": ">", "right": {"ind": "rsi", "n": 3}}]})
    assert flipped["entry"][0] == {"left": {"ind": "rsi", "n": 3}, "op": "<", "right": 30.0}
    assert D.describe(ok) == "BUY when RSI(3) < 25; SELL when RSI(3) > 60 or after 24 bars"


def test_rule_positions_never_look_ahead():
    c = _candles(600)
    specs = D.generate(random.Random(7), 12) + [D.validate_spec(RSI_SPEC)]
    for spec in specs:
        full = D.positions(spec, c)
        for cut in (200, 350, 480):
            assert D.positions(spec, c[:cut]) == full[:cut], D.describe(spec)


def test_generator_makes_unique_valid_new_rules():
    first = D.generate(random.Random(1), 12)
    ids = [D.spec_id(s) for s in first]
    assert len(first) == 12 and len(set(ids)) == 12
    again = D.generate(random.Random(1), 12, skip=ids)
    assert not set(D.spec_id(s) for s in again) & set(ids)


ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><id>http://arxiv.org/abs/2601.00001v1</id><title>Momentum in
 crypto</title><summary>We test 20-day breakouts on bitcoin.</summary></entry></feed>"""
GH = json.dumps({"items": [{"full_name": "a/b", "html_url": "https://github.com/a/b",
                            "description": "RSI mean reversion strategy for crypto with volume filter"},
                           {"full_name": "c/d", "html_url": "https://github.com/c/d", "description": "short"}]}).encode()


def _get(url, **_):
    return ATOM if "arxiv" in url else GH


def test_research_parses_arxiv_and_github_and_skips_seen():
    out = D.research(0, seen=["https://github.com/a/b"], get=_get)
    assert [i["url"] for i in out["ideas"]] == ["http://arxiv.org/abs/2601.00001v1"]   # dedup + seen skipped
    assert out["ideas"][0]["title"] == "Momentum in crypto" and out["errors"] == []

    def broken(url, **_):
        raise OSError("offline")
    assert D.research(1, [], get=broken)["errors"]                                      # errors reported, no crash


def test_llm_output_is_validated_and_skips_are_respected():
    idea = {"source": "arXiv", "title": "t", "text": "x", "url": "https://arxiv.org/abs/1"}
    spec = D.llm_spec(idea, lambda prompt: {**RSI_SPEC, "exec": "rm -rf /"})
    assert "exec" not in spec and spec["source"]["url"] == idea["url"]
    assert D.llm_spec(idea, lambda prompt: {"skip": True}) is None
    with pytest.raises(D.SpecError):
        D.llm_spec(idea, lambda prompt: {"entry": [{"left": {"ind": "os.system"}, "op": ">", "right": 0}], "exit": []})


def _disc(tmp_path, **kw):
    return D.Discovery(klines=lambda s, i, n: _candles(n, seed=hash(s) % 100), get=_get,
                       ask=lambda prompt: RSI_SPEC, path=tmp_path / "d.json", markets=["AUSDT", "BUSDT"], **kw)


def test_a_run_tests_rules_records_results_and_resets_the_schedule(tmp_path):
    d = _disc(tmp_path)
    assert d.due()                                                   # never run -> due
    summary = d.run_once()
    st = d.status()
    assert summary["new"] >= 12 and summary["llm_rules"] == 1 and summary["tested"] == summary["new"]
    assert st["total_trials"] == summary["new"] and st["schedule"]["last_run"] and not d.due()
    rsi = st["candidates"][[c["id"] for c in st["candidates"]].index(D.spec_id(D.validate_spec(RSI_SPEC)))]
    assert rsi["source"]["kind"] == "arXiv" and set(rsi["markets"]) == {"AUSDT", "BUSDT"}
    assert all(c["status"] in {"PASSED", "FAILED"} for c in st["candidates"])
    assert d.run_once()["llm_rules"] == 0                            # the same paper is never re-read
    assert d.status()["total_trials"] > summary["new"]               # DSR trial count keeps growing


def test_survivors_join_the_lab_and_removal_works(tmp_path):
    d = _disc(tmp_path)
    spec = D.validate_spec(RSI_SPEC)
    sid = D.spec_id(spec)
    D.save_state({**D._empty(), "candidates": {sid: {"id": sid, "spec": spec, "status": "PASSED"}}}, tmp_path / "d.json")
    lab = D.discovered_strategies(tmp_path / "d.json")
    label, family, fn = lab["disc_" + sid]
    assert label == "Discovered: RSI dip" and family == "mean reversion" and len(fn(_candles(300))) == 300
    assert d.remove(sid) and D.discovered_strategies(tmp_path / "d.json") == {}
    assert not d.remove("nope")


def test_schedule_every_three_days_and_halt_blocks_runs(tmp_path):
    d = _disc(tmp_path)
    doc = D._empty()
    doc["schedule"]["last_run"] = time.time() - 2 * 86400
    D.save_state(doc, tmp_path / "d.json")
    assert not d.due()
    assert d.due(now=time.time() + 1.01 * 86400)                     # 3 days after the last run
    d.set_schedule(False)
    assert not d.due(now=time.time() + 10 * 86400)
    halted = _disc(tmp_path, halted=lambda: True)
    assert halted.start("manual")["started"] is False


def test_gate_trial_count_override_deflates_more(tmp_path):
    from cryptoscope.desk.strategy_lab import gate_candidates
    c = _candles(1000)
    pos = {"a": D.positions(D.validate_spec(RSI_SPEC), c)}
    one = gate_candidates(c, pos, "1h", 10)["candidates"]["a"]
    many = gate_candidates(c, pos, "1h", 10, n_trials=500)["candidates"]["a"]
    if one["oos_trades"] >= 4:
        assert many["dsr_p"] >= one["dsr_p"]


def test_discovery_endpoints_need_admin(monkeypatch, tmp_path):
    from http.server import ThreadingHTTPServer
    import threading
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
    monkeypatch.setattr(D, "STATE_PATH", tmp_path / "disc.json")
    store = AuthStore(tmp_path / "auth.db")
    data = DashboardData(Path(__file__).resolve().parents[1], {"symbols": ["BTCUSDT"], "interval": "15m", "model": "m",
                         "ollama_url": "http://127.0.0.1:9", "model_timeout_seconds": 1, "model_max_output_tokens": 10,
                         "model_thinking": False})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(data, store, RateLimiter(limit=50, window_sec=60),
                                                            AccountLockoutManager(), None, MarketDataAggregator(["BTCUSDT"])))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        with urlopen(base + "/api/lab/discovery", timeout=20) as r:
            st = json.load(r)
        assert st["schedule"]["enabled"] is True and st["schedule"]["every_days"] == 3
        with urlopen(base + "/lab-discovery.js", timeout=20) as r:
            assert b"RUN DISCOVERY NOW" in r.read()
        for path in ("/api/lab/discovery/run", "/api/lab/discovery/schedule", "/api/lab/discovery/remove"):
            with pytest.raises(HTTPError) as e:
                urlopen(Request(base + path, data=b"{}", headers={"Content-Type": "application/json"}), timeout=20)
            assert e.value.code == 401
    finally:
        srv.shutdown()
        srv.server_close()


def test_ideas_the_llm_could_not_read_are_retried_next_run(tmp_path):
    def down(prompt):
        raise OSError("ollama down")
    d = _disc(tmp_path)
    d._ask = down
    first = d.run_once()
    assert first["llm_errors"] == 1 and first["generated"] == 12 and D.load_state(tmp_path / "d.json")["seen_urls"] == []
    d._ask = lambda prompt: RSI_SPEC
    assert d.run_once()["llm_rules"] == 1
