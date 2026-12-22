"""Read-only MCP server over the running ZILLERS dashboard (stdio, JSON-RPC 2.0, standard library only).

    python -m cryptoscope.mcp                      # talks to http://127.0.0.1:8900
    ZILLERS_URL=http://127.0.0.1:8921 python -m cryptoscope.mcp

Register it with Claude Code (run once, from the project folder):
    claude mcp add zillers -- .venv/Scripts/python.exe -m cryptoscope.mcp

What an agent can do: read P&L, the daily log, open positions, fleet / governor state, the day plan, the chart
digest, candlestick patterns, finBERT news sentiment, the learning agent's lessons, and start or read a Lab
forecast (Chronos / TimesFM / Kronos). What it cannot do: place, size, cancel or approve any trade, change a
setting, or reach anything but the local dashboard. Every tool is an HTTP GET to 127.0.0.1 / localhost; the
paper desk's own debate and risk gates stay the only way an order happens.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, TextIO

PROTOCOL = "2025-06-18"
VERSION = "1.1.0"
MAX_TEXT = 60_000
INTERVALS = ["5m", "15m", "1h", "4h", "1d"]
FORECAST_MODELS = ["amazon/chronos-bolt-small", "google/timesfm-2.5-200m-pytorch", "NeoQuasar/Kronos-small",
                   "NeoQuasar/Kronos-mini"]


def base_url() -> str:
    url = os.environ.get("ZILLERS_URL", "http://127.0.0.1:8900").rstrip("/")
    host = urllib.parse.urlsplit(url).hostname or ""
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("ZILLERS_URL must point at the local dashboard (127.0.0.1 / localhost)")
    return url


def http_get(path: str, params: Optional[Dict[str, Any]] = None, timeout: float = 30.0) -> Any:
    q = {k: v for k, v in (params or {}).items() if v not in (None, "")}
    url = base_url() + path + ("?" + urllib.parse.urlencode(q) if q else "")
    req = urllib.request.Request(url, headers={"User-Agent": "ZILLERS-MCP/1.0", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - local dashboard only (base_url)
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        try:
            body = json.loads(err.read().decode("utf-8"))
        except Exception:
            body = {}
        raise RuntimeError(f"dashboard answered {err.code}: {body.get('error') or err.reason}") from None


def _sym(a: Dict[str, Any], default: str = "BTCUSDT") -> str:
    s = str(a.get("symbol") or default).upper()
    if not s.isalnum() or not 5 <= len(s) <= 20:
        raise ValueError("symbol must look like BTCUSDT")
    return s


def _pnl(_a, get):
    d = get("/api/pnl")
    keep = ("totals", "stats", "periods", "start_nav", "halted", "fleet", "account_since", "generated_at")
    out = {k: d.get(k) for k in keep}
    out["open_positions"] = [{k: p.get(k) for k in ("symbol", "quantity", "entry_price", "mark", "upnl", "upnl_pct",
                                                    "to_stop_pct", "to_target_pct", "created_at", "mode")}
                             for p in d.get("open_positions") or []]
    out["recent_trades"] = (d.get("recent_trades") or [])[:10]
    out["note"] = "paper / testnet money only; amounts in USDT"
    return out


def _daily(a, get):
    return get("/api/pnl/daily", {"tz": str(a.get("tz") or "IST").upper(), "days": int(a.get("days") or 14)})


def _candles(a, get):
    return get("/api/desk/candle-patterns", {"symbol": _sym(a), "interval": a.get("interval") or "1h",
                                             "horizon": int(a.get("horizon") or 5)})


def _forecast(a, get):
    model = a.get("model") or FORECAST_MODELS[0]
    if model not in FORECAST_MODELS:
        raise ValueError("model must be one of " + ", ".join(FORECAST_MODELS))
    return get("/api/lab/engine", {"kind": "chronos", "symbol": _sym(a), "interval": a.get("interval") or "1h",
                                   "horizon": int(a.get("horizon") or 6), "model": model})


def _without(d: Any, *keys: str) -> Any:
    """Chart points left out: they fill the agent's context and the summary fields already say what they show."""
    return {k: v for k, v in d.items() if k not in keys} if isinstance(d, dict) else d


