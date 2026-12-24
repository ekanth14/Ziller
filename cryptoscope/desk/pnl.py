"""P&L dashboard data: one read-only view over everything that can make or lose money.

Sources (all opened read-only; a missing database simply contributes nothing):
- work/runtime/trading_journal.db      fleet pipeline: signals, intents, debates, risk decisions,
                                        orders, fills, closed positions (realised P&L)
- work/runtime/orchestrator_execution.db fleet open positions (marked to the live price -> unrealised)
- PaperBotManager.list()               grid / DCA paper bots (equity vs investment)

Formulas
- Realised P&L       = sum(pnl_usd) of closed fleet positions (net of the fees the execution layer booked)
- Unrealised P&L     = (mark - entry) x qty for each open long
- Win rate           = winners / closed trades
- Profit factor      = gross wins / |gross losses|
- Expectancy         = mean pnl_usd per closed trade
- Equity curve       = starting NAV + cumulative realised P&L (in close order)
- Max drawdown       = min over the curve of equity / running peak - 1
"""
from __future__ import annotations

import json
import sqlite3
import time
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

DAY = 86400


def _ro(path: Path) -> Optional[sqlite3.Connection]:
    if not Path(path).is_file():
        return None
    conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _rows(conn, sql, args=()) -> List[Dict[str, Any]]:
    if conn is None:
        return []
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    except sqlite3.Error:
        return []


def _scalar(conn, sql, default=0):
    if conn is None:
        return default
    try:
        v = conn.execute(sql).fetchone()[0]
        return default if v is None else v
    except sqlite3.Error:
        return default


def load_tier_log(path: Path) -> List[Dict[str, Any]]:
    """Autopilot launch records [{at, tiers: {symbol: tier}}], oldest first (missing file -> [])."""
    out = []
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            rec = json.loads(line)
            out.append({"at": float(rec["at"]), "tiers": dict(rec.get("tiers") or {})})
        except (ValueError, KeyError, TypeError):
            continue
    return sorted(out, key=lambda r: r["at"])


def tier_for(symbol: str, ts: float, log: List[Dict[str, Any]]) -> str:
    """Tier of the most recent autopilot launch at or before ts that included the symbol."""
    tier = "UNKNOWN"
    for rec in log:
        if rec["at"] > ts:
            break
        if symbol in rec["tiers"]:
            tier = rec["tiers"][symbol]
    return tier


def by_tier(closed: List[Dict[str, Any]], log: List[Dict[str, Any]], start_nav: float) -> List[Dict[str, Any]]:
    """Split closed trades by scanner tier, so a tier that loses money can be switched off."""
    groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for t in closed:
        groups[tier_for(t["symbol"], float(t["timestamp"]), log)].append(t)
    keep = ("trades", "wins", "realized", "win_rate", "breakeven_win_rate", "profit_factor", "expectancy")
    order = {"TREND": 0, "SHORT_TERM": 1, "POTENTIAL": 2}
    return [{"tier": k, **{f: s[f] for f in keep}}
            for k, s in sorted(((k, trade_stats(v, start_nav)) for k, v in groups.items()),
                               key=lambda kv: order.get(kv[0], 9))]


def _meta_label(closed, meta_rows):
    from cryptoscope.agents.decision_models import enforce_enabled, min_probability
    return meta_label_report(closed, meta_rows, min_probability(), enforce_enabled())


