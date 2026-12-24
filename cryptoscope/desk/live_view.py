"""Live Tradebot view: what the fleet is trading right now, per coin, from real data only.

Sources (read-only):
- FleetManager.status()              which coins the running fleet trades (PAPER / TESTNET)
- orchestrator_execution.db          open positions (stop / target / opened at)
- trading_journal.db                 fills, closed trades, last signal / debate / meta-label / risk decision
- Binance public REST                last price for all traded coins in ONE request (cached 1 s), 24h stats (cached 30 s)

Position size and entry come from the journal's BUY fills since the coin's last close (volume-weighted),
not from the execution row alone: before the one-position-per-coin fix, extra buys overwrote that row.
Nothing here is simulated or invented; a coin with no data shows "—".
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ENDPOINTS = ("https://api.binance.com", "https://data-api.binance.vision")
EXIT_FEE = 0.001   # estimated taker fee on the exit (paper engine books 0.1% per side)


def _get(path: str, timeout: float = 6.0):
    last = None
    for base in ENDPOINTS:
        try:
            req = urllib.request.Request(base + path, headers={"User-Agent": "ZILLERS-Live/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed https hosts
                return json.loads(r.read().decode("utf-8"))
        except Exception as exc:
            last = exc
    raise RuntimeError(f"Binance unavailable: {type(last).__name__}")


class PriceCache:
    """Last price for many symbols in one call (1 s TTL) and 24h change (30 s TTL), shared by all viewers."""

    def __init__(self, fetch: Optional[Callable[[str], Any]] = None, ttl: float = 1.0, ttl_24h: float = 30.0):
        self.fetch, self.ttl, self.ttl_24h = fetch or _get, ttl, ttl_24h
        self._lock = threading.Lock()
        self._prices: Dict[str, float] = {}
        self._at = 0.0
        self._key: tuple = ()
        self._day: Dict[str, Dict[str, float]] = {}
        self._day_at = 0.0
        self.error: Optional[str] = None

    def _q(self, symbols) -> str:
        return urllib.parse.quote(json.dumps(sorted(symbols), separators=(",", ":")))

    def prices(self, symbols: List[str]) -> Dict[str, float]:
        key = tuple(sorted(set(symbols)))
        if not key:
            return {}
        with self._lock:
            if key == self._key and time.time() - self._at < self.ttl:
                return dict(self._prices)
            try:
                rows = self.fetch(f"/api/v3/ticker/price?symbols={self._q(key)}")
                self._prices = {r["symbol"]: float(r["price"]) for r in rows}
                self._at, self._key, self.error = time.time(), key, None
            except Exception as exc:
                self.error = type(exc).__name__
            return dict(self._prices)

    def day_stats(self, symbols: List[str]) -> Dict[str, Dict[str, float]]:
        key = sorted(set(symbols))
        if not key:
            return {}
        with self._lock:
            if time.time() - self._day_at < self.ttl_24h and set(key) <= set(self._day):
                return dict(self._day)
            try:
                rows = self.fetch(f"/api/v3/ticker/24hr?type=MINI&symbols={self._q(key)}")
                self._day = {r["symbol"]: {"open": float(r["openPrice"]), "high": float(r["highPrice"]),
                                           "low": float(r["lowPrice"]), "quote_volume": float(r["quoteVolume"])}
                             for r in rows}
                self._day_at = time.time()
            except Exception:
                pass
            return dict(self._day)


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


def _one(conn, sql, args=()) -> Optional[Dict[str, Any]]:
    r = _rows(conn, sql, args)
    return r[0] if r else None


def coin_book(runtime_dir: Path, symbol: str, fills_limit: int = 40, since: Optional[float] = None) -> Dict[str, Any]:
    """Everything the journal knows about one coin: open position, fills, closed trades, last decisions.

    `since`: start of the current paper account (cryptoscope/execution/paper_capital.py). Realised P&L, wins and
    fees count only trades opened after it; earlier trades stay listed as history of the previous account."""
    runtime_dir = Path(runtime_dir)
    with closing(_ro(runtime_dir / "orchestrator_execution.db") or sqlite3.connect(":memory:")) as ex, \
            closing(_ro(runtime_dir / "trading_journal.db") or sqlite3.connect(":memory:")) as jr:
        ex.row_factory = jr.row_factory = sqlite3.Row
        pos = _one(ex, "SELECT * FROM positions WHERE symbol=?", (symbol,))
        closed = _rows(jr, "SELECT * FROM positions_closed WHERE symbol=? ORDER BY timestamp DESC", (symbol,))
        last_close = max([float(c["timestamp"]) for c in closed] +
                         [float((_one(jr, "SELECT max(timestamp) t FROM fills WHERE symbol=? AND upper(side)='SELL'",
                                      (symbol,)) or {}).get("t") or 0.0)])
        fills = _rows(jr, "SELECT timestamp, side, fill_price, quantity, fee_usd, slippage_pct FROM fills "
                          "WHERE symbol=? ORDER BY timestamp DESC LIMIT ?", (symbol, fills_limit))
        open_buys = _rows(jr, "SELECT timestamp, fill_price, quantity, fee_usd FROM fills WHERE symbol=? AND upper(side)='BUY' "
                              "AND timestamp>? ORDER BY timestamp", (symbol, last_close))
        signal = _one(jr, "SELECT timestamp, direction, confidence, strategy_id, reasons FROM signals WHERE symbol=? "
                          "ORDER BY timestamp DESC LIMIT 1", (symbol,))
        debate = _one(jr, "SELECT timestamp, verdict, conviction_score, risk_summary FROM debates WHERE symbol=? "
                          "ORDER BY timestamp DESC LIMIT 1", (symbol,))
        meta = _one(jr, "SELECT timestamp, thx02_p, laya_p, mean_p, quality, enforced, vetoed FROM meta_labels "
                        "WHERE symbol=? ORDER BY timestamp DESC LIMIT 1", (symbol,))
        risk = _one(jr, "SELECT timestamp, decision, veto_reasons, position_size_usd FROM risk_decisions WHERE symbol=? "
                        "ORDER BY timestamp DESC LIMIT 1", (symbol,))
        counts = _one(jr, "SELECT (SELECT count(*) FROM signals WHERE symbol=?) signals, "
                          "(SELECT count(*) FROM debates WHERE symbol=?) debates, "
                          "(SELECT count(*) FROM risk_decisions WHERE symbol=? AND decision='APPROVED') approved",
                      (symbol, symbol, symbol)) or {}
        # the strategy behind the latest buy (fills -> orders -> trade_intents), shown on the tile
        opened_by = (_one(jr, "SELECT t.strategy_id s FROM fills f LEFT JOIN orders o ON o.order_id=f.order_id "
                              "LEFT JOIN trade_intents t ON t.intent_id=o.intent_id WHERE f.symbol=? AND upper(f.side)='BUY' "
                              "ORDER BY f.timestamp DESC LIMIT 1", (symbol,)) or {}).get("s") if pos else None
    position = None
    if pos:
        # A position opened in the current paper account owns no buy from before it. 6 Dec: the account was reset and
        # its open positions removed from the book (scripts/archive_paper_account.py --clear-open) with no SELL fill,
        # so a $272 CRCLB buy of the old account was added to the new $5 position and the tile read INVESTED Rs 25,812.
        if since is not None and float(pos["created_at"] or 0) >= since:
            open_buys = [b for b in open_buys if float(b["timestamp"]) >= since]
        qty = sum(float(b["quantity"]) for b in open_buys)
        if qty <= 0:                      # journal missing (older run): fall back to the execution row
            qty, entry, fees = float(pos["quantity"]), float(pos["entry_price"]), 0.0
        else:
            entry = sum(float(b["quantity"]) * float(b["fill_price"]) for b in open_buys) / qty
            fees = sum(float(b["fee_usd"] or 0) for b in open_buys)
        position = {"side": pos["side"], "quantity": qty, "entry": entry, "stop": pos["stop_price"],
                    "target": pos["target_price"],
                    "opened_at": float(open_buys[0]["timestamp"]) if open_buys else pos["created_at"], "mode": pos["mode"],
                    "entry_fees": fees, "fills": len(open_buys) or 1, "strategy": opened_by}
    if position is not None and since is not None:
        position["previous_account"] = float(position["opened_at"] or 0) < since
    mine = [c for c in closed if since is None or float(c["timestamp"]) - float(c.get("duration_seconds") or 0) >= since]
    wins = [c for c in mine if float(c["pnl_usd"]) > 0]
    return {
        "symbol": symbol, "position": position,
        "realized": sum(float(c["pnl_usd"]) for c in mine), "closed_trades": len(mine), "wins": len(wins),
        "previous_account": {"closed_trades": len(closed) - len(mine),
                             "realized": sum(float(c["pnl_usd"]) for c in closed) - sum(float(c["pnl_usd"]) for c in mine)},
        "fees_total": sum(float(f["fee_usd"] or 0) for f in fills if since is None or float(f["timestamp"]) >= since),
        "closed": closed[:20], "fills": fills,
        "last": {"signal": signal, "debate": debate, "meta": meta, "risk": risk},
        "counts": counts,
        # newest fill or close: the page reloads the chart's trade markers when this moves
        "last_trade_at": max([0.0] + ([float(fills[0]["timestamp"])] if fills else []) +
                             ([float(closed[0]["timestamp"])] if closed else [])) or None,
    }


FEED_TTL = 3.0          # the trades feed, pipeline counts and paper-bot rows are re-read at most every 3 s
BOOK_MAX_AGE = 5.0      # coin books are re-read when the fleet's databases change, and at least every 5 s
_feed_cache: Dict[tuple, tuple] = {}
_book_cache: Dict[tuple, tuple] = {}
_feed_lock = threading.Lock()


def _db_stamp(runtime_dir: Path, dbs=("trading_journal.db", "orchestrator_execution.db")) -> tuple:
    """Changes whenever the fleet (or a paper bot) writes one of these databases, WAL files included."""
    out = []
    for name in [n + suffix for n in dbs for suffix in ("", "-wal")]:
        try:
            st = (runtime_dir / name).stat()
            out.append((st.st_mtime_ns, st.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


def _books(runtime_dir: Path, symbols: List[str], since: Optional[float], now: float) -> Dict[str, Dict[str, Any]]:
    """coin_book for each symbol, shared by every viewer until the fleet writes something (a full read of 25 coins
    takes ~0.4 s; the stream sends a frame every second to each open page)."""
    key, stamp = (str(runtime_dir), since), _db_stamp(runtime_dir)
    with _feed_lock:
        hit = _book_cache.get(key)
    fresh = hit is not None and hit[0] == stamp and 0 <= now - hit[1] < BOOK_MAX_AGE
    books = dict(hit[2]) if fresh else {}
    missing = [s for s in symbols if s not in books]
    for s in missing:
        books[s] = coin_book(runtime_dir, s, since=since)
    if missing or not fresh:
        with _feed_lock:
            _book_cache[key] = (stamp, now if not fresh else hit[1], books)
    return books
VETO_CODE = re.compile(r"\b([A-Z][A-Z0-9_]{3,}):")


def recent_trades(runtime_dir: Path, limit: int = 40) -> List[Dict[str, Any]]:
    """Newest trades of every bot, newest first: the fleet's buys (with the strategy that proposed them), the fleet's
    closed positions (P&L, exit reason, time held) and the paper grid / DCA bots' fills."""
    runtime_dir, out = Path(runtime_dir), []
    with closing(_ro(runtime_dir / "trading_journal.db") or sqlite3.connect(":memory:")) as jr:
        jr.row_factory = sqlite3.Row
        for f in _rows(jr, "SELECT f.timestamp, f.symbol, upper(f.side) side, f.fill_price, f.quantity, f.fee_usd, "
                           "t.strategy_id FROM fills f LEFT JOIN orders o ON o.order_id=f.order_id "
                           "LEFT JOIN trade_intents t ON t.intent_id=o.intent_id ORDER BY f.timestamp DESC LIMIT ?", (limit,)):
            out.append({"ts": float(f["timestamp"]), "source": "fleet", "kind": f["side"], "symbol": f["symbol"],
                        "price": f["fill_price"], "qty": f["quantity"], "value": f["fill_price"] * f["quantity"],
                        "fee": f["fee_usd"], "strategy": f["strategy_id"]})
        for c in _rows(jr, "SELECT timestamp, symbol, entry_price, exit_price, quantity, pnl_usd, pnl_pct, "
                           "duration_seconds, exit_reason FROM positions_closed ORDER BY timestamp DESC LIMIT ?", (limit,)):
            out.append({"ts": float(c["timestamp"]), "source": "fleet", "kind": "CLOSE", "symbol": c["symbol"],
                        "price": c["exit_price"], "entry": c["entry_price"], "qty": c["quantity"],
                        "value": c["exit_price"] * c["quantity"], "pnl": c["pnl_usd"],
                        "pnl_pct": float(c["pnl_pct"]) / 100.0,           # the journal stores percent
                        "held_s": c["duration_seconds"], "reason": c["exit_reason"]})
    with closing(_ro(runtime_dir / "paperbots.db") or sqlite3.connect(":memory:")) as pb:
        pb.row_factory = sqlite3.Row
        for f in _rows(pb, "SELECT f.ts, upper(f.side) side, f.price, f.qty, f.fee, f.note, b.kind, b.symbol, b.id "
                           "FROM bot_fills f JOIN bots b ON b.id=f.bot_id ORDER BY f.ts DESC, f.rowid DESC LIMIT ?", (limit,)):
            out.append({"ts": float(f["ts"]), "source": str(f["kind"]).lower(), "kind": f["side"], "symbol": f["symbol"],
                        "price": f["price"], "qty": f["qty"], "value": f["price"] * f["qty"], "fee": f["fee"],
                        "reason": f["note"], "bot_id": f["id"]})
    out.sort(key=lambda t: -t["ts"])
    return out[:limit]


