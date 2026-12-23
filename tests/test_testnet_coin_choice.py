"""TESTNET fleets get coins whose testnet price is close enough to the real one to be traded.

23 Dec 2026: Binance's testnet was 1.6-10 % away from the real market for most coins until about 09:35, and the
entry check refused all 13 trade ideas. The scanner had only asked whether a coin EXISTS on the testnet.
"""
import pytest

from cryptoscope.desk import meme_coins
from cryptoscope.desk.scanner import MAX_TESTNET_GAP, Autopilot, MarketScanner, price_gap
from test_scanner_autopilot import TREND, _Fleet, _klines, _ticker

UP = ["UPBUSDT", "UPCUSDT", "UPDUSDT", "UPEUSDT", "UPFUSDT"]      # the fixture coins that pass the daily trend filter
ONE = "UPDUSDT"


def _quote(gap=0.0, price=10.0):
    p = price * (1 + gap)
    return {"last": p, "bid": p, "ask": p}


def _scanner(quotes, **kw):
    tickers = [_ticker(s) for s in TREND]
    return MarketScanner(book_fetcher=None, tickers_fetcher=lambda: tickers, live_symbols=lambda: set(TREND),
                         klines_fetcher=lambda s, i, n: _klines(TREND[s], n=n, vol=0.03 if i == "1d" else 0.004, seed=len(s)),
                         testnet_symbols=lambda: set(TREND), testnet_quotes=lambda: quotes, **kw)


@pytest.fixture(autouse=True)
def _no_memes(monkeypatch):
    monkeypatch.setattr(meme_coins, "discover", lambda *a, **k: {"selected": []})


def test_the_limit_is_the_widest_gap_the_entry_check_accepts():
    from cryptoscope.execution.lifecycle import MAX_GAP_OF_STOP
    from cryptoscope.orchestrator.bots.strategy_bot import bracket
    widest_stop = max(bracket("SCALP", a / 1000)[0] for a in range(100))
    assert MAX_TESTNET_GAP == pytest.approx(MAX_GAP_OF_STOP * widest_stop)


def test_gap_is_the_worst_of_last_bid_and_ask():
    assert price_gap(_quote(0.0), 10.0) == 0
    assert price_gap({"last": 10.0, "bid": 9.4, "ask": 10.01}, 10.0) == pytest.approx(-0.06)
    for bad in (None, {}, {"last": 10.0, "bid": 0.0, "ask": 10.0}, {"last": float("nan"), "bid": 10.0, "ask": 10.0}):
        assert price_gap(bad, 10.0) is None                       # an empty book cannot be traded
    assert price_gap(_quote(), 0.0) is None


def test_coins_with_a_different_testnet_price_are_not_picked():
    quotes = {s: _quote() for s in TREND}
    quotes["UPAUSDT"], quotes["UPBUSDT"] = _quote(-0.062), {"last": 10.0, "bid": 0.0, "ask": 10.0}
    del quotes["UPCUSDT"]
    r = _scanner(quotes).scan("TESTNET")
    assert not {"UPAUSDT", "UPBUSDT", "UPCUSDT"} & set(r["top"]) and {"UPDUSDT", "UPEUSDT"} <= set(r["top"])
    by = {x["symbol"]: x for x in r["ranked"]}
    assert "testnet price 6.2% below the real one" in by["UPAUSDT"]["why_not"]
    assert "no usable testnet price" in by["UPBUSDT"]["why_not"]
    assert set(r["testnet"]["skipped"]) == {"UPAUSDT", "UPBUSDT", "UPCUSDT"}


def test_paper_does_not_look_at_testnet_prices():
    def never():
        raise AssertionError("PAPER asked for testnet prices")
    sc = _scanner({})
    sc.testnet_quotes = never
    r = sc.scan("PAPER")
    assert "UPAUSDT" in r["top"] and r["testnet"] is None


def test_the_market_mood_is_still_judged_on_every_coin():
    """Skipped coins stay in the ranking, or the falling-market filter would judge the market by a few coins."""
    quotes = {s: _quote(0.05) for s in TREND}
    quotes["UPAUSDT"] = _quote()
    testnet, paper = _scanner(quotes).scan("TESTNET"), _scanner({}).scan("PAPER")
    assert testnet["top"] == ["UPAUSDT"]
    assert testnet["market"] == paper["market"] and testnet["counts"]["scored"] == paper["counts"]["scored"]


def test_without_testnet_prices_the_coins_stay_and_the_entry_check_decides():
    sc = _scanner({})

    def down():
        raise OSError("testnet down")
    sc.testnet_quotes = down
    r = sc.scan("TESTNET")
    assert "UPAUSDT" in r["top"] and r["testnet"]["error"] == "OSError"


