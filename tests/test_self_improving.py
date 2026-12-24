"""Self-improving loop: edge sizer, decay shut-off, regime budgets, scale-out (replay + paper), open-risk cap,
scalper search / promotion and fast-bar signals."""
import asyncio
import json
import sqlite3
import time

import pytest

from cryptoscope.execution.controllers import Controllers
from cryptoscope.learning import adapt
from cryptoscope.learning.outcomes import replay, replay_scale_out


def _journal(path, trades):
    """trades: (strategy, symbol, ret) closed one hour apart, each after its approved intent."""
    db = sqlite3.connect(path)
    db.executescript("""CREATE TABLE trade_intents(timestamp REAL, intent_id TEXT, strategy_id TEXT);
        CREATE TABLE risk_decisions(timestamp REAL, intent_id TEXT, symbol TEXT, decision TEXT);
        CREATE TABLE positions_closed(timestamp REAL, symbol TEXT, entry_price REAL, quantity REAL, pnl_usd REAL);""")
    t = time.time() - 20 * 86400
    for k, (sid, sym, ret) in enumerate(trades):
        ts = t + k * 3600
        db.execute("INSERT INTO trade_intents VALUES(?,?,?)", (ts, f"i{k}", sid))
        db.execute("INSERT INTO risk_decisions VALUES(?,?,?,?)", (ts, f"i{k}", sym, "APPROVED"))
        db.execute("INSERT INTO positions_closed VALUES(?,?,?,?,?)", (ts + 600, sym, 1.0, 100.0, 100.0 * ret))
    db.commit()
    db.close()


def test_closed_trades_are_attributed_to_their_strategy(tmp_path):
    _journal(tmp_path / "j.db", [("a", "XUSDT", 0.01), ("b", "YUSDT", -0.02), ("a", "XUSDT", 0.03)])
    by = adapt.closed_by_strategy(tmp_path / "j.db", 0)
    assert by == {"a": [pytest.approx(0.01), pytest.approx(0.03)], "b": [pytest.approx(-0.02)]}


def test_edge_sizer_grows_only_with_proven_edge_and_cuts_losers(tmp_path):
    ctl = Controllers(tmp_path / "ctl.json")
    win = [0.004 + 0.002 * ((k % 5) - 2) for k in range(40)]                 # mean +0.4 %, small spread
    lose = [-0.004 + 0.002 * ((k % 5) - 2) for k in range(20)]
    few = [0.01] * 10
    changes = adapt.edge_and_decay(ctl, {"winner": win, "loser": lose, "new": few}, max_order_pct=0.17)
    assert ctl.get("winner")["size_mult"] == pytest.approx(0.33 / 0.17, abs=0.01)    # capped at 33 % of NAV per order
    assert ctl.get("loser")["size_mult"] == 0.5 and ctl.get("loser")["enabled"] is False   # cut back + decay off
    assert ctl.get("new")["size_mult"] == 1.0 and ctl.get("new")["enabled"] is True        # not enough evidence
    assert {c["id"] for c in changes} == {"size:winner", "size:loser", "off:loser"}
    assert adapt.edge_and_decay(ctl, {"winner": win}, 0.17) == []              # no change, nothing reported


def _risk_decision(ctl, strategy, nav=1000.0, open_positions=None, stop=0.99):
    from cryptoscope.orchestrator.bots.risk_bot import RiskBot
    from cryptoscope.orchestrator.event_bus import EventBus
    from cryptoscope.orchestrator.events import DebateResult, RiskDecision, TradeIntent

    async def go():
        bot = RiskBot(EventBus(), initial_nav=nav, max_order_pct=0.17, max_per_coin_pct=0.17, controllers=ctl,
                      max_open_positions=20)
        bot.correlation_cap = 2.0
        bot.open_positions.update(open_positions or {})
        it = TradeIntent(strategy_id=strategy, symbol="ADAUSDT", direction="BUY", entry_price=1.0, stop_loss=stop, take_profit=1.02)
        bot.cached_intents[it.intent_id] = it
        out = []

        async def emit(ev):
            out.append(ev)
        bot.emit = emit
        await bot._evaluate_risk(DebateResult(intent_id=it.intent_id, symbol="ADAUSDT", verdict="APPROVE", conviction_score=8))
        return next(e for e in out if isinstance(e, RiskDecision))
    return asyncio.run(go())


def test_risk_bot_applies_edge_size_up_to_33_percent(tmp_path, monkeypatch):
    monkeypatch.setenv("ZILLERS_MAX_OPEN_RISK_PCT", "0")                      # isolate the sizing rule
    ctl = Controllers(tmp_path / "ctl.json")
    base = _risk_decision(ctl, "s")
    ctl.update("s", {"size_mult": 2.0})
    grown = _risk_decision(ctl, "s")
    ctl.update("s", {"size_mult": 0.5})
    cut = _risk_decision(ctl, "s")
    assert base.position_size_usd <= 170.0 + 1e-6
    assert base.position_size_usd < grown.position_size_usd <= 330.0 + 1e-6
    assert cut.position_size_usd == pytest.approx(base.position_size_usd * 0.5, rel=1e-3)


