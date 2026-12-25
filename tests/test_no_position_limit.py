"""The operator can lift the limit on how many trades the fleet opens. The money in the account is then the limit.

23 Dec 2026: "remove the buy limit it can buy as much as want and trade meme coins also". Until then only the limit of
3 trades kept the TESTNET fleet inside its $65: the exchange account behind it holds far more test money.
"""
import asyncio
import json

import pytest

from cryptoscope.desk import meme_coins as mc
from cryptoscope.execution import entry_watchdog, paper_capital as pc
from cryptoscope.execution.controllers import Controllers
from cryptoscope.execution.fund_profile import FundGate, apply_start
from cryptoscope.orchestrator.bots.risk_bot import NO_LIMIT, RiskBot
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import DebateResult, RiskDecision, TradeIntent


class _NotHalted:
    def snapshot(self):
        return {"halted": False}


def _bot(nav=65.0, held=0, usd=5.5, **kw):
    kw = {"max_order_pct": 0.17, "max_per_coin_pct": 0.17, **kw}
    bot = RiskBot(EventBus(), initial_nav=nav, **kw)
    bot.halt_state = _NotHalted()
    for i in range(held):
        bot.open_positions[f"C{i}USDT"] = {"quantity": usd / 100, "entry": 100.0, "usd_value": usd, "stop": 99.0}
    return bot


def _intent(symbol="ADAUSDT", direction="BUY", **meta):
    stop, target = (99.0, 103.0) if direction == "BUY" else (101.0, 97.0)
    return TradeIntent(strategy_id="s", symbol=symbol, direction=direction, entry_price=100.0, stop_loss=stop,
                       take_profit=target, metadata=meta)


def _decide(bot, intent):
    out = []

    async def emit(event):
        out.append(event)
    bot.emit = emit
    bot.cached_intents[intent.intent_id] = intent
    asyncio.run(bot._evaluate_risk(DebateResult(intent_id=intent.intent_id, symbol=intent.symbol, verdict="APPROVE",
                                                conviction_score=9.0)))
    return next(e for e in out if isinstance(e, RiskDecision))


def _has(reasons, code):
    return any(r.startswith(code) for r in reasons)


# ------------------------------------------------------------------ the number of trades
def test_the_limit_is_on_until_the_operator_lifts_it():
    bot = _bot(held=3)
    assert _has(_decide(bot, _intent()).veto_reasons, "MAX_POSITIONS")
    bot.lift_position_limit()
    assert _decide(bot, _intent()).decision == "APPROVED" and bot.check_pre_trade_risk(_intent("DOTUSDT"))[0]


def test_the_cap_of_new_trades_per_day_goes_with_it():
    bot = _bot(max_entries_per_day=2)
    bot.daily_entries = 2
    assert _has(_decide(bot, _intent()).veto_reasons, "MAX_DAILY_TRADES")
    bot.lift_position_limit()
    assert _decide(bot, _intent()).decision == "APPROVED"


def test_the_fund_profile_stops_counting_trades_but_keeps_its_other_rules(tmp_path):
    coins = {s: {"quote_volume": 5e7, "spread_bps": 1.0, "sigma": 0.05} for s in ("ADAUSDT", "WIDEUSDT")}
    coins["WIDEUSDT"]["spread_bps"] = 400.0
    (tmp_path / "m.json").write_text(json.dumps({"at": 9e12, "coins": coins}), encoding="utf-8")
    bot = _bot(held=3)
    bot.fund_gate = FundGate(tmp_path / "m.json")
    bot.fund_gate.market = lambda: coins
    apply_start(bot, bot.fund_gate.profile(65.0, True, list(coins)))
    assert _has(_decide(bot, _intent()).veto_reasons, "FUND_MAX_POSITIONS")
    bot.lift_position_limit()
    assert _decide(bot, _intent()).decision == "APPROVED"
    assert _has(_decide(bot, _intent("WIDEUSDT")).veto_reasons, "FUND_COST")        # fees would eat the target


