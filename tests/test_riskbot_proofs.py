"""The proofs about RiskBot (rattle/risk_gate/src/RiskBot.antt) hold, and their model answers like the real RiskBot.

A proof is about the model, not about the Python text. So the same random trades, and the same random runs of events,
go through both here: a change to RiskBot that the model does not follow fails these tests.
Needs AnTT, the proof checker of Anthropic's Rattle (rattle/risk_gate/check_wsl.sh says how to build it); skipped without.
"""
import asyncio
import os
import random
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cryptoscope.execution.shadow_gate import wsl_path
from cryptoscope.learning.lessons import CAUTION_SIZE
from cryptoscope.orchestrator.bots.risk_bot import NO_LIMIT, RiskBot
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import DebateResult, Fill, PositionClosed, RiskDecision, TradeIntent
from cryptoscope.quant.sizing import optimal_trade_sizing

SCRIPT = Path(__file__).resolve().parents[1] / "rattle" / "risk_gate" / "check_wsl.sh"
CENTS = 8          # the model rounds down to a cent after every step, the bot only at the end
COIN = "ADAUSDT"


def _antt(*args, stdin=""):
    cmd = ["sh", str(SCRIPT)]
    if sys.platform.startswith("win"):
        distro = os.environ.get("ZILLERS_WSL_DISTRO")
        if not shutil.which("wsl.exe"):
            pytest.skip("AnTT runs on Linux only, and WSL is not installed")
        cmd = ["wsl.exe", *(["-d", distro] if distro else []), "--exec", "sh", wsl_path(SCRIPT)]
    try:
        r = subprocess.run([*cmd, *args], input=stdin.encode(), capture_output=True, timeout=100)
    except (OSError, subprocess.TimeoutExpired) as exc:
        pytest.skip(f"AnTT did not run: {type(exc).__name__}")
    return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace").replace("\0", "")


@pytest.fixture(scope="module")
def verdict():
    code, out = _antt()
    if "admitted" not in out:
        pytest.skip("AnTT is not built here (rattle/risk_gate/check_wsl.sh)")
    return code, out


def test_every_proof_is_accepted(verdict):
    code, out = verdict
    assert code == 0, out
    for name in ("Lib", "RiskBot"):
        line = re.search(rf"src/{name}\.antt: (\d+) declaration\(s\) admitted, 0 rejected, 0 with holes", out)
        assert line and int(line[1]) >= 26, out


# ---------------------------------------------------------------- the same question for the bot and for the model
LIMITS = ("daily_loss_bps drawdown_bps max_positions max_entries order_bps coin_bps edge_order_bps open_risk_bps "
          "min_stop_bps min_order min_floor floor_on enforce_verdict lessons_shrink_only caution_bps").split()
BOOK = "halted breaker latched initial nav peak won lost entries positions waiting".split()
TRADE = ("buy prices_ok held held_usd open_risk used correlated stop_bps wanted dust manual verdict_ok meta_veto venue_gap "
         "locked lesson_veto lesson_bps controller_veto controller_room edge fund_veto fund_room flow_bps meme_bps "
         "shaved").split()
OBJECTIONS = "buy prices_ok verdict_ok meta_veto venue_gap locked lesson_veto controller_veto fund_veto".split()


def _record(fields, values):
    show = {True: "true", False: "false"}
    assert set(fields) == set(values), set(fields) ^ set(values)
    return "(record { " + "; ".join(
        f"{f} = {show[values[f]] if isinstance(values[f], bool) else int(values[f])}" for f in fields) + " })"


class _Halt:
    def __init__(self, on):
        self.on = on

    def snapshot(self):
        return {"halted": self.on}


class _Opinions:
    """Stands in for the lessons, the strategy controllers, the fund profile and the protections."""

    def __init__(self, t):
        self.t = t

    def is_locked(self, symbol):
        return self.t["locked"], ["LOCKED"] if self.t["locked"] else []

    def record_close(self, *a):
        return []

    def get(self, strategy):
        return {"size_mult": self.t["edge"] / 10000}


