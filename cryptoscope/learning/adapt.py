"""Self-improvement steps the learning agent runs after every review (cryptoscope/learning/agent.py).

Each step reads what actually happened and writes a setting the fleet picks up on its next entry, with no restart.
Every change is journaled with its reason (P&L page "learning" panel, Telegram).

1. Edge sizer (the operator's choice "grow with proven edge"). Per strategy, closed paper trades of the current
   account in the last 30 days, net of fees: n, mean, t = mean / (sd / sqrt n).
     n < 30 ................................ size_mult 1.0 (not enough evidence)
     t >= 2 and mean > 0 .................... size_mult = min(1 + 0.25 (t - 1), 0.33 / max_order_pct)
                                              (RiskBot then allows up to 33 % of NAV per order)
     n >= 15, mean < 0 and t <= -1 .......... size_mult 0.5 (losing: cut back)
     otherwise .............................. 1.0
2. Decay shut-off. n >= 20 and mean + 1.96 se < 0 (losing with 95 % confidence) -> the strategy's controller is
   switched off. Only the operator switches it back on (Bots page).
3. Market regime. A statistical jump model on BTC 4 h closes (core/quant/jump_model.py, start-independent
   fit) labels the market bull or bear; a bear regime halves every strategy's budget (work/runtime/regime.json).
4. Scale-out. Every scored decision is also replayed with a scale-out (half off at half-way to the target, stop
   to break-even). Per strategy with >= 40 decisions: paired t of (scale-out - plain) >= 2 -> scale_out on;
   t <= 0 -> off.
5. Scalper search, once a day. The short-term scalpers (desk/strategy_lab.py SCALPERS, and their range-regime
   variants) are run through the Lab promotion gate on the fleet's coins, 5 m bars (30 days) and 1 m bars (7 days).
6. Strategy search, once a day: every Lab strategy plus its regime-gated variant (trend-only / range-only, see
   strategy_lab.REGIME_STRATEGIES) is gated on the fleet's coins on 15 m bars (last 60 days). The fleet therefore
   does not stick to one strategy: each day the strategies that still pass on recent data are promoted for each coin,
   the ones that stopped passing are demoted, and regime variants trade only while their regime holds.
A pass is promoted and traded by LabSignalBot on that coin and interval; a strategy that stops passing is demoted.
7. Decision models, every 6 h: the ZILLERS decision model (learning/decision_model.py) is retrained on the scored
   decisions and enforced only with walk-forward proof; THX-02 / Laya are enforced only if their shadow answers
   separated winners from losers by the same rule.
8. Interval scout, once a day (desk/interval_scout.py): every Lab strategy on the fleet's coins on 1m ... 1d bars,
   with the Deflated Sharpe deflated by every (strategy, interval, coin) tried. Passes on 30m / 1h / 4h / 1d are
   promoted (and earlier ones demoted) for LabSignalBot; the report (work/runtime/interval_scout.json) names, per coin,
   the interval with the most gate passes, or none.
"""
from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)
EDGE_MAX_ORDER_PCT = 0.33
LOOKBACK_S = 30 * 86400
SCALP_EVERY_S = 86400


def _stats(xs: List[float]) -> Dict[str, float]:
    n = len(xs)
    if n == 0:
        return {"n": 0, "mean": 0.0, "sd": 0.0, "se": 0.0, "t": 0.0}
    m = sum(xs) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1)) if n > 1 else 0.0
    se = sd / math.sqrt(n) if n > 1 else 0.0
    return {"n": n, "mean": m, "sd": sd, "se": se, "t": m / se if se > 0 else 0.0}


