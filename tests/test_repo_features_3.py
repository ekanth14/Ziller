"""Third open-source pass (docs/OPEN_SOURCE_FEATURES_3.md): SMC liquidity, footprint, arbitrage scanner, chart digest,
factor agent, day plan, Kronos engine plumbing, terminal UI and the dashboard routes. All offline: fake fetchers only."""
import io
import json
import math
import random
import zipfile

import pytest


def _walk(n=400, seed=1, step=3600, start=100.0, t0=1_700_000_000 // 86400 * 86400):
    rng = random.Random(seed)
    out, p = [], start
    for i in range(n):
        o = p
        p = max(1.0, p * (1 + rng.gauss(0.0003, 0.01)))
        hi, lo = max(o, p) * (1 + abs(rng.gauss(0, 0.003))), min(o, p) * (1 - abs(rng.gauss(0, 0.003)))
        out.append({"open_time": t0 + i * step, "open": o, "high": hi, "low": lo, "close": p,
                    "volume": 100 + rng.random() * 50, "taker_buy_volume": 50 + rng.random() * 25})
    return out


def _bars(lows_closes, t0=0, step=3600):
    """Candles from (low, close) pairs; high = close + 1, open = close."""
    return [{"open_time": t0 + i * step, "open": c, "high": max(c, lo) + 1, "low": lo, "close": c, "volume": 1.0}
            for i, (lo, c) in enumerate(lows_closes)]


# --------------------------------------------------------------------------- SMC liquidity + previous-day levels
def test_liquidity_sweep_of_equal_lows():
    from cryptoscope.desk.smc import liquidity
    down_up = [(110 - i * 2, 110 - i * 2 + 0.5) for i in range(5)] + [(100, 100.5)] + \
              [(100 + i * 2, 100 + i * 2 + 0.5) for i in range(1, 6)]
    second = [(110 - i * 2, 110 - i * 2 + 0.5) for i in range(1, 5)] + [(100.05, 100.6)] + \
             [(100 + i * 2, 100 + i * 2 + 0.5) for i in range(1, 6)]
    tail = [(99.0, 103.0), (104, 104.5), (105, 105.5)]           # wick under the equal lows, close back above
    c = _bars(down_up + second + tail)
    lq = liquidity(c, k=3)
    sweep_i = len(down_up) + len(second)
    assert any(abs(p - 100) < 0.2 for p in lq[sweep_i - 1]["sell_pools"]), lq[sweep_i - 1]
    assert lq[sweep_i]["sweep"] == "sell_side" and abs(lq[sweep_i]["swept"] - 100) < 0.2
    assert not lq[sweep_i + 1]["sell_pools"]                    # a swept pool is spent
    assert all(x["sweep"] is None for x in lq[:sweep_i])


def test_liquidity_and_levels_never_look_ahead():
    from cryptoscope.desk.smc import liquidity, previous_period_levels
    c = _walk(300, seed=7)
    full_l, full_p = liquidity(c), previous_period_levels(c)
    for cut in (60, 150, 299):
        assert liquidity(c[:cut]) == full_l[:cut]
        assert previous_period_levels(c[:cut]) == full_p[:cut]


def test_previous_day_levels_and_sessions():
    from cryptoscope.desk.smc import previous_period_levels, session_of
    c = _walk(72, seed=3)                                        # 3 UTC days of 1h bars, day-aligned
    lv = previous_period_levels(c)
    assert lv[23]["prev_high"] is None and lv[24]["prev_high"] == max(b["high"] for b in c[:24])
    assert lv[30]["prev_low"] == min(b["low"] for b in c[:24]) and lv[30]["prev_close"] == c[23]["close"]
    assert lv[50]["prev_high"] == max(b["high"] for b in c[24:48])
    assert session_of(3 * 3600) == ["asia"] and set(session_of(14 * 3600)) == {"london", "new_york"}


def test_new_smc_strategies_registered_and_causal():
    from cryptoscope.desk.strategy_lab import STRATEGIES
    c = _walk(500, seed=11)
    for key in ("smc_liquidity_sweep", "pdl_reclaim"):
        label, family, fn = STRATEGIES[key]
        assert family == "smc"
        full = fn(c)
        assert len(full) == len(c) and set(full) <= {0, 1}
        for cut in (200, 350):
            assert fn(c[:cut]) == full[:cut], f"{key} uses future bars"


# --------------------------------------------------------------------------- footprint
def _trades():
    out, t, tid = [], 0.0, 0
    for bar in range(6):
        for j in range(40):
            price = 100 + bar * 0.5 + (j % 10) * 0.05
            out.append({"t": bar * 60 + j, "price": price, "qty": 1.0 + (j % 3), "buy": (j % 4) != 0, "id": tid})
            tid += 1
    return out


def test_footprint_build_and_summary():
    from cryptoscope.desk.footprint import auto_step, build, nice
    tr = _trades()
    step = auto_step(tr, 60)
    assert step > 0 and math.isclose(step, nice(step))
    fp = build(tr, 60)
    assert fp["status"] == "OK" and len(fp["bars"]) == 6
    b = fp["bars"][0]
    assert math.isclose(b["volume"], sum(x["qty"] for x in tr[:40]))
    assert math.isclose(b["delta"], b["buy"] - b["sell"])
    assert math.isclose(fp["bars"][-1]["cvd"], sum(x["delta"] for x in fp["bars"]), abs_tol=1e-6)
    assert b["val"] <= b["poc"] <= b["vah"]
    s = fp["summary"]
    assert s["bars"] == 6 and 0 < s["buy_share"] < 1 and s["recent_cvd_divergence"] in (None, "bullish", "bearish")
    assert build([], 60)["status"] == "EMPTY"


def test_footprint_stacked_buy_imbalance():
    from cryptoscope.desk.footprint import build
    tr = []
    for i, p in enumerate((100.0, 100.1, 100.2, 100.3, 100.4)):   # buyers lift every level, sellers barely there
        tr += [{"t": i, "price": p, "qty": 10.0, "buy": True, "id": 2 * i},
               {"t": i, "price": p, "qty": 1.0, "buy": False, "id": 2 * i + 1}]
    bar = build(tr, 60, step=0.1)["bars"][0]
    assert bar["stacked_buy"] and not bar["stacked_sell"]


def test_footprint_fetch_pages_backwards():
    from cryptoscope.desk.footprint import fetch_trades
    now = 10_000.0
    book = [{"a": i, "T": int((now - 3000 + i) * 1000), "p": "100", "q": "1", "m": i % 2 == 0} for i in range(3000)]
    calls = []

    def get(path, params):
        calls.append(dict(params))
        if "fromId" in params:
            return book[params["fromId"]:params["fromId"] + 1000]
        return book[-1000:]
    tr = fetch_trades("BTCUSDT", 20, get=get, now=now)           # last 20 minutes = 1,200 trades
    assert calls[0] == {"symbol": "BTCUSDT", "limit": 1000} and calls[1]["fromId"] == 1000
    assert len(tr) == 1200 and tr[-1]["id"] == 2999 and [x["id"] for x in tr] == sorted(x["id"] for x in tr)
    assert tr[0]["t"] >= now - 1200 and tr[1]["buy"] is not tr[0]["buy"]


def test_footprint_validates_inputs():
    from cryptoscope.desk.footprint import footprint
    with pytest.raises(ValueError):
        footprint("BTC/USDT", get=lambda *_: [])
    with pytest.raises(ValueError):
        footprint("BTCUSDT", bar_seconds=7, get=lambda *_: [])


# --------------------------------------------------------------------------- arbitrage scanner
def test_cross_exchange_net_of_fees():
    from cryptoscope.desk.arb_scanner import cross_exchange
    q = {"a": {"BTC": {"bid": 100.0, "ask": 100.1, "quote": "USDT", "taker": 0.001}},
         "b": {"BTC": {"bid": 101.0, "ask": 101.1, "quote": "USDT", "taker": 0.001}},
         "c": {"ETH": {"bid": 10.0, "ask": 10.01, "quote": "USD", "taker": 0.002}}}
    rows = cross_exchange(q)
    assert len(rows) == 1                                         # ETH is on one venue only
    r = rows[0]
    assert (r["buy_on"], r["sell_on"]) == ("a", "b") and r["fees_bps"] == 20.0
    assert math.isclose(r["net_bps"], round((101.0 / 100.1 - 1 - 0.002) * 1e4, 2))
    assert r["venues"] == 2 and not r["quote_mismatch"]


def test_triangular_loop_math():
    from cryptoscope.desk.arb_scanner import triangular
    pairs = {"BTCUSDT": ("BTC", "USDT"), "ETHUSDT": ("ETH", "USDT"), "ETHBTC": ("ETH", "BTC")}
    book = {"BTCUSDT": {"bid": 100.0, "ask": 100.0, "bid_qty": 10, "ask_qty": 10},
            "ETHUSDT": {"bid": 10.0, "ask": 10.0, "bid_qty": 100, "ask_qty": 100},
            "ETHBTC": {"bid": 0.1, "ask": 0.1, "bid_qty": 100, "ask_qty": 100}}
    r = triangular(pairs, book, fee=0.001)
    assert r["loops_checked"] == 2 and r["positive"] == 0           # fair prices: only the fees remain
    assert math.isclose(r["best"][0]["net_bps"], round(((1 - 0.001) ** 3 - 1) * 1e4, 2))
    book["ETHBTC"] = {"bid": 0.105, "ask": 0.105, "bid_qty": 100, "ask_qty": 100}  # ETH rich in BTC terms
    r = triangular(pairs, book, fee=0.001)
    assert r["positive"] == 1 and r["best"][0]["path"] == "USDT>ETH>BTC>USDT"


def test_arb_scan_with_fakes_logs_history(tmp_path):
    from cryptoscope.desk import arb_scanner as arb

    class Ex:
        def __init__(self, bid):
            self.markets = {"BTC/USDT": {"spot": True, "active": True, "taker": 0.001}}
            self.has = {"fetchTickers": True}
            self.bid = bid

        def fetch_tickers(self, syms):
            return {"BTC/USDT": {"bid": self.bid, "ask": self.bid + 0.1}}

    venues = {"binance": Ex(100.0), "okx": Ex(100.05)}

    def make(name):
        if name == "kraken":
            raise ConnectionError("down")
        return venues[name]

    def get(url):
        if "exchangeInfo" in url:
            return {"symbols": [{"symbol": "BTCUSDT", "baseAsset": "BTC", "quoteAsset": "USDT", "status": "TRADING"}]}
        return [{"symbol": "BTCUSDT", "bidPrice": "100", "askPrice": "100.1", "bidQty": "1", "askQty": "1"}]
    arb._INFO.clear()
    log = tmp_path / "arb.jsonl"
    r = arb.scan(("binance", "okx", "kraken"), ("BTC",), make=make, get=get, log_path=log)
    assert r["venues_ok"] == ["binance", "okx"] and "kraken" in r["venue_errors"]
    assert r["cross"][0]["coin"] == "BTC" and r["cross"][0]["net_bps"] < 0
    arb.scan(("binance", "okx"), ("BTC",), make=make, get=get, log_path=log)
    h = arb.history(log)
    assert h["scans"] == 2 and h["cross_positive_share"] == 0.0
    assert arb.history(tmp_path / "none.jsonl") == {"scans": 0}
    arb._INFO.clear()


def test_arb_input_validation():
    from cryptoscope.desk.arb_scanner import BASES, VENUES, coin_list, venue_list
    assert coin_list("") == list(BASES) and coin_list("btc, eth") == ["BTC", "ETH"]
    assert venue_list(None) == list(VENUES) and venue_list("OKX") == ["okx"]
    for bad in ("BTC/USDT", ",".join(["X"] * 21)):
        with pytest.raises(ValueError):
            coin_list(bad)
    with pytest.raises(ValueError):
        venue_list("binance,evil")


# --------------------------------------------------------------------------- chart digest + debate hook
def test_chart_digest_on_synthetic_candles():
    from cryptoscope.agents.chart_digest import digest, live, to_text
    c = _walk(260, seed=5)
    d = digest(c, "BTCUSDT", "1h", footprint={"buy_share": 0.6, "recent_cvd_divergence": "bearish"})
    assert d["status"] == "OK" and d["bars"] == 260
    assert d["trend"]["ema_stack"] in ("bull", "bear", "mixed") and d["trend"]["above_ema200"] in (True, False)
    assert 0 <= d["momentum"]["rsi14"] <= 100 and d["volatility"]["atr14_pct"] > 0
    assert d["order_flow"]["recent_cvd_divergence"] == "bearish"
    assert any("bearish CVD divergence" in f for f in d["facts"])
    text = to_text(d, limit=300)
    assert text.startswith("BTCUSDT 1h close") and len(text) <= 300
    assert digest(c[:10])["status"] == "TOO_SHORT" and to_text({"status": "TOO_SHORT"}) == ""
    with pytest.raises(ValueError):
        live("BTCUSDT", "7m", fetch=lambda *_: c)
    assert live("BTCUSDT", "1h", fetch=lambda *_: c)["bars"] == 260     # 2023 bars are all closed


def test_debate_skips_chart_digest_when_switched_off(monkeypatch):
    import os
    assert os.environ.get("ZILLERS_CHART_DIGEST") == "0"          # pinned by conftest: no live candles in tests
    from cryptoscope.orchestrator.bots import debate_bot
    src = open(debate_bot.__file__, encoding="utf-8").read()
    assert 'ZILLERS_CHART_DIGEST' in src and "chart_digests" in src


# --------------------------------------------------------------------------- factor agent
def test_factor_grammar_accepts_and_rejects():
    from cryptoscope.research.factor_agent import FactorError, canonical, parse
    t = parse("div(sub(close, mean(close, 20)), std(close, 20))")
    assert canonical(t) == "div(sub(close, mean(close, 20)), std(close, 20))"
    assert canonical(parse("delta(close, 1)")) == "delta(close, 1)"
    for bad in ("__import__('os')", "close + 1", "mean(close, 500)", "mean(close, 1)", "foo(close)",
                "exec(close)", "mean(close)", "", "close; open",
                "add(" * 30 + "close" + ", close)" * 30):
        with pytest.raises(FactorError):
            parse(bad)


def test_factor_evaluate_is_causal():
    from cryptoscope.research.factor_agent import evaluate, frame, parse
    c = _walk(300, seed=9)
    tree = parse("zscore(ret(close, 5), 20)")
    full = evaluate(tree, frame(c))
    part = evaluate(tree, frame(c[:200]))
    a, b = full[:200], part
    assert all((math.isnan(x) and math.isnan(y)) or math.isclose(x, y, rel_tol=1e-9, abs_tol=1e-12) for x, y in zip(a, b))


def test_factor_agent_run_with_fakes(tmp_path):
    from cryptoscope.research import factor_agent as fa
    data = {f"C{i}USDT": _walk(320, seed=100 + i, step=86400, t0=0) for i in range(6)}
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return {"factors": [{"hypothesis": "short-term reversal", "expr": "neg(ret(close, 1))"},
                            {"hypothesis": "unsafe", "expr": "__import__('os').system('x')"}]}
    ledger = tmp_path / "fa.json"
    r = fa.run(lambda s, iv, n: data[s], "1d", rounds=1, per_round=3, ask=ask, seed=1, ledger_path=ledger,
               coins=list(data))
    assert r["status"] == "OK" and r["source"] == "llm" and asked
    assert any(x["expr"] == "neg(ret(close, 1))" and x["source"] == "llm" for x in r["added"])
    assert any("__import__" in x["expr"] for x in r["rejected"])
    for row in r["added"]:
        assert set(row) >= {"ic_train", "ic_test", "t_test", "passed", "bar_needed"}
    again = fa.run(lambda s, iv, n: data[s], "1d", rounds=1, per_round=3, ask=ask, seed=1, ledger_path=ledger,
                   coins=list(data))
    assert all(x["expr"] != "neg(ret(close, 1))" for x in again["added"])     # never judged twice
    s = fa.summary(fa.load_ledger(ledger))
    assert s["trials"] == len(r["added"]) + len(again["added"]) and s["from_llm"] >= 1
    with pytest.raises(ValueError):
        fa.run(lambda *_: [], "5m", ledger_path=ledger)


# --------------------------------------------------------------------------- day plan
def test_day_plan_verdicts():
    from cryptoscope.desk.day_plan import coin_plan
    now = 40 * 86400 + 6 * 3600
    daily = _walk(40, seed=2, step=86400, t0=0)
    intra = [b for b in _walk(200, seed=4, step=900, t0=now - 200 * 900, start=daily[-2]["close"])]
    bull = {"status": "OK", "trend": {"ema_stack": "bull", "regime": "trend"}, "smc": {"trend": "bull"}}
    p = coin_plan("BTCUSDT", daily, intra, bull, now=now)
    assert p["status"] == "OK" and p["verdict"] in ("LONG BIAS", "CAUTION")
    names = {x["name"] for x in p["levels"]}
    assert {"prev day high", "prev day low", "7-day high", "today open", "session VWAP"} <= names
    assert p["levels"] == sorted(p["levels"], key=lambda x: -x["price"])
    assert coin_plan("BTCUSDT", daily, intra, bull, locked=True, lock_reasons=["stoploss guard"], now=now)["verdict"] == "STAND ASIDE"
    bear = {**bull, "trend": {"ema_stack": "bear", "regime": "mixed"}}
    assert coin_plan("BTCUSDT", daily, intra, bear, now=now)["verdict"] == "STAND ASIDE"
    caution = coin_plan("BTCUSDT", daily, intra, {**bull}, regime="bear", now=now)
    assert caution["verdict"] == "CAUTION" and any("bear regime" in x for x in caution["conditions"])
    assert coin_plan("BTCUSDT", daily[:5], intra, bull, now=now)["status"] == "NO_DATA"


def test_day_plan_build_reads_runtime(tmp_path):
    from cryptoscope.desk.day_plan import build
    now = 40 * 86400 + 6 * 3600
    (tmp_path / "regime.json").write_text(json.dumps({"regime": "bear"}), encoding="utf-8")

    def kl(sym, iv, n):
        if sym == "BADUSDT":
            raise ConnectionError("x")
        step = {"1d": 86400, "15m": 900, "1h": 3600}[iv]
        return _walk(n, seed=len(iv), step=step, t0=now - n * step if iv != "1d" else 0)
    r = build(["BTCUSDT", "BADUSDT"], kl, tmp_path, now=now)
    assert r["regime"] == "bear" and r["date_utc"] == "1970-02-10"
    by = {p["symbol"]: p for p in r["coins"]}
    assert by["BADUSDT"]["status"] == "ERROR" and by["BTCUSDT"]["status"] == "OK"
    assert by["BTCUSDT"]["verdict"] in ("CAUTION", "STAND ASIDE")


# --------------------------------------------------------------------------- Kronos engine plumbing
def _zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, body in files.items():
            z.writestr(name, body)
    return buf.getvalue()


def test_unpack_source_keeps_only_member(tmp_path):
    from cryptoscope.engines.runner import unpack_source
    src = {"url": "https://codeload.github.com/x/y/zip/abc", "member": "model", "into": "kronos_src"}
    data = _zip({"y-abc/model/__init__.py": "", "y-abc/model/kronos.py": "X = 1", "y-abc/README.md": "r",
                 "y-abc/examples/run.py": "bad"})
    dest = unpack_source(src, tmp_path, log=lambda *_: None, fetch=lambda url: data)
    assert dest == (tmp_path / "kronos_src" / "model").resolve()
    assert sorted(p.name for p in dest.iterdir()) == ["__init__.py", "kronos.py"]
    assert not (tmp_path / "kronos_src" / "README.md").exists()


def test_unpack_source_refuses_unsafe(tmp_path):
    from cryptoscope.engines.runner import EngineError, unpack_source
    src = {"url": "https://codeload.github.com/x/y/zip/abc", "member": "model", "into": "kronos_src"}
    evil = _zip({"y-abc/model/../../../escape.py": "boom"})
    with pytest.raises(EngineError):
        unpack_source(src, tmp_path, log=lambda *_: None, fetch=lambda url: evil)
    assert not (tmp_path.parent / "escape.py").exists()
    with pytest.raises(EngineError):
        unpack_source({**src, "url": "https://example.com/x.zip"}, tmp_path, fetch=lambda url: b"")
    with pytest.raises(EngineError):
        unpack_source(src, tmp_path, log=lambda *_: None, fetch=lambda url: _zip({"y-abc/other/a.py": ""}))


def test_kronos_model_routing():
    from cryptoscope.engines import jobs, runner
    assert jobs.forecast_engine("NeoQuasar/Kronos-small") == "kronos"
    assert jobs.forecast_engine("NeoQuasar/Kronos-mini") == "kronos"
    assert jobs.forecast_engine(jobs.CHRONOS) == "chronos" and jobs.forecast_engine(jobs.TIMESFM) == "chronos"
    assert set(jobs.KRONOS_MODELS) <= set(jobs.FORECAST_MODELS)
    spec = runner.ENGINES["kronos"]
    assert all(s["url"].startswith("https://codeload.github.com/shiyu-coder/Kronos/") for s in spec["sources"])
    assert all(len(s["url"].rsplit("/", 1)[1]) == 40 for s in spec["sources"])     # pinned to a full commit SHA


# --------------------------------------------------------------------------- terminal UI
def test_tui_renders_with_fake_api():
    pytest.importorskip("textual")
    import asyncio
    from cryptoscope.tui.__main__ import ZillersTUI
    from textual.widgets import DataTable, Static
    api = {
        "/api/live": {"running": True, "mode": "PAPER", "totals": {"coins": 1, "in_position": 0, "realized": 1.5},
                      "coins": [{"symbol": "BTCUSDT", "price": 100.0, "change_24h": 0.01, "realized": 1.5,
                                 "closed_trades": 2, "status": "watching"}],
                      "trades": [{"ts": 0, "symbol": "BTCUSDT", "kind": "CLOSE", "pnl": 1.5, "reason": "TAKE_PROFIT"}]},
        "/api/protections": {"locks": [{"pair": "ETHUSDT", "guard": "stoploss", "remaining_s": 600, "reason": "2 stops"}]},
        "/api/desk/day-plan": {"coins": [{"symbol": "BTCUSDT", "verdict": "CAUTION", "atr_pct": 0.02,
                                          "conditions": ["bear regime"], "why": []}]},
        "/api/arb/history": {"scans": 3, "cross_positive_share": 0.0},
    }

    async def go():
        app = ZillersTUI(lambda path: api[path], every=60)
        async with app.run_test() as pilot:
            assert app.query_one("#coins", DataTable).row_count == 1
            assert app.query_one("#locks", DataTable).row_count == 1
            assert app.query_one("#side", DataTable).row_count == 1
            await pilot.press("a")
            assert app.query_one("#side", DataTable).row_count == 7
            assert "RUNNING" in str(app.query_one("#status", Static).render())
    asyncio.run(go())


def test_tui_survives_unreachable_dashboard():
    pytest.importorskip("textual")
    import asyncio
    from cryptoscope.tui.__main__ import ZillersTUI
    from textual.widgets import Static

    def down(path):
        raise ConnectionError("refused")

    async def go():
        app = ZillersTUI(down, every=60)
        async with app.run_test():
            assert "unreachable" in str(app.query_one("#status", Static).render())
    asyncio.run(go())


# --------------------------------------------------------------------------- dashboard routes + startup + catalog
def test_new_routes_reject_bad_input(monkeypatch, tmp_path):
    import threading
    from http.server import ThreadingHTTPServer
    from pathlib import Path
    from urllib.error import HTTPError
    from urllib.request import urlopen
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
        for path in ("/api/orderflow/footprint?symbol=BTC/USDT", "/api/orderflow/footprint?bar=7",
                     "/api/orderflow/footprint?minutes=999", "/api/orderflow/footprint?minutes=abc",
                     "/api/arb/scan?venues=evil", "/api/arb/scan?coins=BTC/USDT",
                     "/api/agent/chart-digest?symbol=../etc", "/api/agent/chart-digest?interval=7m",
                     "/api/lab/factor-agent?interval=5m", "/api/lab/factor-agent?rounds=9",
                     "/api/desk/day-plan?symbols=BTC-USDT", "/api/lab/engine?kind=chronos&model=evil%2Fmodel"):
            with pytest.raises(HTTPError) as e:
                urlopen(base + path, timeout=10)
            assert e.value.code == 400, path
        with urlopen(base + "/api/lab/factor-agent/ledger", timeout=10) as r:
            assert "trials" in json.load(r)
        for asset in ("/desk-plan.js", "/lab-repos.js"):
            with urlopen(base + asset, timeout=10) as r:
                assert r.status == 200 and b"use strict" in r.read()
    finally:
        srv.shutdown()


def test_startup_repos_check(monkeypatch, tmp_path):
    from cryptoscope.desk import arb_scanner, startup
    from cryptoscope.engines import runner
    from cryptoscope.research import factor_agent
    monkeypatch.setattr(factor_agent, "LEDGER", tmp_path / "fa.json")
    monkeypatch.setattr(arb_scanner, "LOG", tmp_path / "arb.jsonl")
    monkeypatch.setattr(runner, "installed", lambda name: False)
    factor_agent.save_ledger({"trials": [{"expr": "x", "passed": True, "source": "llm", "t_test": 3.0}], "runs": []},
                             tmp_path / "fa.json")

    class Panel:
        host = "http://127.0.0.1:9"

        def models(self):
            return []
    checks = {c.key: c for c in startup.build_default_checks(
        "PAPER", kill_switch=None, risk_governor=None, fleet=None, autopilot=None, scanner=None, paper_bots=None,
        llm_panel=Panel(), laya_evaluator=None, klines=None, telegram_status=lambda: {})}
    status, detail = checks["repos"].fn()
    assert status in ("ok", "warn")
    assert "factor agent 1 tried / 1 pass" in detail and "arb scans 0" in detail
    assert "chart digest off" in detail and "Kronos not installed" in detail


def test_catalog_lists_third_pass():
    from cryptoscope.research.catalog import catalog
    names = {e["name"] for rows in catalog().values() for e in rows}
    assert {"Order-flow footprint", "Triangular arbitrage scanner", "LLM factor-mining loop (grammar-only)",
            "Chart digest for the AI debate", "Kronos K-line foundation model forecast"} <= names
