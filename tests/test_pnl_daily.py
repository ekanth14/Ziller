"""P&L page DAILY log: per-day trading outcome (journal + paper bots) and the operator's sign-in history."""
import os
import sqlite3
import time
from unittest.mock import patch

from cryptoscope.auth.store import SESSION_LIFETIME_SECONDS, AuthStore
from cryptoscope.desk.pnl import build_daily

DAY = 86400
D0 = 1_796_000_000 // DAY * DAY          # a UTC midnight
TEST_PW = "AdminSuperSecurePass2026!"    # same fixture password as cryptoscope/tests/test_auth.py


def _journal(path, closed=(), fills=()):
    c = sqlite3.connect(path)
    c.executescript("""
      CREATE TABLE fills(timestamp REAL, fill_id TEXT, order_id TEXT, symbol TEXT, side TEXT, fill_price REAL, quantity REAL, fee_usd REAL, slippage_pct REAL, stop_order_id TEXT);
      CREATE TABLE positions_closed(timestamp REAL, symbol TEXT, side TEXT, entry_price REAL, exit_price REAL, quantity REAL, pnl_usd REAL, pnl_pct REAL, duration_seconds REAL, exit_reason TEXT);
    """)
    for t, pnl in closed:
        c.execute("INSERT INTO positions_closed VALUES (?,?,?,?,?,?,?,?,?,?)", (t, "ADAUSDT", "BUY", 1, 1, 1, pnl, 0, 60, "TP"))
    for i, (t, fee) in enumerate(fills):
        c.execute("INSERT INTO fills VALUES (?,?,?,?,?,?,?,?,?,?)", (t, f"f{i}", f"o{i}", "ADAUSDT", "BUY", 1, 1, fee, 0, None))
    c.commit(); c.close()


def _bots(path, fills):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE bot_fills (bot_id TEXT NOT NULL, ts REAL NOT NULL, side TEXT NOT NULL, price REAL NOT NULL, "
              "qty REAL NOT NULL, fee REAL NOT NULL, note TEXT)")
    for t, fee in fills:
        c.execute("INSERT INTO bot_fills VALUES ('b', ?, 'BUY', 1, 1, ?, 'grid buy L0')", (t, fee))
    c.commit(); c.close()


def test_daily_rows_aggregate_trades_fees_bots_and_sign_ins(tmp_path):
    _journal(tmp_path / "trading_journal.db",
             closed=[(D0 + 3600, 10.0), (D0 + 7200, -4.0), (D0 + 9000, 2.0), (D0 + DAY + 60, -1.5)],
             fills=[(D0 + 3500, 0.25), (D0 + 3600, 0.25), (D0 + DAY + 50, 0.1)])
    _bots(tmp_path / "paperbots.db", [(D0 + 100, 0.1), (D0 + 200, 0.1)])
    sign_ins = [{"ts": D0 + 600, "event": "login"}, {"ts": D0 + 4000, "event": "login"},
                {"ts": D0 + 20000, "event": "logout"}, {"ts": D0 + DAY + 30, "event": "login"}]
    d = build_daily(tmp_path, sign_ins, tz="UTC", now=D0 + DAY + 100)
    assert [r["date"] for r in d["days"]] == [time.strftime("%Y-%m-%d", time.gmtime(D0 + DAY)),
                                              time.strftime("%Y-%m-%d", time.gmtime(D0))]   # newest first
    today, day0 = d["days"]
    assert today["today"] and not day0["today"]
    assert day0["trades"] == 3 and day0["wins"] == 2 and day0["losses"] == 1
    assert abs(day0["realized"] - 8.0) < 1e-9 and abs(day0["win_rate"] - 2 / 3) < 1e-12
    assert abs(day0["fees"] - 0.5) < 1e-9 and day0["fills"] == 2
    assert day0["bot_fills"] == 2 and abs(day0["bot_fees"] - 0.2) < 1e-9
    assert day0["login"] == D0 + 600 and day0["logins"] == 2                  # first sign-in of the day
    assert day0["logout"] == D0 + 20000 and day0["logout_event"] == "logout"  # last sign-out of the day
    assert today["trades"] == 1 and today["win_rate"] == 0.0 and today["logout"] is None   # nothing recorded -> None


