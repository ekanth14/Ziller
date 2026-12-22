"""What the dashboard runs: one function per engine, real Binance candles in, a JSON report out."""
from __future__ import annotations

import math
import time
from typing import Any, Callable, Dict, List, Optional, Sequence

from cryptoscope.engines import runner

Candles = Sequence[Dict[str, float]]
Progress = Callable[[str], None]
STEP = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}


def _stamp(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(t))


def vbt_sweep(c: Candles, interval: str, fee_bps: float = 10.0, slippage_bps: float = 0.0,
              progress: Progress = lambda _t: None) -> Dict[str, Any]:
    if interval not in STEP:
        raise ValueError("Unsupported interval")
    return runner.run("vectorbt", "vbt_sweep.py", {"candles": list(c), "interval": interval, "fee_bps": fee_bps,
                                                   "slippage_bps": slippage_bps}, timeout=900, progress=progress)


def lab_plan(c: Candles, key: str, fee_bps: float = 10.0) -> Dict[str, Any]:
    """The Lab's own entries, exits and closed trades for one strategy (strategy_lab.backtest's rule: decided on
    bar t's close, filled at bar t+1's open, `fee_bps` per side). Signal bars are identified by open_time."""
    from cryptoscope.desk.strategy_lab import all_strategies
    strategies = all_strategies()
    if key not in strategies:
        raise ValueError("Unknown strategy")
    label, _family, fn = strategies[key]
    pos = list(fn(c))
    fee = fee_bps / 10000
    buys, sells, trades = [], [], []
    open_at: Optional[int] = None
    for t in range(1, len(c)):
        want, before = pos[t - 1], pos[t - 2] if t >= 2 else 0
        if want == 1 and before == 0:
            buys.append(int(c[t - 1]["open_time"]))
            open_at = t
        elif want == 0 and before == 1 and open_at is not None:
            sells.append(int(c[t - 1]["open_time"]))
            o_in, o_out = c[open_at]["open"], c[t]["open"]
            trades.append({"signal": int(c[open_at - 1]["open_time"]), "entry": o_in, "exit": o_out,
                           "net": o_out / o_in * (1 - fee) ** 2 - 1})
            open_at = None
    return {"label": label, "buys": buys, "sells": sells, "trades": trades,
            "open_trade": int(c[open_at - 1]["open_time"]) if open_at else None}