def test_loss_limits_and_one_trade_per_coin_stay():
    bot = _bot(held=1)
    bot.lift_position_limit()
    assert _has(_decide(bot, _intent("C0USDT")).veto_reasons, "ALREADY_IN_POSITION")
    bot.daily_loss_circuit_breaker = True
    assert _has(_decide(bot, _intent()).veto_reasons, "DAILY_LOSS_LIMIT")
    bot = _bot()
    bot.lift_position_limit()
    bot.peak_nav = 80.0                                                              # 19 % below the peak
    assert _has(_decide(bot, _intent()).veto_reasons, "MAX_DRAWDOWN")


# ------------------------------------------------------------------ the money is the limit
def test_a_fund_can_be_spent_but_never_overspent(monkeypatch):
    monkeypatch.setenv("ZILLERS_MAX_OPEN_RISK_PCT", "0")
    bot = _bot()
    bot.lift_position_limit()
    bot.entry_working = lambda intent_id: True                                       # approved orders wait in the book
    decisions = [_decide(bot, _intent(f"N{i}USDT")) for i in range(30)]
    spent = sum(p["usd_value"] for p in bot.pending.values())
    assert 60.0 < spent <= 65.0 and len(bot.pending) > 3
    assert decisions[-1].decision == "VETOED" and [r.split(":")[0] for r in decisions[-1].veto_reasons] == ["FUND_SPENT"]
    ok, why = bot.check_pre_trade_risk(_intent("LASTUSDT"))                          # known before the slow AI debate
    assert not ok and _has(why, "FUND_SPENT")


def test_the_last_buy_is_cut_to_the_money_that_is_left():
    d = _decide(_bot(held=2, usd=28.0, max_open_positions=9), _intent())             # $9 left; the order limit is $11.05
    assert d.decision == "APPROVED" and d.position_size_usd == pytest.approx(9.0, abs=0.01)


def test_money_already_in_use_never_blocks_a_sale_and_binds_the_operator_too():
    full = _bot(held=1, usd=64.0)
    assert not _has(_decide(full, _intent(direction="SELL")).veto_reasons, "FUND_SPENT")
    assert _has(_decide(full, _intent(manual=True, manual_size_usd=8.0)).veto_reasons, "FUND_SPENT")


def test_a_sale_is_not_cut_to_the_money_that_is_left():
    d = _decide(_bot(held=2, usd=28.0, max_open_positions=9), _intent(direction="SELL"))       # $9 left, order limit $11.05
    assert d.decision == "APPROVED" and d.position_size_usd == pytest.approx(11.05, abs=0.01)


def test_an_unknown_amount_in_use_blocks_a_buy():
    bot = _bot(held=1)
    bot.open_positions["C0USDT"]["usd_value"] = float("nan")
    assert _has(_decide(bot, _intent()).veto_reasons, "FUND_SPENT")


def test_a_spent_fund_reads_as_full_and_not_as_a_fault():
    assert entry_watchdog.classify("FUND_SPENT: $64.00 of the $65.00 fund is in use")["kind"] == "full"


# ------------------------------------------------------------------ no false BLOCKED
# 25 Dec 2026: every coin read BLOCKED while the whole fund sat in 7 trades. The fleet writes "the fund is spent"
# together with "the order is below the exchange minimum", and the label took the second one. The tests above passed
# because they only ever gave classify() the first one, so these ask the real RiskBot.
def _label(bot, intent=None):
    d = _decide(bot, intent or _intent())
    assert d.decision == "VETOED"
    return entry_watchdog.classify(d.veto_reasons), d.veto_reasons


def _with_budget(bot, tmp_path, budget_pct=1.0):
    bot.controllers = Controllers(tmp_path / "ctl.json")
    bot.controllers.update("s", {"budget_pct": budget_pct})
    for sym in bot.open_positions:
        bot.position_strategy[sym] = "s"
    return bot


def test_a_spent_fund_is_full_although_the_order_is_also_below_the_minimum(tmp_path):
    bot = _with_budget(_bot(held=1, usd=64.98), tmp_path)       # $0.02 left, as on the 25 Dec fleet
    bot.lift_position_limit()
    label, why = _label(bot)
    assert _has(why, "FUND_SPENT") and _has(why, "BELOW_MIN_ORDER")
    assert (label["kind"], label["code"]) == ("full", "FUND_SPENT")