def test_daily_buckets_by_ist_day(tmp_path):
    # 20:00 UTC is 01:30 IST the next calendar day.
    _journal(tmp_path / "trading_journal.db", closed=[(D0 + 20 * 3600, 5.0), (D0 + 10 * 3600, 1.0)])
    utc = build_daily(tmp_path, [], tz="UTC", now=D0)
    ist = build_daily(tmp_path, [], tz="IST", now=D0)
    assert [r["trades"] for r in utc["days"]] == [2]
    assert [r["trades"] for r in ist["days"]] == [1, 1] and ist["tz"] == "IST"
    assert ist["days"][0]["day_start"] == D0 + DAY - 19800                  # IST midnight, as a UTC epoch


def test_daily_without_databases_and_previous_account_flag(tmp_path):
    assert build_daily(tmp_path, None, tz="UTC")["days"] == []
    _journal(tmp_path / "trading_journal.db", closed=[(D0 + 60, 1.0), (D0 + 3 * DAY, 1.0)])
    d = build_daily(tmp_path, [], tz="bogus", since=D0 + 2 * DAY, now=D0 + 3 * DAY)
    assert d["tz"] == "UTC"
    assert [r["previous_account"] for r in d["days"]] == [False, True]


def test_auth_store_records_login_logout_and_revocations(tmp_path):
    store = AuthStore(tmp_path / "users.db")
    with patch.dict(os.environ, {"ADMIN_INITIAL_PASSWORD": TEST_PW}):
        admin = store.bootstrap_admin("admin@zillers.local")
    store.record_login(admin)
    token, _ = store.create_session(admin)
    assert store.validate_session(token) is not None           # auth itself unchanged
    store.revoke_session(token)
    assert store.validate_session(token) is None
    store.record_login(admin)
    store.create_session(admin)
    store.change_password(admin, TEST_PW + "x")                # signs out every session
    events = [e["event"] for e in store.sign_in_history()]
    assert events == ["login", "logout", "login", "revoked"]
    with sqlite3.connect(tmp_path / "users.db") as c:          # only timestamp, event, user, session id: no token
        assert [r[1] for r in c.execute("PRAGMA table_info(auth_events)")] == ["id", "ts", "event", "user_id", "session_id"]


def test_sign_in_history_reads_older_sessions_and_expiries(tmp_path):
    store = AuthStore(tmp_path / "users.db")
    with patch.dict(os.environ, {"ADMIN_INITIAL_PASSWORD": TEST_PW}):
        admin = store.bootstrap_admin("admin@zillers.local")
    now = time.time()
    with sqlite3.connect(tmp_path / "users.db") as c:          # sessions from before auth_events existed
        c.execute("INSERT INTO sessions (user_id, token_hash, csrf_token, created_at, expires_at) VALUES (?,?,?,?,?)",
                  (admin, "h1", "c1", now - 10 * DAY, now - 10 * DAY + 3600 + SESSION_LIFETIME_SECONDS))
        c.execute("INSERT INTO sessions (user_id, token_hash, csrf_token, created_at, expires_at) VALUES (?,?,?,?,?)",
                  (admin, "h2", "c2", now - DAY, now + 5 * DAY))
    ev = store.sign_in_history()
    assert [(e["event"], e["derived"]) for e in ev] == [("login", True), ("expired", True), ("login", True)]
    assert abs(ev[1]["ts"] - (now - 10 * DAY + 3600 + SESSION_LIFETIME_SECONDS)) < 1e-6
    # Once real login events exist, later sessions are not counted twice.
    store.record_login(admin)
    store.create_session(admin)
    assert [e["event"] for e in store.sign_in_history()].count("login") == 3
    # Only the operator (admin) is reported by default.
    with patch.dict(os.environ, {"SIGNUP_MODE": "open"}):
        try:
            other = store.create_user("someone@example.com", TEST_PW)
        except ValueError:
            other = None
    if other:
        store.record_login(other)
        assert all(e["user_id"] == admin for e in store.sign_in_history())
