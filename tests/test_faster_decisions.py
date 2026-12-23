"""An idea that a fixed rule refuses anyway must not wait for the AI, and nothing may stop the trading loop.

23 Dec 2026, measured on the TESTNET fleet: 12 of 16 AI debates (about 10 s each) were about ideas whose target could
not cover the fees, which RiskBot found out only afterwards. And the funding / delisting filters asked Binance from
inside the trading loop, which stood still for 2 to 3 s while stops and price checks waited.
"""
import asyncio
import random
import threading
import time

import pytest

from cryptoscope.execution import entry_watchdog
from cryptoscope.execution.fund_profile import FundGate
from cryptoscope.orchestrator.bots.debate_bot import DebateBot
from cryptoscope.orchestrator.bots.risk_bot import RiskBot
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import DebateResult, RiskDecision, TradeIntent

TRX = {"quote_volume": 5e7, "spread_bps": 3.5, "sigma": 0.02}


class _NotHalted:
    def snapshot(self):
        return {"halted": False}


def _bot(tmp_path, nav=65.0, coin=TRX, **kw):
    kw = {"max_order_pct": 0.17, "max_per_coin_pct": 0.17, **kw}
    bot = RiskBot(EventBus(), initial_nav=nav, **kw)
    bot.halt_state = _NotHalted()
    bot.fund_gate = FundGate(tmp_path / "market.json")
    bot.fund_gate.market = lambda: {"TRXUSDT": coin}
    return bot


def _intent(target_pct=0.005, stop_pct=0.0052, **meta):
    return TradeIntent(strategy_id="s", symbol="TRXUSDT", direction="BUY", entry_price=100.0,
                       stop_loss=100.0 * (1 - stop_pct), take_profit=100.0 * (1 + target_pct), horizon_bars=4, metadata=meta)


def _capture(bot):
    out = []

    async def emit(event):
        out.append(event)
    bot.emit = emit
    return out


def _decide(bot, intent, verdict="APPROVE"):
    out = _capture(bot)
    bot.cached_intents[intent.intent_id] = intent
    asyncio.run(bot._evaluate_risk(DebateResult(intent_id=intent.intent_id, symbol=intent.symbol, verdict=verdict,
                                                conviction_score=9.0 if verdict == "APPROVE" else 0.0)))
    return next(e for e in out if isinstance(e, RiskDecision))


def _debate(risk_bot):
    """(the bot, what it sent out, the ideas that reached the AI). The AI itself is never called."""
    bot, asked = DebateBot(EventBus(), risk_bot=risk_bot), []

    async def ask(pre):
        asked.append(pre.symbol)
    bot._deliberate_pre_approved = ask
    return bot, _capture(bot), asked


def _starts(reasons, *codes):
    return any(r.startswith(codes) for r in reasons)


# ------------------------------------------------------------------ the fee rule comes before the AI debate
def test_a_target_that_cannot_cover_the_fees_is_refused_before_the_debate(tmp_path):
    bot = _bot(tmp_path)
    ok, why = bot.check_pre_trade_risk(_intent(0.005))
    assert not ok and _starts(why, "FUND_COST")
    assert bot.check_pre_trade_risk(_intent(0.03)) == (True, [])


def test_the_ai_is_not_asked_about_it(tmp_path):
    debate, out, asked = _debate(_bot(tmp_path))
    asyncio.run(debate._deliberate_intent(_intent(0.005)))
    assert asked == [] and [type(e) for e in out] == [DebateResult]
    assert out[0].verdict == "REJECT" and out[0].bear_thesis.startswith("FUND_COST")
    asyncio.run(debate._deliberate_intent(_intent(0.03)))
    assert asked == ["TRXUSDT"] and len(out) == 1


def test_the_page_names_the_fees_and_not_the_debate_that_was_skipped(tmp_path):
    d = _decide(_bot(tmp_path), _intent(0.005), verdict="REJECT")
    assert d.decision == "VETOED" and entry_watchdog.classify(d.veto_reasons)["code"] == "FUND_COST"


