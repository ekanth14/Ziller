"""The three gaps that the proofs about RiskBot found (rattle/risk_gate/src/RiskBot.antt), closed.

A. the final decision did not ask the daily-loss breaker;  B. the edge multiplier could pass a strategy's budget;
C. approved orders that had not filled yet were not counted, so two trades could take one free place.
"""
import asyncio
import time

import pytest

from cryptoscope.execution import fill_model as fm
from cryptoscope.orchestrator.bots.execution_bot import ExecutionBot
from cryptoscope.orchestrator.bots.risk_bot import RiskBot
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import DebateResult, Fill, PositionClosed, RiskDecision, TradeIntent


class _NotHalted:
    def snapshot(self):
        return {"halted": False}

    def halt(self, *a):
        raise AssertionError("must not halt")


def _bot(**kw):
    bot = RiskBot(EventBus(), initial_nav=kw.pop("nav", 10000.0), **kw)
    bot.halt_state, bot.sent = _NotHalted(), []

    async def emit(event):
        bot.sent.append(event)
    bot.emit = emit
    return bot


def _intent(symbol="ADAUSDT", strategy="s", stop=97.0):
    return TradeIntent(strategy_id=strategy, symbol=symbol, direction="BUY", entry_price=100.0, stop_loss=stop,
                       take_profit=106.0, metadata={})


async def _ask(bot, intent):
    bot.cached_intents[intent.intent_id] = intent
    await bot._evaluate_risk(DebateResult(intent_id=intent.intent_id, symbol=intent.symbol, verdict="APPROVE",
                                          conviction_score=9.0))
    return next(d for d in bot.sent if isinstance(d, RiskDecision) and d.intent_id == intent.intent_id)


def _decide(bot, intent):
    return asyncio.run(_ask(bot, intent))


def _resting(bot):
    """Every approved order rests in the book until its intent is taken out of the returned set."""
    resting, emit = set(), bot.emit

    async def rest(event):
        if isinstance(event, RiskDecision) and event.decision == "APPROVED":
            resting.add(event.intent_id)
        await emit(event)
    bot.emit, bot.entry_working = rest, resting.__contains__
    return resting


def _starts(decision, code):
    return decision.decision == "VETOED" and any(r.startswith(code) for r in decision.veto_reasons)


# ------------------------------------------------------------------ A. the daily-loss breaker
def test_the_final_decision_asks_the_daily_loss_breaker():
    bot = _bot()
    bot._handle_position_closed(PositionClosed(symbol="XRPUSDT", pnl_usd=-300.0))          # 3 % of 10,000: it trips
    bot._handle_position_closed(PositionClosed(symbol="DOTUSDT", pnl_usd=200.0))           # and the day recovers
    assert bot.daily_loss_circuit_breaker and bot.daily_realized_pnl == -100.0
    assert _starts(_decide(bot, _intent()), "DAILY_LOSS_LIMIT")
    bot._day = "2000-01-01"
    assert _decide(bot, _intent()).decision == "APPROVED"                                  # a new day clears it


def test_an_unknown_daily_result_blocks():
    bot = _bot()
    bot.daily_realized_pnl = float("nan")
    assert _starts(_decide(bot, _intent()), "DAILY_LOSS_LIMIT")


# ------------------------------------------------------------------ B. the strategy's budget
class _Controllers:
    def __init__(self, edge, budget):
        self.edge, self.budget, self.seen = edge, budget, None

    def get(self, strategy):
        return {"size_mult": self.edge}

    def check(self, strategy, symbol, usd, nav, by_strategy):
        self.seen = by_strategy
        room = self.budget - sum(by_strategy.get(strategy, {}).values())
        return ("CONTROLLER_BUDGET: used", 0.0) if room <= 0 else (None, min(usd, room))


@pytest.mark.parametrize("edge,budget,expected", [(2.0, 300.0, 300.0), (2.0, 5000.0, 1000.0), (1.0, 300.0, 300.0)])
def test_a_proven_edge_never_passes_the_strategy_budget(edge, budget, expected):
    bot = _bot()
    bot.controllers = _Controllers(edge, budget)
    assert _decide(bot, _intent()).position_size_usd == pytest.approx(expected, abs=0.01)


# ------------------------------------------------------------------ C. approved orders that have not filled yet
class _SlowLessons:
    def check(self, intent, debate):
        time.sleep(0.05)
        return {"veto": False, "size_mult": 1.0, "matched": []}


