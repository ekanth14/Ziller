"""Configurable paper capital (set in rupees, fixed in USDT), a fresh P&L account, and the exchange minimum order."""
import asyncio
import json
import sqlite3

import pytest

from cryptoscope.execution import paper_capital as pc


def test_capital_set_in_inr_and_fixed_in_usdt(tmp_path):
    f = tmp_path / "cap.json"
    assert pc.capital_usdt(f) == pc.DEFAULT_USDT and pc.account_start(f) is None      # original account
    d = pc.set_inr(3000, 92.89, f, now=1000.0)
    assert d["usdt"] == pytest.approx(32.2963, abs=1e-4) and pc.capital_usdt(f) == pytest.approx(32.2963, abs=1e-4)
    assert pc.account_start(f) == 1000.0
    with pytest.raises(ValueError):
        pc.set_inr(0, 92.0, f)


def test_pnl_counts_only_the_new_account(tmp_path):
    from cryptoscope.desk.pnl import build_pnl
    jr = sqlite3.connect(tmp_path / "trading_journal.db")
    jr.executescript("""CREATE TABLE positions_closed(timestamp REAL, symbol TEXT, side TEXT, entry_price REAL, exit_price REAL,
                            quantity REAL, pnl_usd REAL, pnl_pct REAL, duration_seconds REAL, exit_reason TEXT);
                        CREATE TABLE fills(timestamp REAL, fee_usd REAL);""")
    jr.execute("INSERT INTO positions_closed VALUES(500, 'OLDUSDT', 'BUY', 1, 0.9, 100, -10, -10, 100, 'STOP_LOSS')")   # previous account
    jr.execute("INSERT INTO positions_closed VALUES(2000, 'NEWUSDT', 'BUY', 1, 1.1, 5, 0.5, 10, 100, 'TAKE_PROFIT')")
    jr.executemany("INSERT INTO fills VALUES(?,?)", [(400, 0.2), (1950, 0.01)])
    jr.commit()
    jr.close()
    ex = sqlite3.connect(tmp_path / "orchestrator_execution.db")
    ex.execute("CREATE TABLE positions(symbol TEXT, side TEXT, quantity REAL, entry_price REAL, stop_price REAL, target_price REAL, created_at REAL, mode TEXT)")
    ex.execute("INSERT INTO positions VALUES('OLDUSDT','BUY',100,1,0.9,1.1,600,'PAPER')")
    ex.commit()
    ex.close()
    r = build_pnl(tmp_path, price=lambda s: 1.0, start_nav=32.3, since=1000.0, now=3000.0)
    assert r["totals"]["fleet_realized"] == pytest.approx(0.5) and r["totals"]["fees"] == pytest.approx(0.01)
    assert r["totals"]["fleet_equity"] == pytest.approx(32.8) and r["totals"]["exposure"] == 0
    assert r["open_positions"][0]["previous_account"] is True and r["previous_account_trades"] == 1
    assert len(r["recent_trades"]) == 2                                                  # history still visible


def _decide(nav, max_order_pct=0.05, max_per_coin_pct=0.15):
    from cryptoscope.orchestrator.bots.risk_bot import RiskBot
    from cryptoscope.orchestrator.event_bus import EventBus
    from cryptoscope.orchestrator.events import DebateResult, RiskDecision, TradeIntent

    async def go():
        bot = RiskBot(EventBus(), initial_nav=nav, max_order_pct=max_order_pct, max_per_coin_pct=max_per_coin_pct)
        it = TradeIntent(symbol="ADAUSDT", direction="BUY", entry_price=1.0, stop_loss=0.99, take_profit=1.01)
        bot.cached_intents[it.intent_id] = it
        out = []

        async def emit(ev):
            out.append(ev)
        bot.emit = emit
        await bot._evaluate_risk(DebateResult(intent_id=it.intent_id, symbol="ADAUSDT", verdict="APPROVE", conviction_score=8))
        return next(e for e in out if isinstance(e, RiskDecision))
    return asyncio.run(go())


def test_orders_below_the_exchange_minimum_are_refused():
    small = _decide(32.3)                                      # 5 % of 32.3 USDT = 1.6 USDT < 5 USDT minimum
    assert small.decision == "VETOED" and any(r.startswith("BELOW_MIN_ORDER") for r in small.veto_reasons)
    assert _decide(10_000).decision == "APPROVED"
    assert _decide(32.3, max_order_pct=0.16).decision == "VETOED"   # the 15 % per-coin cap still binds (4.84 USDT)
    ok = _decide(32.3, max_order_pct=0.17, max_per_coin_pct=0.17)       # the operator allows ~5.5 USDT per order
    assert ok.decision == "APPROVED" and ok.position_size_usd >= 5.0


def test_operator_limits_are_stored_with_the_account(tmp_path, monkeypatch):
    f = tmp_path / "cap.json"
    pc.set_inr(3000, 92.89, f)
    assert pc.limit("max_order_pct", 0.05, f) == 0.05                       # default until chosen
    pc.set_limits(f, max_order_pct=0.17, max_per_coin_pct=0.17)
    assert pc.limit("max_order_pct", 0.05, f) == 0.17 and pc.limit("max_per_coin_pct", 0.15, f) == 0.17
    monkeypatch.setenv("ZILLERS_MAX_ORDER_PCT", "0.1")
    assert pc.limit("max_order_pct", 0.05, f) == 0.1                        # environment overrides
    with pytest.raises(ValueError):
        pc.set_limits(f, max_order_pct=0.9)                                 # never more than half the account


