"""ZILLERS Terminal (terminal_app/): the command line, public prices, order tickets and the pipe to the window.
No network: every answer from the internet is a fake."""
import io
import json
import time
import threading
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlsplit

import pytest

from terminal_app.engine import __main__ as engine
from terminal_app.engine import market as mk
from terminal_app.engine.terminal import CODES, Problem, Terminal, order_args, parse

MIN = 60_000
COINS = {"BTCUSDT": 100.0, "ETHUSDT": 10.0, "WUSDT": 1.0, "COMPUSDT": 50.0}


class Web:
    """Binance's public answers, as far as the terminal uses them."""

    def __init__(self):
        self.px, self.calls, self.down, self.now, self.lows = dict(COINS), [], False, 10_000 * MIN + 20_000, {}

    def clock(self):
        return self.now

    def __call__(self, url):
        self.calls.append(url)
        if self.down:
            raise OSError("no internet")
        u = urlsplit(url)
        q, what = dict(parse_qsl(u.query)), u.path.split("/api/v3/")[-1]
        if what == "ticker/24hr":
            rows = [{"symbol": s, "openPrice": str(p / 1.1), "highPrice": str(p * 1.2), "lowPrice": str(p * 0.8),
                     "lastPrice": str(p), "quoteVolume": "5000000", "count": 900} for s, p in self.px.items()]
            return rows + [{"symbol": "OLDUSDT", "openPrice": "1", "highPrice": "1", "lowPrice": "1", "lastPrice": "1",
                            "quoteVolume": "0", "count": 0},
                           {"symbol": "ETHBTC", "openPrice": "1", "highPrice": "1", "lowPrice": "1", "lastPrice": "1",
                            "quoteVolume": "9", "count": 9}]
        p = self.px[q["symbol"]]
        if what == "depth":
            return {"bids": [[str(p * 0.999), "1000"]], "asks": [[str(p), "1000"]]}
        if what == "aggTrades":
            return [{"p": str(p), "q": "2", "T": self.now - 1000, "m": True}]
        assert what == "klines"
        step = {"1m": MIN, "1h": 60 * MIN, "4h": 240 * MIN, "1d": 1440 * MIN}[q["interval"]]
        n, last = int(q["limit"]), self.now // step
        first = int(q["startTime"]) // step if "startTime" in q else last - n + 1
        return [[m * step, str(p), str(p), str(self.lows.get(m, p)), str(p), "3", (m + 1) * step - 1, "9", 4, "1", "4", "0"]
                for m in range(first, min(last, first + n - 1) + 1)]


@pytest.fixture
def web():
    return Web()


@pytest.fixture
def term(tmp_path, web):
    return Terminal(tmp_path, get=web, now=web.clock)


# ------------------------------------------------------------------ the command line
@pytest.mark.parametrize("text,code,coin,args", [
    ("BTC GP", "GP", "BTCUSDT", []), ("btc gp 4h", "GP", "BTCUSDT", ["4H"]), ("GP", "GP", "ETHUSDT", []),
    ("BTC", "GP", "BTCUSDT", []), ("BTCUSDT DES", "DES", "BTCUSDT", []), ("GP BTC 4H", "GP", "BTCUSDT", ["4H"]),
    ("W", "W", "ETHUSDT", []), ("W GP", "GP", "WUSDT", []),                      # W is a code and also a coin
    ("COMP GP", "GP", "COMPUSDT", []), ("BTC COMP ETH", "COMP", "BTCUSDT", ["ETH"]), ("COMP W", "COMP", "ETHUSDT", ["W"]),
    ("BUY COMP 50", "BUY", "COMPUSDT", ["50"]), ("BTC BUY 50 @ 90", "BUY", "BTCUSDT", ["50", "@", "90"]),
    ("  most   vol ", "MOST", "ETHUSDT", ["VOL"]),
])
def test_a_line_is_read_as_coin_code_and_the_rest(text, code, coin, args):
    assert parse(text, "ETHUSDT", COINS) == (code, coin, args)


@pytest.mark.parametrize("text,hint", [("", "HELP"), ("BTC XYZ", "XYZ"), ("NOPE GP", "NOPE"), ("BT GP", "BTC"), ("<b>", "HELP")])
def test_a_line_that_makes_no_sense_says_what_is_wrong(text, hint):
    with pytest.raises(Problem, match=hint):
        parse(text, "ETHUSDT", COINS)


