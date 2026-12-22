import json
import random
import sqlite3

import pytest

from cryptoscope.learning import calibration as C
from cryptoscope.learning import postmortem as P


def _dbs(tmp_path, truth, n=900, same_hour=1):
    rnd, j, l = random.Random(7), sqlite3.connect(tmp_path / "j.db"), sqlite3.connect(tmp_path / "l.db")
    j.execute("CREATE TABLE meta_labels (timestamp, intent_id, symbol, thx02_p, laya_p, mean_p)")
    l.execute("CREATE TABLE decisions (intent_id, features, ret)")
    for i in range(n):
        p = rnd.uniform(0.5, 0.75)
        for k in range(same_hour):
            j.execute("INSERT INTO meta_labels VALUES (?,?,?,?,?,?)", (i * 3600 + k, f"{i}-{k}", "AUSDT", p, None, p))
            l.execute("INSERT INTO decisions VALUES (?,?,?)", (f"{i}-{k}", None, 0.01 if rnd.random() < truth(p) else -0.01))
    j.commit(), l.commit()
    return tmp_path / "j.db", tmp_path / "l.db"


def test_a_model_without_information_is_called_that(tmp_path):
    r = C.report(*_dbs(tmp_path, lambda p: 0.4))
    m = r["models"][0]
    assert not m["informative"] and "no opinion" in m["verdict"] and "won" in m["verdict"] and m["skill"] < 0
    assert r["models"][1]["n"] == 0 and "needed" in r["models"][1]["verdict"]


def test_an_overconfident_but_informative_model_is_recognised(tmp_path):
    m = C.report(*_dbs(tmp_path, lambda p: 0.1 + 3 * (p - 0.5)))["models"][0]
    assert m["informative"] and m["auc"] > 0.6 and m["skill"] < m["calibrated_skill"] and m["platt"][0] > 1
    won = [b["won"] for b in m["bins"]]
    assert won[-1] > won[0] + 0.3 and sum(b["n"] for b in m["bins"]) == 900
    assert m["conformal"]["coverage"] >= 0.74 and 0 < m["conformal"]["named"] < 1


def test_repeats_within_an_hour_count_once(tmp_path):
    assert C.report(*_dbs(tmp_path, lambda p: 0.4, n=150, same_hour=6))["rows"] == 150


def test_auc():
    assert C.auc([1, 2, 3, 4], [0, 0, 1, 1])[0] == 1.0 and C.auc([1, 1, 1, 1], [0, 1, 0, 1])[0] == 0.5
    assert C.auc([1, 2], [1, 1]) is None


def test_postmortem_puts_the_costly_and_the_faulty_first(tmp_path):
    j, l = sqlite3.connect(tmp_path / "j.db"), sqlite3.connect(tmp_path / "l.db")
    j.executescript("""CREATE TABLE positions_closed (timestamp, symbol, side, entry_price, exit_price, quantity, pnl_usd,
        pnl_pct, duration_seconds, exit_reason); CREATE TABLE fills (timestamp, order_id, symbol, side);
        CREATE TABLE signals (timestamp); CREATE TABLE orders (order_id, intent_id); CREATE TABLE trade_intents (intent_id, entry_price, stop_loss, strategy_id);""")
    l.execute("CREATE TABLE decisions (intent_id, features, ret)")
    now, f = 100 * 86400.0, {"strategy": "s", "vol": "high", "hour": "12", "btc": "up"}
    # (coin, days ago, pnl with a planned loss of 10)
    for n, (sym, ago, pnl) in enumerate([("OLD", 90, -14), ("PLAN", 1, -12), ("GAP", 1, -24), ("WIN", 1, 15)]):
        t = now - ago * 86400 + 5000 * (sym == "GAP")
        j.executemany("INSERT INTO signals VALUES (?)", [(t - 900 + 60 * k,) for k in range(16)])
        j.execute("INSERT INTO positions_closed VALUES (?,?,'BUY',100,0,10,?,?,600,'STOP_LOSS')", (t, sym, pnl, pnl / 10))
        j.execute("INSERT INTO fills VALUES (?,?,?,'BUY')", (t - (4400 if sym == "GAP" else 600), f"o{n}", sym))
        j.execute("INSERT INTO orders VALUES (?,?)", (f"o{n}", f"i{n}"))
        j.execute("INSERT INTO trade_intents VALUES (?,100,99,'s')", (f"i{n}",))
        l.execute("INSERT INTO decisions VALUES (?,?,?)", (f"i{n}", json.dumps(f), pnl / 1000))
    l.execute("INSERT INTO decisions VALUES ('x',?,0.5)", (json.dumps({**f, "vol": "low", "btc": "down"}),))
    j.commit(), l.commit()
    r = P.report(tmp_path / "j.db", tmp_path / "l.db", now=now)
    assert [t["symbol"] for t in r["trades"]] == ["GAP", "PLAN", "OLD"] and r["overshoots"] == 1
    assert r["trades"][0]["r"] == pytest.approx(-2) and r["trades"][1]["r"] == pytest.approx(-1)
    assert r["trades"][0]["similar"] == {"n": 3, "won": pytest.approx(1 / 3), "mean": pytest.approx(-0.011 / 3)}
    assert r["trades"][0]["unwatched_h"] == pytest.approx(3500 / 3600, abs=0.02) and r["trades"][1]["unwatched_h"] == 0
    assert r["unwatched"] == {"losses": 1, "lost_usd": 24, "watched_mean_r": pytest.approx(-(1 + 14 / 12) / 2)}
    assert r["lost_usd"] == 50 and P.report(tmp_path / "none.db", tmp_path / "l.db")["status"] == "EMPTY"