def pipeline_funnel(runtime_dir: Path, now: float, window_s: float = 3600.0) -> Dict[str, Any]:
    """What each stage of the fleet did in the last hour: signals per source, proposals, debate verdicts, risk
    approvals and vetoes (most common veto codes), fills and closes. Read from the journal, nothing estimated."""
    t0 = now - window_s
    with closing(_ro(Path(runtime_dir) / "trading_journal.db") or sqlite3.connect(":memory:")) as jr:
        jr.row_factory = sqlite3.Row
        sig = _rows(jr, "SELECT coalesce(strategy_id,'?') s, upper(direction) d, count(*) n FROM signals "
                        "WHERE timestamp>=? GROUP BY 1, 2", (t0,))
        intents = (_one(jr, "SELECT count(*) n FROM trade_intents WHERE timestamp>=?", (t0,)) or {}).get("n") or 0
        verdicts = {r["v"]: r["n"] for r in _rows(jr, "SELECT verdict v, count(*) n FROM debates WHERE timestamp>=? "
                                                      "GROUP BY 1", (t0,))}
        risk = _rows(jr, "SELECT decision d, veto_reasons r FROM risk_decisions WHERE timestamp>=?", (t0,))
        fills = (_one(jr, "SELECT count(*) n FROM fills WHERE timestamp>=?", (t0,)) or {}).get("n") or 0
        closes = _one(jr, "SELECT count(*) n, coalesce(sum(pnl_usd), 0) pnl FROM positions_closed WHERE timestamp>=?",
                      (t0,)) or {}
        last_signal = (_one(jr, "SELECT max(timestamp) t FROM signals") or {}).get("t")
    by: Dict[str, Dict[str, int]] = {}
    for r in sig:
        by.setdefault(r["s"], {"BUY": 0, "SELL": 0, "HOLD": 0})[r["d"] if r["d"] in ("BUY", "SELL") else "HOLD"] += r["n"]
    codes: Dict[str, int] = {}
    for r in risk:
        if r["d"] != "APPROVED":
            for c in set(VETO_CODE.findall(str(r["r"] or ""))):
                codes[c] = codes.get(c, 0) + 1
    return {"window_s": window_s, "signals": sum(r["n"] for r in sig),
            "actionable": sum(v["BUY"] + v["SELL"] for v in by.values()),        # HOLD signals left out
            "sources": [{"source": s, **v} for s, v in sorted(by.items(), key=lambda kv: -sum(kv[1].values()))],
            "intents": intents, "debates": sum(verdicts.values()), "verdicts": verdicts,
            "approved": sum(1 for r in risk if r["d"] == "APPROVED"),
            "vetoed": sum(1 for r in risk if r["d"] != "APPROVED"),
            "veto_top": sorted(codes.items(), key=lambda kv: -kv[1])[:5],
            "fills": fills, "closes": closes.get("n") or 0, "closed_pnl": float(closes.get("pnl") or 0.0),
            "last_signal_at": last_signal}


