"""ZILLERS Terminal (terminal_app/): the practice account. Real prices, practice money, nothing shared with ZILLERS."""
import ast
import random
import sys
from pathlib import Path

import pytest

from terminal_app.engine.account import FEE, STOP_SLIPPAGE, Account, Refused

APP = Path(__file__).resolve().parents[1] / "terminal_app"
MIN = 60_000
BOOK = {"bids": [(99.0, 1.0), (98.0, 100.0)], "asks": [(100.0, 1.0), (101.0, 100.0)]}


class Clock:
    ms = 1_000 * MIN + 30_000                                             # half-way through a minute

    def __call__(self):
        return self.ms


@pytest.fixture
def acc(tmp_path):
    return Account(tmp_path / "account.db", now=Clock(), start=10_000.0)


def candle(minute, o, h, lo, c):
    return (minute * MIN, o, h, lo, c)


# ------------------------------------------------------------------ market orders
def test_a_market_buy_walks_the_order_book_and_pays_the_fee(acc):
    done = acc.order("BUY", "BTCUSDT", BOOK, qty=1.5)
    assert done["status"] == "FILLED" and done["price"] == pytest.approx(150.5 / 1.5)
    assert done["fee"] == pytest.approx(0.1505)                           # 0.1% of 150.50 dollars
    assert acc.state({})["cash"] == pytest.approx(10_000 - 150.5 * (1 + FEE))


def test_an_amount_in_dollars_includes_the_fee(acc):
    done = acc.order("BUY", "BTCUSDT", BOOK, usd=50.0)
    assert done["qty"] * done["price"] + done["fee"] == pytest.approx(50.0)


def test_a_ticket_shows_the_same_numbers_and_changes_nothing(acc):
    ticket = acc.ticket("BUY", "BTCUSDT", BOOK, qty=1.5)
    assert acc.state({})["cash"] == 10_000 and acc.state({})["orders"] == []
    done = acc.order("BUY", "BTCUSDT", BOOK, qty=1.5)
    assert (ticket["price"], ticket["fee"], ticket["total"]) == (done["price"], done["fee"], done["total"])


def test_a_price_that_moved_since_the_ticket_is_shown_again_not_filled(acc):
    with pytest.raises(Refused, match="price moved"):
        acc.order("BUY", "BTCUSDT", BOOK, qty=0.5, seen=98.0)
    assert acc.state({})["positions"] == []


@pytest.mark.parametrize("why,side,args", [
    ("order book", "BUY", dict(qty=500.0)),
    ("cash", "BUY", dict(qty=100.5)),
    ("hold", "SELL", dict(qty=0.1)),
    ("amount", "BUY", dict(qty=0.0)),
    ("amount", "BUY", dict(qty=float("nan"))),
    ("amount", "BUY", dict(usd=-5.0)),
    ("amount", "BUY", dict()),
    ("minimum", "BUY", dict(usd=1.0)),
    ("side", "SHORT", dict(qty=1.0)),
    ("price", "BUY", dict(qty=1.0, kind="LIMIT")),
    ("price", "BUY", dict(qty=1.0, kind="LIMIT", price=-3.0)),
    ("stop", "BUY", dict(qty=1.0, kind="STOP", price=90.0)),
])
def test_impossible_orders_are_refused_and_change_nothing(acc, why, side, args):
    with pytest.raises(Refused, match=why):
        acc.order(side, "BTCUSDT", BOOK, **args)
    s = acc.state({})
    assert s["cash"] == 10_000 and s["positions"] == [] and s["orders"] == []


def test_a_small_rest_can_always_be_sold_whole(acc):
    acc.order("BUY", "BTCUSDT", BOOK, usd=6.0)
    held = acc.state({})["positions"][0]["qty"]
    cheap = {"bids": [(50.0, 9.0)], "asks": [(51.0, 9.0)]}                 # now worth less than the minimum order
    with pytest.raises(Refused, match="minimum"):
        acc.order("SELL", "BTCUSDT", cheap, qty=held / 2)
    assert acc.order("SELL", "BTCUSDT", cheap, qty=held)["status"] == "FILLED" and acc.state({})["positions"] == []