def test_open_risk_cap_shrinks_then_vetoes(tmp_path, monkeypatch):
    monkeypatch.setenv("ZILLERS_MAX_OPEN_RISK_PCT", "0.02")                   # 2 % of 1,000 = 20 USDT at risk
    ctl = Controllers(tmp_path / "ctl.json")
    some = {"XUSDT": {"quantity": 100, "entry": 1.0, "usd_value": 100.0, "stop": 0.85}}      # risks 15
    d = _risk_decision(ctl, "s", open_positions=some, stop=0.95)                              # 5 % stop
    assert d.decision == "APPROVED" and d.risk_usd <= 5.0 + 1e-6
    full = {"XUSDT": {"quantity": 200, "entry": 1.0, "usd_value": 200.0, "stop": 0.89}}      # risks 22
    d = _risk_decision(ctl, "s", open_positions=full)
    assert d.decision == "VETOED" and any(r.startswith("OPEN_RISK_CAP") for r in d.veto_reasons)


def test_regime_budget_factor(tmp_path):
    ctl = Controllers(tmp_path / "ctl.json")
    assert ctl.regime_factor() == 1.0
    (tmp_path / "regime.json").write_text(json.dumps({"at": time.time(), "regime": "bear", "budget_factor": 0.5}))
    assert ctl.regime_factor() == 0.5
    why, cap = ctl.check("s", "AUSDT", 900, 1000, {})
    assert why is None and cap == pytest.approx(500.0)
    (tmp_path / "regime.json").write_text(json.dumps({"at": time.time() - 4 * 86400, "budget_factor": 0.5}))
    assert ctl.regime_factor() == 1.0                                         # stale file has no effect


def test_regime_from_jump_model(tmp_path):
    import math
    now = 1_800_000_000.0
    bars = [{"open_time": now - (500 - i) * 14400, "close": 100 * math.exp(0.002 * i if i < 400 else 0.8 - 0.01 * (i - 400))}
            for i in range(500)]
    doc = adapt.regime(lambda *a: bars, tmp_path / "regime.json", now)
    assert doc["regime"] in ("bull", "bear") and json.loads((tmp_path / "regime.json").read_text())["budget_factor"] in (0.5, 1.0)


def _c1m(path):
    return [{"open_time": 60.0 * i, "open": p, "high": p * 1.001, "low": p * 0.999, "close": p} for i, p in enumerate(path)]


def test_scale_out_replay_locks_half_then_breakeven():
    up_then_down = [100, 100.6, 101.1, 100.5, 99.9, 99.0, 98.0]          # reaches half-way (101), then falls
    plain = replay(_c1m(up_then_down), 0, 99.0, 102.0, 420, fee=0.001)
    so = replay_scale_out(_c1m(up_then_down), 0, 99.0, 102.0, 420, fee=0.001)
    assert plain["reason"] == "STOP_LOSS" and plain["ret"] < -0.01
    assert so["reason"].startswith("BREAKEVEN") and so["ret"] > 0
    straight_up = [100, 100.8, 101.5, 102.5]
    assert replay_scale_out(_c1m(straight_up), 0, 99.0, 102.0, 300)["ret"] < replay(_c1m(straight_up), 0, 99.0, 102.0, 300)["ret"]


def test_scale_out_choice_needs_evidence(tmp_path):
    ctl = Controllers(tmp_path / "ctl.json")
    rows = [{"strategy": "s", "ret": -0.01, "ret_so": 0.0 + 0.001 * (k % 3)} for k in range(45)]
    assert [c["id"] for c in adapt.scale_out_choice(ctl, rows)] == ["scaleout:s"] and ctl.get("s")["scale_out"] is True
    assert adapt.scale_out_choice(ctl, rows[:10] + [{"strategy": "t", "ret": 0, "ret_so": 0}]) == []


def _sell_half_first(tmp_path, *prices):
    """A PAPER trade of 100 units (bought at 1.00, stop 0.98, target 1.04) that sells half at 1.02, shown these prices."""
    from cryptoscope.orchestrator.bots.execution_bot import ExecutionBot
    from cryptoscope.orchestrator.event_bus import EventBus
    from cryptoscope.orchestrator.events import MarketUpdate, PositionClosed

    class Ok:
        def snapshot(self):
            return {"halted": False}
    ctl = Controllers(tmp_path / "ctl.json")
    ctl.update("s", {"scale_out": True})

    async def go():
        ex = ExecutionBot(EventBus(), mode="PAPER", db_path=str(tmp_path / "ex.db"), fill_realism=True)
        ex.halt_state, ex.controllers = Ok(), ctl
        ex.fill_cfg.update(slippage=0.0, trailing_pct=None, fee=0.001)
        ex.active_positions["ADAUSDT"] = {"symbol": "ADAUSDT", "side": "BUY", "quantity": 100.0, "entry_price": 1.0,
                                          "stop_price": 0.98, "target_price": 1.04, "created_at": time.time(),
                                          "mode": "PAPER", "peak": 1.0, "strategy_id": "s", "expires_at": None}
        out, after = [], []

        async def emit(ev):
            out.append(ev)
        ex.emit = emit
        for price in prices:
            await ex._check_position_exits(MarketUpdate(symbol="ADAUSDT", price=price))
            after.append(dict(ex.active_positions.get("ADAUSDT", {})))
        return after, [e for e in out if isinstance(e, PositionClosed)]
    return asyncio.run(go())