class _Lessons(_Opinions):
    def check(self, intent, debate):
        return {"veto": self.t["lesson_veto"], "size_mult": self.t["lesson_bps"] / 10000, "matched": ["ACTIVE x"]}


class _Controllers(_Opinions):
    def check(self, strategy, symbol, usd, nav, by_strategy):
        return ("CONTROLLER", 0.0) if self.t["controller_veto"] else (None, min(usd, self.t["controller_room"] / 100))


class _Fund(_Opinions):
    def check(self, nav, symbol, entry, target, usd, *rest):
        return ("FUND", 0.0, []) if self.t["fund_veto"] else (None, min(usd, self.t["fund_room"] / 100), [])


def _limits(rnd):
    return {"daily_loss_bps": rnd.choice([200, 300, 500]), "drawdown_bps": rnd.choice([1000, 2000]),
            "max_positions": rnd.choice([1, 3, 5, NO_LIMIT]), "max_entries": rnd.choice([2, 12, NO_LIMIT]),
            "order_bps": rnd.choice([500, 1000, 3300]), "coin_bps": rnd.choice([1000, 1500, 3500]),
            "edge_order_bps": rnd.choice([800, 3300]), "open_risk_bps": rnd.choice([0, 100, 200, 600]),
            "min_stop_bps": rnd.choice([0, 50]), "min_order": 500, "min_floor": 510, "floor_on": rnd.random() < 0.9,
            "enforce_verdict": rnd.random() < 0.8, "lessons_shrink_only": rnd.random() < 0.4,
            "caution_bps": int(CAUTION_SIZE * 10000)}


def _bot(lim, book, monkeypatch):
    monkeypatch.setenv("ZILLERS_MIN_ORDER_USDT", str(lim["min_order"] / 100))
    monkeypatch.setenv("ZILLERS_MIN_ORDER_FLOOR", "1" if lim["floor_on"] else "0")
    bot = RiskBot(EventBus(), initial_nav=book["initial"] / 100, max_daily_loss_pct=lim["daily_loss_bps"] / 10000,
                  max_drawdown_pct=lim["drawdown_bps"] / 10000, max_open_positions=lim["max_positions"],
                  max_per_coin_pct=lim["coin_bps"] / 10000, max_order_pct=lim["order_bps"] / 10000,
                  max_entries_per_day=lim["max_entries"])
    bot.edge_max_order_pct, bot.max_open_risk_pct = lim["edge_order_bps"] / 10000, lim["open_risk_bps"] / 10000
    bot.min_stop_fraction, bot.enforce_debate_verdict = lim["min_stop_bps"] / 10000, lim["enforce_verdict"]
    bot.lessons_shrink_only = lim["lessons_shrink_only"]
    bot.halt_state = _Halt(book["halted"])
    bot.current_nav, bot.peak_nav = book["nav"] / 100, book["peak"] / 100
    bot.daily_realized_pnl, bot.daily_entries = (book["won"] - book["lost"]) / 100, book["entries"]
    bot.daily_loss_circuit_breaker, bot.drawdown_circuit_breaker = book["breaker"], book["latched"]
    bot.resting = set()                       # approved orders that ExecutionBot still works on, by intent id
    bot.entry_working = bot.resting.__contains__
    return bot


def _open(bot, symbol, usd, stop=97.0):
    bot.open_positions[symbol] = {"quantity": usd / 100, "entry": 100.0, "usd_value": float(usd)}
    if stop:
        bot.open_positions[symbol]["stop"] = stop


def _wait(bot, symbol, usd, stop=97.0):
    bot.resting.add(symbol)
    bot.pending[symbol] = {"intent_id": symbol, "strategy": "s", "sending": False, "quantity": usd / 100, "entry": 100.0,
                           "usd_value": float(usd), "stop": stop}


