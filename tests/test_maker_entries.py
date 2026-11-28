"""Feature 1: limit (maker) paper entries and the BNB fee discount."""
import asyncio

import pytest

from cryptoscope.execution import fill_model as fm
from cryptoscope.execution import paper_capital as pc


def test_maker_fill_rule_and_wait():
    assert fm.maker_filled(100.0, (99.99, 100.01)) is True         # the bid traded below our limit
    assert fm.maker_filled(100.0, (100.0, 100.01)) is False        # only touching our price: back of the queue
    assert fm.maker_filled(100.0, None) is False
    t = {"now": 0.0}
    quotes = iter([(100.0, 100.1), (100.0, 100.1), (99.9, 100.0)])
    assert fm.wait_for_maker(lambda: next(quotes), 100.0, 10, sleep=lambda s: t.update(now=t["now"] + s), clock=lambda: t["now"])
    t["now"] = 0.0
    assert not fm.wait_for_maker(lambda: (100.2, 100.3), 100.0, 10, sleep=lambda s: t.update(now=t["now"] + s), clock=lambda: t["now"])


def test_costs_from_account_and_environment(tmp_path, monkeypatch):
    f = tmp_path / "cap.json"
    pc.set_inr(6000, 92.75, f)
    pc.set_options(f, bnb_fee_discount=True, entry_mode="maker", maker_wait_s=30)
    monkeypatch.delenv("ZILLERS_BNB_FEES", raising=False)          # conftest pins taker for other tests
    monkeypatch.delenv("ZILLERS_ENTRY_MODE", raising=False)
    monkeypatch.setattr(pc, "FILE", f)
    c = fm.trading_costs()
    assert c == {"fee": 0.00075, "bnb_fee_discount": True, "entry_mode": "maker", "maker_wait_s": 30.0}
    monkeypatch.setenv("ZILLERS_BNB_FEES", "0")
    monkeypatch.setenv("ZILLERS_ENTRY_MODE", "taker")
    assert fm.trading_costs()["fee"] == 0.001 and fm.trading_costs()["entry_mode"] == "taker"
    with pytest.raises(ValueError):
        pc.set_options(f, entry_mode="iceberg")
    assert pc.set_inr(7000, 92.75, f)["entry_mode"] == "maker"            # kept when the capital changes


class _NotHalted:
    def snapshot(self):
        return {"halted": False}

    def halt(self, *a):
        raise AssertionError("must not halt")


def _run(tmp_path, quotes, wait=0.2):
    from cryptoscope.orchestrator.bots.execution_bot import ExecutionBot
    from cryptoscope.orchestrator.event_bus import EventBus
    from cryptoscope.orchestrator.events import RiskDecision, TradeIntent
    bot = ExecutionBot(EventBus(), mode="PAPER", db_path=str(tmp_path / "ex.db"), fill_realism=True)
    bot.halt_state = _NotHalted()
    bot.fill_cfg.update(entry_mode="maker", maker_wait_s=wait, fee=0.00075)
    it_q = iter(quotes)
    last = {"q": quotes[-1]}

    def quote(_s):
        try:
            last["q"] = next(it_q)
        except StopIteration:
            pass
        return last["q"]
    bot.book = fm.BookSource(fetch=quote, ttl=0)
    out = []

    async def emit(ev):
        out.append(ev)
    bot.emit = emit
    it = TradeIntent(symbol="XRPUSDT", direction="BUY", entry_price=1.0, stop_loss=0.99, take_profit=1.02, horizon_bars=16)
    bot.cached_intents[it.intent_id] = it

    async def go():
        await bot._execute_approved_trade(RiskDecision(intent_id=it.intent_id, symbol="XRPUSDT", decision="APPROVED",
                                                       approved_quantity=100, position_size_usd=100))
        for _ in range(60):
            await asyncio.sleep(0.02)
            if "XRPUSDT" in bot.active_positions or not bot._maker_pending:
                break
        await asyncio.sleep(0.05)
    asyncio.run(go())
    return bot, out


def test_paper_maker_entry_fills_at_the_bid(tmp_path):
    from cryptoscope.orchestrator.events import Fill
    bot, out = _run(tmp_path, [(0.999, 1.001), (0.999, 1.001), (0.998, 0.999)])
    pos = bot.active_positions["XRPUSDT"]
    assert pos["entry_price"] == pytest.approx(0.999)                       # the bid, not the 1.001 ask
    fill = next(e for e in out if isinstance(e, Fill))
    assert fill.fee == pytest.approx(100 * 0.999 * 0.00075)                 # BNB-discounted fee


def test_paper_maker_entry_skips_when_never_filled(tmp_path):
    bot, _ = _run(tmp_path / "b", [(0.999, 1.001)], wait=0.1)
    assert "XRPUSDT" not in bot.active_positions and bot.maker_unfilled == 1
