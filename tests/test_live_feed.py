"""LIVE page feed (2026-12-06): the newest trades of every bot, what each pipeline stage did in the last hour, the
paper grid / DCA bots marked live, and coin books that are re-read as soon as the fleet writes."""
import os
import sqlite3
import time

from cryptoscope.desk import live_view as lv
from cryptoscope.desk.paperbots import PaperBotManager
from cryptoscope.orchestrator.bots.journal_bot import JournalBot
from cryptoscope.orchestrator.event_bus import EventBus


class Marks(lv.PriceCache):
    def __init__(self, marks):
        super().__init__(fetch=lambda path: [])
        self.marks, self.calls = marks, []

    def prices(self, symbols):
        self.calls.append(sorted(symbols))
        return {s: self.marks[s] for s in symbols if s in self.marks}

    def day_stats(self, symbols):
        return {}


def _runtime(tmp_path, now):
    JournalBot(EventBus(), db_path=str(tmp_path / "trading_journal.db"))          # real journal schema + indexes
    ex = sqlite3.connect(tmp_path / "orchestrator_execution.db")
    ex.execute("CREATE TABLE positions(symbol TEXT PRIMARY KEY, side TEXT, quantity REAL, entry_price REAL, stop_price REAL,"
               " target_price REAL, stop_order_id TEXT, created_at REAL, updated_at REAL, mode TEXT)")
    ex.execute("INSERT INTO positions VALUES('FETUSDT','BUY',100,1.0,0.99,1.01,'s',?,?,'PAPER')", (now - 600, now - 600))
    ex.commit(); ex.close()
    j = sqlite3.connect(tmp_path / "trading_journal.db")
    j.execute("INSERT INTO trade_intents VALUES(?,?,?,?,?,?,?,?)", (now - 610, "i1", "FETUSDT", "BUY", 1.0, 0.99, 1.01, "kalman_trend"))
    j.execute("INSERT INTO orders VALUES(?,?,?,?,?,?,?,?,?,?)", (now - 600, "o1", "i1", "FETUSDT", "BUY", "MARKET", 100, 1.0, None, "FILLED"))
    j.execute("INSERT INTO fills VALUES(?,?,?,?,?,?,?,?,?,?)", (now - 600, "f1", "o1", "FETUSDT", "BUY", 1.0, 100, 0.1, 0.0, None))
    j.execute("INSERT INTO positions_closed VALUES(?,?,?,?,?,?,?,?,?,?)",
              (now - 300, "ADAUSDT", "BUY", 0.5, 0.49, 200, -2.1, -2.0, 900, "STOP_LOSS"))
    j.executemany("INSERT INTO signals VALUES(?,?,?,?,?,?,?)", [
        (now - 100, "s1", "FETUSDT", "BUY", 0.7, "", "trend_structure"),
        (now - 90, "s2", "ADAUSDT", "SELL", 0.7, "", "quant_alpha"),
        (now - 9000, "s0", "ADAUSDT", "BUY", 0.7, "", "trend_structure")])                # outside the hour
    j.executemany("INSERT INTO risk_decisions VALUES(?,?,?,?,?,?,?,?)", [
        (now - 80, "r1", "FETUSDT", "VETOED", "ALREADY_IN_POSITION: FETUSDT is already held; one position per coin.; "
                                              "BELOW_MIN_ORDER: $3.94 is below $5.00", 0, 0, 0),
        (now - 70, "r2", "XRPUSDT", "VETOED", "MAX_POSITIONS: Active positions (23) reach maximum (23)", 0, 0, 0),
        (now - 60, "r3", "BNBUSDT", "APPROVED", None, 1, 500, 0.8)])
    j.execute("INSERT INTO debates VALUES(?,?,?,?,?,?,?,?)", (now - 85, "i1", "FETUSDT", "APPROVE", 7.0, "", "", ""))
    j.commit(); j.close()
    pb = PaperBotManager(str(tmp_path / "paperbots.db"), candles=lambda s, n: [], price=lambda s: 100.0)
    bot = pb.create("DCA", "SOLUSDT", {"investment": 100, "base_order": 10, "safety_orders": 2}, "test")
    pb.stop_loop()
    return bot