# ------------------------------------------------------------------ waiting orders
def test_waiting_orders_reserve_cash_so_it_is_never_spent_twice(acc):
    acc.order("BUY", "BTCUSDT", BOOK, qty=60.0, kind="LIMIT", price=90.0)            # 5,400 of 10,000
    with pytest.raises(Refused, match="cash"):
        acc.order("BUY", "ETHUSDT", BOOK, qty=60.0, kind="LIMIT", price=90.0)
    assert acc.state({})["free"] == pytest.approx(10_000 - 5_400 * (1 + FEE))


def test_coins_behind_a_stop_cannot_be_sold_again_until_it_is_cancelled(acc):
    acc.order("BUY", "BTCUSDT", BOOK, qty=1.0)
    stop = acc.order("SELL", "BTCUSDT", BOOK, qty=1.0, kind="STOP", price=95.0)
    with pytest.raises(Refused, match="hold"):
        acc.order("SELL", "BTCUSDT", BOOK, qty=1.0)
    acc.cancel(stop["id"])
    assert acc.order("SELL", "BTCUSDT", BOOK, qty=1.0)["status"] == "FILLED"


def test_a_stop_above_the_price_is_refused(acc):
    acc.order("BUY", "BTCUSDT", BOOK, qty=1.0)
    with pytest.raises(Refused, match="below"):
        acc.order("SELL", "BTCUSDT", BOOK, qty=1.0, kind="STOP", price=99.5)


def test_a_limit_order_the_market_already_meets_fills_at_once_and_never_above_its_price(acc):
    done = acc.order("BUY", "BTCUSDT", BOOK, qty=0.5, kind="LIMIT", price=100.5)
    assert done["status"] == "FILLED" and done["price"] == 100.0
    waits = acc.order("BUY", "BTCUSDT", BOOK, qty=1.5, kind="LIMIT", price=100.5)      # only 1.0 is for sale up to 100.5
    assert waits["status"] == "WAITING"


def test_a_limit_order_only_fills_from_candles_that_began_after_it(acc):
    acc.order("BUY", "BTCUSDT", BOOK, qty=1.0, kind="LIMIT", price=95.0)
    assert acc.candles("BTCUSDT", [candle(1_000, 99, 99, 90, 96)]) == []             # its low may be from before
    assert acc.candles("BTCUSDT", [candle(1_001, 96, 97, 95.5, 96)]) == []           # never got there
    fill, = acc.candles("BTCUSDT", [candle(1_002, 96, 97, 94, 96)])
    assert fill["price"] == 95.0 and acc.state({})["orders"] == []


def test_a_gap_fills_at_the_opening_price(acc):
    acc.order("BUY", "BTCUSDT", BOOK, qty=1.0, kind="LIMIT", price=95.0)
    assert acc.candles("BTCUSDT", [candle(1_001, 92, 93, 91, 92)])[0]["price"] == 92.0        # better than asked
    acc.order("SELL", "BTCUSDT", BOOK, qty=1.0, kind="STOP", price=90.0)
    sold, = acc.candles("BTCUSDT", [candle(1_001, 80, 81, 79, 80)])                           # worse than asked
    assert sold["price"] == pytest.approx(80.0 * (1 - STOP_SLIPPAGE))


def test_a_candle_is_never_used_twice_and_other_coins_are_left_alone(acc):
    acc.order("BUY", "BTCUSDT", BOOK, qty=1.0, kind="LIMIT", price=95.0)
    row = candle(1_001, 96, 97, 94, 96)
    assert acc.candles("ETHUSDT", [row]) == []
    assert len(acc.candles("BTCUSDT", [row, row])) == 1 and acc.candles("BTCUSDT", [row]) == []


# ------------------------------------------------------------------ profit, records
def test_profit_counts_both_fees(acc):
    acc.order("BUY", "BTCUSDT", BOOK, qty=1.0)
    p, = acc.state({"BTCUSDT": 110.0})["positions"]
    assert p["avg"] == pytest.approx(100 * (1 + FEE)) and p["pnl"] == pytest.approx(110 - 100 * (1 + FEE))
    acc.order("SELL", "BTCUSDT", {"bids": [(110.0, 5.0)], "asks": []}, qty=1.0)
    s = acc.state({})
    assert s["realised"] == pytest.approx(110 * (1 - FEE) - 100 * (1 + FEE)) and s["positions"] == []
    assert s["cash"] == pytest.approx(10_000 + s["realised"])