def _bot_rows(runtime_dir: Path) -> List[Dict[str, Any]]:
    with closing(_ro(Path(runtime_dir) / "paperbots.db") or sqlite3.connect(":memory:")) as pb:
        pb.row_factory = sqlite3.Row
        return _rows(pb, "SELECT * FROM bots ORDER BY created_at DESC")


def _feed(runtime_dir: Path, now: float) -> tuple:
    """(trades, funnel, paper-bot rows), shared by every viewer for FEED_TTL seconds."""
    key, stamp = str(runtime_dir), _db_stamp(runtime_dir, ("trading_journal.db", "paperbots.db"))
    with _feed_lock:
        hit = _feed_cache.get(key)
        if hit and hit[1] == stamp and 0 <= now - hit[0] < FEED_TTL:
            return hit[2]
    val = (recent_trades(runtime_dir), pipeline_funnel(runtime_dir, now), _bot_rows(runtime_dir))
    with _feed_lock:
        _feed_cache[key] = (now, stamp, val)
    return val


def paper_bots(rows: List[Dict[str, Any]], marks: Dict[str, float]) -> Dict[str, Any]:
    """The paper grid / DCA bots (Bots page) marked at the live price: equity, P&L, orders, vs buy-and-hold."""
    from cryptoscope.desk.paperbots import summarize
    bots = []
    for b in rows:
        try:
            s = summarize(b, marks.get(b["symbol"]))
        except Exception:                 # a malformed row must not take the LIVE page down
            continue
        s.pop("levels", None)
        s["investment"] = (s.pop("config", None) or {}).get("investment")
        bots.append(s)
    run = [b for b in bots if b["status"] == "RUNNING"]
    return {"bots": bots, "running": len(run), "invested": sum(b["investment"] or 0 for b in run),
            "equity": sum(b["equity"] for b in run), "pnl": sum(b["pnl"] for b in run),
            "realized": sum(b["realized"] for b in run)}