def test_trades_feed_merges_fleet_buys_closes_and_paper_bot_fills(tmp_path):
    now = time.time()
    bot = _runtime(tmp_path, now)
    t = lv.recent_trades(tmp_path)
    kinds = [(x["source"], x["kind"], x["symbol"]) for x in t]
    assert kinds[0] == ("dca", "BUY", "SOLUSDT") and x_by(t, "fleet", "BUY")["strategy"] == "kalman_trend"
    close = x_by(t, "fleet", "CLOSE")
    assert close["pnl"] == -2.1 and close["pnl_pct"] == -0.02 and close["reason"] == "STOP_LOSS" and close["held_s"] == 900
    assert t == sorted(t, key=lambda x: -x["ts"]) and x_by(t, "dca", "BUY")["bot_id"] == bot["id"]


def x_by(trades, source, kind):
    return next(x for x in trades if x["source"] == source and x["kind"] == kind)


def test_pipeline_funnel_counts_the_last_hour_and_reads_veto_codes(tmp_path):
    now = time.time()
    _runtime(tmp_path, now)
    f = lv.pipeline_funnel(tmp_path, now)
    assert f["signals"] == 2 and f["actionable"] == 2 and {s["source"]: (s["BUY"], s["SELL"]) for s in f["sources"]} == {
        "trend_structure": (1, 0), "quant_alpha": (0, 1)}
    assert f["intents"] == 1 and f["verdicts"] == {"APPROVE": 1} and f["approved"] == 1 and f["vetoed"] == 2
    # "is already held; one position per coin." is part of a sentence, not a veto code
    assert dict(f["veto_top"]) == {"ALREADY_IN_POSITION": 1, "BELOW_MIN_ORDER": 1, "MAX_POSITIONS": 1}
    assert f["fills"] == 1 and f["closes"] == 1 and f["closed_pnl"] == -2.1


def test_build_live_adds_feed_workflow_paper_bots_and_exit_only(tmp_path):
    now = time.time()
    _runtime(tmp_path, now)
    marks = Marks({"FETUSDT": 1.005, "XRPUSDT": 2.0, "SOLUSDT": 110.0})
    fleet = {"running": True, "mode": "PAPER", "symbols": ["XRPUSDT", "FETUSDT"], "exit_only": ["FETUSDT"],
             "started_at": now - 3600}
    health = {"bots": {"quant_bot": {"status": "HEALTHY", "details": {"trading": False}}}}
    d = lv.build_live(tmp_path, fleet, marks, now=now, health=health)
    assert marks.calls == [["FETUSDT", "SOLUSDT", "XRPUSDT"]]           # one batched request incl. the paper bot's coin
    fet = next(c for c in d["coins"] if c["symbol"] == "FETUSDT")
    assert fet["exit_only"] and fet["position"]["strategy"] == "kalman_trend" and fet["last_trade_at"] == now - 600
    assert d["workflow"] == health and d["trades"] and d["funnel"]["signals"] == 2
    pb = d["paper_bots"]
    assert pb["running"] == 1 and pb["bots"][0]["mark"] == 110.0 and pb["bots"][0]["pnl"] > 0 and "levels" not in pb["bots"][0]
    assert lv.build_live(tmp_path, {**fleet, "running": False}, marks, now=now, health=health)["workflow"] is None


def test_coin_books_are_reread_when_the_fleet_writes(tmp_path):
    now = time.time()
    _runtime(tmp_path, now)
    fleet = {"running": True, "mode": "PAPER", "symbols": ["FETUSDT"], "started_at": now - 3600}
    marks = Marks({"FETUSDT": 1.0})
    assert lv.build_live(tmp_path, fleet, marks, now=now)["coins"][0]["closed_trades"] == 0
    j = sqlite3.connect(tmp_path / "trading_journal.db")
    j.execute("INSERT INTO positions_closed VALUES(?,?,?,?,?,?,?,?,?,?)",
              (now + 1, "FETUSDT", "BUY", 1.0, 1.01, 100, 0.8, 1.0, 60, "TAKE_PROFIT"))
    j.commit(); j.close()
    os.utime(tmp_path / "trading_journal.db", ns=(time.time_ns(), time.time_ns() + 10**9))   # coarse clocks
    assert lv.build_live(tmp_path, fleet, marks, now=now + 0.5)["coins"][0]["closed_trades"] == 1
