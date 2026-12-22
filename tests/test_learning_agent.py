"""Learning agent: scoring past decisions, learning and retiring lessons, and RiskBot enforcing them
(veto / shrink only)."""
import asyncio
import json
import random
import sqlite3
from pathlib import Path

import pytest

from cryptoscope.learning import lessons as L
from cryptoscope.learning.agent import LearningAgent
from cryptoscope.learning.features import closed_before, context, resample
from cryptoscope.learning.guard import LessonGuard
from cryptoscope.learning.outcomes import FEE, replay

T0 = 1_800_000_000.0 - 1_800_000_000.0 % 86400          # a UTC midnight


def mins(prices, start=T0):
    """1m candles from (open, high, low, close) tuples."""
    return [{"open_time": start + 60 * i, "open": o, "high": h, "low": lo, "close": c, "volume": 1.0}
            for i, (o, h, lo, c) in enumerate(prices)]


# --------------------------------------------------------------------------- outcomes
def test_replay_target_stop_both_gap_and_time():
    flat = [(100, 100.2, 99.8, 100)] * 30
    hit_t = mins(flat[:5] + [(100, 101.2, 99.9, 101)] + flat)
    r = replay(hit_t, T0, 99.0, 101.0, 1800)
    assert r["reason"] == "TAKE_PROFIT" and r["ret"] == pytest.approx(101 * (1 - FEE) / (100 * (1 + FEE)) - 1)
    hit_s = replay(mins(flat[:5] + [(100, 100.1, 98.9, 99)] + flat), T0, 99.0, 101.0, 1800)
    assert hit_s["reason"] == "STOP_LOSS" and hit_s["exit"] == 99.0
    both = replay(mins(flat[:5] + [(100, 101.5, 98.5, 100)] + flat), T0, 99.0, 101.0, 1800)
    assert both["reason"] == "STOP_LOSS"                                   # worst case when both are touched
    gap = replay(mins(flat[:5] + [(97, 97.5, 96.5, 97)] + flat), T0, 99.0, 101.0, 1800)
    assert gap["reason"] == "STOP_LOSS" and gap["exit"] == 97              # gapped through: worse than the stop
    tm = replay(mins(flat), T0, 99.0, 101.0, 1800)
    assert tm["reason"] == "TIME_STOP" and tm["exit"] == 100
    assert replay(mins(flat[:10]), T0, 99.0, 101.0, 1800) is None          # time limit not over yet: no score


# --------------------------------------------------------------------------- features
def test_resample_and_closed_bars_only():
    c1 = mins([(100 + i, 101 + i, 99 + i, 100.5 + i) for i in range(45)])
    c15 = resample(c1, 900)
    assert len(c15) == 3 and c15[0]["open"] == 100 and c15[0]["close"] == 114.5 and c15[0]["high"] == 115
    assert len(closed_before(c15, T0 + 1799, 900)) == 1                   # the second bar has not closed yet


def test_context_buckets():
    rnd = random.Random(1)
    c15 = [{"open_time": T0 + 900 * i, "open": 100, "high": 100 * (1 + rnd.random() * 0.02), "low": 99, "close": 100 + i * 0.05,
            "volume": 1} for i in range(120)]
    btc = [{"open_time": T0 + 3600 * i, "open": 1, "high": 1, "low": 1, "close": 50_000 - i, "volume": 1} for i in range(70)]
    f = context({"timestamp": T0 + 120 * 900, "symbol": "XRPUSDT", "strategy_id": "s1", "entry_price": 100,
                 "stop_loss": 99, "take_profit": 102, "verdict": "APPROVE", "conviction": 70, "meta_p": 0.6}, c15, btc)
    assert f["profile"] == "SWING" and f["rr"] == ">=1.5" and f["btc_regime"] == "BTC down"
    assert f["trend15"] == "above EMA50" and f["debate"] == "approve strong" and f["meta"] == ">0.55"
    assert f["vol"].startswith("high") and f["move24h"] == "up >3%"


# --------------------------------------------------------------------------- lessons
def rows_with(bad_feature, bad_value, days=4, n_bad=30, n_good=60, bad_ret=-0.01, seed=0, start=T0):
    """Decisions over `days` days: a losing context and a mildly profitable rest."""
    rnd, out = random.Random(seed), []
    for i in range(n_bad + n_good):
        bad = i < n_bad
        f = {k: "x" for k in L.FEATURES}
        f.update(vol="low <0.4%" if i % 2 else "mid 0.4-0.8%", symbol=f"C{i % 5}USDT")
        if bad:
            f[bad_feature] = bad_value
        out.append({"intent_id": f"i{seed}-{i}", "ts": start + (i % days) * 86400 + i, "decision": "APPROVED",
                    "features": f, "ret": (bad_ret if bad else 0.002) + rnd.gauss(0, 0.003)})
    return out