def _status(book: Dict[str, Any], fleet_started: Optional[float] = None) -> str:
    """IN POSITION, WATCHING, or the kind of the latest risk veto (execution/entry_watchdog.py): BLOCKED (a switch or
    fault that needs the operator), PAUSED (a safety pause that ends by itself), FULL (the book is full) or SKIPPED
    (that trade was not worth taking). Until 6 Dec every veto read BLOCKED, so "10 positions already open" looked
    like a fault. A veto from before this fleet run started (an old session or a previous paper account) is stale:
    the coin is WATCHING until the fleet decides on it again."""
    if book["position"]:
        return "IN POSITION"
    risk = (book["last"] or {}).get("risk") or {}
    if fleet_started and float(risk.get("timestamp") or 0) < float(fleet_started):
        return "WATCHING"
    if risk.get("decision") == "VETOED" and risk.get("veto_reasons"):
        from cryptoscope.execution.entry_watchdog import classify
        c = classify(risk["veto_reasons"])
        if c:
            return f"{c['label']}: {c['code'][:40]}"
        return "SKIPPED: " + str(risk["veto_reasons"]).split(";")[0].split(":")[0][:40]
    return "WATCHING"


def _result(p: Dict[str, Any], px: Optional[float]) -> tuple:
    """(invested, value now, result before fees, result after fees) of an open position at price `px`."""
    cost = p["quantity"] * p["entry"]
    value = p["quantity"] * px if px else None
    gross = (px - p["entry"]) * p["quantity"] if px else None
    return cost, value, gross, gross - p["entry_fees"] - (value or 0) * EXIT_FEE if gross is not None else None


