"""The results on the phone: the P&L page of the PC in a few numbers, with Paper and Testnet apart."""
import asyncio
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import pytest

from cryptoscope.desk.live_view import PriceCache
from cryptoscope.desk.phone_books import PhoneBooks
from cryptoscope.desk.pnl import build_daily, build_pnl, build_short
from cryptoscope.fx.rate_service import FxRateService
from cryptoscope.market_data.live_prices import LivePrices
from cryptoscope.orchestrator.bots.execution_bot import ExecutionBot
from cryptoscope.orchestrator.bots.journal_bot import JournalBot
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import PositionClosed, RiskDecision, TradeIntent
from cryptoscope.tests.exchange_fixtures import with_fees
from tests.test_live_prices import Binance
from tests.test_testnet_price_gap import make_bot, quote

DAY, TODAY = 86400, 20_800                                  # a day in India, counted from 1 January 1970
MIDNIGHT = TODAY * DAY - 19800
NOON = MIDNIGHT + DAY / 2


class Books:
    """The two databases of the fleet, made by its own bots."""

    def __init__(self, folder):
        self.folder, self.n = folder, 0
        JournalBot(EventBus(), db_path=str(folder / "trading_journal.db"))
        ExecutionBot(EventBus(), mode="PAPER", db_path=str(folder / "orchestrator_execution.db"))

    def _write(self, db, table, **row):
        with closing(sqlite3.connect(self.folder / db)) as c:
            c.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))
            c.commit()

    def trade(self, coin, pnl, closed, held=600, mode="PAPER"):
        self.n += 1
        stop = {"PAPER": f"paper_stop_{self.n}", "TESTNET": str(900 + self.n), "TESTNET without a stop": None}[mode]
        self._write("trading_journal.db", "fills", timestamp=closed - held, fill_id=f"f{self.n}", order_id=f"o{self.n}", symbol=coin,
                    side="BUY", fill_price=1.0, quantity=10, fee_usd=0, slippage_pct=0, stop_order_id=stop)
        self._write("trading_journal.db", "positions_closed", timestamp=closed, symbol=coin, side="BUY", entry_price=1.0, exit_price=1.0,
                    quantity=10, pnl_usd=pnl, pnl_pct=0, duration_seconds=held, exit_reason="TAKE_PROFIT")

    def hold(self, coin, quantity, entry, opened=NOON, mode="TESTNET"):
        self._write("orchestrator_execution.db", "positions", symbol=coin, side="BUY", quantity=quantity, entry_price=entry, stop_price=0.9,
                    target_price=1.1, created_at=opened, updated_at=opened, mode=mode)

    def short(self, prices=None, **kw):
        known = prices or {}
        return build_short(self.folder, lambda coins: {c: known[c] for c in coins if c in known}, **{"start_nav": 1000.0, "now": NOON, **kw})


@pytest.fixture
def books(tmp_path):
    return Books(tmp_path)


def test_the_phone_and_the_pnl_page_never_disagree(books):
    since = NOON - 3 * DAY
    books.trade("SOLUSDT", 500.0, since + 60, held=3600)                            # opened before this account began
    books.trade("ADAUSDT", 5.25, NOON - 2 * DAY)
    books.trade("XRPUSDT", -2.5, NOON - 90, mode="TESTNET")
    books.trade("UNIUSDT", 1.0, NOON - 60, mode="TESTNET")
    books.trade("ADAUSDT", 0.0, NOON - 30)
    books.hold("ADAUSDT", 10, 1.0), books.hold("LTCUSDT", 2, 40.0), books.hold("SOLUSDT", 7, 100.0, opened=since - 60)
    prices = {"ADAUSDT": 1.1, "LTCUSDT": 39.0, "SOLUSDT": 200.0}
    short = books.short(prices, since=since)
    page = build_pnl(books.folder, [], price=prices.__getitem__, start_nav=1000.0, now=NOON, since=since)
    assert sum(c[0] for c in short["closed"].values()) == pytest.approx(page["totals"]["fleet_realized"])
    assert short["open"] == pytest.approx(page["totals"]["fleet_unrealized"]) == pytest.approx(-1.0)
    assert sum(c[1] for c in short["closed"].values()) == page["stats"]["trades"] == 4 and short["won"] == page["stats"]["wins"] == 2
    today = build_daily(books.folder, tz="IST", since=since, now=NOON)["days"][0]
    assert short["days"][-1] == [today["realized"], today["trades"]] == [-1.5, 3]
    assert short["start"] == 1000 and short["since"] == TODAY - 3