def test_a_used_strategy_budget_is_full_too(tmp_path):
    bot = _with_budget(_bot(held=1, usd=32.48), tmp_path, budget_pct=0.5)       # the fund has money, the budget not
    label, why = _label(bot)
    assert not _has(why, "FUND_SPENT")
    assert (label["kind"], label["code"]) == ("full", "CONTROLLER_BUDGET")


def test_a_used_up_open_risk_allowance_is_full_too():
    bot = _bot(held=1, usd=12.999)                               # stop 10 % away: $1.2999 of the $1.30 allowance
    bot.open_positions["C0USDT"]["stop"] = 90.0
    label, _ = _label(bot)
    assert (label["kind"], label["code"]) == ("full", "OPEN_RISK_CAP")


def test_a_fund_too_small_for_any_order_stays_blocked(tmp_path):
    label, why = _label(_with_budget(_bot(nav=4.0), tmp_path))
    assert (label["kind"], label["code"]) == ("blocked", "FUND_TOO_SMALL"), why


@pytest.mark.parametrize("reasons, kind", [
    ("MAX_DRAWDOWN: 19%; BELOW_MIN_ORDER: $0.00 is below", "paused"),
    ("MAX_POSITIONS: 3; INVALID_SIZE: No positive size within limits.", "full"),
    ("CONTROLLER_OFF: off; FUND_SPENT: $1; BELOW_MIN_ORDER: $0.00", "blocked"),
    ("Debate layer verdict is REJECT; BELOW_MIN_ORDER: $2.75", "blocked"),
])
def test_a_size_cut_to_nothing_takes_the_label_of_what_cut_it(reasons, kind):
    assert entry_watchdog.classify(reasons)["kind"] == kind


def test_a_coin_with_a_high_price_can_still_be_bought():
    """The per-coin cap compared dollars with 0.1 % of the price, so with $66 no coin above $11,000 could be bought."""
    btc = TradeIntent(strategy_id="s", symbol="BTCUSDT", direction="BUY", entry_price=100_000.0, stop_loss=99_000.0,
                      take_profit=103_000.0)
    d = _decide(_bot(), btc)
    assert d.decision == "APPROVED" and d.position_size_usd == pytest.approx(11.05, abs=0.01), d.veto_reasons


def test_a_coin_at_its_cap_is_still_refused():
    bot = _bot(held=1, usd=12.0)                                  # the cap is 17 % of $65 = $11.05
    assert _has(_decide(bot, _intent("C0USDT")).veto_reasons, "EXPOSURE_CAP")


# ------------------------------------------------------------------ the saved switch
def test_the_switch_is_saved_with_the_account_and_never_reaches_live(tmp_path):
    f = tmp_path / "c.json"
    assert not pc.no_position_limit("TESTNET", f)                                    # no file: the limit is on
    pc.set_usdt(65.0, 92.0, f)
    assert not pc.no_position_limit("TESTNET", f)
    pc.set_options(f, position_limit=False)
    assert pc.no_position_limit("TESTNET", f) and pc.no_position_limit("PAPER", f)
    assert not pc.no_position_limit("LIVE", f)
    pc.set_usdt(70.0, 92.0, f)                                                       # a new account keeps the choice
    assert pc.no_position_limit("TESTNET", f)
    pc.set_options(f, position_limit=True)
    assert not pc.no_position_limit("TESTNET", f)


@pytest.mark.parametrize("position_limit", [True, False])
def test_the_fleet_applies_the_switch_after_the_fund_profile(tmp_path, monkeypatch, position_limit):
    """The fund profile sets its own number of trades at start, so the switch has to come after it."""
    from cryptoscope.orchestrator.engine import OrchestratorEngine
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(pc, "load", lambda path=None: {"usdt": 65.0, "position_limit": position_limit})
    bot = OrchestratorEngine(mode="PAPER", work_dir=str(tmp_path / "runtime"), symbols=["ADAUSDT", "XRPUSDT"]).risk_bot
    assert bot.position_limit_lifted is not position_limit
    if position_limit:
        assert bot.max_open_positions <= 3 and bot.max_entries_per_day == 12
    else:
        assert bot.max_open_positions == bot.max_entries_per_day == NO_LIMIT