def meta_label_report(closed: List[Dict[str, Any]], labels: List[Dict[str, Any]], min_p: float = 0.5,
                      enforced: bool = False, needed: int = 100) -> Dict[str, Any]:
    """Would the THX-02 / Laya veto have helped? Compare closed trades the models said take vs skip.

    Each closed trade is matched to the latest meta-label answer for its coin given before the trade
    opened (close time - holding time, +2 min slack for the debate). Trades with no answer are 'no opinion'.
    """
    by_sym: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in sorted(labels, key=lambda r: r["timestamp"]):
        by_sym[r["symbol"]].append(r)

    def label_for(t):
        opened = float(t["timestamp"]) - float(t.get("duration_seconds") or 0) + 120
        best = None
        for r in by_sym.get(t["symbol"], []):
            if r["timestamp"] > opened:
                break
            best = r
        return best

    matched = [(t, label_for(t)) for t in closed]
    keep = ("trades", "win_rate", "expectancy", "realized")
    rows = []
    for model, col in (("THX-02 + Laya", "mean_p"), ("THX-02", "thx02_p"), ("Laya", "laya_p")):
        groups: Dict[str, List[Dict[str, Any]]] = {"take": [], "skip": [], "no opinion": []}
        for t, lab in matched:
            p = None if lab is None else lab.get(col)
            groups["no opinion" if p is None else ("take" if p >= min_p else "skip")].append(t)
        for g, ts in groups.items():
            s = trade_stats(ts, 0.0)
            rows.append({"model": model, "group": g, **{k: s[k] for k in keep}})
    take = next(r for r in rows if r["model"] == "THX-02 + Laya" and r["group"] == "take")
    skip = next(r for r in rows if r["model"] == "THX-02 + Laya" and r["group"] == "skip")
    judged = take["trades"] + skip["trades"]
    if judged < needed:
        verdict = f"Keep shadow mode: {judged}/{needed} closed trades have a model answer."
    elif (skip["expectancy"] or 0) < 0 and (skip["expectancy"] or 0) < (take["expectancy"] or 0):
        verdict = (f"Skipped trades averaged {skip['expectancy']:+.2f} USDT vs {take['expectancy']:+.2f} for taken: "
                   "the veto would have helped. Enforce with ZILLERS_META_ENFORCE=1 if you agree.")
    else:
        verdict = "The models' skips did not pick out worse trades: keep shadow mode."
    return {"min_p": min_p, "enforced": enforced, "answered": len(labels), "judged": judged, "needed": needed,
            "rows": rows, "verdict": verdict}


def trade_stats(closed: List[Dict[str, Any]], start_nav: float) -> Dict[str, Any]:
    pnls = [float(t["pnl_usd"]) for t in closed]
    wins, losses = [p for p in pnls if p > 0], [p for p in pnls if p <= 0]
    gross_win, gross_loss = sum(wins), sum(losses)
    equity, peak, max_dd, curve = start_nav, start_nav, 0.0, []
    for t in sorted(closed, key=lambda r: r["timestamp"]):
        equity += float(t["pnl_usd"])
        peak = max(peak, equity)
        max_dd = min(max_dd, equity / peak - 1 if peak else 0.0)
        curve.append({"time": int(t["timestamp"]), "equity": round(equity, 4)})
    streak, kind = 0, None
    for p in reversed([float(t["pnl_usd"]) for t in sorted(closed, key=lambda r: r["timestamp"])]):
        k = "win" if p > 0 else "loss"
        if kind in (None, k):
            kind, streak = k, streak + 1
        else:
            break
    avg_w = gross_win / len(wins) if wins else 0.0
    avg_l = -gross_loss / len(losses) if losses else 0.0
    # Win rate needed to break even given the average win/loss size (below this the bot loses money).
    breakeven = avg_l / (avg_w + avg_l) if (avg_w + avg_l) > 0 else None
    mean = sum(pnls) / len(pnls) if pnls else 0.0
    sd = (sum((p - mean) ** 2 for p in pnls) / (len(pnls) - 1)) ** 0.5 if len(pnls) > 1 else 0.0
    return {
        "breakeven_win_rate": breakeven,
        "sharpe_per_trade": mean / sd if sd > 0 else None,   # per-trade, not annualised
        "trades": len(pnls), "wins": len(wins), "losses": len(losses),
        "realized": gross_win + gross_loss, "gross_win": gross_win, "gross_loss": gross_loss,
        "win_rate": len(wins) / len(pnls) if pnls else None,
        "profit_factor": gross_win / -gross_loss if gross_loss < 0 else None,
        "expectancy": sum(pnls) / len(pnls) if pnls else None,
        "avg_win": gross_win / len(wins) if wins else None,
        "avg_loss": gross_loss / len(losses) if losses else None,
        "best": max(pnls) if pnls else None, "worst": min(pnls) if pnls else None,
        "avg_hold_s": sum(float(t["duration_seconds"]) for t in closed) / len(closed) if closed else None,
        "max_drawdown": max_dd, "curve": curve,
        "streak": {"kind": kind, "count": streak} if kind else None,
    }