def test_a_coin_without_a_price_is_said_so_and_not_counted_as_zero(acc):
    acc.order("BUY", "BTCUSDT", BOOK, qty=1.0)
    s = acc.state({})
    assert s["positions"][0]["pnl"] is None and s["equity"] is None


def test_closing_the_app_keeps_everything(tmp_path):
    a = Account(tmp_path / "a.db", now=Clock(), start=5_000.0)
    a.order("BUY", "BTCUSDT", BOOK, qty=1.0)
    a.order("SELL", "BTCUSDT", BOOK, qty=1.0, kind="STOP", price=95.0)
    before = a.state({"BTCUSDT": 100.0})
    a.close()
    b = Account(tmp_path / "a.db", now=Clock(), start=777.0)                  # the start amount is only for a new account
    assert b.state({"BTCUSDT": 100.0}) == before
    assert len(b.candles("BTCUSDT", [candle(1_005, 96, 96, 94, 95)])) == 1    # the stop still works


def test_reset_starts_again_and_keeps_the_old_trades(acc):
    acc.order("BUY", "BTCUSDT", BOOK, qty=1.0)
    acc.order("SELL", "BTCUSDT", BOOK, qty=1.0, kind="STOP", price=95.0)
    acc.reset(400.0)
    s = acc.state({})
    assert (s["cash"], s["free"], s["realised"], s["positions"], s["orders"]) == (400.0, 400.0, 0.0, [], [])
    assert acc.history() == [] and len(acc.history(all_accounts=True)) == 1
    with pytest.raises(Refused, match="amount"):
        acc.reset(0)


def test_the_books_always_balance(tmp_path):
    rnd, clock = random.Random(11), Clock()
    a, filled = Account(tmp_path / "r.db", now=clock, start=1_000.0), 0
    for _ in range(1_500):
        clock.ms += MIN
        sym, px = rnd.choice(["AUSDT", "BUSDT"]), rnd.uniform(50, 150)
        book = {"bids": [(px * 0.999, 3.0), (px * 0.99, 9.0)], "asks": [(px * 1.001, 3.0), (px * 1.01, 9.0)]}
        side, kind = rnd.choice(["BUY", "SELL"]), rnd.choice(["MARKET", "MARKET", "LIMIT", "STOP"])
        try:
            filled += a.order(side, sym, book, qty=rnd.uniform(0.01, 8), kind=kind,
                              price=None if kind == "MARKET" else px * rnd.uniform(0.9, 1.1))["status"] == "FILLED"
        except Refused:
            pass
        clock.ms += MIN
        filled += len(a.candles(sym, [candle(clock.ms // MIN, px, px * 1.05, px * 0.95, px)]))
        s = a.state({"AUSDT": 100.0, "BUSDT": 100.0})
        assert s["cash"] >= -1e-6 and s["free"] >= -1e-6 and all(p["qty"] > 0 for p in s["positions"])
        assert s["equity"] == pytest.approx(1_000 + s["realised"] + sum(p["pnl"] for p in s["positions"]), abs=1e-5)
        if s["orders"] and rnd.random() < 0.3:
            a.cancel(rnd.choice(s["orders"])["id"])
    assert filled > 200


# ------------------------------------------------------------------ separate from ZILLERS
def _imports(path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and not node.level:
            yield node.module.split(".")[0]


def test_it_shares_no_code_with_zillers_and_the_engine_needs_no_packages():
    files = list(APP.rglob("*.py"))
    assert files
    for f in files:
        used = set(_imports(f))
        assert not used & {"cryptoscope", "desktop_app"}, f
        if "engine" in f.parts:
            assert used <= set(sys.stdlib_module_names) | {"terminal_app"}, f


def test_the_engine_cannot_sign_an_order():
    for f in (APP / "engine").rglob("*.py"):
        text = f.read_text(encoding="utf-8").lower()
        assert not [w for w in ("hmac", "x-mbx-apikey", "signature", "api_key", "api_secret", "credentials") if w in text], f