@pytest.mark.parametrize("args,expected", [
    (["50"], dict(usd=50.0)), (["$1,250.5"], dict(usd=1250.5)), (["0.5", "BTC"], dict(qty=0.5)),
    (["ALL"], dict(share=1.0)), (["25%"], dict(share=0.25)),
    (["50", "@", "90"], dict(usd=50.0, kind="LIMIT", price=90.0)), (["50", "@90"], dict(usd=50.0, kind="LIMIT", price=90.0)),
    (["ALL", "STOP", "95"], dict(share=1.0, kind="STOP", price=95.0)),
])
def test_order_amounts(args, expected):
    assert order_args(args, "BTCUSDT") == expected


@pytest.mark.parametrize("args", [[], ["ABC"], ["50", "@"], ["5", "5"], ["-5"], ["0"], ["150%"], ["NAN"], ["INF"], ["50", "STOP"]])
def test_unclear_amounts_are_never_guessed(args):
    with pytest.raises(Problem):
        order_args(args, "BTCUSDT")


def test_every_code_opens_and_the_answer_can_be_sent_to_the_window(term, web):
    term.calendar.load = lambda: None
    term.run("BTC BUY 50", None)
    for code in CODES:
        line = {"BUY": "BTC BUY 50", "COMP": "BTC COMP ETH", "RESET": "RESET 500", "SELL": "BTC SELL 50"}.get(code, code)
        if code == "SELL":
            term.act("order", {"ticket": term.run("BTC BUY 90", None)["ticket"]["id"]})
        view = term.run(line, "BTCUSDT")
        assert view["code"] == code and view["title"], code
        json.dumps(view, allow_nan=False)


# ------------------------------------------------------------------ prices
def test_only_the_fixed_public_hosts_can_be_reached():
    for url in ("https://example.com/", "http://data-api.binance.vision/api/v3/time", "https://api.binance.com/api/v3/order",
                "https://127.0.0.1/", "https://data-api.binance.vision.example.com/", "file:///c:/x"):
        with pytest.raises(mk.NotAllowed):
            mk.fetch(url)


def test_coins_that_stopped_trading_are_hidden(term):
    assert set(term.market.coins()) == set(COINS)


def test_the_list_of_all_coins_is_shared_and_not_loaded_again_each_time(term, web):
    for line in ("MOST", "W", "PORT", "EQS"):
        term.run(line, "BTCUSDT")
    assert sum("ticker/24hr" in c for c in web.calls) == 1
    web.now += 16_000
    term.run("MOST", "BTCUSDT")
    assert sum("ticker/24hr" in c for c in web.calls) == 2


def test_old_prices_are_marked_and_never_used_for_an_order(term, web):
    ticket = term.run("BTC BUY 50", None)["ticket"]
    assert term.run("BTC BOOK", None)["old"] is False
    web.now += 30_000
    web.down = True
    view = term.run("BTC BOOK", None)
    assert view["old"] is True and view["bids"]
    with pytest.raises(Problem, match="price"):
        term.act("order", {"ticket": ticket["id"]})
    assert term.run("PORT", "BTCUSDT")["positions"] == []


def test_without_any_price_the_panel_says_so(term, web):
    web.down = True
    with pytest.raises(Problem, match="internet"):
        term.run("BTC BOOK", "BTCUSDT")


def test_the_screener_filters(term, web):
    web.px["BTCUSDT"] = 200.0
    rows = term.run("EQS PX>20", "BTCUSDT")["rows"]
    assert {r["symbol"] for r in rows} == {"BTCUSDT", "COMPUSDT"}
    assert term.run("EQS PX>20 CHG<0", "BTCUSDT")["rows"] == []
    with pytest.raises(Problem, match="EQS"):
        term.run("EQS FOO>1", "BTCUSDT")


# ------------------------------------------------------------------ orders need a ticket first
def test_a_buy_line_only_shows_a_ticket(term):
    view = term.run("BTC BUY 50", "BTCUSDT")
    assert view["ticket"]["total"] == pytest.approx(50.0) and term.run("PORT", None)["positions"] == []


def test_a_ticket_buys_once_however_often_enter_is_pressed(term):
    ticket = term.run("BTC BUY 50", "BTCUSDT")["ticket"]
    assert term.act("order", {"ticket": ticket["id"]})["done"]["status"] == "FILLED"
    with pytest.raises(Problem, match="ticket"):
        term.act("order", {"ticket": ticket["id"]})
    assert len(term.run("BLTR", None)["fills"]) == 1