def _flow(a, get):
    r = _without(get("/api/flow/regime", {"symbol": _sym(a), "interval": a.get("interval") or "1h"}), "series")
    return {**r, "map": _without(r["map"], "cells", "t", "close")} if r.get("map") else r


def _levels(a, get):
    r = _without(get("/api/flow/zones", {"symbol": _sym(a), "interval": a.get("interval") or "1h"}), "bars")
    z, p = _without(r.get("zones"), "archive"), r.get("profile") or {}
    return {**r, "zones": z, "profile": {**p, "range": _without(p.get("range"), "levels"),
                                         "days": [_without(d, "levels") for d in p.get("days", [])]}}


def _str(desc: str, enum: Optional[List[str]] = None, default: Any = None) -> Dict[str, Any]:
    s: Dict[str, Any] = {"type": "string", "description": desc}
    if enum:
        s["enum"] = enum
    if default is not None:
        s["default"] = default
    return s


SYMBOL = _str("Binance spot pair, e.g. BTCUSDT", default="BTCUSDT")
TOOLS: Dict[str, Dict[str, Any]] = {
    "pnl_summary": {"description": "Paper P&L: net, realised, unrealised, fees, win rate, drawdown, period totals, "
                                   "open positions marked to the live price and the last 10 closed trades.",
                    "schema": {}, "run": _pnl},
    "daily_pnl": {"description": "One row per day: realised P&L, trades, wins / losses, win rate, fees, paper-bot "
                                 "fills and the operator's login / logout times.",
                  "schema": {"tz": _str("Day boundaries", ["IST", "UTC"], "IST"),
                             "days": {"type": "integer", "minimum": 1, "maximum": 366, "default": 14}},
                  "run": _daily},
    "fleet_status": {"description": "Which coins the autotrader fleet is trading, its mode and state.",
                     "schema": {}, "run": lambda a, get: get("/api/fleet/status")},
    "governor_status": {"description": "Kill switch / emergency governor state and risk limits.",
                        "schema": {}, "run": lambda a, get: get("/api/governor/status")},
    "day_plan": {"description": "Per-coin plan for today: previous-day high / low / close, opening range, VWAP, ATR "
                                "and a bias (LONG BIAS / NEUTRAL / CAUTION / STAND ASIDE).",
                 "schema": {"symbols": _str("Comma-separated pairs; empty = the fleet's coins", default="")},
                 "run": lambda a, get: get("/api/desk/day-plan", {"symbols": a.get("symbols")}, timeout=120)},
    "chart_digest": {"description": "Closed-bar chart facts (trend, momentum, volatility, SMC structure, liquidity, "
                                    "levels, candlestick pattern) as text and fields: what the AI debate reads.",
                     "schema": {"symbol": SYMBOL, "interval": _str("Bar size", INTERVALS, "15m")},
                     "run": lambda a, get: get("/api/agent/chart-digest",
                                               {"symbol": _sym(a), "interval": a.get("interval") or "15m"})},
    "candle_patterns": {"description": "TA-Lib-style candlestick patterns on recent bars, and whether each pattern "
                                       "has had a statistically significant edge after fees on this coin.",
                        "schema": {"symbol": SYMBOL, "interval": _str("Bar size", INTERVALS, "1h"),
                                   "horizon": {"type": "integer", "minimum": 1, "maximum": 48, "default": 5}},
                        "run": _candles},
    "news_sentiment": {"description": "finBERT (ProsusAI/finbert) sentiment of the last 24 h of crypto-news "
                                      "headlines, market-wide and for one coin.",
                       "schema": {"symbol": SYMBOL},
                       "run": lambda a, get: get("/api/news/sentiment", {"symbol": _sym(a)})},
    "learning_lessons": {"description": "The learning agent's scored lessons (veto / half-size / retired), gate "
                                        "audit and what changed.",
                         "schema": {}, "run": lambda a, get: get("/api/learning")},
    "forecast": {"description": "Lab forecast of the close by a time-series foundation model (Chronos-Bolt, TimesFM "
                                "2.5 or Kronos), judged out of sample. Starts a background job on the first call; "
                                "call again until job is not RUNNING. Research only.",
                 "schema": {"symbol": SYMBOL, "interval": _str("Bar size", INTERVALS, "1h"),
                            "horizon": {"type": "integer", "minimum": 1, "maximum": 48, "default": 6},
                            "model": _str("Forecast model", FORECAST_MODELS, FORECAST_MODELS[0])},
                 "run": _forecast},
    "forecast_board": {"description": "Last night's forecast scoreboard: Chronos-Bolt, TimesFM and Kronos on the same "
                                      "5 coins and windows, each judged against the best always-up / always-down "
                                      "call, plus each model's latest 6 h forecast per coin. Instant (no job).",
                       "schema": {}, "run": lambda _a, get: _board(get)},
    "flow_regime": {"description": "Who is moving the price now: spot buyers or leverage (spot and perpetual order flow "
                                   "next to open interest), open interest by exchange, and an estimated liquidation "
                                   "map, each with its measured record. Starts a background job; call again until job "
                                   "is not RUNNING. Information only.",
                    "schema": {"symbol": SYMBOL, "interval": _str("Bar size", ["5m", "15m", "1h"], "1h")}, "run": _flow},
    "funding_board": {"description": "Funding-rate differences for the same coin across Binance, Bybit, OKX, Bitget and "
                                     "Hyperliquid, after order-book costs, with what was really paid over the last three "
                                     "days and why a pair is refused. Starts a background job; call again until job is "
                                     "not RUNNING. Never places an order.",
                      "schema": {}, "run": lambda _a, get: get("/api/flow/funding")},
    "price_zones": {"description": "Order blocks with their state (untouched, tested, broken) and whether such zones held "
                                   "more often than ordinary levels on this coin, plus the market profile (value area, "
                                   "most-traded price, levels not revisited).",
                    "schema": {"symbol": SYMBOL, "interval": _str("Bar size", INTERVALS, "1h")}, "run": _levels},
    "loss_review_data": {"description": "Whether the AI models' win probabilities match what happened, and the costliest losing "
                                    "trades: loss against plan, hours ZILLERS was off while they were open, and how the "
                                    "same situation usually ended. Call again until job is not RUNNING.",
                     "schema": {}, "run": lambda _a, get: get("/api/flow/review")},
}


