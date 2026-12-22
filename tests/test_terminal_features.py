"""Bloomberg / Jane Street terminal features, the strategy-unblocking fix and the fund-size algorithm. Offline."""
from __future__ import annotations

import asyncio
import json
import math
import random
import sqlite3

import pytest

from cryptoscope.execution import fund_profile as fp
from cryptoscope.execution.controllers import Controllers
from cryptoscope.learning import adapt

LIQUID = {"quote_volume": 2e9, "spread_bps": 0.2, "sigma": 0.03}       # a major
THIN = {"quote_volume": 2e5, "spread_bps": 8.0, "sigma": 0.06}         # a small cap


# --------------------------------------------------------------------------- fund profile
def test_tiers_and_minimum_position():
    assert [fp.tier_of(x) for x in (100, 1000, 25_000, 100_000, 1e6)] == ["micro", "small", "medium", "large", "institutional"]
    assert fp.min_position_usd(5.0, True) == 11.0 and fp.min_position_usd(5.0, False) == 5.5


def test_build_scales_positions_and_order_size_with_nav():
    coins = {f"C{i}USDT": dict(LIQUID) for i in range(25)}
    micro, medium, inst = fp.build(100, coins), fp.build(25_000, coins), fp.build(2e6, coins)
    assert micro["max_positions"] == 3 and micro["order_share"] == pytest.approx(0.30)
    assert medium["max_positions"] == 10 and medium["order_usd"] == pytest.approx(2250, rel=1e-3)
    assert inst["max_positions"] == 20 and inst["order_share"] == pytest.approx(0.045)
    assert micro["risk_per_trade"] > medium["risk_per_trade"] > inst["risk_per_trade"]
    tiny = fp.build(8, coins)
    assert tiny["max_positions"] == 0 and any("too small to trade" in n for n in tiny["notes"])
    with pytest.raises(ValueError):
        fp.build(float("nan"), coins)
    # market data for only 2 of the fleet's 23 coins must not cap the fund at 2 positions
    assert fp.build(25_000, {"AUSDT": dict(LIQUID), "BUSDT": dict(LIQUID)})["max_positions"] == 2
    assert fp.build(25_000, {"AUSDT": dict(LIQUID), "BUSDT": dict(LIQUID)}, universe=23)["max_positions"] == 10


def test_build_flags_thin_coins_and_expensive_timeframes():
    p = fp.build(200_000, {"BIGUSDT": dict(LIQUID), "THINUSDT": dict(THIN)})
    assert p["coins"]["BIGUSDT"]["tradable"] and p["coins"]["THINUSDT"]["max_order_usd"] < p["order_usd"]
    big = p["coins"]["BIGUSDT"]
    assert big["round_trip_bps"] > 2 * 0.001 * 1e4                       # fees + spread + impact
    assert "4h" in big["intervals_ok"] and "1m" not in big["intervals_ok"]  # a 1m target cannot pay 20 bp of fees


def test_impact_grows_with_square_root_of_size():
    a, b = fp.impact_bps(1e4, 1e9, 0.03), fp.impact_bps(4e4, 1e9, 0.03)
    assert b == pytest.approx(2 * a) and fp.impact_bps(0, 1e9, 0.03) == 0 and fp.impact_bps(1, 0, 0.03) == math.inf


def test_check_vetoes_and_shrinks_but_never_raises():
    p = fp.build(25_000, {"BIGUSDT": dict(LIQUID), "THINUSDT": dict(THIN)})
    why, cap, _ = fp.check(p, "BIGUSDT", 100, 103, 5000, open_positions=10, coin=LIQUID)
    assert why.startswith("FUND_MAX_POSITIONS") and cap == 0
    why, cap, _ = fp.check(p, "BIGUSDT", 100, 103, 5000, open_positions=1, coin=LIQUID)
    assert why is None and cap == pytest.approx(p["order_usd"])         # shrunk to the order share
    why, cap, _ = fp.check(p, "BIGUSDT", 100, 103, 100, open_positions=1, coin=LIQUID)
    assert why is None and cap == 100                                     # never above what was asked
    why, _, _ = fp.check(p, "BIGUSDT", 100, 100.05, 1000, open_positions=1, coin=LIQUID)
    assert why.startswith("FUND_COST")                                    # 5 bp target vs >= 20 bp round trip
    thin_p = fp.build(25_000, {"DUSTUSDT": {"quote_volume": 1000, "spread_bps": 30, "sigma": 0.1}})
    why, _, _ = fp.check(thin_p, "DUSTUSDT", 1, 1.1, 500, open_positions=0, coin=None)
    assert why.startswith("FUND_LIQUIDITY")
    why, cap, notes = fp.check(p, "BIGUSDT", 100, 103, 2000, open_positions=1, coin=LIQUID, stop_distance=0.10,
                               current_risk_fraction=0.01)
    assert cap == pytest.approx(25_000 * 0.005 / 0.10) and any("risk" in n for n in notes)