# ------------------------------------------------------------------ meme coins
def _tick(**volumes):
    return [{"symbol": s + "USDT", "quoteVolume": str(v), "priceChangePercent": "1"} for s, v in volumes.items()]


def test_the_operator_can_let_smaller_meme_coins_in(tmp_path, monkeypatch):
    monkeypatch.delenv("ZILLERS_MEME_MIN_VOLUME", raising=False)
    monkeypatch.delenv("ZILLERS_MEMES", raising=False)
    f, tick = tmp_path / "m.json", _tick(DOGE=9e7, PENGU=1.7e6, WIF=8e5)
    assert mc.discover(lambda: tick, path=f, now=1000)["selected"] == ["DOGEUSDT"]
    mc.set_min_volume(1_000_000, f)
    assert mc.discover(lambda: tick, path=f, now=1001)["selected"] == ["DOGEUSDT", "PENGUUSDT"]
    monkeypatch.setenv("ZILLERS_MEME_MIN_VOLUME", "500000")                          # the environment still wins
    assert mc.discover(lambda: tick, path=f, now=1002)["selected"] == ["DOGEUSDT", "PENGUUSDT", "WIFUSDT"]
    for bad in (0, -1, 99_999, float("nan")):
        with pytest.raises(ValueError):
            mc.set_min_volume(bad, f)


def test_a_changed_setting_works_at_once_and_not_an_hour_later(tmp_path, monkeypatch):
    monkeypatch.setattr(mc, "PATH", tmp_path / "m.json")
    monkeypatch.setattr(mc, "_cache", {})
    monkeypatch.delenv("ZILLERS_MEME_MIN_VOLUME", raising=False)
    monkeypatch.delenv("ZILLERS_MEMES", raising=False)
    tick = _tick(DOGE=9e7, PEPE=8e7, SHIB=7e7, BONK=6e7, WIF=5.5e6)
    assert len(mc.discover(lambda: tick)["selected"]) == 4
    mc.set_picks(5)
    assert len(mc.discover(lambda: tick)["selected"]) == 5


def test_a_meme_coin_with_a_wrong_testnet_price_gives_its_place_to_the_next():
    doc = {"meme_picks": 2, "liquid": ["DOGEUSDT", "PEPEUSDT", "SHIBUSDT", "WIFUSDT"], "selected": ["DOGEUSDT", "PEPEUSDT"]}
    assert mc.pick(doc) == ["DOGEUSDT", "PEPEUSDT"]
    assert mc.pick(doc, lambda s: s != "PEPEUSDT") == ["DOGEUSDT", "SHIBUSDT"]
    assert mc.pick({"selected": ["DOGEUSDT"], "meme_picks": 4}) == ["DOGEUSDT"]       # a file saved by an older version
    assert mc.pick({"selected": [], "liquid": ["DOGEUSDT"], "disabled": True, "meme_picks": 4}) == []


def test_the_autopilot_fills_the_meme_places_on_testnet(monkeypatch):
    from test_scanner_autopilot import TREND, _Fleet
    from test_testnet_coin_choice import _quote, _scanner
    from cryptoscope.desk.scanner import Autopilot
    names = ["DOWNXUSDT", "FLATUSDT"]
    monkeypatch.setattr(mc, "discover", lambda *a, **k: {"meme_picks": 1, "liquid": names, "selected": names[:1]})
    quotes = {s: _quote() for s in TREND}
    quotes["DOWNXUSDT"] = _quote(0.05)
    fleet = _Fleet()
    pilot = Autopilot(_scanner(quotes, fallback=False), fleet, lambda: 0)      # the scanner itself picks neither coin
    pilot.mode = "TESTNET"
    pilot._cycle("t")
    started = fleet.status()["symbols"]
    assert "FLATUSDT" in started and "DOWNXUSDT" not in started