@pytest.mark.parametrize("lessons", [None, _SlowLessons()])
@pytest.mark.parametrize("limits,code", [(dict(max_open_positions=1), "MAX_POSITIONS"),
                                         (dict(max_open_positions=9, max_entries_per_day=1), "MAX_DAILY_TRADES")])
def test_two_trades_decided_at_once_cannot_take_one_place(limits, code, lessons):
    bot = _bot(**limits)
    bot.lessons = lessons
    _resting(bot)

    async def both():
        return await asyncio.gather(_ask(bot, _intent("ADAUSDT")), _ask(bot, _intent("XRPUSDT")))
    got = asyncio.run(both())
    assert sorted(d.decision for d in got) == ["APPROVED", "VETOED"]
    assert _starts(next(d for d in got if d.decision == "VETOED"), code)


def test_an_order_that_is_being_sent_keeps_its_place():
    """On TESTNET, ExecutionBot asks for prices and waits for the exchange while RiskBot can decide the next trade."""
    async def go():
        bot, answer = _bot(max_open_positions=1), asyncio.Event()
        note = bot.emit

        async def slow(event):
            await note(event)
            if isinstance(event, RiskDecision) and event.decision == "APPROVED":
                await answer.wait()
        bot.emit = slow
        first = asyncio.create_task(_ask(bot, _intent("ADAUSDT")))
        await asyncio.sleep(0)
        second = await asyncio.wait_for(_ask(bot, _intent("XRPUSDT")), 2)       # an approved one would wait too
        assert _starts(second, "MAX_POSITIONS")
        answer.set()
        assert (await first).decision == "APPROVED" and not bot.pending
    asyncio.run(go())


def test_a_resting_order_counts_like_a_position():
    bot = _bot(max_open_positions=9)
    bot.controllers = _Controllers(1.0, 700.0)
    _resting(bot)
    assert _decide(bot, _intent("ADAUSDT")).position_size_usd == pytest.approx(500.0)
    again = _intent("ADAUSDT")
    assert _starts(_decide(bot, again), "ALREADY_IN_POSITION")
    ok, why = bot.check_pre_trade_risk(again)                                # and before the AI debate
    assert not ok and any(r.startswith("ALREADY_IN_POSITION") for r in why)
    assert _decide(bot, _intent("XRPUSDT")).position_size_usd == pytest.approx(200.0)      # 700 - 500 resting
    assert bot.controllers.seen == {"s": {"ADAUSDT": pytest.approx(500.0)}}


def test_a_resting_order_uses_up_the_open_risk():
    bot = _bot(max_open_positions=9)
    bot.max_open_risk_pct = 0.002                                            # $20; $500 at a 3 % stop risks $15
    _resting(bot)
    _decide(bot, _intent("ADAUSDT"))
    d = _decide(bot, _intent("XRPUSDT"))
    assert d.decision == "APPROVED" and d.risk_usd == pytest.approx(5.0, abs=0.01)


def test_the_fund_profile_is_told_about_resting_orders():
    class Fund:
        counts = []

        def check(self, nav, symbol, entry, target, usd, positions, *rest):
            self.counts.append(positions)
            return None, usd, []
    bot = _bot(max_open_positions=9)
    bot.fund_gate = Fund()
    _resting(bot)
    _decide(bot, _intent("ADAUSDT"))
    _decide(bot, _intent("XRPUSDT"))
    assert Fund.counts == [0, 1]


def test_correlated_coins_are_refused_while_the_first_order_rests():
    bot = _bot(max_open_positions=9)
    _resting(bot)
    _decide(bot, _intent("BTCUSDT"))
    assert _starts(_decide(bot, _intent("ETHUSDT")), "CORRELATION_CAP")


def test_the_check_before_the_debate_counts_resting_orders():
    bot = _bot(max_open_positions=1)
    _resting(bot)
    _decide(bot, _intent("ADAUSDT"))
    ok, why = bot.check_pre_trade_risk(_intent("XRPUSDT"))
    assert not ok and any(r.startswith("MAX_OPEN_POSITIONS") for r in why)
    bot = _bot(max_open_positions=9, max_entries_per_day=1)
    _resting(bot)
    _decide(bot, _intent("ADAUSDT"))
    ok, why = bot.check_pre_trade_risk(_intent("XRPUSDT"))
    assert not ok and any(r.startswith("MAX_DAILY_TRADES") for r in why)


