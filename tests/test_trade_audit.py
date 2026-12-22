"""Client trade-list audit (cryptoscope/desk/trade_audit.py): import, checks, report and dashboard routes. Offline."""
import json
import math
import random
import threading
from datetime import datetime, timezone

import pytest

from cryptoscope.desk import trade_audit as ta
from cryptoscope.desk.lab_jobs import LabJobs

T0 = 1_760_000_400 - 1_760_000_400 % 3600          # on the hour, UTC


def _candles(n=1500, step=3600, seed=5, drift=0.0):
    rnd = random.Random(seed)
    out, px = [], 100.0
    for i in range(n):
        o = px
        px = max(1.0, px * math.exp(drift + rnd.gauss(0, 0.01)))
        out.append({"open_time": float(T0 + i * step), "open": o, "high": max(o, px) * 1.002, "low": min(o, px) * 0.998,
                    "close": px, "volume": 1000.0})
    return out


def _stamp(t, offset_min=0):
    return datetime.fromtimestamp(t + offset_min * 60, timezone.utc).strftime("%Y-%m-%d %H:%M")


def _csv(c, spans, side="long", offset_min=0, bump=1.0):
    rows = ["entry_time,exit_time,side,entry_price,exit_price"]
    for i, j in spans:
        rows.append(f"{_stamp(c[i]['open_time'], offset_min)},{_stamp(c[j]['open_time'], offset_min)},{side},"
                    f"{c[i]['open'] * bump!r},{c[j]['open'] * bump!r}")
    return "\n".join(rows)


