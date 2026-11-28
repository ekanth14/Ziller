"""Paper test mode: let the PAPER fleet take every trade its strategies propose, to test them.

Switch:  python -m cryptoscope.execution.paper_capital --test-mode on     (stored with the paper account)
         ZILLERS_PAPER_TEST_MODE=1 / 0 overrides it. Applied only when the fleet runs in PAPER mode;
         TESTNET and LIVE ignore it. Read when the fleet starts: restart the fleet after switching.

Lifted (PAPER only)
  trades-per-day cap        12 -> no cap
  open positions            3 -> one per coin in the fleet (N coins -> N positions at once)
  per-order / per-coin cap  5 % / 15 % -> 1/N of the account each, so every coin can be held at once with the
                            account's own cash (spot cannot borrow); the edge sizer can't grow past it either
  open-risk cap             2 % of NAV across open stops -> off
  correlation cap           0.85 -> off
  loss circuit breakers     3 % daily loss and 10 % drawdown halts -> off (paper money: the test keeps running
                            through a losing streak so the strategies are measured on all of it)
  debate verdict            a REJECT from the AI debate (and the meta-label skip) -> logged, no longer vetoes
  minimum stop distance     0.50 % -> 0.05 % (only a stop on the wrong side or at the entry is refused)
  protections               cooldowns, stop-loss guard, low-profit pair lock, closed-trade drawdown lock -> off
  market filters            funding, BTC trend gate, macro blackout -> off
  learned lessons           veto / shrink from the learning agent -> off
  analyst vetoes            news, fundamental, small-cap and derivatives analysts in the debate -> off

Kept (they make the test real, or keep you in control)
  every trade's own stop-loss and take-profit (without them a position never closes and P&L means nothing),
  one position per coin (the execution layer tracks one bracket per coin), fill realism (bid/ask, spread guard),
  Binance's minimum order value, your per-strategy controllers on the Bots page, the kill switch / emergency
  halt, and the LIVE lock: none of this ever applies to TESTNET or LIVE.
"""
from __future__ import annotations

from typing import Any, Dict, List

# Lifted regardless of how many coins the fleet trades
LIMITS = {"max_entries_per_day": 1_000_000, "max_open_risk_pct": 0.0, "correlation_cap": 1.01,
          "max_daily_loss_pct": 1.0, "max_drawdown_pct": 1.0,          # breakers: only a 100 % loss would trip
          "enforce_debate_verdict": False, "min_stop_fraction": 0.0005}


def limits(coins: int) -> Dict[str, Any]:
    """All test-mode limits for a fleet trading `coins` coins: one position per coin, each 1/N of the account."""
    n = max(1, int(coins or 1))
    share = round(1.0 / n, 4)
    return {**LIMITS, "max_open_positions": n, "max_order_pct": share, "max_per_coin_pct": share,
            "edge_max_order_pct": share}


def applies(mode: str, enabled: bool) -> bool:
    return enabled and str(mode).upper() == "PAPER"


def relax(risk_bot: Any, debate_bot: Any = None, coins: int = 10) -> List[str]:
    """Apply the lifted limits to a PAPER RiskBot (and DebateBot). Returns what changed, for the log."""
    changed: List[str] = []
    for attr, value in limits(coins).items():
        old = getattr(risk_bot, attr, None)
        if old != value:
            setattr(risk_bot, attr, value)
            changed.append(f"{attr} {old} -> {value}")
    for flag in ("daily_loss_circuit_breaker", "drawdown_circuit_breaker"):   # a fresh test starts un-halted
        if getattr(risk_bot, flag, False):
            setattr(risk_bot, flag, False)
            changed.append(f"{flag} cleared")
    for attr in ("protections", "lessons"):
        if getattr(risk_bot, attr, None) is not None:
            setattr(risk_bot, attr, None)
            changed.append(f"{attr} off")
    if getattr(risk_bot, "market_filters", None):
        changed.append(f"market filters off ({', '.join(risk_bot.market_filters)})")
        risk_bot.market_filters = {}
    if debate_bot is not None and getattr(debate_bot, "analysts", None) is not None:
        debate_bot.analysts = None
        changed.append("analyst vetoes off")
    return changed


def describe(coins: int = 10) -> Dict[str, Any]:
    return {"limits": limits(coins), "method": __doc__}