def test_lesson_needs_evidence_across_days_and_survives_fdr():
    now = T0 + 5 * 86400
    rows = rows_with("btc_regime", "BTC down", days=4)
    book, changes = L.update({}, rows, now)
    act = [b for b in book.values() if b["status"] == "ACTIVE"]
    assert [b["text"] for b in act] == ["btc_regime = BTC down"] and changes[0]["to"] == "ACTIVE"
    one_day = L.update({}, rows_with("btc_regime", "BTC down", days=1), now)[0]
    assert {b["status"] for b in one_day.values()} == {"CAUTION"}         # one episode: half size at most
    noise = L.update({}, rows_with("btc_regime", "BTC down", bad_ret=0.002), now)[0]
    assert not noise                                                       # no losing context: nothing learned


def test_whole_system_and_duplicate_contexts_are_not_lessons():
    now = T0 + 5 * 86400
    rows = rows_with("btc_regime", "BTC down")
    for r in rows:
        r["features"]["strategy"] = "only_one"                             # matches everything: not a context
        if r["features"]["btc_regime"] == "BTC down":
            r["features"]["move24h"] = "down >3%"                          # selects exactly the same decisions
    texts = [c["text"] for c in L.evaluate(rows, now)]
    assert not any(t.startswith("strategy = only_one") and " AND " not in t for t in texts)
    same = [t for t in texts if t in ("btc_regime = BTC down", "move24h = down >3%")]
    assert len(same) == 1                                                  # merged into one


def test_retire_when_the_market_changes_and_cooldown():
    t_learn = T0 + 5 * 86400
    rows = rows_with("btc_regime", "BTC down")
    book, _ = L.update({}, rows, t_learn)
    lid = next(k for k, b in book.items() if b["status"] == "ACTIVE")
    later = rows + [{**r, "intent_id": "new" + r["intent_id"], "ts": t_learn + 3600 + i * 60, "ret": 0.008}
                    for i, r in enumerate(rows[:20])]                      # the same context now wins
    book2, changes = L.update(book, later, t_learn + 86400)
    assert book2[lid]["status"] == "RETIRED" and "market changed" in changes[0]["why"]
    book3, _ = L.update(book2, rows, t_learn + 2 * 86400)                  # old evidence alone: still in cooldown
    assert book3[lid]["status"] == "RETIRED"


def test_bh_and_gate_audit():
    assert L.bh_qvalues([0.01, 0.04, 0.03, 0.5]) == pytest.approx([0.04, 0.0533333, 0.0533333, 0.5])
    rows = ([{"ret": -0.01 + i * 1e-5, "decision": "VETOED", "vetoes": "MAX_POSITIONS: full"} for i in range(20)] +
            [{"ret": 0.01 + i * 1e-5, "decision": "VETOED", "vetoes": "COOLDOWN: x"} for i in range(20)] +
            [{"ret": 0.001, "decision": "APPROVED", "vetoes": ""} for _ in range(5)])
    audit = {g["reason"]: g["verdict"] for g in L.gate_audit(rows)}
    assert audit == {"MAX_POSITIONS": "helped", "COOLDOWN": "cost money - review"}


# --------------------------------------------------------------------------- guard and RiskBot
class Intent:
    symbol, strategy_id, entry_price, stop_loss, take_profit = "XRPUSDT", "s1", 100.0, 99.0, 101.0