def test_a_ticket_is_only_good_for_a_minute(term, web):
    ticket = term.run("BTC BUY 50", "BTCUSDT")["ticket"]
    web.now += 61_000
    with pytest.raises(Problem, match="ticket"):
        term.act("order", {"ticket": ticket["id"]})


def test_a_price_that_moved_is_not_filled(term, web):
    ticket = term.run("BTC BUY 50", "BTCUSDT")["ticket"]
    web.px["BTCUSDT"] = 105.0
    web.now += 5_000
    with pytest.raises(Problem, match="moved"):
        term.act("order", {"ticket": ticket["id"]})


def test_sell_all_sells_everything_that_is_free(term):
    term.act("order", {"ticket": term.run("BTC BUY 50", None)["ticket"]["id"]})
    term.act("order", {"ticket": term.run("BTC SELL ALL", None)["ticket"]["id"]})
    assert term.run("PORT", None)["positions"] == []


def test_reset_needs_its_own_confirmation(term):
    term.act("order", {"ticket": term.run("BTC BUY 50", None)["ticket"]["id"]})
    view = term.run("RESET 500", None)
    assert view["confirm"] == {"reset": 500.0} and term.run("PORT", None)["cash"] != 500.0
    term.act("reset", {"amount": 500.0})
    assert term.run("PORT", None)["cash"] == 500.0


# ------------------------------------------------------------------ waiting orders
def test_waiting_orders_are_caught_up_after_the_app_was_closed(tmp_path, web):
    a = Terminal(tmp_path, get=web, now=web.clock)
    a.act("order", {"ticket": a.run("BTC BUY 50 @ 90", None)["ticket"]["id"]})
    a.close()
    web.lows[12_500] = 89.0                                                   # 2,500 minutes later: more than one page
    web.now += 4_000 * MIN
    b = Terminal(tmp_path, get=web, now=web.clock)
    fill, = b.check_waiting()
    assert fill["price"] == 90.0 and b.run("PORT", None)["orders"] == [] and b.check_waiting() == []