def test_paper_scale_out_books_half_and_reports_one_close(tmp_path):
    after, closes = _sell_half_first(tmp_path, 1.025, 0.99)            # past half-way (1.02), then below break-even
    assert after[0]["quantity"] == pytest.approx(50.0) and after[0]["stop_price"] >= 1.002
    assert len(closes) == 1 and closes[0].quantity == pytest.approx(100.0)
    assert closes[0].pnl_usd > 0                                       # half banked at +2.5 % beats the break-even stop


def test_half_way_and_target_in_one_price_check_count_the_trade_once(tmp_path):
    _, closes = _sell_half_first(tmp_path, 1.05)
    assert len(closes) == 1 and closes[0].quantity == pytest.approx(100.0)
    assert 0 < closes[0].pnl_usd < 5.0                                 # 100 units that rose 5 % cannot earn more


def test_scalper_promotions_replace_only_scalpers(tmp_path):
    from cryptoscope.desk.strategy_lab import SCALPERS, load_promoted_strategies, record_promotions
    path = tmp_path / "p.json"
    path.write_text(json.dumps({"promoted": [{"symbol": "XUSDT", "interval": "5m", "strategy": "ema_cross"},
                                             {"symbol": "XUSDT", "interval": "5m", "strategy": "scalp_rsi_snapback"}]}))
    res = {"status": "OK", "interval": "5m", "bars": 9000, "from": 0, "to": 1,
           "gate": {"status": "OK", "fee_bps": 10, "thresholds": {}},
           "results": [{"key": "scalp_vwap_bounce", "label": "v", "family": "scalp",
                        "gate": {"passed": True, "oos_trades": 120, "expectancy": 0.001, "win_rate": 0.6, "dsr_p": 0.01, "pbo": 0.1}}]}
    record_promotions(res, "XUSDT", path=path, keys=set(SCALPERS))
    assert sorted(p["strategy"] for p in load_promoted_strategies(path)) == ["ema_cross", "scalp_vwap_bounce"]


def test_lab_signal_bot_trades_fast_bar_promotions(tmp_path):
    from cryptoscope.orchestrator.bots.lab_signal_bot import LabSignalBot
    from cryptoscope.orchestrator.event_bus import EventBus
    from cryptoscope.orchestrator.events import Signal
    path = tmp_path / "p.json"
    path.write_text(json.dumps({"promoted": [{"symbol": "XUSDT", "interval": "5m", "strategy": "ema_cross"}]}))
    now = 1_800_000_000.0 + 30
    # falling then rising closes: EMA 12/26 crosses up on the last bar
    closes = [100 - 0.1 * i for i in range(250)] + [75 + 2.0 * i for i in range(12)]
    bars = [{"open_time": now - 30 - (len(closes) - i) * 300, "open": p, "high": p, "low": p, "close": p, "volume": 1}
            for i, p in enumerate(closes)]
    calls = []

    def fetch(sym, iv, a, b):
        calls.append((sym, iv))
        return bars

    async def go():
        bot = LabSignalBot(EventBus(), interval="15m", promoted_path=path, fetch=fetch)
        out = []

        async def emit(ev):
            out.append(ev)
        bot.emit = emit
        first = await bot.poll_fast(now)
        again = await bot.poll_fast(now + 1)                          # same closed bar: not fetched again
        return first, again, out
    first, again, out = asyncio.run(go())
    assert calls == [("XUSDT", "5m")] and again == 0
    sigs = [e for e in out if isinstance(e, Signal)]
    assert first == len(sigs) and all(s.timeframe == "5m" and s.strategy_id == "lab:ema_cross" for s in sigs)


def test_risk_of_ruin_and_hour_weekday():
    from cryptoscope.desk.pnl import by_hour_weekday, risk_of_ruin
    assert risk_of_ruin([{"pnl_usd": 1}] * 5, 100)["status"] == "INSUFFICIENT_DATA"
    winners = [{"pnl_usd": 2.0 if k % 3 else -1.0, "timestamp": 1_800_000_000 + 3600 * k, "duration_seconds": 600} for k in range(60)]
    r = risk_of_ruin(winners, 100.0)
    assert r["status"] == "OK" and r["final_return"]["p05"] < r["final_return"]["p50"] < r["final_return"]["p95"]
    assert r["p_loss"] < 0.05 and r["p_ruin_50"] == 0
    losers = [{"pnl_usd": -2.0 if k % 3 else 1.0} for k in range(60)]
    assert risk_of_ruin(losers, 100.0)["p_loss"] > 0.95
    hw = by_hour_weekday(winners)
    assert sum(h["trades"] for h in hw["by_hour"]) == 60 and {d["day"] for d in hw["by_weekday"]} <= {"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"}