def test_meme_coins_follow_the_same_rule(monkeypatch):
    monkeypatch.setattr(meme_coins, "discover", lambda *a, **k: {"selected": ["DOWNXUSDT", "FLATUSDT"]})
    quotes = {s: _quote() for s in TREND}
    quotes["DOWNXUSDT"] = _quote(-0.10)
    for mode, expected in (("TESTNET", {"FLATUSDT"}), ("PAPER", {"DOWNXUSDT", "FLATUSDT"})):
        fleet = _Fleet()
        ap = Autopilot(_scanner(quotes, fallback=False), fleet, lambda: 0)
        ap.mode = mode
        ap._cycle("admin")
        assert set(fleet.symbols) & {"DOWNXUSDT", "FLATUSDT"} == expected, mode


# ------------------------------------------------------------------ prices move while the fleet runs
def _running(quotes, mode="TESTNET", holding=0):
    fleet = _Fleet()
    ap = Autopilot(_scanner(quotes, fallback=False), fleet, lambda: holding)
    ap.mode, ap.enabled = mode, True
    ap._cycle("admin", first=True)
    return ap, fleet


def test_coins_that_come_back_are_added_before_the_next_full_rescan():
    quotes = {s: _quote(0.05) for s in TREND}
    quotes[ONE] = _quote()
    ap, fleet = _running(quotes)
    assert fleet.symbols == [ONE]
    assert not ap.recheck("admin")                                   # nothing changed: leave the fleet alone
    quotes.update({s: _quote() for s in UP})                         # the testnet catches up with the market
    assert ap.recheck("admin") and set(fleet.symbols) == set(UP) and ap.last["action"] == "rotated"


def test_one_coin_coming_back_does_not_restart_a_working_fleet():
    quotes = {s: _quote() for s in TREND}
    quotes[ONE] = _quote(0.05)
    ap, fleet = _running(quotes)
    quotes[ONE], before = _quote(), list(fleet.calls)
    assert not ap.recheck("admin") and fleet.calls == before


def test_a_fleet_whose_coins_drift_away_is_rescanned():
    quotes = {s: _quote() for s in TREND}
    ap, fleet = _running(quotes)
    quotes.update({s: _quote(-0.04) for s in UP if s != ONE})
    assert ap.recheck("admin") and fleet.symbols == [ONE]


def test_recheck_never_starts_a_stopped_fleet_or_touches_open_positions():
    quotes = {s: _quote(0.05) for s in TREND}
    quotes[ONE] = _quote()
    ap, fleet = _running(quotes)
    quotes.update({s: _quote() for s in UP})
    fleet.stop("operator")
    calls = list(fleet.calls)
    assert not ap.recheck("admin") and fleet.calls == calls          # the operator stopped it: it stays stopped
    ap, fleet = _running({**{s: _quote(0.05) for s in TREND}, ONE: _quote()}, holding=1)
    ap.scanner.testnet_quotes = lambda: {s: _quote() for s in TREND}
    ap.recheck("admin")
    assert fleet.symbols == [ONE] and ap.last["action"] == "rotation deferred (open positions)"


def test_recheck_is_for_testnet_only_and_survives_an_outage():
    ap, fleet = _running({}, mode="PAPER")
    ap.scanner.testnet_quotes = lambda: pytest.fail("PAPER asked for testnet prices")
    assert not ap.recheck("admin")
    ap, fleet = _running({s: _quote() for s in TREND})
    ap.scanner.testnet_quotes = lambda: {s: _quote(0.05) for s in TREND}
    plain, calls = fleet.status, list(fleet.calls)
    fleet.status = lambda: {**plain(), "mode": "PAPER"}              # started by hand in another mode
    assert not ap.recheck("admin") and fleet.calls == calls
    fleet.status = plain

    def down():
        raise OSError("testnet down")
    ap.scanner.testnet_quotes = down
    calls = list(fleet.calls)
    assert not ap.recheck("admin") and fleet.calls == calls


def test_the_loop_rechecks_between_full_rescans_and_only_while_switched_on():
    import threading
    ap, calls = Autopilot(_scanner({}), _Fleet(), lambda: 0, period_seconds=0.5), []
    ap.RECHECK_S, ap.mode, ap.enabled = 0.1, "TESTNET", True
    ap._cycle = lambda actor, first=False: calls.append("scan")
    ap.recheck = lambda actor: calls.append("recheck")
    t = threading.Thread(target=ap._loop, args=("admin",), daemon=True)
    t.start()
    t.join(1.25)
    ap.enabled = False                                               # switched off without ending the thread
    t.join(0.1)
    seen = len(calls)
    t.join(0.3)
    ap.stop()
    t.join(2)
    assert calls.count("scan") == 2 and calls[0] == "recheck" and calls.count("recheck") >= 4
    assert len(calls) == seen and not t.is_alive()