def open_trades(runtime_dir: Path, prices: PriceCache, since: Optional[float] = None) -> List[tuple]:
    """(coin, mode, result after fees as a fraction or None) of every open trade, the same numbers as the LIVE page. A file
    that cannot be read raises sqlite3.Error: that is not the same as no trades."""
    runtime_dir = Path(runtime_dir)
    conn = _ro(runtime_dir / "orchestrator_execution.db")
    if conn is None:
        return []
    with closing(conn):
        held = [r["symbol"] for r in conn.execute("SELECT symbol FROM positions")]
    marks, books, out = prices.prices(held), _books(runtime_dir, held, since, time.time()), []
    for sym in held:
        p = books[sym]["position"]
        if p:
            cost, _, _, net = _result(p, marks.get(sym))
            out.append((sym, p["mode"], net / (cost + p["entry_fees"]) if net is not None and cost else None))
    return out


def build_live(runtime_dir: Path, fleet_status: Dict[str, Any], prices: PriceCache, now: Optional[float] = None,
               with_detail: Optional[str] = None, since: Optional[float] = None,
               health: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Overview of every coin the fleet trades (plus any coin still held), with live marks and P&L, the newest trades
    of every bot, what each pipeline stage did in the last hour, each fleet bot's health (FleetManager.health())
    and the paper grid / DCA bots."""
    now = time.time() if now is None else now
    runtime_dir = Path(runtime_dir)
    running = bool(fleet_status.get("running"))
    symbols = list(fleet_status.get("symbols") or []) if running else []
    exit_only = set(fleet_status.get("exit_only") or [])
    with closing(_ro(runtime_dir / "orchestrator_execution.db") or sqlite3.connect(":memory:")) as ex:
        held = [r["symbol"] for r in _rows(ex, "SELECT symbol FROM positions")]
    for s in held:
        if s not in symbols:
            symbols.append(s)
    trades, funnel, bot_rows = _feed(runtime_dir, now)
    bot_syms = sorted({b["symbol"] for b in bot_rows if b.get("status") == "RUNNING"} - set(symbols))
    marks = prices.prices(symbols + bot_syms)      # one request for fleet coins and paper-bot coins together
    day = prices.day_stats(symbols)
    coins, tot = [], {"invested": 0.0, "value": 0.0, "upnl": 0.0, "realized": 0.0, "fees": 0.0}
    books = _books(runtime_dir, symbols, since, now)
    for sym in symbols:
        book = books[sym]
        px = marks.get(sym)
        p = book["position"]
        row = {"symbol": sym, "price": px, "status": _status(book, fleet_status.get("started_at") if running else None), "traded_by_fleet": sym in (fleet_status.get("symbols") or []),
               "change_24h": (px / day[sym]["open"] - 1) if px and sym in day and day[sym]["open"] else None,
               "realized": book["realized"], "closed_trades": book["closed_trades"], "wins": book["wins"],
               "last": book["last"], "counts": book["counts"], "last_trade_at": book["last_trade_at"],
               "exit_only": sym in exit_only}
        if p:
            cost, value, gross, net = _result(p, px)
            row.update(position=p, invested=cost + p["entry_fees"], value=value, upnl_gross=gross, upnl=net,
                       upnl_pct=net / (cost + p["entry_fees"]) if net is not None and cost else None,
                       to_stop=(p["stop"] / px - 1) if px and p["stop"] else None,
                       to_target=(p["target"] / px - 1) if px and p["target"] else None,
                       held_s=now - float(p["opened_at"] or now))
            if not p.get("previous_account"):          # a previous account's position is shown, not totalled
                tot["invested"] += cost + p["entry_fees"]
                tot["value"] += value or 0
                tot["upnl"] += net or 0
        tot["realized"] += book["realized"]
        tot["fees"] += book["fees_total"]
        if with_detail == sym:
            row["detail"] = {"fills": book["fills"], "closed": book["closed"]}
        coins.append(row)
    coins.sort(key=lambda r: (r.get("position") is None, -(r.get("invested") or 0), r["symbol"]))
    return {"status": "OK", "generated_at": now, "running": running, "mode": fleet_status.get("mode"),
            "paused": bool(fleet_status.get("paused")), "pause_reason": fleet_status.get("pause_reason") or "",
            "started_at": fleet_status.get("started_at"), "symbols": symbols, "coins": coins,
            "account_since": since,
            "totals": {**tot, "net": tot["upnl"] + tot["realized"], "in_position": sum(1 for c in coins if c.get("position")),
                       "coins": len(coins)},
            "trades": trades, "funnel": funnel, "workflow": health if running else None,
            "paper_bots": paper_bots(bot_rows, marks),
            "price_error": prices.error}