def test_paper_and_testnet_are_kept_apart(books):
    books.trade("ADAUSDT", 5.0, NOON - DAY)
    books.trade("ADAUSDT", -1.0, NOON - 60, mode="TESTNET")                         # the same coin, later in the other mode
    books.trade("XRPUSDT", 2.0, NOON - 30)
    books.trade("STRKUSDT", 0.5, NOON - 20, mode="TESTNET without a stop")          # Binance refused its stop, 22 Dec
    assert books.short()["closed"] == {"PAPER": [7.0, 2, 2.0, 1], "TESTNET": [-0.5, 2, -0.5, 2]}


def _idea(**kw):
    return TradeIntent(**{**dict(symbol="BTCUSDT", direction="BUY", entry_price=100.0, stop_loss=99.0, take_profit=101.0), **kw})


async def _buy_and_sell(bot, idea, folder):
    """A buy by the real order bot and the event of its sale, both written by the real journal bot."""
    journal = JournalBot(bot.bus, db_path=str(folder / "trading_journal.db"))
    await journal.start()
    bot.cached_intents[idea.intent_id] = idea
    await bot._execute_approved_trade(RiskDecision(intent_id=idea.intent_id, symbol=idea.symbol, decision="APPROVED", approved_quantity=0.01))
    held = bot.active_positions[idea.symbol]
    await bot.emit(PositionClosed(symbol=idea.symbol, side="BUY", entry_price=held["entry_price"], exit_price=101.0, quantity=0.01, pnl_usd=0.01,
                                  duration_seconds=round(time.time() - held["created_at"], 2), exit_reason="TAKE_PROFIT"))
    await journal.stop()


def test_what_the_bots_really_write_counts_for_the_right_mode(tmp_path):
    (tmp_path / "paper").mkdir(), (tmp_path / "testnet").mkdir()
    paper = ExecutionBot(EventBus(), mode="PAPER", db_path=str(tmp_path / "paper" / "orchestrator_execution.db"))
    paper.live_prices = LivePrices(fetch=Binance(BTCUSDT=100.0))
    testnet = make_bot(tmp_path / "testnet", quote(100.2, bid=100.1, ask=100.3))
    order = dict(status="FILLED", executedQty="0.01")
    testnet.binance_client.create_order.side_effect = [with_fees({**order, "cummulativeQuoteQty": "1.003", "orderId": 10}),
                                                       dict(status="NEW", orderId=11, executedQty="0")]
    for bot, mode in ((paper, "PAPER"), (testnet, "TESTNET")):
        folder = bot.db_path.parent
        asyncio.run(_buy_and_sell(bot, _idea(), folder))
        with closing(sqlite3.connect(folder / "trading_journal.db")) as c:
            assert c.execute("SELECT count(*) FROM fills WHERE side = 'BUY'").fetchone() == (1,)
        assert build_short(folder, lambda coins: {}, 1000.0)["closed"] == {mode: [0.01, 1, 0.01, 1]}


def test_days_follow_the_calendar_in_india(books):
    for coin, pnl, closed in (("ADAUSDT", 1.0, MIDNIGHT - 1), ("XRPUSDT", 2.0, MIDNIGHT + 1), ("UNIUSDT", 4.0, MIDNIGHT - 6 * DAY),
                              ("LTCUSDT", 8.0, MIDNIGHT - 6 * DAY - 1)):            # the last one is eight days ago
        books.trade(coin, pnl, closed)
    for now in (MIDNIGHT + 60, NOON, MIDNIGHT + DAY - 1):                            # just after midnight it is still yesterday in UTC
        short = books.short(now=now)
        assert short["day"] == TODAY and short["days"] == [[4.0, 1], [0, 0], [0, 0], [0, 0], [0, 0], [1.0, 1], [2.0, 1]]
        assert short["closed"]["PAPER"] == [15.0, 4, 2.0, 1] and short["since"] is None


def test_a_missing_price_is_unknown_not_zero(books):
    books.hold("ADAUSDT", 10, 1.0), books.hold("XRPUSDT", 10, 1.0)
    assert books.short({"ADAUSDT": 1.1})["open"] is None
    assert books.short({"ADAUSDT": 1.1, "XRPUSDT": 0.8})["open"] == pytest.approx(-1.0)


def test_before_the_first_trade_everything_is_zero(tmp_path):
    short = build_short(tmp_path, lambda coins: {}, 500.0, now=NOON)
    assert short["closed"] == {} and short["won"] == 0 and short["open"] == 0 and short["days"] == [[0, 0]] * 7


