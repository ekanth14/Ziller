"""Paper carry trades: two perpetual legs, simulated from live books. No exchange order is ever sent."""
import inspect

import pytest

from cryptoscope.derivatives import carry as C
from cryptoscope.derivatives import venues as V

T0 = 1_800_000_000.0


class Market:
    """Two venues whose prices, funding and settlements the test controls."""
    def __init__(self):
        self.now, self.price, self.paid = T0, {"binance": 100.0, "bybit": 100.0}, {"binance": [], "bybit": []}
        self.rate = {"binance": 0.0, "bybit": 0.0008}

    def rows(self, base):
        return [V.row(v, base + "USDT", base, self.rate[v], 8, self.price[v], (self.now + 3600) * 1000, 5e7, 5e7)
                for v in ("binance", "bybit")]

    def book(self, row):
        p = self.price[row["venue"]]
        return {"bids": [(p * 0.9999, 1e6)], "asks": [(p * 1.0001, 1e6)]}

    def settled(self, row, since):
        return [x for x in self.paid[row["venue"]] if x[0] > since]


@pytest.fixture
def market():
    return Market()


@pytest.fixture
def carry(tmp_path, market):
    sent = []
    book = C.CarryBook(tmp_path / "carry.db", rows=market.rows, book=market.book, settled=market.settled,
                       clock=lambda: market.now, notify=sent.append)
    book.sent = sent
    return book


def test_open_is_delta_neutral_and_starts_at_minus_the_costs(carry, market):
    t = carry.open("ABC", 1000, 2, "admin")
    assert t["long_venue"] == "binance" and t["short_venue"] == "bybit" and t["status"] == "OPEN"
    assert t["long_entry"] == pytest.approx(100.01) and t["short_entry"] == pytest.approx(99.99)
    assert t["fees"] == pytest.approx(1000 * (0.0005 + 0.00055), rel=1e-3)
    assert t["net"] == pytest.approx(-t["fees"] - 0.2, abs=0.01)       # half a spread paid on each leg
    market.price = {"binance": 120.0, "bybit": 120.0}                   # +20% in price moves the total by nothing
    assert carry.list()[0]["price_pnl"] == pytest.approx(t["price_pnl"], abs=0.01)


def test_funding_is_booked_once_per_settlement_with_the_right_sign(carry, market):
    carry.open("ABC", 1000, 2, "admin")
    market.now = T0 + 8 * 3600
    market.paid = {"binance": [(T0 + 7200, 0.0001)], "bybit": [(T0 + 7200, 0.0008)]}
    carry.tick()
    carry.tick()
    t = carry.list()[0]
    assert t["funding"] == pytest.approx(1000 * (0.0008 - 0.0001), rel=1e-3) and t["settlements"] == 2


def test_one_leg_is_liquidated_while_the_other_is_in_profit(carry, market):
    carry.open("ABC", 1000, 5, "admin")
    market.now += 60
    market.price = {"binance": 118.0, "bybit": 118.0}
    carry.tick()
    assert carry.list()[0]["status"] == "OPEN" and "liquidation" in carry.sent[-1]
    market.price = {"binance": 125.0, "bybit": 125.0}
    carry.tick()
    t = carry.list()[0]
    assert t["status"] == "LIQUIDATED" and "short leg on bybit" in t["note"]
    assert t["price_pnl"] == pytest.approx(249.9 - 200, abs=0.5)        # long gain at 125, short lost its $200 margin


def test_close_keeps_the_result(carry, market):
    t = carry.open("ABC", 1000, 2, "admin")
    market.now += 60
    done = carry.close(t["id"])
    assert done["status"] == "CLOSED" and done["fees"] == pytest.approx(2 * t["fees"], rel=1e-3)
    market.price = {"binance": 50.0, "bybit": 60.0}
    carry.tick()
    assert carry.list()[0]["net"] == pytest.approx(done["net"])
    with pytest.raises(ValueError):
        carry.close(t["id"])


def test_refuses_when_halted_when_too_big_or_when_there_is_no_spread(tmp_path, market):
    halted = C.CarryBook(tmp_path / "h.db", rows=market.rows, book=market.book, settled=market.settled,
                         clock=lambda: market.now, gate=lambda: False)
    with pytest.raises(ValueError, match="halt"):
        halted.open("ABC", 1000, 2, "admin")
    ok = C.CarryBook(tmp_path / "o.db", rows=market.rows, book=lambda r: {"bids": [(100, 1)], "asks": [(100, 1)]},
                     settled=market.settled, clock=lambda: market.now)
    with pytest.raises(ValueError, match="order book"):
        ok.open("ABC", 1000, 2, "admin")
    market.rate["bybit"] = 0.0
    with pytest.raises(ValueError, match="no funding spread"):
        ok.open("ABC", 1000, 2, "admin")


def test_the_module_cannot_reach_an_exchange_account():
    src = inspect.getsource(C) + inspect.getsource(V)
    for word in ("API_KEY", "API_SECRET", "signature", "X-MBX", "binance_testnet", "/order?", "order/create"):
        assert word not in src