def test_check_in_test_mode_keeps_count_and_size():
    p = fp.build(25_000, {"BIGUSDT": dict(LIQUID)})
    why, cap, _ = fp.check(p, "BIGUSDT", 100, 103, 9000, open_positions=50, coin=LIQUID, test_mode=True)
    assert why is None and cap == 9000


def test_apply_start_raises_only_for_tiny_funds_and_tightens_count():
    class Bot:
        max_order_pct, max_per_coin_pct, max_open_positions = 0.05, 0.05, 23
    tiny = Bot()
    changed = fp.apply_start(tiny, fp.build(60, {"BIGUSDT": dict(LIQUID)}))
    assert tiny.max_order_pct > 0.05 and tiny.max_order_pct * 60 >= 11.0 and changed
    big = Bot()
    fp.apply_start(big, fp.build(25_000, {f"C{i}USDT": dict(LIQUID) for i in range(30)}))
    assert big.max_order_pct == 0.05 and big.max_open_positions == 10
    test = Bot()
    fp.apply_start(test, fp.build(25_000, {f"C{i}USDT": dict(LIQUID) for i in range(30)}), test_mode=True)
    assert test.max_open_positions == 23


def test_fund_gate_modes_and_market_file(tmp_path, monkeypatch):
    path = tmp_path / "fund_market.json"
    fp.save_market({"BIGUSDT": dict(LIQUID)}, path)
    assert fp.load_market(path)["BIGUSDT"]["quote_volume"] == 2e9
    monkeypatch.setenv("ZILLERS_FUND_PROFILE", "apply")
    gate = fp.FundGate(path)
    assert gate.check(25_000, "BIGUSDT", 100, 103, 9000, 11)[0].startswith("FUND_MAX_POSITIONS")
    few = fp.FundGate(path)
    assert few.profile(25_000, coins=[f"C{i}USDT" for i in range(22)] + ["BIGUSDT"])["max_positions"] == 10
    monkeypatch.setenv("ZILLERS_FUND_PROFILE", "report")
    assert fp.FundGate(path).check(25_000, "BIGUSDT", 100, 103, 9000, 11) == (None, 9000, [])


def test_fetch_market_from_public_ticker():
    def get(url):
        assert url.endswith("/ticker/24hr")
        return [{"symbol": "BTCUSDT", "quoteVolume": "1e9", "highPrice": "105", "lowPrice": "95", "lastPrice": "100",
                 "bidPrice": "99.99", "askPrice": "100.01"},
                {"symbol": "OTHERUSDT", "quoteVolume": "5"}]
    m = fp.fetch_market(["BTCUSDT"], get)
    assert set(m) == {"BTCUSDT"} and m["BTCUSDT"]["quote_volume"] == 1e9 and m["BTCUSDT"]["spread_bps"] == pytest.approx(2, rel=0.01)
    assert 0 < m["BTCUSDT"]["sigma"] < 0.2


def _risk_bot_decision(gate, nav=25_000.0, open_positions=None, take_profit=103.0):
    from cryptoscope.orchestrator.bots.risk_bot import RiskBot
    from cryptoscope.orchestrator.event_bus import EventBus
    from cryptoscope.orchestrator.events import DebateResult, RiskDecision, TradeIntent

    async def go():
        bot = RiskBot(EventBus(), initial_nav=nav, max_order_pct=0.17, max_per_coin_pct=0.17, max_open_positions=30,
                      fund_gate=gate)
        bot.correlation_cap = 2.0
        bot.open_positions.update(open_positions or {})
        it = TradeIntent(strategy_id="s", symbol="BIGUSDT", direction="BUY", entry_price=100.0, stop_loss=99.0,
                         take_profit=take_profit)
        bot.cached_intents[it.intent_id] = it
        out = []

        async def emit(ev):
            out.append(ev)
        bot.emit = emit
        await bot._evaluate_risk(DebateResult(intent_id=it.intent_id, symbol="BIGUSDT", verdict="APPROVE", conviction_score=8))
        return next(e for e in out if isinstance(e, RiskDecision))
    return asyncio.run(go())