def _spans(n, count, hold=6, seed=1):
    """Non-overlapping random spans."""
    rnd = random.Random(seed)
    slots = rnd.sample(range(0, (n - 1) // hold - 1), count)
    return [(s * hold, s * hold + hold - 1) for s in sorted(slots)]


def _winners(c, count, hold=6):
    """Spans picked with hindsight: only those that rise well above costs."""
    good = [(i, i + hold - 1) for i in range(0, len(c) - hold, hold) if c[i + hold - 1]["open"] / c[i]["open"] > 1.006]
    return good[:: max(1, len(good) // count)][:count]


def _audit(c, csv, **kw):
    kw.setdefault("variants", 1)
    return ta.evaluate(ta.parse_trades(csv, "BTCUSDT", kw.pop("tz_minutes", 0)), c, "1h", symbol="BTCUSDT", **kw)


# ---------------------------------------------------------------------------------------------------- import
def test_reads_one_row_per_trade():
    p = ta.parse_trades("entry_time,exit_time,side,entry_price,exit_price\n"
                        "2026-01-02 03:00,2026-01-02 09:00,long,100,103\n"
                        "2026-01-03T00:00:00Z,2026-01-03T05:00:00Z,SHORT,\"1,200.5\",1100\n", "BTCUSDT")
    a, b = p["trades"]
    assert (a["side"], a["entry"], a["exit"]) == (1, 100.0, 103.0)
    assert a["entry_time"] == datetime(2026, 1, 2, 3, tzinfo=timezone.utc).timestamp()
    assert (b["side"], b["entry"]) == (-1, 1200.5)
    assert p["skipped"] == []


@pytest.mark.parametrize("header,price,pnl", [
    ("Trade #,Type,Signal,Date/Time,Price USDT,Contracts,Profit USDT,Profit %", "Price USDT", "Profit %"),
    ("Trade #,Type,Date and time,Signal,Price USDT,Position size (qty),Net P&L USDT,Net P&L %", "Price USDT", "Net P&L %"),
])
def test_reads_tradingview_export_with_two_rows_per_trade_in_either_order(header, price, pnl):
    cols = header.split(",")

    def row(n, kind, when, px, pct, sig="x"):
        v = {"Trade #": n, "Type": kind, "Signal": sig, "Date/Time": when, "Date and time": when, price: px, pnl: pct}
        return ",".join(str(v.get(k, "1")) for k in cols)
    csv = "\ufeff" + "\n".join([header,
                                row(1, "Exit long", "2026-01-02 09:00", 103, "3.0"),
                                row(1, "Entry long", "2026-01-02 03:00", 100, "3.0"),
                                row(2, "Entry short", "2026-01-04 03:00", 100, "-2"),
                                row(2, "Exit short", "2026-01-04 09:00", 102, "-2"),
                                row(3, "Entry long", "2026-01-05 03:00", 100, "1"),
                                row(3, "Exit long", "2026-01-05 09:00", 101, "1", sig="Open")])
    p = ta.parse_trades(csv, "BTCUSDT")
    assert p["format"] == "tradingview"
    assert [(t["side"], t["entry"], t["exit"], t["claimed"]) for t in p["trades"]] == [(1, 100, 103, 0.03), (-1, 100, 102, -0.02)]
    assert "still open" in p["skipped"][0]["reason"]


def test_reads_freqtrade_columns_and_ratio_profit():
    p = ta.parse_trades("pair,open_date,close_date,open_rate,close_rate,profit_ratio,is_short\n"
                        "BTC/USDT,2026-01-02 03:00:00+00:00,2026-01-02 09:00:00+00:00,100,103,0.028,False\n"
                        "ETH/USDT,2026-01-02 03:00:00+00:00,2026-01-02 09:00:00+00:00,10,11,0.1,False\n"
                        "BTC/USDT:USDT,2026-01-03 03:00:00+00:00,2026-01-03 09:00:00+00:00,100,97,0.028,True\n", "BTCUSDT")
    assert [(t["side"], t["claimed"]) for t in p["trades"]] == [(1, 0.028), (-1, 0.028)]
    assert p["other_symbols"] == {"ETHUSDT": 1}


def test_time_zone_applies_only_to_times_without_their_own_offset():
    csv = ("entry_time,exit_time,side,entry_price,exit_price\n"
           "2026-01-02 05:30,2026-01-02 08:30,long,100,103\n"
           "2026-01-02T05:30:00+05:30,2026-01-02T03:00:00Z,long,100,104\n")
    a, b = ta.parse_trades(csv, "BTCUSDT", tz_minutes=330)["trades"]
    assert a["entry_time"] == b["entry_time"] == datetime(2026, 1, 2, 0, tzinfo=timezone.utc).timestamp()


def test_dates_without_times_are_exchange_days_whatever_the_time_zone():
    p = ta.parse_trades("entry_time,exit_time,side,entry_price,exit_price\n2026-01-02,2026-01-05,long,100,103\n",
                        "BTCUSDT", tz_minutes=330)
    assert p["daily"] and p["trades"][0]["entry_time"] == datetime(2026, 1, 2, tzinfo=timezone.utc).timestamp()


def test_bad_rows_are_reported_not_hidden():
    good = "".join(f"2026-01-{d:02d} 03:00,2026-01-{d:02d} 09:00,long,100,103\n" for d in range(1, 21))
    p = ta.parse_trades("entry_time,exit_time,side,entry_price,exit_price\n" + good +
                        "2026-02-02 09:00,2026-02-02 03:00,long,100,103\n", "BTCUSDT")
    assert len(p["trades"]) == 20
    assert p["skipped"] == [{"row": 22, "reason": "closes before it opens"}]


@pytest.mark.parametrize("csv,message", [
    ("", "empty"),
    ("a,b,c\n1,2,3\n", "entry_time"),
    ("entry_time,exit_time,entry_price,exit_price\n2026-01-02 03:00,2026-01-02 09:00,1,2\n", "side"),
    ("entry_time,exit_time,side,entry_price,exit_price\n03/04/2026 03:00,03/04/2026 09:00,long,1,2\n", "YYYY-MM-DD"),
    ("symbol,entry_time,exit_time,side,entry_price,exit_price\nETHUSDT,2026-01-02 03:00,2026-01-02 09:00,long,1,2\n", "ETHUSDT"),
])
def test_unusable_files_say_what_is_wrong(csv, message):
    with pytest.raises(ValueError, match=message):
        ta.parse_trades(csv, "BTCUSDT")


@pytest.mark.parametrize("year", ["0001", "1026", "2016"])
def test_a_mistyped_year_is_skipped_with_a_reason(year):
    p = ta.parse_trades("entry_time,exit_time,side,entry_price,exit_price\n2026-01-02 03:00,2026-01-02 09:00,long,100,103\n"
                        f"{year}-01-01 00:00,2026-01-02 09:00,long,100,103\n", "BTCUSDT", tz_minutes=330)
    assert len(p["trades"]) == 1 and p["skipped"] == [{"row": 3, "reason": "date is before Binance opened in 2017"}]


def test_european_files_use_semicolons_and_decimal_commas():
    p = ta.parse_trades("Entry Time;Exit Time;Direction;Entry Price;Exit Price\n"
                        "2026.01.02 03:00;2026.01.02 09:00;buy;1.200,50;1.210,25\n", "BTCUSDT")
    t = p["trades"][0]
    assert (t["side"], t["entry"], t["exit"]) == (1, 1200.5, 1210.25)


def test_repeated_rows_count_once():
    row = "2026-01-02 03:00,2026-01-02 09:00,long,100,103\n"
    p = ta.parse_trades("entry_time,exit_time,side,entry_price,exit_price\n" + row * 3, "BTCUSDT")
    assert len(p["trades"]) == 1 and [s["reason"] for s in p["skipped"]] == ["same trade as row 2"] * 2


# ---------------------------------------------------------------------------------------------------- returns
def test_net_return_charges_both_sides_long_and_short():
    assert ta.net_return(1, 1.10, 0.001) == pytest.approx(1.10 * 0.999 * 0.999 - 1)
    assert ta.net_return(-1, 0.90, 0.001) == pytest.approx(0.999 - 0.90 * 1.001)
    assert ta.net_return(1, 1.0, 0.001) < 0 and ta.net_return(-1, 1.0, 0.001) < 0


def test_overlapping_trades_share_the_account():
    t = [{"entry_time": 0, "exit_time": 10}, {"entry_time": 5, "exit_time": 15}, {"entry_time": 15, "exit_time": 20}]
    assert ta.max_open_at_once(t) == 2                 # a trade opening as another closes does not overlap it


# ---------------------------------------------------------------------------------------------------- checks
def test_invented_prices_are_caught():
    c = _candles()
    r = _audit(c, _csv(c, _spans(len(c), 60), bump=1.05))
    assert r["verdict"] == "PRICES_DONT_MATCH" and r["checks"]["prices"]["match_rate"] < 0.2
    assert r["checks"]["prices"]["examples"][0]["market_high"] < r["checks"]["prices"]["examples"][0]["claimed"]


def test_wrong_time_zone_is_suggested_not_silently_applied():
    c = _candles()
    r = _audit(c, _csv(c, _winners(c, 60), offset_min=330))
    assert r["verdict"] == "PRICES_DONT_MATCH"
    assert r["checks"]["prices"]["try_tz_minutes"] == 330
    assert _audit(c, _csv(c, _winners(c, 60), offset_min=330), tz_minutes=330)["checks"]["prices"]["pass"]


def test_random_entries_do_not_pass():
    c = _candles()
    verdicts = [_audit(c, _csv(c, _spans(len(c), 60, seed=s)))["verdict"] for s in range(12)]
    assert "PASSES_AUDIT" not in verdicts


def test_strong_timing_passes_and_heavy_costs_break_it():
    c = _candles()
    csv = _csv(c, _winners(c, 60))
    ok = _audit(c, csv)
    assert ok["verdict"] == "PASSES_AUDIT", ok["checks"]
    assert ok["checks"]["timing"]["p"] <= 0.01
    worse = _audit(c, csv, fee_bps=ok["break_even_bps"] + 5)
    assert worse["verdict"] == "LOSES_AFTER_COSTS"


def test_rising_market_alone_is_not_skill():
    c = _candles(drift=0.0015)
    r = _audit(c, _csv(c, _spans(len(c), 90)))
    assert r["checks"]["costs"]["pass"] and r["verdict"] == "NO_BETTER_THAN_LUCK"


def test_many_versions_tried_raises_the_bar():
    c = _candles()
    rnd = random.Random(3)
    spans = sorted(_winners(c, 40) + [s for s in _spans(len(c), 60, seed=9) if rnd.random() < 0.6])
    spans = [s for k, s in enumerate(spans) if k == 0 or s[0] > spans[k - 1][1]]
    one, many = (_audit(c, _csv(c, spans), variants=v)["checks"]["overfit"]["dsr"] for v in (1, 5000))
    assert many < one


def test_unstated_versions_are_flagged():
    c = _candles()
    assert any("how many versions" in n for n in _audit(c, _csv(c, _winners(c, 60)), variants=None)["notes"])


def test_few_trades_cannot_pass():
    c = _candles()
    r = _audit(c, _csv(c, _winners(c, 12)))
    assert r["verdict"] != "PASSES_AUDIT" and not r["checks"]["sample"]["pass"]


def test_trades_shorter_than_a_candle_are_inconclusive():
    c = _candles()
    rows = ["entry_time,exit_time,side,entry_price,exit_price"]
    for i in range(10, 900, 12):
        b = c[i]
        rows.append(f"{_stamp(b['open_time'] + 60)},{_stamp(b['open_time'] + 600)},long,{b['low'] * 1.001},{b['high'] * 0.999}")
    r = _audit(c, "\n".join(rows))
    assert r["checks"]["timing"]["pass"] is None and r["verdict"] == "INCONCLUSIVE"


def test_perfect_fills_at_random_times_are_not_timing_skill():
    """Buying every candle's low and selling its high passes a price check; the times still carry no information."""
    c = _candles()
    rows = ["entry_time,exit_time,side,entry_price,exit_price"]
    for i, j in _spans(len(c), 80):
        rows.append(f"{_stamp(c[i]['open_time'])},{_stamp(c[j]['open_time'])},long,{c[i]['low']!r},{c[j]['high']!r}")
    r = _audit(c, "\n".join(rows))
    assert r["checks"]["prices"]["pass"] and r["checks"]["costs"]["pass"]
    assert r["verdict"] == "NO_BETTER_THAN_LUCK" and any("fill prices" in n for n in r["notes"])


def test_overlapping_trades_are_not_counted_as_separate_evidence():
    c = _candles()
    spans = [(i + k, j) for i, j in _winners(c, 12) for k in range(4)]
    r = _audit(c, _csv(c, spans))
    assert r["trades"] == 48 and r["checks"]["sample"]["independent"] == 12
    assert not r["checks"]["sample"]["pass"]


def test_edited_profit_column_is_noted():
    c = _candles()
    lines = _csv(c, _winners(c, 40)).splitlines()
    csv = "\n".join([lines[0] + ",pnl_pct"] + [x + ",9.5" for x in lines[1:]])
    r = _audit(c, csv)
    assert r["claims"]["mismatched"] == 40 and any("claimed" in n for n in r["notes"])


def test_same_input_gives_same_result_and_never_touches_the_trial_ledger(monkeypatch):
    from cryptoscope.desk import verdict as vd

    def boom(*_a, **_k):
        raise AssertionError("client trades must not enter the trial ledger")
    monkeypatch.setattr(vd, "ledger", boom)
    c = _candles()
    csv = _csv(c, _winners(c, 60))
    assert _audit(c, csv) == _audit(c, csv)


# ---------------------------------------------------------------------------------------------------- run + report
@pytest.mark.parametrize("days,want", [(10, "1m"), (90, "5m"), (300, "15m"), (1000, "1h"), (3000, "4h")])
def test_picks_the_finest_candles_that_fit(days, want):
    assert ta.pick_interval(0, days * 86400, daily=False) == want
    assert ta.pick_interval(0, days * 86400, daily=True) == "1d"


@pytest.mark.parametrize("step,want", [(86400, "1d"), (14400, "4h"), (3600, "1h"), (900, "15m"), (60, "1m")])
def test_finds_the_chart_bar_size_from_the_timestamps(step, want):
    """A 4h chart stamps an intrabar stop with the bar's start, so its price must be checked against the 4h bar."""
    day = T0 - T0 % 86400
    trades = [{"entry_time": day + k * step, "exit_time": day + (k + 3) * step} for k in range(1, 40, 3)]
    assert ta.chart_interval(trades) == want


def test_run_fetches_the_span_of_the_trades():
    c = _candles()
    seen = {}

    def fetch(symbol, interval, start, end, max_bars):
        seen.update(symbol=symbol, interval=interval, start=start, end=end)
        return c
    monthly = _csv(c, [(i, i + 5) for i in range(0, 1400, 30)])
    r = ta.run(monthly, "BTCUSDT", variants=1, fetch=fetch, now=T0 + 10 ** 9, interval="1h")
    assert r["status"] == "OK" and seen["symbol"] == "BTCUSDT"
    assert seen["start"] <= c[0]["open_time"] and seen["end"] >= c[1375]["open_time"]


def test_long_downloads_are_split_and_joined_without_gaps_or_repeats(monkeypatch):
    c = _candles(3500)
    asked = []

    def one_page(symbol, interval, start, end, max_bars):
        asked.append((start, end))
        return [b for b in c if start <= b["open_time"] <= end][:1000]
    monkeypatch.setattr(ta, "fetch_range", one_page)
    got = ta._fetch("BTCUSDT", "1h", c[3]["open_time"] - 1800, c[3400]["open_time"], max_bars=9999)
    assert [b["open_time"] for b in got] == [b["open_time"] for b in c[3:3401]]
    assert len(asked) == 4


def test_run_explains_an_unknown_coin():
    def fetch(*_a, **_k):
        raise RuntimeError("Candles unavailable: HTTPError")
    c = _candles()
    with pytest.raises(ValueError, match="Binance"):
        ta.run(_csv(c, _spans(len(c), 40)), "NOPEUSDT", fetch=fetch)


def test_report_is_escaped_and_says_what_was_not_tested():
    c = _candles()
    r = _audit(c, _csv(c, _winners(c, 60)))
    page = ta.report_html(r, "<script>alert(1)</script> Capital")
    assert "<script" not in page and "&lt;script&gt;" in page
    assert "Not tested" in page and "not investment advice" in page and r["trades_hash"] in page
    assert "unregulated and can be highly risky" in page


def test_result_carries_one_plain_row_per_check_and_survives_json():
    c = _candles()
    r = json.loads(json.dumps(_audit(c, _csv(c, _winners(c, 60)))))
    assert [ok for _, ok, _ in r["rows"]] == [True] * 6 == [k["pass"] for k in r["checks"].values()]


def test_nothing_else_is_judged_when_the_prices_are_wrong():
    c = _candles()
    rows = _audit(c, _csv(c, _spans(len(c), 60), bump=1.05))["rows"]
    assert [ok for _, ok, _ in rows] == [False] + [None] * 5


def test_a_pass_says_how_often_luck_passes():
    assert "3 in 100" in ta.PLAIN["PASSES_AUDIT"][1]


@pytest.mark.parametrize("verdict", list(ta.PLAIN))
def test_every_verdict_has_a_plain_sentence(verdict):
    assert ta.PLAIN[verdict][1].endswith(".")


# ---------------------------------------------------------------------------------------------------- jobs + routes
def test_jobs_peek_never_starts_work():
    jobs = LabJobs()
    assert jobs.peek("audit", ("x",)) is None
    done = threading.Event()
    jobs.get("audit", ("x",), lambda p: (done.set(), {"status": "OK"})[1])
    done.wait(5)
    for _ in range(100):
        hit = jobs.peek("audit", ("x",))
        if hit["job"] == "DONE":
            break
        threading.Event().wait(0.02)
    assert hit["status"] == "OK" and jobs.peek("audit", ("y",)) is None


def test_audit_routes_need_an_admin_and_return_the_report(monkeypatch, tmp_path):
    import time
    from http.server import ThreadingHTTPServer
    from pathlib import Path
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen
    from cryptoscope.auth.security import AccountLockoutManager, RateLimiter
    from cryptoscope.auth.store import AuthStore
    from cryptoscope.dashboard.__main__ import handler_for
    from cryptoscope.dashboard.data import DashboardData
    from cryptoscope.market_data.aggregator import MarketDataAggregator
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")
    c = _candles()
    monkeypatch.setattr(ta, "_fetch", lambda *_a, **_k: c)
    monkeypatch.setattr(ta, "pick_interval", lambda *_a, **_k: "1h")
    data = DashboardData(Path(__file__).resolve().parents[1], {"symbols": ["BTCUSDT"], "interval": "15m", "model": "m",
                         "ollama_url": "http://127.0.0.1:9", "model_timeout_seconds": 1, "model_max_output_tokens": 10,
                         "model_thinking": False})
    store = AuthStore(tmp_path / "auth.db")
    sessions = {"admin": {"role": "admin", "csrf_token": "c", "user_id": 1, "email": "a@x"},
                "user": {"role": "user", "csrf_token": "c", "user_id": 2, "email": "u@x"}}
    monkeypatch.setattr(store, "validate_session", sessions.get)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(data, store, RateLimiter(limit=500, window_sec=60),
                                                            AccountLockoutManager(), None, MarketDataAggregator(["BTCUSDT"])))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(path, who=None, body=None):
        h = {"Content-Type": "application/json", "X-CSRF-Token": "c"}
        if who:
            h["Cookie"] = f"session_token={who}"
        try:
            with urlopen(Request(base + path, headers=h, data=None if body is None else json.dumps(body).encode()), timeout=20) as r:
                return r.status, r.read().decode("utf-8")
        except HTTPError as e:
            return e.code, e.read().decode("utf-8")
    good = {"csv": _csv(c, _winners(c, 60)), "symbol": "BTCUSDT", "fee_bps": 10, "tz_minutes": 0, "variants": 1, "label": "Acme"}
    try:
        assert call("/api/lab/audit", None, good)[0] == 401
        assert call("/api/lab/audit", "user", good)[0] == 403
        for bad in ({"symbol": "BTC/USDT"}, {"fee_bps": 900}, {"tz_minutes": 5000}, {"variants": 0}, {"csv": "x"}, {"csv": 7}):
            assert call("/api/lab/audit", "admin", {**good, **bad})[0] == 400, bad
        status, text = call("/api/lab/audit", "admin", good)
        assert status == 202
        ident = json.loads(text)["id"]
        assert call(f"/api/lab/audit?id={ident}")[0] == 401
        assert call("/api/lab/audit?id=0000000000000000", "admin")[0] == 404
        for _ in range(200):
            d = json.loads(call(f"/api/lab/audit?id={ident}", "admin")[1])
            if d["job"] == "DONE":
                break
            time.sleep(0.05)
        assert d["verdict"] == "PASSES_AUDIT"
        assert call(f"/api/lab/audit/report?id={ident}")[0] == 401
        status, page = call(f"/api/lab/audit/report?id={ident}", "admin")
        assert status == 200 and "Acme" in page and page.startswith("<!doctype html>")
        assert call("/lab-audit.js")[0] == 200
    finally:
        srv.shutdown()