def _trade(rnd, bot, symbol):
    """A random trade as the model sees it; the parts that follow from the bot's books are read off the bot."""
    no = rnd.choice([None] * 14 + OBJECTIONS)         # at most one, so each is seen to block on its own
    taken = {**bot.pending, **bot.open_positions}
    others = [p for s, p in taken.items() if s != symbol]
    t = {"buy": no != "buy", "prices_ok": no != "prices_ok", "held": symbol in taken,
         "held_usd": round(taken.get(symbol, {}).get("usd_value", 0) * 100),
         "open_risk": round(sum(p["usd_value"] * ((100 - p["stop"]) if p.get("stop") else 2) for p in others)),
         "used": round(sum(p["usd_value"] for p in taken.values()) * 100),
         "correlated": any(bot.correlation_matrix.get(symbol, {}).get(s, 0) >= bot.correlation_cap
                           for s in taken),
         "stop_bps": rnd.choice([40, 50, 100, 300, 300, 800, 2000]), "dust": 10, "manual": rnd.random() < 0.2,
         "verdict_ok": no != "verdict_ok", "meta_veto": no == "meta_veto", "venue_gap": no == "venue_gap",
         "locked": no == "locked", "lesson_veto": no == "lesson_veto",
         "lesson_bps": rnd.choice([10000, 10000, 5000, 0, 15000]), "controller_veto": no == "controller_veto",
         "controller_room": rnd.choice([10 ** 9, 10 ** 9, rnd.randrange(100, 100000)]),
         "edge": rnd.choice([10000, 10000, 15000, 20000, 30000, 2500, 1000]), "fund_veto": no == "fund_veto",
         "fund_room": rnd.choice([10 ** 9, 10 ** 9, rnd.randrange(100, 100000)]),
         "flow_bps": rnd.choice([10000, 10000, 5000, 2500]), "meme_bps": rnd.choice([10000, 10000, 5000]), "shaved": 0}
    if t["manual"]:
        t["wanted"] = rnd.randrange(600, 200000)
    else:
        t["wanted"] = int(optimal_trade_sizing(
            account_balance=bot.current_nav, entry_price=100.0, stop_loss=_stop(t), win_rate=0.55, win_loss_ratio=2.0,
            max_account_risk_pct=bot.max_order_pct * 100, sizing_mode="FIXED_FRACTIONAL", fixed_risk_fraction=0.005,
            enable_kelly_sizing=False)["position_size_usd"] * 100 + 1e-6)
    return t


def _stop(t):
    away = t["stop_bps"] / 100
    return round(100 - away if t["buy"] else 100 + away, 6)


def _decide(bot, t, symbol, monkeypatch):
    """(approved, cents) from RiskBot itself. An approved order rests in the book until the test ends it."""
    from cryptoscope.agents import decision_models
    from cryptoscope.desk import meme_coins
    monkeypatch.setattr(decision_models, "veto_reason", lambda meta: "META" if t["meta_veto"] else None)
    monkeypatch.setattr(meme_coins, "size_mult", lambda s: t["meme_bps"] / 10000)
    bot.protections, bot.lessons, bot.controllers, bot.fund_gate = _Opinions(t), _Lessons(t), _Controllers(t), _Fund(t)

    async def gap(intent):
        return "GAP" if t["venue_gap"] else None
    bot.venue_gap_reason = gap
    target = (110.0 if t["buy"] else 50.0) if t["prices_ok"] else 100.0
    regime = {10000: "NORMAL", 5000: "HIGH_VOL", 2500: "EXTREME_VOL"}[t["flow_bps"]]
    meta = {"features": {"regime": regime}, **({"manual_size_usd": t["wanted"] / 100} if t["manual"] else {})}
    it = TradeIntent(strategy_id="s", symbol=symbol, direction="BUY" if t["buy"] else "SELL", entry_price=100.0,
                     stop_loss=_stop(t), take_profit=target, metadata=meta)
    sent = []

    async def emit(event):
        sent.append(event)
        if isinstance(event, RiskDecision) and event.decision == "APPROVED":
            bot.resting.add(event.intent_id)
    bot.emit = emit
    bot.cached_intents[it.intent_id] = it
    asyncio.run(bot._evaluate_risk(DebateResult(intent_id=it.intent_id, symbol=symbol,
                                                verdict="APPROVE" if t["verdict_ok"] else "REJECT")))
    out = [e for e in sent if isinstance(e, RiskDecision)]
    if not out or out[0].decision != "APPROVED":
        return False, 0
    return True, round(out[0].approved_quantity * 100 * 100)