def test_previous_account_positions_never_touch_the_new_account():
    """The 01:29 incident: three $500 positions from the old 10,000 USDT account stopped out and were charged to the
    new 32 USDT account (-41 %, daily-loss and drawdown breakers tripped)."""
    from cryptoscope.orchestrator.bots.risk_bot import RiskBot
    from cryptoscope.orchestrator.event_bus import EventBus
    from cryptoscope.orchestrator.events import PositionClosed
    bot = RiskBot(EventBus(), initial_nav=32.3, account_since=1000.0)
    bot.seed_open_positions({"NEARUSDT": {"quantity": 166, "entry_price": 3.0, "side": "BUY", "created_at": 500.0},
                             "BNBUSDT": {"quantity": 0.009, "entry_price": 557.0, "side": "BUY", "created_at": 1500.0}})
    assert list(bot.open_positions) == ["BNBUSDT"] and bot.previous_account_symbols == {"NEARUSDT"}
    bot._handle_position_closed(PositionClosed(symbol="NEARUSDT", pnl_usd=-5.23, pnl_pct=-0.85, exit_reason="STOP_LOSS"))
    assert bot.current_nav == 32.3 and bot.daily_realized_pnl == 0 and not bot.daily_loss_circuit_breaker
    bot._handle_position_closed(PositionClosed(symbol="BNBUSDT", pnl_usd=-0.10, pnl_pct=-2.0, exit_reason="STOP_LOSS"))
    assert bot.current_nav == pytest.approx(32.2) and "BNBUSDT" not in bot.open_positions     # this account's trade counts


def test_live_page_totals_only_the_current_account(tmp_path):
    """The Live page summed every closed trade ever (-58 USD = -Rs 5,400) although they belonged to the old account."""
    from cryptoscope.desk.live_view import build_live
    jr = sqlite3.connect(tmp_path / "trading_journal.db")
    jr.executescript("""CREATE TABLE positions_closed(timestamp REAL, symbol TEXT, side TEXT, entry_price REAL, exit_price REAL,
                            quantity REAL, pnl_usd REAL, pnl_pct REAL, duration_seconds REAL, exit_reason TEXT);
                        CREATE TABLE fills(timestamp REAL, side TEXT, symbol TEXT, fill_price REAL, quantity REAL, fee_usd REAL, slippage_pct REAL);
                        CREATE TABLE signals(timestamp REAL, symbol TEXT, direction TEXT, confidence REAL, strategy_id TEXT, reasons TEXT);
                        CREATE TABLE debates(timestamp REAL, symbol TEXT, verdict TEXT, conviction_score REAL, risk_summary TEXT);
                        CREATE TABLE meta_labels(timestamp REAL, symbol TEXT, thx02_p REAL, laya_p REAL, mean_p REAL, quality REAL, enforced INT, vetoed INT);
                        CREATE TABLE risk_decisions(timestamp REAL, symbol TEXT, decision TEXT, veto_reasons TEXT, position_size_usd REAL);""")
    jr.execute("INSERT INTO positions_closed VALUES(900, 'NEARUSDT', 'BUY', 3, 2.9, 166, -24.96, -3, 400, 'STOP_LOSS')")   # old account
    jr.execute("INSERT INTO positions_closed VALUES(5000, 'NEARUSDT', 'BUY', 3, 3.1, 1.7, 0.17, 3, 400, 'TAKE_PROFIT')")
    jr.executemany("INSERT INTO fills VALUES(?,?,?,?,?,?,?)", [(800, 'BUY', 'NEARUSDT', 3, 166, 0.5, 0), (4700, 'BUY', 'NEARUSDT', 3, 1.7, 0.005, 0)])
    jr.commit()
    jr.close()

    class Prices:
        error = None

        def prices(self, s):
            return {x: 3.0 for x in s}

        def day_stats(self, s):
            return {}
    fleet = {"running": True, "mode": "PAPER", "symbols": ["NEARUSDT"]}
    everything = build_live(tmp_path, fleet, Prices())["totals"]
    mine = build_live(tmp_path, fleet, Prices(), since=1000.0)
    assert everything["realized"] == pytest.approx(-24.79)
    assert mine["totals"]["realized"] == pytest.approx(0.17) and mine["totals"]["fees"] == pytest.approx(0.005)
    assert mine["coins"][0]["closed_trades"] == 1


def test_live_badge_ignores_vetoes_from_before_the_fleet_started():
    from cryptoscope.desk.live_view import _status
    old = {"position": None, "last": {"risk": {"timestamp": 100.0, "decision": "VETOED", "veto_reasons": "MAX_POSITIONS: 3"}}}
    new = {"position": None, "last": {"risk": {"timestamp": 900.0, "decision": "VETOED", "veto_reasons": "BELOW_MIN_ORDER: $2.75"}}}
    assert _status(old, fleet_started=500.0) == "WATCHING"
    assert _status(new, fleet_started=500.0) == "BLOCKED: BELOW_MIN_ORDER"
    assert _status(old) == "BLOCKED: MAX_POSITIONS"                        # fleet off: the last known reason is shown


def test_changing_capital_keeps_the_chosen_limits(tmp_path):
    f = tmp_path / "cap.json"
    pc.set_inr(3000, 92.75, f, now=1.0)
    pc.set_limits(f, max_order_pct=0.17, max_per_coin_pct=0.17)
    d = pc.set_inr(6000, 92.75, f, now=2.0)
    assert d["max_order_pct"] == 0.17 and pc.limit("max_per_coin_pct", 0.15, f) == 0.17 and pc.account_start(f) == 2.0