def test_the_early_check_never_refuses_a_trade_the_final_check_would_take(tmp_path):
    """It asks the same rule about the smallest order the exchange takes: a larger one only costs more."""
    rnd, early, late_only, passed = random.Random(7), 0, 0, 0
    for _ in range(1500):
        coin = {"quote_volume": 10 ** rnd.uniform(3, 9), "spread_bps": rnd.uniform(0, 40), "sigma": rnd.uniform(0.005, 0.15)}
        bot = _bot(tmp_path, nav=10 ** rnd.uniform(1.3, 6), coin=coin, max_order_pct=rnd.uniform(0.02, 0.9),
                   max_per_coin_pct=rnd.uniform(0.02, 0.9))
        it = _intent(rnd.uniform(0.002, 0.05), rnd.uniform(0.0051, 0.05))
        ok, why = bot.check_pre_trade_risk(it)
        final = _decide(bot, it)
        if not ok:
            assert final.decision == "VETOED", (why, coin)
            assert _starts(why, "FUND_") and _starts(final.veto_reasons, "FUND_", "BELOW_MIN_ORDER", "INVALID_SIZE")
            early += 1
        elif final.decision == "APPROVED":
            passed += 1
        else:
            late_only += 1
    assert early > 200 and passed > 200                                   # both sides were really tried


def test_an_order_whose_size_the_operator_chose_is_not_held_to_the_fund_rule(tmp_path):
    assert _bot(tmp_path).check_pre_trade_risk(_intent(0.005, manual=True, manual_size_usd=6.0))[0]


def test_a_broken_fund_rule_never_blocks_trading(tmp_path):
    bot = _bot(tmp_path)

    def broken(*a, **k):
        raise RuntimeError("no market file")
    bot.fund_gate.check = broken
    assert bot.check_pre_trade_risk(_intent(0.005))[0]


# ------------------------------------------------------------------ the filters ask Binance outside the trading loop
class _SlowFilter:
    def __init__(self, answer=None, seconds=0.5):
        self.answer, self.seconds, self.threads = answer, seconds, []

    def veto(self, symbol=""):
        self.threads.append(threading.current_thread())
        time.sleep(self.seconds)                                          # a slow answer from Binance
        return self.answer


@pytest.mark.parametrize("answer", [None, "FUNDING_CROWDED: TRXUSDT"])
def test_a_slow_filter_does_not_stop_the_trading_loop(tmp_path, answer):
    slow = _SlowFilter(answer)
    debate, out, asked = _debate(_bot(tmp_path, market_filters={"funding": slow}))

    async def run():
        gaps, done = [], asyncio.Event()

        async def ticker():                                               # what a stop check would notice
            while not done.is_set():
                t = time.monotonic()
                await asyncio.sleep(0.01)
                gaps.append(time.monotonic() - t)
        tick = asyncio.create_task(ticker())
        await asyncio.sleep(0.03)
        await debate._deliberate_intent(_intent(0.03))
        done.set()
        await tick
        return max(gaps)
    assert asyncio.run(run()) < 0.3
    assert len(slow.threads) == 1 and slow.threads[0] is not threading.main_thread()
    if answer:                                                            # and its answer still counts
        assert asked == [] and out[0].bear_thesis == answer
    else:
        assert asked == ["TRXUSDT"] and out == []


def test_what_changed_while_the_filter_answered_still_counts(tmp_path):
    """The other rules are read after the wait, so a trade that opened meanwhile takes its place."""
    bot = _bot(tmp_path, max_open_positions=1)

    class Meanwhile:
        def veto(self, symbol):
            bot.open_positions["ADAUSDT"] = {"quantity": 0.055, "entry": 100.0, "usd_value": 5.5, "stop": 99.0}
    bot.market_filters = {"funding": Meanwhile()}
    ok, why = asyncio.run(bot.pre_trade_risk(_intent(0.03)))
    assert not ok and _starts(why, "MAX_OPEN_POSITIONS")