def closed_by_strategy(journal: Path, since: float) -> Dict[str, List[float]]:
    """Net return of each closed position, attributed to the strategy of the last approved entry on that coin."""
    if not Path(journal).exists():
        return {}
    with closing(sqlite3.connect(Path(journal).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
        closes = db.execute("SELECT timestamp, symbol, entry_price, quantity, pnl_usd FROM positions_closed "
                            "WHERE timestamp >= ? ORDER BY timestamp", (since,)).fetchall()
        approved = db.execute("SELECT r.timestamp, r.symbol, i.strategy_id FROM risk_decisions r JOIN trade_intents i "
                              "USING(intent_id) WHERE r.decision = 'APPROVED' AND r.timestamp >= ? ORDER BY r.timestamp",
                              (since - 7 * 86400,)).fetchall()
    out: Dict[str, List[float]] = {}
    for ts, sym, entry, qty, pnl in closes:
        cost = (entry or 0) * (qty or 0)
        if cost <= 0 or pnl is None:
            continue
        sid = next((s for t, sy, s in reversed(approved) if sy == sym and t <= ts), None) or "unknown"
        out.setdefault(sid, []).append(float(pnl) / cost)
    return out


PROBATION_S = 48 * 3600          # first wait before a decayed strategy gets a paper probation; doubles each time
PROBATION_MAX_S = 14 * 86400
MIN_SIZE_MULT = 0.25             # Controllers.update's lower bound


def _switched_off_by_learning(cur: Dict[str, Any]) -> bool:
    """Off because of the decay rule (never because an admin said so). Entries written before off_by existed carry
    only the last writer in 'by'; a learning writer there means no admin has touched the switch since."""
    if cur.get("enabled", True):
        return False
    if cur.get("off_by"):
        return cur["off_by"] == "learning"
    return str(cur.get("by", "")).startswith("learning")


def edge_and_decay(ctl, by_strategy: Dict[str, List[float]], max_order_pct: float, now: Optional[float] = None,
                   mode: str = "") -> List[Dict[str, Any]]:
    """Edge sizer + decay switch. The decay switch is no longer a one-way latch: on 6 Dec it switched off
    trend_structure (the fleet's only idea source) and nothing ever switched it back on, so every entry for every coin
    was vetoed CONTROLLER_OFF. Now:
      * decayed (n >= 20 and mean + 1.96 se < 0): switched off with a retry time (48 h, doubling, max 14 days);
        a strategy the operator pinned keeps trading in PAPER at minimum size instead;
      * off because of the decay rule and the evidence has cleared: switched back on at half size;
      * off because of the decay rule, still losing, retry time passed, PAPER mode: back on at minimum size
        (a probation, so the paper fleet keeps collecting evidence instead of going silent);
      * switched off by an admin: never touched. Outside PAPER the rule only ever switches off."""
    now = time.time() if now is None else now
    paper = mode.upper() == "PAPER"
    changes = []
    top = max(1.0, EDGE_MAX_ORDER_PCT / max(max_order_pct, 1e-6))
    for sid, rets in by_strategy.items():
        if sid in ("unknown", "manual"):
            continue
        st, cur = _stats(rets), ctl.get(sid)
        decayed = st["n"] >= 20 and st["mean"] + 1.96 * st["se"] < 0
        if st["n"] >= 15 and st["mean"] < 0 and st["t"] <= -1:
            mult, why = 0.5, f"losing: mean {st['mean']:+.3%} per trade, t {st['t']:.1f}, n {st['n']}"
        elif st["n"] < 30:
            mult, why = 1.0, f"{st['n']} closed trades (< 30): normal size"
        elif st["t"] >= 2 and st["mean"] > 0:
            mult, why = round(min(1 + 0.25 * (st["t"] - 1), top), 2), f"proven edge: mean {st['mean']:+.3%} per trade, t {st['t']:.1f}, n {st['n']}"
        else:
            mult, why = 1.0, f"no significant edge yet: mean {st['mean']:+.3%}, t {st['t']:.1f}, n {st['n']}"
        if decayed and cur.get("pinned") and paper:
            mult, why = MIN_SIZE_MULT, (f"pinned by the operator, so kept on at minimum size although losing with 95% "
                                        f"confidence: mean {st['mean']:+.3%} ± {1.96 * st['se']:.3%}, n {st['n']}")
        if _switched_off_by_learning(cur) and not decayed:
            mult = min(mult, 0.5)
            why = f"back on at half size: no longer losing with 95% confidence (mean {st['mean']:+.3%} ± {1.96 * st['se']:.3%}, n {st['n']})"
            ctl.update(sid, {"enabled": True, "size_mult": mult, "auto_note": why}, "learning:decay")
            changes.append({"id": f"on:{sid}", "text": f"{sid} switched back on", "from": "OFF", "to": "ON", "why": why})
            continue
        if _switched_off_by_learning(cur) and paper and now >= float(cur.get("retry_at") or 0):
            why = (f"paper probation at minimum size after {((now - float(cur.get('updated_at') or now)) / 3600):.0f} h off; "
                   f"still losing (mean {st['mean']:+.3%}, n {st['n']}), so it is switched off again if that continues")
            ctl.update(sid, {"enabled": True, "size_mult": MIN_SIZE_MULT, "auto_note": why}, "learning:decay")
            changes.append({"id": f"on:{sid}", "text": f"{sid} on probation", "from": "OFF", "to": f"ON x{MIN_SIZE_MULT:g}", "why": why})
            continue
        if abs(float(cur.get("size_mult", 1.0)) - mult) > 1e-9 and cur.get("enabled", True):
            ctl.update(sid, {"size_mult": mult, "auto_note": why}, "learning:edge_sizer")
            changes.append({"id": f"size:{sid}", "text": f"{sid} size x{mult:g}", "from": f"x{cur.get('size_mult', 1.0):g}",
                            "to": f"x{mult:g}", "why": why})
        if cur.get("enabled", True) and decayed and not (cur.get("pinned") and paper):
            n_off = int(cur.get("off_count") or 0)
            wait = min(PROBATION_S * 2 ** n_off, PROBATION_MAX_S)
            why = (f"losing with 95% confidence: mean {st['mean']:+.3%} ± {1.96 * st['se']:.3%}, n {st['n']}"
                   + (f"; paper probation in {wait / 3600:.0f} h" if paper else "; stays off until an admin or better evidence"))
            ctl.update(sid, {"enabled": False, "auto_note": why, "retry_at": now + wait,
                             "off_count": n_off + 1}, "learning:decay")
            changes.append({"id": f"off:{sid}", "text": f"{sid} switched off", "from": "ON", "to": "OFF", "why": why})
    return changes


def regime(fetch: Callable, out_file: Path, now: float) -> Dict[str, Any]:
    from core.quant.jump_model import online_bull_states
    c = fetch("BTCUSDT", "4h", now - 420 * 14400, now)
    c = [b for b in c if b["open_time"] + 14400 <= now]          # closed bars only
    if len(c) < 300:
        return {"status": "INSUFFICIENT_DATA"}
    states = online_bull_states([b["close"] for b in c], fit_window=250, times=[b["open_time"] for b in c])
    last = next((s for s in reversed(states) if s is not None), None)
    doc = {"at": now, "regime": "bull" if last == 1 else "bear", "budget_factor": 1.0 if last == 1 else 0.5,
           "model": "statistical jump model on BTC 4h closes (fit window 250, refit every 20 bars)",
           "bars": len(c), "since_bars": next((i for i, s in enumerate(reversed(states)) if s != last), len(states))}
    _write_json(Path(out_file), doc)
    return doc


def _write_json(path: Path, doc: Dict[str, Any]) -> None:
    """Atomic write through a temp file unique to this process and thread. A shared "<name>.tmp" let two reviews
    running at once interleave their bytes: 28 Nov 23:39 adapt_state.json ended in a stray "}" and START ALL read
    it as "last adapt never". With a unique temp name the last writer wins and the file is always whole."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(doc, indent=1, default=float), encoding="utf-8")
        with _WRITE_LOCK:                       # threads of this process take turns
            for attempt in range(40):           # Windows: another process replacing or reading it -> Access denied
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError:
                    if attempt == 39:
                        raise
                    time.sleep(0.05)
    finally:
        tmp.unlink(missing_ok=True)


_WRITE_LOCK = threading.Lock()


def scale_out_choice(ctl, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    changes, by = [], {}
    for r in rows:
        if r.get("ret") is not None and r.get("ret_so") is not None and r.get("strategy"):
            by.setdefault(r["strategy"], []).append(r["ret_so"] - r["ret"])
    for sid, diffs in by.items():
        st, cur = _stats(diffs), bool(ctl.get(sid).get("scale_out"))
        if st["n"] < 40:
            continue
        want = True if st["t"] >= 2 else False if st["t"] <= 0 else cur
        if want != cur:
            why = f"scale-out vs plain bracket over {st['n']} replayed decisions: {st['mean']:+.3%} per trade, t {st['t']:.1f}"
            ctl.update(sid, {"scale_out": want, "auto_note": why}, "learning:scale_out")
            changes.append({"id": f"scaleout:{sid}", "text": f"{sid} scale-out {'on' if want else 'off'}",
                            "from": "on" if cur else "off", "to": "on" if want else "off", "why": why})
    return changes


STEP = {"1m": 60, "5m": 300, "15m": 900}


def scalp_search(fetch: Callable, symbols: List[str], fee_bps: float, now: float,
                 promoted_path: Optional[Path] = None, progress: Callable[[str], None] = lambda _t: None) -> Dict[str, Any]:
    from cryptoscope.desk.strategy_lab import REGIME_STRATEGIES, SCALPERS
    keys = list(SCALPERS) + [k for k in REGIME_STRATEGIES if k.split("@")[0] in SCALPERS]
    return gate_search(fetch, symbols, fee_bps, now, (("5m", 30), ("1m", 7)), keys, promoted_path, progress, "scalper")


def strategy_search(fetch: Callable, symbols: List[str], fee_bps: float, now: float,
                    promoted_path: Optional[Path] = None, progress: Callable[[str], None] = lambda _t: None) -> Dict[str, Any]:
    from cryptoscope.desk.strategy_lab import REGIME_STRATEGIES, STRATEGIES
    return gate_search(fetch, symbols, fee_bps, now, (("15m", 60),), list(STRATEGIES) + list(REGIME_STRATEGIES),
                       promoted_path, progress, "strategy")


def gate_search(fetch: Callable, symbols: List[str], fee_bps: float, now: float, plan, keys: List[str],
                promoted_path: Optional[Path], progress: Callable[[str], None], name: str) -> Dict[str, Any]:
    from cryptoscope.desk.strategy_lab import record_promotions, regime_labels, run_lab
    tested, passed, regimes = 0, [], {}
    for iv, days in plan:
        for sym in symbols:
            progress(f"{name} search {sym} {iv}")
            try:
                c = fetch(sym, iv, now - days * 86400, now - 60)
                c = [b for b in c if b["open_time"] + STEP[iv] <= now]
                if iv == "15m" and c:
                    regimes[sym] = regime_labels(c)[-1]
                res = run_lab(c, iv, fee_bps=fee_bps, only=keys, catalog=False, detail=False)   # only the gate is read
            except Exception as exc:
                logger.warning("scalper search %s %s failed: %s", sym, iv, exc)
                continue
            if res.get("status") != "OK":
                continue
            record_promotions(res, sym, path=promoted_path, keys=set(keys))
            tested += len(res.get("results", []))
            passed += [f"{sym}:{iv}:{r['key']}" for r in res.get("results", []) if r.get("gate", {}).get("passed")]
            ranked = sorted((r for r in res.get("results", []) if r.get("gate")), key=lambda r: -(r["gate"].get("expectancy") or -9))
            regimes.setdefault("best", {})[f"{sym}:{iv}"] = [{"key": r["key"], "expectancy": r["gate"].get("expectancy"),
                                                              "oos_trades": r["gate"].get("oos_trades")} for r in ranked[:3]]
    return {"at": now, "tested": tested, "passed": passed, "symbols": symbols, "regime_now": {k: v for k, v in regimes.items() if k != "best"},
            "closest": regimes.get("best", {})}


def run(agent, now: float, progress: Callable[[str], None] = lambda _t: None) -> Dict[str, Any]:
    """All steps; one failing step never stops the others. Returns a summary and the list of changes."""
    from cryptoscope.execution import paper_capital as pc
    from cryptoscope.execution.controllers import Controllers
    rt = agent.runtime
    ctl = Controllers(rt / "controllers.json")
    out: Dict[str, Any] = {"changes": []}
    since = max(pc.account_start() or 0.0, now - LOOKBACK_S)
    try:
        by = closed_by_strategy(rt / "trading_journal.db", since)
        out["strategies"] = {k: {kk: round(vv, 6) for kk, vv in _stats(v).items()} for k, v in by.items()}
        try:
            mode = str(json.loads((rt / "fleet_control.json").read_text(encoding="utf-8")).get("mode") or "")
        except (OSError, ValueError):
            mode = ""
        out["changes"] += edge_and_decay(ctl, by, float(pc.limit("max_order_pct", 0.05)), now=now, mode=mode)
    except Exception as exc:
        out["edge_error"] = f"{type(exc).__name__}: {exc}"[:200]
    try:
        progress("market regime")
        prev = ctl.regime().get("regime")
        out["regime"] = regime(agent.fetch, rt / "regime.json", now)
        if out["regime"].get("regime") and out["regime"]["regime"] != prev:
            out["changes"].append({"id": "regime", "text": f"market regime {out['regime']['regime']}", "from": prev or "-",
                                   "to": out["regime"]["regime"], "why": f"BTC 4h jump model; strategy budgets x{out['regime']['budget_factor']:g}"})
    except Exception as exc:
        out["regime_error"] = f"{type(exc).__name__}: {exc}"[:200]
    try:
        out["changes"] += scale_out_choice(ctl, agent.rows())
    except Exception as exc:
        out["scale_out_error"] = f"{type(exc).__name__}: {exc}"[:200]
    state_file = rt / "adapt_state.json"
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    if now - float(state.get("scalp_search_at", 0)) >= SCALP_EVERY_S:
        try:
            syms = json.loads((rt / "fleet_control.json").read_text(encoding="utf-8")).get("symbols", [])[:6]
        except (OSError, ValueError):
            syms = []
        if syms:
            res = scalp_search(agent.fetch, syms, max(10.0, agent.fee * 1e4), now, rt / "promoted_strategies.json", progress)
            state.update(scalp_search_at=now, scalp_search=res)
            if res["passed"]:
                out["changes"].append({"id": "scalp", "text": f"{len(res['passed'])} scalper(s) passed the gate",
                                       "from": "-", "to": "PROMOTED", "why": ", ".join(res["passed"])[:300]})
    if now - float(state.get("strategy_search_at", 0)) >= SCALP_EVERY_S:
        try:
            syms = json.loads((rt / "fleet_control.json").read_text(encoding="utf-8")).get("symbols", [])[:8]
        except (OSError, ValueError):
            syms = []
        if syms:
            res = strategy_search(agent.fetch, syms, max(10.0, agent.fee * 1e4), now, rt / "promoted_strategies.json", progress)
            state.update(strategy_search_at=now, strategy_search=res)
            if res["passed"]:
                out["changes"].append({"id": "strategies", "text": f"{len(res['passed'])} strategy(ies) passed the gate today",
                                       "from": "-", "to": "PROMOTED", "why": ", ".join(res["passed"])[:300]})
    if now - float(state.get("interval_scout_at", 0)) >= SCALP_EVERY_S:
        try:
            syms = json.loads((rt / "fleet_control.json").read_text(encoding="utf-8")).get("symbols", [])[:6]
        except (OSError, ValueError):
            syms = []
        if syms:
            try:
                from cryptoscope.desk.interval_scout import run_scout
                rep = run_scout(syms, fetch=agent.fetch, fee_bps=max(10.0, agent.fee * 1e4), now=now,
                                promoted_path=rt / "promoted_strategies.json", report_path=rt / "interval_scout.json",
                                progress=progress)
                best = {s: c["recommendation"]["interval"] for s, c in rep["coins"].items()}
                state.update(interval_scout_at=now, interval_scout={"at": now, "best": best, "runtime": rep["runtime"],
                                                                    "by_interval": rep["by_interval"]})
                found = {s: iv for s, iv in best.items() if iv}
                if found:
                    out["changes"].append({"id": "interval_scout", "text": f"{len(found)} coin(s) have an interval that passed the gate",
                                           "from": "-", "to": "PROMOTED", "why": ", ".join(f"{s}:{iv}" for s, iv in found.items())[:300]})
            except Exception as exc:
                out["interval_scout_error"] = f"{type(exc).__name__}: {exc}"[:200]
    if now - float(state.get("decision_model_at", 0)) >= 6 * 3600:
        try:
            progress("decision models")
            from cryptoscope.learning.decision_model import DecisionModel, evaluate_meta_models
            rows = agent.rows()
            prev = DecisionModel(rt).status().get("enforced")
            dm = DecisionModel(rt).train(rows, now)
            meta = evaluate_meta_models(rt / "trading_journal.db", rows, rt / "meta_enforce.json", now)
            state.update(decision_model_at=now, decision_model={k: v for k, v in dm.items() if k not in ("vocab", "method")},
                         meta_models=meta)
            if bool(dm.get("enforced")) != bool(prev):
                out["changes"].append({"id": "decision_model", "text": "ZILLERS decision model " + ("ENFORCED" if dm.get("enforced") else "shadow"),
                                       "from": "on" if prev else "off", "to": "on" if dm.get("enforced") else "off",
                                       "why": (dm.get("evidence") or {}).get("why", dm.get("status", ""))})
        except Exception as exc:
            out["decision_model_error"] = f"{type(exc).__name__}: {exc}"[:200]
    if os.environ.get("ZILLERS_FACTOR_AGENT", "1") != "0" and now - float(state.get("factor_agent_at", 0)) >= SCALP_EVERY_S:
        # RD-Agent-style factor mining: the local LLM proposes, the ledger's Bonferroni bar judges (research only)
        try:
            progress("factor agent")
            from cryptoscope.desk.feed import fetch_klines
            from cryptoscope.research import factor_agent as fa
            try:
                from cryptoscope.desk.strategy_discovery import ollama_ask
                ask = ollama_ask(timeout=120)
            except Exception:
                ask = None
            res = fa.run(fetch_klines, "1d", rounds=2, per_round=6, ask=ask, ledger_path=rt / "factor_agent.json",
                         progress=progress)
            passed = [r["expr"] for r in res["added"] if r["passed"]]
            state.update(factor_agent_at=now, factor_agent={"at": now, "added": len(res["added"]), "passed": passed,
                                                            "source": res["source"], "trials": res["summary"]["trials"]})
            if passed:
                out["changes"].append({"id": "factor_agent", "text": f"{len(passed)} new factor(s) cleared the Bonferroni bar",
                                       "from": "-", "to": "CANDIDATE", "why": "; ".join(passed)[:300]})
        except Exception as exc:
            state["factor_agent_at"] = now          # a failing day is retried tomorrow, not every adapt step
            out["factor_agent_error"] = f"{type(exc).__name__}: {exc}"[:200]
    if os.environ.get("ZILLERS_FUND_PROFILE", "apply").lower() not in ("off", "0") and \
            os.environ.get("ZILLERS_FUND_MARKET_REFRESH", "1") != "0" and \
            now - float(state.get("fund_market_at", 0)) >= 6 * 3600:
        # liquidity, spread and volatility of the fleet's coins for the fund-size profile (execution/fund_profile.py)
        try:
            from cryptoscope.execution import fund_profile as fp
            try:
                syms = list(json.loads((rt / "fleet_control.json").read_text(encoding="utf-8")).get("symbols") or [])
            except (OSError, ValueError):
                syms = []
            res = fp.refresh(syms or ["BTCUSDT", "ETHUSDT", "SOLUSDT"], rt / "fund_market.json")
            prof = fp.build(pc.capital_usdt(), fp.load_market(rt / "fund_market.json"))
            prev = (state.get("fund_profile") or {}).get("tier")
            state.update(fund_market_at=now, fund_profile={"at": now, "coins": res["coins"], "tier": prof["tier"],
                                                           "max_positions": prof["max_positions"],
                                                           "order_usd": prof["order_usd"], "notes": prof["notes"]})
            if prev and prev != prof["tier"]:
                out["changes"].append({"id": "fund_tier", "text": f"fund profile {prof['tier']}", "from": prev,
                                       "to": prof["tier"], "why": "; ".join(prof["notes"])[:300]})
        except Exception as exc:
            state["fund_market_at"] = now
            out["fund_profile_error"] = f"{type(exc).__name__}: {exc}"[:200]
    out["fund_profile"] = state.get("fund_profile")
    out["factor_agent"] = state.get("factor_agent")
    out["decision_model"] = state.get("decision_model")
    out["meta_models"] = state.get("meta_models")
    out["scalp_search"] = state.get("scalp_search")
    out["strategy_search"] = state.get("strategy_search")
    out["interval_scout"] = state.get("interval_scout")
    state["last"] = {k: v for k, v in out.items() if k != "changes"}
    state["last"]["at"] = now
    _write_json(state_file, state)
    for c in out["changes"]:
        c.setdefault("at", now)
    return out