def test_the_minute_that_is_still_running_is_left_for_later(term, web):
    term.act("order", {"ticket": term.run("BTC BUY 50 @ 90", None)["ticket"]["id"]})
    web.now += 2 * MIN
    assert term.check_waiting() == []
    web.lows[web.now // MIN] = 89.0                                           # the low comes later in this same minute
    assert term.check_waiting() == []
    web.now += MIN
    assert len(term.check_waiting()) == 1


# ------------------------------------------------------------------ watchlist, calendar
def test_the_watchlist_is_kept(tmp_path, web):
    a = Terminal(tmp_path, get=web, now=web.clock)
    a.run("W ADD COMP", None)
    a.run("W DEL ETH", None)
    a.close()
    rows = [r["symbol"] for r in Terminal(tmp_path, get=web, now=web.clock).run("W", None)["rows"]]
    assert "COMPUSDT" in rows and "ETHUSDT" not in rows


@pytest.mark.parametrize("year,month,day,hour,zone,utc", [
    (2026, 1, 28, 14, "ET", "2026-01-28T19:00"), (2026, 7, 29, 14, "ET", "2026-07-29T18:00"),
    (2026, 3, 8, 14, "ET", "2026-03-08T18:00"), (2026, 3, 7, 14, "ET", "2026-03-07T19:00"),
    (2026, 11, 1, 14, "ET", "2026-11-01T19:00"), (2026, 10, 31, 14, "ET", "2026-10-31T18:00"),
    (2026, 1, 13, 7, "CT", "2026-01-13T13:00"),
])
def test_us_times_follow_daylight_saving(year, month, day, hour, zone, utc):
    t = mk.us_time(year, month, day, hour, 0, zone)
    assert datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M") == utc


def test_a_missing_calendar_source_is_named(web):
    def get(url):
        if "fred" in url:
            raise TimeoutError
        return ('2026 FOMC Meetings <div class="fomc-meeting__month"><strong>December</strong></div>'
                '<div class="fomc-meeting__date">29-30</div>')
    cal = mk.Calendar(get=get, now=lambda: datetime(2026, 12, 23, tzinfo=timezone.utc).timestamp() * 1000)
    cal.load()
    doc = cal.doc()
    assert [e["label"] for e in doc["events"]] == ["US interest rate decision"] and doc["missing"] == ["inflation", "jobs"]


# ------------------------------------------------------------------ the pipe to the window
def _talk(term, *lines):
    out = io.StringIO()
    engine.serve(term, io.StringIO("".join(x + "\n" for x in lines)), out, every=None)
    return [json.loads(x) for x in out.getvalue().splitlines()]


def test_each_answer_carries_the_number_of_its_question(term):
    got = {m["id"]: m for m in _talk(term, '{"id": 1, "do": "run", "text": "BTC GP"}', '{"id": 2, "do": "run", "text": "PORT"}')}
    assert got[1]["view"]["code"] == "GP" and got[2]["view"]["code"] == "PORT"


def test_bad_lines_and_bugs_never_stop_the_engine(term):
    def boom():
        raise ZeroDivisionError("secret detail")
    term.market.all_coins = boom
    got = _talk(term, "not json", "[]", '{"id": 3, "do": "format_disk"}', '{"id": 4, "do": "run", "text": "MOST"}',
                '{"id": 5, "do": "run", "text": "HELP"}')
    by = {m.get("id"): m for m in got}
    assert "error" in by[3] and "error" in by[4] and "secret detail" not in json.dumps(got) and by[5]["view"]["code"] == "HELP"


def test_the_engine_stops_when_the_window_is_gone(term):
    t = threading.Thread(target=engine.serve, args=(term, io.StringIO(""), io.StringIO()), kwargs={"every": 0.01}, daemon=True)
    t.start()
    t.join(5)
    assert not t.is_alive()


def test_a_slow_calendar_page_does_not_hold_back_the_others():
    import threading
    go = threading.Event()

    def get(url):
        if "federalreserve" in url:
            return ('2027 FOMC Meetings <div class="fomc-meeting__month"><strong>January</strong></div>'
                    '<div class="fomc-meeting__date">26-27</div>')
        go.wait(5)
        raise OSError("no answer")
    cal = mk.Calendar(get=get, now=lambda: 1_798_032_000_000)
    cal.start()
    try:
        end = time.time() + 3
        while not cal.doc()["events"] and time.time() < end:
            time.sleep(0.01)
        doc = cal.doc()
        assert [e["label"] for e in doc["events"]] == ["US interest rate decision"] and doc["loading"]
    finally:
        go.set()


def test_every_request_says_what_it_accepts(monkeypatch):
    """fred.stlouisfed.org leaves a request without an Accept line, or from a pretend browser, hanging until it times out."""
    seen = []

    class Opener:
        def open(self, req, timeout):
            seen.append(dict(req.header_items()))
            return io.BytesIO(b"[]")
    monkeypatch.setattr(mk, "build_opener", lambda *a: Opener())
    mk.fetch_json(mk.API + "time")
    assert seen[0].get("Accept") and "mozilla" not in seen[0]["User-agent"].lower()


def test_dates_that_are_not_published_yet_are_named():
    """FRED lists next year's dates late: the page loads, but every date on it has passed."""
    page = "Tuesday November 10, 2026 Updated 7:30 am Consumer Price Index"
    cal = mk.Calendar(get=lambda url: page if "rid=10" in url and "2026" in url else "", now=lambda: 1_798_032_000_000)
    cal.load()
    doc = cal.doc()
    assert doc["unpublished"] == ["inflation"] and "inflation" not in doc["missing"] and "jobs" in doc["missing"]


def test_a_page_cannot_send_it_to_another_address():
    follow = mk._SameHosts().redirect_request
    req = mk.Request(mk.API + "time")
    assert follow(req, None, 302, "", {}, mk.API + "ping").full_url == mk.API + "ping"
    for bad in ("https://example.com/", "http://data-api.binance.vision/", "http://127.0.0.1:8900/"):
        with pytest.raises(mk.NotAllowed):
            follow(req, None, 302, "", {}, bad)


def test_it_stops_asking_when_binance_says_too_many_requests():
    clock, asked = [1_798_032_000_000], []

    def get(url):
        asked.append(url)
        raise mk.HTTPError(url, 429, "slow down", {}, None)
    market = mk.Market(get, lambda: clock[0])
    for _ in range(5):
        with pytest.raises(mk.Offline):
            market.coins()
    assert len(asked) == 1
    clock[0] += 61_000
    with pytest.raises(mk.Offline):
        market.coins()
    assert len(asked) == 2