def _board(get):
    d = get("/api/lab/forecast-board")
    latest = d.get("latest") or {}
    return {"board": d.get("board"), "run_at": latest.get("at"), "interval": latest.get("interval"),
            "horizon": latest.get("horizon"), "schedule": d.get("schedule"), "running": (d.get("state") or {}).get("running"),
            "latest_forecasts": [{k: r.get(k) for k in ("symbol", "model", "last_close", "latest", "hit_rate")}
                                 for r in latest.get("results") or [] if r.get("status") == "OK"]}


# Ready-made requests (MCP prompts): the client shows them as commands; each tells the agent which tools to read.
PROMPTS: Dict[str, Dict[str, Any]] = {
    "morning_brief": {
        "description": "Morning brief of the paper desk: P&L, open positions, today's plan, news tone, model board.",
        "arguments": [],
        "text": ("Write a short morning brief of my ZILLERS paper desk (paper / testnet money, USDT). Read, in this "
                 "order: pnl_summary, daily_pnl (days 3), fleet_status, governor_status, day_plan, news_sentiment "
                 "(for BTCUSDT and each coin I hold), learning_lessons and forecast_board. Then report: 1) yesterday's "
                 "realised P&L, fees and win rate; 2) each open position with unrealised P&L and distance to stop and "
                 "target; 3) today's plan per coin (bias, key levels, stand-aside conditions); 4) news tone, flagging any "
                 "held coin whose tone is negative; 5) active lessons and any model that beats a constant call. "
                 "Under 250 words, numbers first. These tools are read-only: suggest, never claim to have traded."),
    },
    "loss_review": {
        "description": "Why did the fleet lose today? Trades, fees, the context they were taken in, and what the "
                       "learning agent already knows.",
        "arguments": [{"name": "tz", "description": "IST or UTC day boundary (default IST)", "required": False}],
        "text": ("Explain why my ZILLERS paper fleet lost money today ({tz} day). Read daily_pnl (tz {tz}, days 2), "
                 "pnl_summary (recent trades, fees, open positions), learning_lessons, news_sentiment and chart_digest "
                 "for the coins that lost, and governor_status. Separate: losses from fees vs from price; losers by "
                 "coin and strategy; whether they were taken against the chart trend or into negative news; whether a "
                 "learning lesson already covers that context. If today was not a loss, say so and give the numbers. "
                 "End with at most three concrete checks to make, not orders. Read-only: never claim to change anything."),
    },
}