def compare(lab: List[Dict[str, Any]], other: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Trade-by-trade comparison keyed by the signal bar."""
    by_signal = {t["signal"]: t for t in other if t.get("signal") is not None}
    pairs, gaps = [], []
    for z in lab:
        o = by_signal.get(z["signal"])
        pairs.append({"signal": _stamp(z["signal"]), "lab_entry": z["entry"], "engine_entry": o and o["entry"],
                      "lab_exit": z["exit"], "engine_exit": o and o["exit"], "lab_net": z["net"],
                      "engine_net": o and o["net"], "engine_fees": o and o["fees"]})
        if o:
            gaps.append(o["net"] - z["net"])

    def total(xs):
        return math.prod(1 + x for x in xs) - 1 if xs else 0.0
    matched = [p for p in pairs if p["engine_net"] is not None]
    return {"trades": {"lab": len(lab), "engine": len(other), "matched": len(matched)},
            "return": {"lab": total([z["net"] for z in lab]), "engine": total([t["net"] for t in other])},
            "engine_fees": sum(t["fees"] for t in other),
            "mean_gap": sum(gaps) / len(gaps) if gaps else None,
            "max_gap": max(abs(g) for g in gaps) if gaps else None,
            "same_sign": (sum(1 for p in matched if (p["lab_net"] > 0) == (p["engine_net"] > 0)) / len(matched)
                          if matched else None),
            "pairs": pairs[-60:]}


def nautilus_crosscheck(c: Candles, symbol: str, key: str, interval: str, fee_bps: float = 10.0,
                        progress: Progress = lambda _t: None) -> Dict[str, Any]:
    if interval not in STEP:
        raise ValueError("Unsupported interval")
    progress("Lab plan")
    plan = lab_plan(c, key, fee_bps)
    if not plan["trades"]:
        return {"status": "NO_TRADES", "label": plan["label"], "symbol": symbol,
                "error": "The Lab strategy made no closed trade on these bars"}
    progress("NautilusTrader backtest")
    out = runner.run("nautilus", "nautilus_replay.py",
                     {"symbol": symbol, "interval": interval, "candles": list(c), "fee_bps": fee_bps,
                      "notional": 10_000.0, "buys": plan["buys"], "sells": plan["sells"]}, timeout=600, progress=progress)
    return {"status": "OK", "symbol": symbol, "strategy": key, "label": plan["label"], "interval": interval,
            "fee_bps": fee_bps, "nautilus": out.get("nautilus"), "orders": out.get("orders"),
            "open_at_end": out.get("open_at_end"), "comparison": compare(plan["trades"], out["trades"]),
            "took_s": out.get("took_s")}


def market_making(symbol: str, seconds: float = 300.0, maker_fee_bps: float = 10.0, gamma: float = 0.1,
                  tau_s: float = 60.0, order_notional: float = 100.0, max_position: float = 5.0,
                  reuse_minutes: float = 60.0, progress: Progress = lambda _t: None) -> Dict[str, Any]:
    """Record `seconds` of Binance spot book + trades (or reuse a recording of the symbol from the last
    `reuse_minutes`), then backtest Avellaneda-Stoikov quoting on it in HftBacktest."""
    from cryptoscope.engines import l2_recorder
    symbol = symbol.upper()
    rec = next((m for m in l2_recorder.recordings(symbol)
                if time.time() - float(m.get("ended", 0)) < reuse_minutes * 60 and float(m.get("seconds", 0)) >= seconds * 0.9),
               None)
    if rec is None:
        rec = l2_recorder.record(symbol, seconds, progress=progress)
    out = runner.run("hftbacktest", "hft_mm.py",
                     {"file": rec["file"], "tick_size": rec["tick_size"], "lot_size": rec["lot_size"],
                      "maker_fee_bps": maker_fee_bps, "taker_fee_bps": max(maker_fee_bps, 10.0), "gamma": gamma,
                      "tau_s": tau_s, "order_notional": max(order_notional, float(rec.get("min_notional") or 0) * 1.1),
                      "max_position": max_position, "warmup_s": 30, "step_ms": 100,
                      "entry_latency_ms": 20, "response_latency_ms": 20}, timeout=900, progress=progress)
    out.update(symbol=symbol, recording={k: rec.get(k) for k in ("started", "ended", "seconds", "depth", "trade",
                                                                 "tick_size", "lot_size")})
    return out


def rl_ppo(c: Candles, interval: str, fee_bps: float = 10.0, timesteps: int = 20_000, symbol: str = "COINUSDT",
           progress: Progress = lambda _t: None) -> Dict[str, Any]:
    if interval not in STEP:
        raise ValueError("Unsupported interval")
    timesteps = int(max(2_048, min(timesteps, 200_000)))
    base = symbol.upper()[:-4] if symbol.upper().endswith("USDT") else "COIN"
    return runner.run("tensortrade", "rl_ppo.py", {"candles": list(c), "interval": interval, "fee_bps": fee_bps,
                                                   "timesteps": timesteps, "base": base, "seeds": [7, 11, 23]},
                      timeout=3600, progress=progress)


def market_selection(maker_fee_bps: float = 10.0, gamma: float = 0.1, tau_s: float = 60.0, top: int = 25,
                     get: Optional[Callable[[str], Any]] = None, progress: Progress = lambda _t: None) -> Dict[str, Any]:
    """KalshiMarketMaker's dynamic market selection on Binance spot: for the `top` most traded USDT pairs, the live
    spread, the 1-minute volatility and the Avellaneda-Stoikov spread, scored by the edge left after two maker
    fees. kappa is not measured here (that needs a recording), so the score uses kappa = 1 per bps."""
    import json as _json
    import urllib.request
    from cryptoscope.engines import avellaneda_stoikov as avs

    def _get(path: str) -> Any:
        req = urllib.request.Request("https://api.binance.com" + path, headers={"User-Agent": "ZILLERS-MM/1.0"})
        with urllib.request.urlopen(req, timeout=10) as r:   # noqa: S310 - fixed public host
            return _json.loads(r.read().decode("utf-8"))
    get = get or _get
    tickers = [t for t in get("/api/v3/ticker/24hr") if t["symbol"].endswith("USDT")
               and not any(s in t["symbol"] for s in ("UPUSDT", "DOWNUSDT", "USDCUSDT", "FDUSDUSDT", "TUSDUSDT"))]
    tickers.sort(key=lambda t: -float(t["quoteVolume"]))
    rows = []
    for t in tickers[:top]:
        sym = t["symbol"]
        progress(f"market selection: {sym}")
        bid, ask = float(t["bidPrice"]), float(t["askPrice"])
        if not (bid > 0 and ask > bid):
            continue
        mid = (bid + ask) / 2
        k1 = get(f"/api/v3/klines?symbol={sym}&interval=1m&limit=61")
        closes = [float(k[4]) for k in k1]
        rets = [math.log(b / a) * 1e4 for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]
        if len(rets) < 10:
            continue
        sigma = (sum(r * r for r in rets) / len(rets)) ** 0.5 / math.sqrt(60)      # bps per sqrt(second)
        live = (ask - bid) / mid * 1e4
        rows.append({"symbol": sym, "spread_bps": live, "sigma_bps_per_sqrt_s": sigma,
                     "model_spread_bps": avs.spread_bps(gamma, sigma, tau_s, 1.0),
                     "edge_bps": avs.market_score(live, sigma, 1.0, gamma, tau_s, maker_fee_bps),
                     "quote_volume": float(t["quoteVolume"])})
    rows.sort(key=lambda r: -r["edge_bps"])
    return {"status": "OK", "maker_fee_bps": maker_fee_bps, "gamma": gamma, "tau_s": tau_s, "pairs": rows,
            "worth_quoting": [r["symbol"] for r in rows if r["edge_bps"] > 0]}


CHRONOS = "amazon/chronos-bolt-small"
TIMESFM = "google/timesfm-2.5-200m-pytorch"
KRONOS = "NeoQuasar/Kronos-small"
KRONOS_MODELS = (KRONOS, "NeoQuasar/Kronos-mini")
FORECAST_MODELS = (CHRONOS, "amazon/chronos-bolt-tiny", "amazon/chronos-bolt-base", TIMESFM) + KRONOS_MODELS


def forecast_engine(model: str) -> str:
    """Which environment runs a forecast model: Kronos has its own (pinned repo source), the rest share chronos."""
    return "kronos" if model in KRONOS_MODELS else "chronos"


def chronos_forecast(c: Candles, interval: str, horizon: int = 6, fee_bps: float = 10.0, symbol: str = "",
                     model: str = CHRONOS, progress: Progress = lambda _t: None) -> Dict[str, Any]:
    """Zero-shot forecasts of the close `horizon` bars ahead from a Hugging Face foundation model (Chronos-Bolt by
    default, or TimesFM 2.5), judged on the last 30 % of bars by rolling origin. Chronos-Bolt was released in Nov 2024
    and TimesFM 2.5 in Sep 2025, so 2026 bars cannot be in either model's training data."""
    if interval not in STEP:
        raise ValueError("Unsupported interval")
    if model not in FORECAST_MODELS:
        raise ValueError(f"model must be one of {', '.join(FORECAST_MODELS)}")
    horizon = int(max(1, min(horizon, 48)))
    engine = forecast_engine(model)
    # Kronos samples paths autoregressively (8 draws per origin), so it judges fewer origins in the same time
    out = runner.run(engine, "chronos_forecast.py", {"candles": list(c), "interval": interval, "horizon": horizon,
                                                     "context": 512, "eval_share": 0.3,
                                                     "max_origins": 120 if engine == "kronos" else 300,
                                                     "samples": 8, "fee_bps": fee_bps, "model": model},
                     timeout=3600 if engine == "kronos" else 1800, progress=progress)
    out.update(symbol=symbol, interval=interval, fee_bps=fee_bps)
    return out


def kronos_forecast(c: Candles, interval: str, horizon: int = 6, fee_bps: float = 10.0, symbol: str = "",
                    model: str = KRONOS, progress: Progress = lambda _t: None) -> Dict[str, Any]:
    """Kronos (K-line foundation model, MIT) through the same rolling-origin report as chronos_forecast."""
    return chronos_forecast(c, interval, horizon, fee_bps, symbol, model=model, progress=progress)


def timesfm_forecast(c: Candles, interval: str, horizon: int = 6, fee_bps: float = 10.0, symbol: str = "",
                     progress: Progress = lambda _t: None) -> Dict[str, Any]:
    """Google TimesFM 2.5 (200M, Apache-2.0) through the same rolling-origin report as chronos_forecast."""
    return chronos_forecast(c, interval, horizon, fee_bps, symbol, model=TIMESFM, progress=progress)