def test_risk_bot_fund_gate_vetoes_and_shrinks(tmp_path, monkeypatch):
    monkeypatch.setenv("ZILLERS_FUND_PROFILE", "apply")
    path = tmp_path / "m.json"
    fp.save_market({"BIGUSDT": dict(LIQUID)}, path)
    gate = fp.FundGate(path)
    full = {f"X{i}USDT": {"usd_value": 10.0, "entry": 1.0, "stop": 0.99} for i in range(10)}
    d = _risk_bot_decision(gate, open_positions=full)
    assert d.decision == "VETOED" and "FUND_MAX_POSITIONS" in " ".join(d.veto_reasons)
    d = _risk_bot_decision(gate, take_profit=100.05)
    assert d.decision == "VETOED" and "FUND_COST" in " ".join(d.veto_reasons)
    d = _risk_bot_decision(gate)
    assert d.decision == "APPROVED" and d.position_size_usd <= 25_000 * 0.10 + 1e-6


class _Broken:
    def check(self, *a, **k):
        raise RuntimeError("boom")


def test_risk_bot_survives_a_broken_fund_gate():
    assert _risk_bot_decision(_Broken()).decision == "APPROVED"


# --------------------------------------------------------------------------- unblocking: reversible decay
def _losing(n=40):
    return [-0.004 + 0.002 * ((k % 5) - 2) for k in range(n)]


def test_controllers_record_who_switched_off(tmp_path):
    ctl = Controllers(tmp_path / "c.json")
    ctl.update("a", {"enabled": False}, "learning:decay")
    ctl.update("b", {"enabled": False}, "admin")
    assert ctl.get("a")["off_by"] == "learning" and ctl.get("b")["off_by"] == "admin"
    ctl.update("a", {"retry_at": 123.0, "off_count": 99, "pinned": True}, "learning:decay")
    assert ctl.get("a")["retry_at"] == 123.0 and ctl.get("a")["off_count"] == 20 and ctl.get("a")["pinned"] is True
    ctl.update("a", {"enabled": True}, "admin")
    assert ctl.get("a")["off_by"] is None and ctl.get("a")["retry_at"] is None


def test_decay_switches_off_with_a_doubling_retry(tmp_path):
    ctl = Controllers(tmp_path / "c.json")
    adapt.edge_and_decay(ctl, {"s": _losing()}, 0.17, now=1000.0, mode="PAPER")
    c = ctl.get("s")
    assert c["enabled"] is False and c["retry_at"] == 1000.0 + 48 * 3600 and c["off_count"] == 1


def test_decay_re_enables_when_the_evidence_clears(tmp_path):
    ctl = Controllers(tmp_path / "c.json")
    ctl.update("s", {"enabled": False}, "learning:decay")
    flat = [0.001 * ((k % 5) - 2) for k in range(40)]
    ch = adapt.edge_and_decay(ctl, {"s": flat}, 0.17, now=1000.0, mode="LIVE")
    assert ctl.get("s")["enabled"] is True and ctl.get("s")["size_mult"] <= 0.5 and ch[0]["id"] == "on:s"


def test_probation_only_in_paper_after_the_retry_time(tmp_path):
    ctl = Controllers(tmp_path / "c.json")
    ctl.update("s", {"enabled": False, "retry_at": 5000.0, "off_count": 1}, "learning:decay")
    adapt.edge_and_decay(ctl, {"s": _losing()}, 0.17, now=4000.0, mode="PAPER")
    assert ctl.get("s")["enabled"] is False                               # not yet
    adapt.edge_and_decay(ctl, {"s": _losing()}, 0.17, now=6000.0, mode="LIVE")
    assert ctl.get("s")["enabled"] is False                               # never outside PAPER
    adapt.edge_and_decay(ctl, {"s": _losing()}, 0.17, now=6000.0, mode="PAPER")
    assert ctl.get("s")["enabled"] is True and ctl.get("s")["size_mult"] == adapt.MIN_SIZE_MULT
    adapt.edge_and_decay(ctl, {"s": _losing()}, 0.17, now=7000.0, mode="PAPER")  # still losing: off again, longer
    assert ctl.get("s")["enabled"] is False and ctl.get("s")["retry_at"] == 7000.0 + 96 * 3600