def _ask(answers, helpers):
    """Put the model a list of questions; every answer is a whole number."""
    text = ("from Prim.Native.Nat use ℕ, ◌+◌, ◌*◌\nfrom risk_gate.RiskBot use Book, Limits, Trade, approved, ask, "
            "close_lost, close_won, done, ended, filled, mark, new_day, run, size, then_\nfrom std.Bool use Bool, cond, false, true\n"
            "from std.List use List, [], ◌++◌, ◌∷◌\n\n" + helpers + "\nanswers : List ℕ\nanswers =\n  "
            + "\n  ++ ".join(answers) + "\n")
    code, out = _antt("--ask", stdin=text)
    assert code == 0, out[:3000]
    line = [ln for ln in out.splitlines() if re.match(r"^\s*\d+ ∷ ", ln)]
    return [int(n) for n in re.findall(r"\d+(?= ∷)", "\n".join(line))]


def test_the_model_decides_like_riskbot(verdict, monkeypatch):
    rnd, asked, real, short = random.Random(20261223), [], [], 0
    for i in range(800):
        lim = _limits(rnd)
        nav = rnd.choice([4300, 100000, 1000000, 1000000])
        cap = nav * lim["daily_loss_bps"] // 10000
        book = {"halted": rnd.random() < 0.02, "breaker": rnd.random() < 0.05, "latched": rnd.random() < 0.02,
                "initial": nav, "nav": nav, "peak": rnd.choice([nav, nav, nav, nav * 10 // 9 + 1, nav * 105 // 100]),
                "won": rnd.choice([0, 0, cap]), "lost": rnd.choice([0, 0, 0, 0, cap // 2, cap - 1, cap, cap + 1]),
                "entries": rnd.choice([0, 0, 0, 1, 1, lim["max_entries"]]), "positions": 0, "waiting": 0}
        bot = _bot(lim, book, monkeypatch)
        symbol = rnd.choice([COIN, COIN, COIN, "ETHUSDT"])
        for s in rnd.sample(["BTCUSDT", "XRPUSDT", "DOTUSDT", symbol], rnd.choice([0, 0, 0, 1, 1, 2, 3])):
            usd = rnd.randrange(1, max(2, nav // rnd.choice([1000, 1000, 250])))      # up to 10 % or 40 % of the account
            if rnd.random() < 0.4:
                _wait(bot, s, usd, rnd.choice([97.0, 99.0]))
            else:
                _open(bot, s, usd, rnd.choice([97.0, 99.0, None]))
        if rnd.random() < 0.15:                          # most of the money is in one other coin already
            _open(bot, "LTCUSDT", round(nav * rnd.randrange(80, 101) / 10000, 2), 99.0)
        book["positions"], book["waiting"] = len(bot.open_positions), len(bot.pending)
        t = _trade(rnd, bot, symbol)
        real.append((_decide(bot, t, symbol, monkeypatch), lim, book, t))
        short += t["buy"] and nav - t["used"] < 4 * lim["min_floor"] + nav // 20
        asked.append(f"answer {_record(LIMITS, lim)} {_record(BOOK, book)} {_record(TRADE, t)}")
    got = _ask(asked, "answer : Limits → Book → Trade → List ℕ\n"
                      "answer c b t = cond (approved c b t) 1 0 ∷ size c b t ∷ []\n")
    assert len(got) == 2 * len(real)
    wrong, close_calls = [], 0
    for i, ((ok, cents), lim, book, t) in enumerate(real):
        model_ok, model_cents = got[2 * i] == 1, got[2 * i + 1]
        if ok == model_ok and (not ok or abs(cents - model_cents) <= CENTS):
            continue
        if min(abs(model_cents - lim["min_order"]), abs(model_cents - lim["min_floor"])) <= CENTS:
            close_calls += 1         # a cent of rounding decides whether it is a valid order
            continue
        wrong.append((i, "bot", ok, cents, "model", model_ok, model_cents, lim, book, t))
    approved = sum(ok for (ok, _), *_ in real)
    assert not wrong, f"{len(wrong)} of {len(real)} differ, the first: {wrong[0]}"
    assert close_calls <= 12 and 100 <= approved <= 500, (close_calls, approved)      # both answers are well covered
    assert short >= 40, short                                 # and so is an account whose money is nearly spent


def test_the_model_keeps_the_books_like_riskbot(verdict, monkeypatch):
    rnd, asked, real, crowded = random.Random(7), [], [], 0
    for i in range(150):
        lim, nav = _limits(rnd), rnd.choice([100000, 1000000])
        book = {"halted": False, "breaker": False, "latched": False, "initial": nav, "nav": nav, "peak": nav, "won": 0,
                "lost": 0, "entries": 0, "positions": 0, "waiting": 0}
        bot, events, coins = _bot(lim, book, monkeypatch), [], 0
        for _ in range(20):
            kind = rnd.choice(["ask"] * 6 + ["fill"] * 4 + ["end", "win", "loss", "loss", "loss", "mark", "mark", "day"])
            if kind == "ask":
                coins += 1
                symbol = f"C{coins}USDT"
                t = _trade(rnd, bot, symbol)
                crowded += len(bot.open_positions) < lim["max_positions"] <= len(bot.open_positions) + len(bot.pending)
                ok, _ = _decide(bot, t, symbol, monkeypatch)
                assert (symbol in bot.pending) == (ok and t["buy"])
                events.append(f"ask {_record(TRADE, t)}")
            elif kind == "fill" and bot.pending:
                symbol, order = rnd.choice(list(bot.pending.items()))
                bot._handle_fill(Fill(symbol=symbol, side="BUY", quantity=order["quantity"], executed_price=100.0))
                events.append("filled")
            elif kind == "end" and bot.pending:
                bot.resting.discard(rnd.choice(list(bot.pending.values()))["intent_id"])
                bot._taken()
                events.append("ended")
            elif kind in ("win", "loss") and bot.open_positions:
                usd = rnd.randrange(1, nav // (40 if kind == "win" else 20))
                bot._handle_position_closed(PositionClosed(symbol=rnd.choice(list(bot.open_positions)),
                                                           pnl_usd=(usd if kind == "win" else -usd) / 100))
                events.append(f"{'close_won' if kind == 'win' else 'close_lost'} {usd}")
            elif kind == "mark":
                worth = round(bot.current_nav * 100) * rnd.choice([85, 97, 99, 100, 101]) // 100
                bot.observe_portfolio_nav(worth / 100)
                events.append(f"mark {worth}")
            elif kind == "day":
                bot._day = "2000-01-01"
                bot._roll_day()
                events.append("new_day")
        run = "done"
        for e in reversed(events):
            run = f"(then_ ({e}) {run})"
        asked.append(f"books (run {_record(LIMITS, lim)} {run} {_record(BOOK, book)})")
        pnl = round(bot.daily_realized_pnl * 100)
        real.append([len(bot.open_positions), len(bot.pending), bot.daily_entries, round(bot.current_nav * 100),
                     round(bot.peak_nav * 100), int(bot.drawdown_circuit_breaker), int(bot.daily_loss_circuit_breaker),
                     pnl, events])
    got = _ask(asked, "bit : Bool → ℕ\nbit x = cond x 1 0\n\nbooks : Book → List ℕ\nbooks b = b.positions ∷ b.waiting ∷ "
                      "b.entries ∷ b.nav ∷ b.peak ∷ bit b.latched ∷ bit b.breaker ∷ b.won ∷ b.lost ∷ []\n")
    assert len(got) == 9 * len(real)
    for i, (*bot_books, pnl, events) in enumerate(real):
        *model, won, lost = got[9 * i:9 * i + 9]
        assert model == bot_books and won - lost == pnl, (i, bot_books, pnl, model, won - lost, events)
    # open positions, waiting orders, drawdown breaker, daily breaker, and trades that only a waiting order kept out
    tripped = [sum(bool(r[k]) for r in real) for k in (0, 1, 5, 6)] + [crowded]
    assert min(tripped) >= 5, tripped