def risk_of_ruin(closed: List[Dict[str, Any]], start_nav: float, sims: int = 2000, horizon: int = 100,
                 seed: int = 7) -> Dict[str, Any]:
    """Monte Carlo of the account's own trades: draw `horizon` trades at random (with replacement) from the closed
    trades' returns on equity, `sims` times, and report the spread of outcomes. It shows the range luck alone
    could produce with the same trade distribution; it does not predict the market."""
    import random
    rets = [float(t["pnl_usd"]) / start_nav for t in closed if start_nav > 0]
    if len(rets) < 20:
        return {"status": "INSUFFICIENT_DATA", "trades": len(rets), "required": 20}
    rng = random.Random(seed)
    finals, dds = [], []
    for _ in range(sims):
        eq, peak, dd = 1.0, 1.0, 0.0
        for _ in range(horizon):
            eq *= 1 + rng.choice(rets)
            if eq <= 0:
                eq, dd = 0.0, -1.0
                break
            peak = max(peak, eq)
            dd = min(dd, eq / peak - 1)
        finals.append(eq - 1)
        dds.append(dd)
    finals.sort()
    dds.sort()
    q = lambda xs, p: xs[min(len(xs) - 1, max(0, int(p * len(xs))))]  # noqa: E731
    return {"status": "OK", "trades_sampled": len(rets), "horizon": horizon, "sims": sims,
            "final_return": {"p05": q(finals, 0.05), "p50": q(finals, 0.5), "p95": q(finals, 0.95)},
            "max_drawdown": {"p50": q(dds, 0.5), "p05": q(dds, 0.05)},
            "p_loss": sum(1 for f in finals if f < 0) / sims,
            "p_drawdown_20": sum(1 for d in dds if d <= -0.2) / sims,
            "p_ruin_50": sum(1 for f in finals if f <= -0.5) / sims}