def test_pinned_strategy_keeps_trading_small_in_paper(tmp_path):
    ctl = Controllers(tmp_path / "c.json")
    ctl.update("s", {"pinned": True}, "admin")
    adapt.edge_and_decay(ctl, {"s": _losing()}, 0.17, now=1000.0, mode="PAPER")
    assert ctl.get("s")["enabled"] is True and ctl.get("s")["size_mult"] == adapt.MIN_SIZE_MULT
    adapt.edge_and_decay(ctl, {"s": _losing()}, 0.17, now=1000.0, mode="LIVE")
    assert ctl.get("s")["enabled"] is False                               # pinning is a paper-only exception


def test_admin_off_is_never_touched(tmp_path):
    ctl = Controllers(tmp_path / "c.json")
    ctl.update("s", {"enabled": False}, "admin")
    great = [0.01 + 0.001 * (k % 3) for k in range(60)]
    assert adapt.edge_and_decay(ctl, {"s": great}, 0.17, now=1e9, mode="PAPER") == []
    assert ctl.get("s")["enabled"] is False


def test_startup_controllers_check(tmp_path, monkeypatch):
    from cryptoscope.desk import startup
    from cryptoscope.execution import controllers as cmod
    monkeypatch.setattr(cmod, "FILE", tmp_path / "c.json")
    monkeypatch.setattr(cmod.Controllers.__init__, "__defaults__", (tmp_path / "c.json", None))

    class Panel:
        host = "http://127.0.0.1:9"

        def models(self):
            return []
    checks = {c.key: c for c in startup.build_default_checks(
        "PAPER", kill_switch=None, risk_governor=None, fleet=None, autopilot=None, scanner=None, paper_bots=None,
        llm_panel=Panel(), laya_evaluator=None, klines=None, telegram_status=lambda: {})}
    Controllers(tmp_path / "c.json").update("a", {"pinned": True}, "admin")
    assert checks["controllers"].fn()[0] == "ok"
    Controllers(tmp_path / "c.json").update("b", {"enabled": False, "retry_at": 9e18}, "learning:decay")
    status, detail = checks["controllers"].fn()
    assert status == "warn" and "b off by learning" in detail and "CONTROLLER_OFF" in detail


# --------------------------------------------------------------------------- Bloomberg YCRV / FXIP
CSV = ('Date,"1 Mo","3 Mo","2 Yr","10 Yr","30 Yr"\n'
       '12/05/2026,4.10,4.05,3.60,3.90,4.40\n12/04/2026,4.11,4.06,3.62,3.88,4.39\n'
       '11/03/2026,4.30,4.20,3.95,3.85,4.30\nbad,row\n')


def test_curve_spreads_and_month_ago():
    from datetime import date
    from cryptoscope.desk import macro_rates as mr
    rows = mr.parse_curve_csv(CSV)
    assert [r["date"] for r in rows] == ["2026-12-05", "2026-12-04", "2026-11-03"]
    c = mr.curve(lambda url: CSV.encode(), today=date(2026, 12, 6))
    assert c["spread_2s10s_bp"] == 30.0 and c["spread_3m10y_bp"] == -15.0 and c["inverted"] is True
    assert c["month_ago_date"] == "2026-11-03" and c["spread_2s10s_month_ago_bp"] == -10.0
    assert c["change_1d_bp"]["10 Yr"] == 2.0


def test_currencies_dollar_moves():
    from datetime import date
    from cryptoscope.desk import macro_rates as mr

    def get(url):
        rates = {"EUR": 0.9, "JPY": 150.0, "GBP": 0.8, "CNY": 7.2, "CHF": 0.88, "INR": 84.0}
        if "latest" not in url:
            rates = {k: v / 1.02 for k, v in rates.items()}
        return json.dumps({"date": "2026-12-05", "rates": rates}).encode()
    fx = mr.currencies(get, today=date(2026, 12, 6))
    assert len(fx["rates"]) == 6 and fx["usd_broad_1m"] == pytest.approx(0.02, abs=1e-4)
    snap = mr.snapshot(lambda url: (_ for _ in ()).throw(OSError("down")))
    assert "error" in snap["curve"] and "error" in snap["fx"]


# --------------------------------------------------------------------------- RRG / lead-lag
def _bars(closes, step=86400, t0=0):
    return [{"open_time": t0 + i * step, "open": c, "high": c, "low": c, "close": c, "volume": 1.0} for i, c in enumerate(closes)]