def test_books_that_cannot_be_read_are_not_empty_books(books):
    (books.folder / "trading_journal.db").write_bytes(b"this is no database " * 400)
    with pytest.raises(sqlite3.Error):
        books.short()


def test_open_trades_that_cannot_be_read_are_unknown_not_zero(books):
    """"No trades are open" would be a reason to stop ZILLERS without a second thought."""
    (books.folder / "orchestrator_execution.db").write_bytes(b"this is no database " * 400)
    fx = FxRateService()
    fx._fetch_locked = lambda now: False
    state = PhoneBooks.of_account(books.folder, PriceCache(), fx).state()
    assert state["open"] is None and state["open_n"] is None and state["pnl"] is None


def test_rupees_when_the_rate_is_known_else_dollars(books):
    books.trade("ADAUSDT", 5.0, NOON - 60)
    books.hold("XRPUSDT", 10, 1.0)
    in_rupees = books.short({"XRPUSDT": 1.1}, rate=90.0)
    assert in_rupees["cur"] == "INR" and in_rupees["start"] == 90_000 and in_rupees["open"] == pytest.approx(90.0)
    assert in_rupees["closed"] == {"PAPER": [450.0, 1, 450.0, 1]} and in_rupees["days"][-1] == [450.0, 1]
    in_dollars = books.short({"XRPUSDT": 1.1})
    assert in_dollars["cur"] == "USD" and in_dollars["closed"] == {"PAPER": [5.0, 1, 5.0, 1]}


def test_the_app_understands_exactly_this(books):
    """phone_app reads this file too: what one side writes, the other must be able to read."""
    shared = json.loads((Path(__file__).resolve().parents[1] / "phone_app/app/src/test/resources/vectors.json").read_text(encoding="utf-8"))
    books.trade("XRPUSDT", -1.8, NOON - DAY), books.trade("UNIUSDT", 0.08, NOON - DAY, mode="TESTNET")
    books.trade("ADAUSDT", 15.19, NOON - 90), books.trade("LTCUSDT", 22.17, NOON - 60)
    books.trade("UNIUSDT", 0.63, NOON - 40, mode="TESTNET"), books.trade("SOLUSDT", -0.02, NOON - 30, mode="TESTNET")
    books.hold("DOGEUSDT", 100, 0.10)
    assert books.short({"DOGEUSDT": 0.0991}, since=NOON - 3 * DAY, rate=90.0, start_nav=10_000.0) == shared["pnl"]


def test_the_dashboard_and_the_phone_link_read_the_same_account(books):
    """While ZILLERS is closed the phone link reads the files itself, with the code of the dashboard."""
    now = time.time()
    (books.folder / "paper_capital.json").write_text(json.dumps({"usdt": 40.0, "set_at": now - 3600, "usd_inr": 88.0}), encoding="utf-8")
    books.trade("XRPUSDT", 5.0, now - 3000, held=1200)                              # opened before this account began
    books.trade("ADAUSDT", 2.0, now - 60)
    books.hold("ADAUSDT", 10, 1.0, opened=now - 50, mode="PAPER")
    fx, prices = FxRateService(), PriceCache(fetch=lambda path: [{"symbol": "ADAUSDT", "price": "1.1"}])
    fx.rates, fx.last_fetch = {"INR": 90.0}, now
    got = PhoneBooks.of_account(books.folder, prices, fx).state()
    assert got["pnl"] == books.short({"ADAUSDT": 1.1}, since=now - 3600, rate=90.0, start_nav=40.0, now=now)
    assert got["pnl"]["closed"] == {"PAPER": [180.0, 1, 180.0, 1]} and got["pnl"]["open"] == 90.0
    assert [row[:2] for row in got["open"]] == [["ADA", "PAPER"]] and got["open_n"] == 1
    assert got["open"][0][2] == pytest.approx(10, abs=0.5)                          # in %, after fees


def test_without_a_rate_from_the_network_the_one_of_the_account_counts(books):
    (books.folder / "paper_capital.json").write_text(json.dumps({"usdt": 40.0, "usd_inr": 88.0}), encoding="utf-8")
    fx = FxRateService()
    fx._fetch_locked = lambda now: False
    pnl = PhoneBooks.of_account(books.folder, PriceCache(), fx).state()["pnl"]
    assert pnl["cur"] == "INR" and pnl["start"] == 3520.0