def fake_fetch(symbol, interval, start, end):
    step = 900 if interval == "15m" else 3600
    n = int((end - start) // step)
    return [{"open_time": start - start % step + step * i, "open": 100, "high": 100.1, "low": 99.9,
             "close": 100 - (i if symbol == "BTCUSDT" else 0) * 0.01, "volume": 1} for i in range(n)]


def write_lessons(path, *lessons):
    path.write_text(json.dumps({"lessons": list(lessons)}), encoding="utf-8")


def test_guard_veto_shrink_and_fail_open(tmp_path):
    f = tmp_path / "lessons.json"
    g = LessonGuard(f, fetch=fake_fetch, ttl=0)
    assert g.check(Intent())["size_mult"] == 1.0                           # no file: no change
    write_lessons(f, {"id": "a", "conditions": [["btc_regime", "BTC down"]], "text": "btc down", "status": "CAUTION", "size_mult": 0.5})
    r = g.check(Intent(), now=T0 + 200 * 3600)
    assert r["veto"] is False and r["size_mult"] == 0.5 and r["features"]["btc_regime"] == "BTC down"
    write_lessons(f, {"id": "b", "conditions": [["symbol", "XRPUSDT"]], "text": "xrp", "status": "ACTIVE", "size_mult": 0.0},
                  {"id": "c", "conditions": [["symbol", "ETHUSDT"]], "text": "eth", "status": "ACTIVE", "size_mult": 0.0})
    r = g.check(Intent(), now=T0 + 200 * 3600 + 1)
    assert r["veto"] is True and r["matched"] == ["ACTIVE: xrp ()"]

    def broken(*a):
        raise OSError("offline")
    assert LessonGuard(f, fetch=broken).check(Intent())["veto"] is False   # candles down: no lesson, others still apply


def _risk(lesson_result):
    from cryptoscope.orchestrator.bots.risk_bot import RiskBot
    from cryptoscope.orchestrator.event_bus import EventBus
    from cryptoscope.orchestrator.events import DebateResult, RiskDecision, TradeIntent

    class Stub:
        def check(self, intent, debate):
            return lesson_result

    async def go():
        bot = RiskBot(EventBus(), initial_nav=10_000, lessons=Stub() if lesson_result else None)
        it = TradeIntent(symbol="ADAUSDT", direction="BUY", entry_price=1.0, stop_loss=0.99, take_profit=1.01)
        bot.cached_intents[it.intent_id] = it
        out = []

        async def emit(ev):
            out.append(ev)
        bot.emit = emit
        await bot._evaluate_risk(DebateResult(intent_id=it.intent_id, symbol="ADAUSDT", verdict="APPROVE", conviction_score=8))
        return next(e for e in out if isinstance(e, RiskDecision))
    return asyncio.run(go())


def test_risk_bot_applies_lessons_only_to_restrict():
    base = _risk(None)
    half = _risk({"veto": False, "size_mult": 0.5, "matched": ["CAUTION: x"]})
    big = _risk({"veto": False, "size_mult": 3.0, "matched": []})          # a bad multiplier can never enlarge
    vetoed = _risk({"veto": True, "size_mult": 0.0, "matched": ["ACTIVE: xrp losing"]})
    assert base.decision == "APPROVED" and half.position_size_usd == pytest.approx(base.position_size_usd * 0.5, abs=0.02)
    assert big.position_size_usd == base.position_size_usd
    assert vetoed.decision == "VETOED" and any(r.startswith("LESSON: ACTIVE: xrp") for r in vetoed.veto_reasons)


# --------------------------------------------------------------------------- the agent end to end
def journal(path, decisions):
    db = sqlite3.connect(path)
    db.executescript("""CREATE TABLE trade_intents(timestamp REAL, intent_id TEXT PRIMARY KEY, symbol TEXT, direction TEXT,
                            entry_price REAL, stop_loss REAL, take_profit REAL, strategy_id TEXT);
                        CREATE TABLE debates(timestamp REAL, intent_id TEXT, symbol TEXT, verdict TEXT, conviction_score REAL);
                        CREATE TABLE meta_labels(timestamp REAL, intent_id TEXT, symbol TEXT, mean_p REAL);
                        CREATE TABLE risk_decisions(timestamp REAL, intent_id TEXT, symbol TEXT, decision TEXT, veto_reasons TEXT);""")
    for d in decisions:
        db.execute("INSERT INTO trade_intents VALUES(?,?,?,?,?,?,?,?)", (d["t"], d["id"], d["sym"], "BUY", 100.0, 99.0, 101.0, "s1"))
        db.execute("INSERT INTO debates VALUES(?,?,?,?,?)", (d["t"], d["id"], d["sym"], "APPROVE", 40))
        db.execute("INSERT INTO risk_decisions VALUES(?,?,?,?,?)", (d["t"], d["id"], d["sym"], d["dec"], d.get("veto", "")))
    db.commit()
    db.close()


def test_agent_scores_learns_publishes_and_notifies(tmp_path):
    # LOSERUSDT always drops to its stop; the other coins drift up to their targets
    def fetch(symbol, interval, start, end):
        step = {"1m": 60, "15m": 900, "1h": 3600}[interval]
        out, t = [], start - start % step
        while t < end:
            if interval == "1m":
                px = 100.0
                lo, hi = (98.0, 100.1) if symbol == "LOSERUSDT" and (t % 3600) > 600 else (99.9, 101.5 if (t % 3600) > 1200 else 100.1)
                out.append({"open_time": t, "open": px, "high": hi, "low": lo, "close": px, "volume": 1})
            else:
                out.append({"open_time": t, "open": 100, "high": 100.1, "low": 99.9, "close": 100, "volume": 1})
            t += step
        return out
    decisions = [{"t": T0 + day * 86400 + k * 3600, "id": f"{sym}-{day}-{k}", "sym": sym, "dec": "APPROVED" if k % 3 else "VETOED",
                  "veto": "MAX_POSITIONS: full" if k % 3 == 0 else ""}
                 for day in range(4) for k in range(6) for sym in ("LOSERUSDT", "AUSDT", "BUSDT")]
    journal(tmp_path / "trading_journal.db", decisions)
    told = []
    agent = LearningAgent(tmp_path, fetch=fetch, notify=lambda text: told.append(text))
    now = T0 + 5 * 86400
    assert len(agent.pending(now)) == len(decisions)
    out = agent.run_once(now=now)
    assert out["status"] == "OK" and out["scored"] == len(decisions)
    published = json.loads((tmp_path / "lessons.json").read_text())["lessons"]
    assert any(l["text"] == "symbol = LOSERUSDT" and l["status"] == "ACTIVE" for l in published)
    assert told and "LOSERUSDT" in told[0] and "veto or shrink" in told[0]
    assert agent.run_once(now=now + 3600)["scored"] == 0                   # each decision is scored once
    st = agent.status()
    assert st["scored"] == len(decisions) and st["changes"] and st["gate_audit"][0]["reason"] == "MAX_POSITIONS"