def test_the_place_is_free_again_when_the_order_ends_without_a_fill():
    bot = _bot(max_open_positions=1)
    resting = _resting(bot)
    _decide(bot, _intent("ADAUSDT"))
    assert _starts(_decide(bot, _intent("XRPUSDT")), "MAX_POSITIONS")
    resting.clear()                                                          # it was never filled
    assert _decide(bot, _intent("DOTUSDT")).decision == "APPROVED" and bot.daily_entries == 0


def test_a_filled_order_is_counted_once():
    bot = _bot(max_open_positions=2)
    resting = _resting(bot)
    first = _decide(bot, _intent("ADAUSDT", stop=95.0))
    bot._handle_fill(Fill(symbol="ADAUSDT", side="BUY", quantity=first.approved_quantity, executed_price=100.0))
    assert not bot.pending and bot.daily_entries == 1 and bot.open_positions["ADAUSDT"]["stop"] == 95.0
    resting.clear()
    assert _decide(bot, _intent("XRPUSDT")).decision == "APPROVED"


def test_an_order_that_nobody_works_on_frees_its_place_at_once():
    """Taker entries, refusals by ExecutionBot and an emergency halt: the order is over when the approval call returns."""
    bot = _bot(max_open_positions=1)
    assert _decide(bot, _intent("ADAUSDT")).decision == "APPROVED" and not bot.pending

    async def broken(event):
        raise RuntimeError("bus down")
    bot.emit = broken
    with pytest.raises(RuntimeError):
        asyncio.run(_ask(bot, _intent("XRPUSDT")))
    assert not bot.pending


# ------------------------------------------------------------------ with the real ExecutionBot and event bus
def _fleet(tmp_path, quote, wait):
    bus = EventBus()
    risk = RiskBot(bus, initial_nav=10000.0, max_open_positions=1)
    execution = ExecutionBot(bus, mode="PAPER", db_path=str(tmp_path / "ex.db"), fill_realism=True)
    execution.fill_cfg.update(entry_mode="maker", maker_wait_s=wait, fee=0.00075)
    execution.book = fm.BookSource(fetch=quote, ttl=0)
    risk.entry_working = execution.entry_is_working
    seen = []

    async def note(event):
        seen.append(event)
    bus.subscribe(RiskDecision, note)
    for bot in (risk, execution):
        bot.halt_state, bot._running = _NotHalted(), True                    # events only, no background loops
    return bus, risk, execution, seen


async def _trade(bus, seen, symbol):
    it = _intent(symbol)
    await bus.publish(it)
    await bus.publish(DebateResult(intent_id=it.intent_id, symbol=symbol, verdict="APPROVE", conviction_score=9.0))
    return next(d for d in seen if d.intent_id == it.intent_id)


async def _until(done):
    for _ in range(150):
        if done():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("timed out")


def test_a_paper_maker_order_keeps_its_place_until_it_expires(tmp_path):
    async def go():
        bus, risk, execution, seen = _fleet(tmp_path, lambda s: (99.9, 100.1), wait=0.4)
        assert (await _trade(bus, seen, "ADAUSDT")).decision == "APPROVED"
        assert not execution.active_positions and list(risk.pending) == ["ADAUSDT"]
        assert _starts(await _trade(bus, seen, "XRPUSDT"), "MAX_POSITIONS")
        await _until(lambda: execution.maker_unfilled == 1 and not execution.working_entries)
        assert (await _trade(bus, seen, "DOTUSDT")).decision == "APPROVED"
        await _until(lambda: not execution.working_entries)
    asyncio.run(go())


def test_a_paper_maker_order_that_fills_becomes_the_position(tmp_path):
    book = {"q": (99.9, 100.1)}

    async def go():
        bus, risk, execution, seen = _fleet(tmp_path, lambda s: book["q"], wait=3)
        await _trade(bus, seen, "ADAUSDT")
        assert list(risk.pending) == ["ADAUSDT"]
        book["q"] = (99.8, 99.9)                                             # the market trades through the bid
        await _until(lambda: not execution.working_entries)
        assert list(execution.active_positions) == list(risk.open_positions) == ["ADAUSDT"] and not risk.pending
        assert risk.daily_entries == 1 and _starts(await _trade(bus, seen, "XRPUSDT"), "MAX_POSITIONS")
    asyncio.run(go())


def test_the_engine_connects_the_two():
    import inspect

    from cryptoscope.orchestrator import engine
    assert "self.risk_bot.entry_working = self.execution_bot.entry_is_working" in inspect.getsource(engine)