def test_rrg_quadrants_follow_relative_strength():
    from cryptoscope.desk import rrg
    bench = _bars([100.0] * 80)
    up = _bars([100 * 1.01 ** (i ** 1.3) for i in range(80)])      # accelerating out- / under-performance
    down = _bars([100 * 0.99 ** (i ** 1.3) for i in range(80)])
    assert rrg.quadrant(rrg.series(up, bench)[-1]["ratio"], rrg.series(up, bench)[-1]["momentum"]) == "LEADING"
    assert rrg.quadrant(rrg.series(down, bench)[-1]["ratio"], rrg.series(down, bench)[-1]["momentum"]) == "LAGGING"
    assert rrg.quadrant(101, 99) == "WEAKENING" and rrg.quadrant(99, 101) == "IMPROVING"
    data = {"BTCUSDT": bench, "UPUSDT": up, "DNUSDT": down}
    out = rrg.build(lambda s, iv, n: data[s], ["UPUSDT", "DNUSDT"], "1d", now=1e12)
    assert out["quadrants"]["LEADING"] == 1 and out["quadrants"]["LAGGING"] == 1
    with pytest.raises(ValueError):
        rrg.build(lambda s, iv, n: [], ["UPUSDT"], "3m")


def test_lead_lag_finds_a_one_bar_delay():
    from cryptoscope.desk import lead_lag
    rnd = random.Random(7)
    r = [rnd.gauss(0, 0.01) for _ in range(800)]
    btc, coin = [100.0], [100.0]
    for i in range(1, 800):
        btc.append(btc[-1] * math.exp(r[i]))
        coin.append(coin[-1] * math.exp(0.8 * r[i - 1] + rnd.gauss(0, 0.004)))
    out = lead_lag.cross_corr(_bars(btc, 60), _bars(coin, 60), max_lag=3)
    assert out["best_lag"] == 1 and out["btc_leads"] and out["corr"][1] > 0.8
    rev = lead_lag.cross_corr(_bars(coin, 60), _bars(btc, 60), max_lag=3)
    assert rev["best_lag"] == -1 and rev["coin_leads"]
    noise = lead_lag.cross_corr(_bars(btc, 60), _bars([100 * math.exp(rnd.gauss(0, .01)) for _ in range(800)], 60))
    assert not noise["btc_leads"]
    # common factor with a shared 2-bar reversal: big matching c(+2) and c(-2) -> symmetric, no lead either way
    f = [rnd.gauss(0, 0.01) for _ in range(800)]
    shock = [f[i] - 0.5 * f[i - 2] if i >= 2 else f[i] for i in range(800)]
    x, y = [100.0], [100.0]
    for i in range(1, 800):
        x.append(x[-1] * math.exp(shock[i] + rnd.gauss(0, 0.002)))
        y.append(y[-1] * math.exp(shock[i] + rnd.gauss(0, 0.002)))
    sym = lead_lag.cross_corr(_bars(x, 60), _bars(y, 60), max_lag=3)
    assert lead_lag._clip({i: (0.5 if i == 3 else 0.001 * (i % 7 - 3)) for i in range(50)})[3] < 0.05   # spike clipped
    assert abs(sym["best_lag"]) == 2 and sym["symmetric"] and not sym["btc_leads"] and not sym["coin_leads"]


# --------------------------------------------------------------------------- markouts / portfolio risk
def test_markouts_from_journal_and_minute_bars(tmp_path):
    from cryptoscope.desk import markouts
    db = sqlite3.connect(tmp_path / "j.db")
    db.execute("CREATE TABLE fills (timestamp REAL, symbol TEXT, side TEXT, fill_price REAL, fee_usd REAL, slippage_pct REAL)")
    t0 = 1_700_000_010.0
    db.executemany("INSERT INTO fills VALUES (?,?,?,?,?,?)", [(t0, "AUSDT", "BUY", 100.0, 0.1, 0.0),
                                                            (t0 + 30, "AUSDT", "SELL", 101.0, 0.1, 0.0)])
    db.commit()
    db.close()
    base = math.floor(t0 / 60) * 60

    def fetch(sym, iv, start, end):
        return [{"open_time": base + k * 60, "close": 100.0 - 0.1 * k if k <= 5 else 99.5 + 0.05 * (k - 5)} for k in range(-1, 63)]
    m = markouts.markout(t0, 100.0, fetch("AUSDT", "1m", 0, 0))
    assert m[1] == pytest.approx(-10.0) and m[5] == pytest.approx(-50.0)
    out = markouts.build(tmp_path / "j.db", fetch, now=t0 + 7200)
    assert out["entries"] == 1 and out["summary"][1]["mean_bp"] == pytest.approx(-10.0)
    assert "urgency" in out["verdict"]
    assert markouts.build(tmp_path / "j.db", fetch, now=t0 + 60)["entries"] == 0   # the hour has not closed yet
    assert markouts.entries(tmp_path / "missing.db") == []