def prompt_list() -> List[Dict[str, Any]]:
    return [{"name": n, "description": p["description"], "arguments": p["arguments"]} for n, p in PROMPTS.items()]


def get_prompt(name: str, args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if name not in PROMPTS:
        raise KeyError(name)
    tz = str((args or {}).get("tz") or "IST").upper()
    tz = tz if tz in ("IST", "UTC") else "IST"
    return {"description": PROMPTS[name]["description"],
            "messages": [{"role": "user", "content": {"type": "text", "text": PROMPTS[name]["text"].format(tz=tz)}}]}


def tool_list() -> List[Dict[str, Any]]:
    return [{"name": n, "description": t["description"],
             "inputSchema": {"type": "object", "properties": t["schema"], "additionalProperties": False},
             "annotations": {"readOnlyHint": True, "openWorldHint": False}} for n, t in TOOLS.items()]


def call_tool(name: str, args: Dict[str, Any], get: Callable[..., Any] = http_get) -> Dict[str, Any]:
    if name not in TOOLS:
        return {"content": [{"type": "text", "text": f"Unknown tool {name!r}"}], "isError": True}
    unknown = set(args or {}) - set(TOOLS[name]["schema"])
    if unknown:
        return {"content": [{"type": "text", "text": f"Unknown argument(s): {', '.join(sorted(unknown))}"}],
                "isError": True}
    try:
        result = TOOLS[name]["run"](args or {}, get)
    except Exception as exc:  # noqa: BLE001 - reported to the agent as a tool error
        return {"content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}], "isError": True}
    text = json.dumps(result, default=str, separators=(",", ":"))
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + " …(truncated)"
    return {"content": [{"type": "text", "text": text}], "isError": False}


def handle(msg: Dict[str, Any], get: Callable[..., Any] = http_get) -> Optional[Dict[str, Any]]:
    """One JSON-RPC message in, the response out (None for notifications)."""
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:                                   # notification (e.g. notifications/initialized)
        return None

    def ok(result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    if method == "initialize":
        asked = (msg.get("params") or {}).get("protocolVersion")
        return ok({"protocolVersion": asked if asked in ("2024-11-05", "2025-03-26", PROTOCOL) else PROTOCOL,
                   "capabilities": {"tools": {"listChanged": False}, "prompts": {"listChanged": False}},
                   "serverInfo": {"name": "zillers", "version": VERSION},
                   "instructions": "ZILLERS paper / testnet crypto desk, read-only. Amounts are USDT. These tools "
                                   "cannot place or change trades; treat forecasts and patterns as research."})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": tool_list()})
    if method == "tools/call":
        p = msg.get("params") or {}
        return ok(call_tool(str(p.get("name")), p.get("arguments") or {}, get))
    if method == "prompts/list":
        return ok({"prompts": prompt_list()})
    if method == "prompts/get":
        p = msg.get("params") or {}
        try:
            return ok(get_prompt(str(p.get("name")), p.get("arguments") or {}))
        except KeyError:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"Unknown prompt {p.get('name')!r}"}}
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def serve(stdin: TextIO, stdout: TextIO, get: Callable[..., Any] = http_get) -> None:
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            out: Optional[Dict[str, Any]] = {"jsonrpc": "2.0", "id": None,
                                             "error": {"code": -32700, "message": "Parse error"}}
        else:
            batch = msg if isinstance(msg, list) else [msg]
            replies = [r for r in (handle(m, get) for m in batch if isinstance(m, dict)) if r is not None]
            out = (replies if isinstance(msg, list) else replies[0]) if replies else None
        if out is not None:
            stdout.write(json.dumps(out) + "\n")
            stdout.flush()


def main() -> int:
    base_url()                                        # fail fast on a non-local ZILLERS_URL
    sys.stdin.reconfigure(encoding="utf-8")           # type: ignore[attr-defined]
    sys.stdout.reconfigure(encoding="utf-8")          # type: ignore[attr-defined]
    serve(sys.stdin, sys.stdout)
    return 0