def by_hour_weekday(closed: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Realised P&L by the UTC hour and weekday each trade CLOSED (the fleet runs 24/7; find hours worth avoiding)."""
    import datetime as _dt
    hours: Dict[int, Dict[str, float]] = {}
    days: Dict[int, Dict[str, float]] = {}
    for t in closed:
        d = _dt.datetime.fromtimestamp(float(t["timestamp"]) - float(t.get("duration_seconds") or 0), _dt.timezone.utc)
        for book, key in ((hours, d.hour), (days, d.weekday())):
            r = book.setdefault(key, {"trades": 0, "wins": 0, "pnl": 0.0})
            r["trades"] += 1
            r["wins"] += float(t["pnl_usd"]) > 0
            r["pnl"] += float(t["pnl_usd"])
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    return {"by_hour": [{"hour": h, **v, "win_rate": v["wins"] / v["trades"]} for h, v in sorted(hours.items())],
            "by_weekday": [{"day": names[k], **v, "win_rate": v["wins"] / v["trades"]} for k, v in sorted(days.items())]}


def _india_tax(closed: List[Dict[str, Any]]) -> Dict[str, Any]:
    try:
        from cryptoscope.desk.india_tax import summary
        return summary(closed)
    except Exception as exc:  # the tax view is informational; the P&L page still renders without it
        return {"status": "UNAVAILABLE", "error": type(exc).__name__}


def build_pnl(runtime_dir: Path, paper_bots: Optional[List[Dict[str, Any]]] = None,
              price: Optional[Callable[[str], float]] = None, start_nav: float = 10_000.0,
              now: Optional[float] = None, since: Optional[float] = None) -> Dict[str, Any]:
    """`since`: start of the current paper account (cryptoscope/execution/paper_capital.py). Trades opened before
    it belong to a previous account: they stay in the lists but do not count towards this account's equity."""
    now = time.time() if now is None else now
    runtime_dir = Path(runtime_dir)
    paper_bots = paper_bots or []

    with closing(_ro(runtime_dir / "trading_journal.db") or sqlite3.connect(":memory:")) as jr:
        jr.row_factory = sqlite3.Row
        all_closed = _rows(jr, "SELECT * FROM positions_closed ORDER BY timestamp")
        closed = [t for t in all_closed if since is None
                  or float(t["timestamp"]) - float(t.get("duration_seconds") or 0) >= since]
        fees = float(_scalar(jr, f"SELECT sum(fee_usd) FROM fills WHERE timestamp >= {float(since or 0)!r}", 0.0))
        recent_fills = _rows(jr, "SELECT timestamp, symbol, side, fill_price, quantity, fee_usd, slippage_pct "
                                 "FROM fills ORDER BY timestamp DESC LIMIT 25")
        funnel = {
            "signals": _scalar(jr, "SELECT count(*) FROM signals"),
            "intents": _scalar(jr, "SELECT count(*) FROM trade_intents"),
            "debates": _scalar(jr, "SELECT count(*) FROM debates"),
            "debate_approved": _scalar(jr, "SELECT count(*) FROM debates WHERE upper(verdict) IN ('APPROVE','APPROVED')"),
            "risk_approved": _scalar(jr, "SELECT count(*) FROM risk_decisions WHERE decision='APPROVED'"),
            "risk_vetoed": _scalar(jr, "SELECT count(*) FROM risk_decisions WHERE decision='VETOED'"),
            "orders": _scalar(jr, "SELECT count(*) FROM orders"),
            "fills": _scalar(jr, "SELECT count(*) FROM fills"),
            "closed": len(closed),
        }
        vetoes: Counter = Counter()
        for r in _rows(jr, "SELECT veto_reasons FROM risk_decisions WHERE decision='VETOED' ORDER BY timestamp DESC LIMIT 500"):
            for reason in str(r["veto_reasons"] or "").split("; "):
                if not reason:
                    continue
                vetoes[str(reason).split(":", 1)[0].split(" (", 1)[0][:60]] += 1
        last_signal = _scalar(jr, "SELECT max(timestamp) FROM signals", None)
        meta_rows = _rows(jr, "SELECT timestamp, symbol, thx02_p, laya_p, mean_p FROM meta_labels ORDER BY timestamp")

    with closing(_ro(runtime_dir / "orchestrator_execution.db") or sqlite3.connect(":memory:")) as ex:
        ex.row_factory = sqlite3.Row
        open_rows = _rows(ex, "SELECT symbol, side, quantity, entry_price, stop_price, target_price, created_at, mode FROM positions")

    open_positions, unrealized = [], 0.0
    for p in open_rows:
        mark = None
        if price:
            try:
                mark = float(price(p["symbol"]))
            except Exception:
                mark = None
        qty, entry = float(p["quantity"]), float(p["entry_price"])
        upnl = (mark - entry) * qty if mark is not None else None
        previous = since is not None and float(p.get("created_at") or 0) < since
        if not previous:
            unrealized += upnl or 0.0
        open_positions.append({**p, "previous_account": previous, "mark": mark, "value": mark * qty if mark is not None else None,
                               "upnl": upnl, "upnl_pct": mark / entry - 1 if mark is not None and entry else None,
                               "to_stop_pct": p["stop_price"] / mark - 1 if mark and p.get("stop_price") else None,
                               "to_target_pct": p["target_price"] / mark - 1 if mark and p.get("target_price") else None})

    stats = trade_stats(closed, start_nav)
    periods = {}
    for name, secs in (("today", None), ("7d", 7 * DAY), ("30d", 30 * DAY)):
        cut = now - (now % DAY) if secs is None else now - secs
        sel = [t for t in closed if t["timestamp"] >= cut]
        periods[name] = {"pnl": sum(float(t["pnl_usd"]) for t in sel), "trades": len(sel)}
    periods["all"] = {"pnl": stats["realized"], "trades": stats["trades"]}

    by_symbol: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"pnl": 0.0, "trades": 0, "wins": 0})
    by_reason: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"pnl": 0.0, "trades": 0})
    daily: Dict[int, float] = defaultdict(float)
    for t in closed:
        s = by_symbol[t["symbol"]]
        s["pnl"] += float(t["pnl_usd"]); s["trades"] += 1; s["wins"] += float(t["pnl_usd"]) > 0
        r = by_reason[t["exit_reason"]]
        r["pnl"] += float(t["pnl_usd"]); r["trades"] += 1
        daily[int(t["timestamp"] // DAY * DAY)] += float(t["pnl_usd"])

    bots_pnl = sum(float(b.get("pnl") or 0) for b in paper_bots)
    bots_invested = sum(float((b.get("config") or {}).get("investment") or 0) for b in paper_bots)
    fleet_equity = start_nav + stats["realized"] + unrealized
    return {
        "status": "OK", "generated_at": now, "start_nav": start_nav, "account_since": since,
        "previous_account_trades": len(all_closed) - len(closed),
        "totals": {
            "net": stats["realized"] + unrealized + bots_pnl,
            "fleet_realized": stats["realized"], "fleet_unrealized": unrealized, "paper_bots": bots_pnl,
            "fees": fees, "fleet_equity": fleet_equity, "fleet_return": fleet_equity / start_nav - 1,
            "exposure": sum(p["value"] or 0 for p in open_positions if not p["previous_account"]),
            "bots_invested": bots_invested, "bots_return": bots_pnl / bots_invested if bots_invested else None,
        },
        "periods": periods,
        "stats": {k: v for k, v in stats.items() if k != "curve"},
        "equity_curve": stats["curve"],
        "daily": [{"time": d, "pnl": round(v, 4)} for d, v in sorted(daily.items())],
        "by_symbol": sorted(({"symbol": k, **v} for k, v in by_symbol.items()), key=lambda r: r["pnl"]),
        "meta_label": _meta_label(closed, meta_rows),
        "india_tax": _india_tax(closed),
        "risk_of_ruin": risk_of_ruin(closed, start_nav),
        **by_hour_weekday(closed),
        "by_tier": by_tier(closed, load_tier_log(runtime_dir / "scanner_tiers.jsonl"), start_nav),
        "by_exit_reason": sorted(({"reason": k, **v} for k, v in by_reason.items()), key=lambda r: r["pnl"]),
        "open_positions": open_positions,
        "recent_trades": [dict(t) for t in all_closed[-25:]][::-1],
        "recent_fills": recent_fills,
        "paper_bots": [{k: b.get(k) for k in ("id", "kind", "symbol", "status", "equity", "pnl", "pnl_pct",
                                                "realized", "fees", "fills", "hold_pnl_pct")}
                       | {"investment": (b.get("config") or {}).get("investment")} for b in paper_bots],
        "funnel": funnel,
        "top_vetoes": [{"reason": k, "count": v} for k, v in vetoes.most_common(8)],
        "last_signal_at": last_signal,
    }


TZ_OFFSETS = {"UTC": 0, "IST": 19800}


def build_short(runtime_dir: Path, prices: Callable[[List[str]], Dict[str, float]], start_nav: float,
                since: Optional[float] = None, rate: Optional[float] = None, now: Optional[float] = None,
                tz: str = "IST") -> Dict[str, Any]:
    """The account in a few numbers for the phone, the same as on the P&L page (without the grid and DCA bots, which the
    phone neither starts nor stops), in rupees when `rate` is known, else in dollars:
    closed  {mode: [P&L, trades, P&L today, trades today]}, by the buy that opened the trade
    won     how many of the closed trades made money
    open    what the open trades would add right now; None while a price is missing, never "nothing"
    days    [P&L, trades] of the last seven days by closing time, today (`day`, counted from 1 January 1970) last
    Books that exist but cannot be read raise sqlite3.Error: they are not empty books."""
    now, runtime_dir, k = time.time() if now is None else now, Path(runtime_dir), rate or 1.0
    today = int((now + TZ_OFFSETS[tz]) // DAY)
    money = lambda usd: round(usd * k, 2)  # noqa: E731

    def read(name: str, sql: str, *args) -> List[Any]:
        conn = _ro(runtime_dir / name)
        if conn is None:
            return []
        with closing(conn):
            return conn.execute(sql, args).fetchall()

    closed: Dict[str, List[float]] = {}
    days, won = [[0.0, 0] for _ in range(7)], 0
    # The journal has no mode for a closed trade. Its buy has: only the paper engine numbers its stops "paper_stop_...".
    # The buy is the coin's last one up to the opening; both times are noted within a second of each other.
    for at, usd, stop in read("trading_journal.db", """
            SELECT c.timestamp, c.pnl_usd, (SELECT f.stop_order_id FROM fills f WHERE f.symbol = c.symbol AND upper(f.side) = 'BUY'
                                            AND f.timestamp <= c.timestamp - c.duration_seconds + 5 ORDER BY f.timestamp DESC LIMIT 1)
            FROM positions_closed c WHERE c.timestamp - c.duration_seconds >= ? ORDER BY c.timestamp""", since or 0.0):
        ago = today - int((at + TZ_OFFSETS[tz]) // DAY)
        book = closed.setdefault("PAPER" if str(stop or "").startswith("paper_stop_") else "TESTNET", [0.0, 0, 0.0, 0])
        won += usd > 0
        book[0] += usd
        book[1] += 1
        if ago == 0:
            book[2] += usd
            book[3] += 1
        if 0 <= ago < 7:
            days[6 - ago][0] += usd
            days[6 - ago][1] += 1
    held = read("orchestrator_execution.db", "SELECT symbol, quantity, entry_price FROM positions WHERE created_at >= ?", since or 0.0)
    marks = prices([coin for coin, _, _ in held]) if held else {}
    known = all(marks.get(coin) for coin, _, _ in held)
    return {"cur": "INR" if rate else "USD", "start": money(start_nav),
            "since": None if since is None else int((since + TZ_OFFSETS[tz]) // DAY), "day": today,
            "closed": {mode: [money(b[0]), b[1], money(b[2]), b[3]] for mode, b in closed.items()}, "won": won,
            "open": money(sum((marks[coin] - entry) * quantity for coin, quantity, entry in held)) if known else None,
            "days": [[money(usd), n] for usd, n in days]}


def build_daily(runtime_dir: Path, sign_ins: Optional[List[Dict[str, Any]]] = None, tz: str = "UTC",
                since: Optional[float] = None, now: Optional[float] = None, days: int = 90) -> Dict[str, Any]:
    """One row per calendar day in `tz` (IST or UTC), newest first: the fleet's closed trades that day (realised P&L,
    wins / losses, win rate), fleet fees (journal fills), paper-bot fills and fees (paperbots.db), and the operator's
    first sign-in and last sign-out (`sign_ins` from AuthStore.sign_in_history). Read-only; nothing is estimated:
    a day without data for a column reports None. `since` marks days before the current paper account began."""
    now = time.time() if now is None else now
    runtime_dir = Path(runtime_dir)
    off = TZ_OFFSETS.get(str(tz).upper(), 0)
    tz = str(tz).upper() if str(tz).upper() in TZ_OFFSETS else "UTC"

    def key(ts: float) -> int:
        return int((float(ts) + off) // DAY * DAY)

    rows: Dict[int, Dict[str, Any]] = {}

    def row(ts: float) -> Dict[str, Any]:
        k = key(ts)
        if k not in rows:
            rows[k] = {"realized": 0.0, "trades": 0, "wins": 0, "losses": 0, "fees": 0.0, "fills": 0,
                       "bot_fills": 0, "bot_fees": 0.0, "login": None, "logins": 0, "logout": None, "logout_event": None}
        return rows[k]

    with closing(_ro(runtime_dir / "trading_journal.db") or sqlite3.connect(":memory:")) as jr:
        for t in _rows(jr, "SELECT timestamp, pnl_usd FROM positions_closed"):
            r, p = row(t["timestamp"]), float(t["pnl_usd"])
            r["realized"] += p; r["trades"] += 1
            r["wins" if p > 0 else "losses"] += 1
        for f in _rows(jr, "SELECT timestamp, fee_usd FROM fills"):
            r = row(f["timestamp"])
            r["fees"] += float(f["fee_usd"] or 0); r["fills"] += 1
    with closing(_ro(runtime_dir / "paperbots.db") or sqlite3.connect(":memory:")) as pb:
        for f in _rows(pb, "SELECT ts, fee FROM bot_fills"):
            r = row(f["ts"])
            r["bot_fees"] += float(f["fee"] or 0); r["bot_fills"] += 1
    for e in sorted(sign_ins or [], key=lambda e: e["ts"]):
        r = row(e["ts"])
        if e["event"] == "login":
            r["logins"] += 1
            r["login"] = r["login"] or float(e["ts"])
        elif e["event"] in ("logout", "expired", "revoked"):
            r["logout"], r["logout_event"] = float(e["ts"]), e["event"]

    out = []
    for k in sorted(rows, reverse=True)[:max(1, int(days))]:
        r = rows[k]
        start = k - off   # UTC epoch of local midnight
        out.append({**r, "date": time.strftime("%Y-%m-%d", time.gmtime(k)), "day_start": start,
                    "realized": round(r["realized"], 6), "fees": round(r["fees"], 6), "bot_fees": round(r["bot_fees"], 6),
                    "win_rate": r["wins"] / r["trades"] if r["trades"] else None,
                    "previous_account": since is not None and start + DAY <= since,
                    "today": key(now) == k})
    return {"status": "OK", "tz": tz, "generated_at": now, "account_since": since, "days": out,
            "sign_ins_recorded": bool(sign_ins)}