def test_portfolio_risk_contributions_and_var():
    from cryptoscope.desk import port_risk
    rnd = random.Random(3)
    n = 24 * 30
    common = [rnd.gauss(0, 0.004) for _ in range(n)]
    a = [100.0]
    b = [100.0]
    c = [100.0]
    for i in range(1, n):
        a.append(a[-1] * math.exp(common[i] + rnd.gauss(0, 0.001)))
        b.append(b[-1] * math.exp(common[i] + rnd.gauss(0, 0.001)))
        c.append(c[-1] * math.exp(rnd.gauss(0, 0.012)))
    candles = {"AUSDT": _bars(a, 3600), "BUSDT": _bars(b, 3600), "CUSDT": _bars(c, 3600)}
    pos = {"AUSDT": {"usd": 1000, "stop": 98, "price": 100}, "BUSDT": {"usd": 1000}, "CUSDT": {"usd": 1000}}
    out = port_risk.analyse(pos, candles, 10_000)
    assert out["status"] == "OK" and sum(r["risk_share"] for r in out["rows"]) == pytest.approx(1, abs=0.01)
    assert out["rows"][0]["symbol"] == "CUSDT"                            # the volatile coin carries the most risk
    assert out["most_correlated"]["a"] == "AUSDT" and out["most_correlated"]["corr"] > 0.9
    assert out["cvar95_1d_usd"] >= out["var95_1d_usd"] > 0
    assert out["all_stops_loss_usd"] == pytest.approx(20.0) and out["diversification_ratio"] > 1
    assert port_risk.analyse({}, {}, 1000)["status"] == "NO_POSITIONS"
    assert port_risk.analyse({"AUSDT": {"usd": 5}}, {"AUSDT": _bars(a[:20], 3600)}, 1000)["status"] == "TOO_SHORT"


# --------------------------------------------------------------------------- ntfy push
def test_ntfy_topic_validation_and_send(monkeypatch):
    from cryptoscope.telegram import notify
    assert notify.ntfy_topic({"NTFY_TOPIC": "abc"}) == "" and notify.ntfy_topic({"NTFY_TOPIC": "a/../b"}) == ""
    assert notify.send_ntfy("x", {})["ok"] is False
    assert "https" in notify.send_ntfy("x", {"NTFY_TOPIC": "zillers-test", "NTFY_SERVER": "http://evil"})["error"]
    sent = {}

    class Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake(req, timeout=10):
        sent.update(url=req.full_url, body=req.data, headers=dict(req.headers))
        return Resp()
    monkeypatch.setattr("urllib.request.urlopen", fake)
    out = notify.send_ntfy("<b>BUY</b> BTC", {"NTFY_TOPIC": "zillers-test"})
    assert out == {"ok": True} and sent["url"] == "https://ntfy.sh/zillers-test" and sent["body"] == b"BUY BTC"
    assert "zillers-test" not in json.dumps(out)


# --------------------------------------------------------------------------- dashboard routes and assets
def test_terminal_routes_and_assets(monkeypatch, tmp_path):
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
        for path in ("/api/markets/rrg?interval=5m", "/api/lab/lead-lag?interval=1d", "/api/fund/profile?nav=-5",
                     "/api/fund/profile?nav=abc"):
            with pytest.raises(HTTPError) as e:
                urlopen(base + path, timeout=10)
            assert e.value.code == 400, path
        for asset in ("/cmdbar.js", "/fund.js", "/markets-terminal.js", "/pnl-risk.js"):
            with urlopen(base + asset, timeout=10) as r:
                assert r.status == 200 and b"use strict" in r.read(), asset
        for page, ids in (("/markets", (b'id="rates"', b'id="rrg"', b'id="leadlag"', b"/markets-terminal.js")),
                          ("/pnl", (b'id="port"', b'id="markouts"', b'id="fund"', b"/pnl-risk.js"))):
            with urlopen(base + page, timeout=10) as r:
                html = r.read()
            assert all(i in html for i in ids) and b"/cmdbar.js" in html, page
            assert html.count(b'id="cot"') <= 1 and html.count(b'id="macro"') <= 1
    finally:
        srv.shutdown()
