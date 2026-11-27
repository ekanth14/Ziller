"""Portfolio Lab: backtest simple crypto allocations with periodic rebalancing, net of fees.

Data: Binance daily candles for each asset's USDT pair, aligned on the dates all assets share. Cash is
USDT and earns nothing. Each mix starts fully invested at its target weights on the first shared close.

Mixes (the risk sleeve is 1 - cash; cash stays fixed)
  Equal weight        every asset gets the same share of the sleeve
  Inverse volatility  share proportional to 1 / sd(daily log returns, last 60 days)
  Equal + trend       equal weight, but an asset whose 90-day return is <= 0 is held in cash instead
                      (time-series momentum as an on/off switch per asset, checked every day;
                      the weights of assets that stay on follow the rebalance schedule)
  Buy & hold mix      equal weight at the start, never rebalanced (shows what rebalancing adds)
  BTC only            100% BTC buy and hold (benchmark)

Rebalancing: never, weekly (Mondays), monthly (first day of the month), quarterly, or "band": trade
back to target whenever any asset drifts more than 5 percentage points from it (checked daily).
Weights are decided on a day's close from data up to that close and traded at that close; they earn
returns from the next day on. Every trade pays `fee_bps` per side on the notional traded.

Metrics: total return, CAGR, annualised volatility, Sharpe, max drawdown, Calmar, number of
rebalances, annualised turnover (sum of |weight changes| per year), fees paid as % of starting equity,
and the final weights. Past results do not predict future returns.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Sequence

REBALANCE = ("never", "weekly", "monthly", "quarterly", "band")
BAND = 0.05
VOL_DAYS, TREND_DAYS = 60, 90
MIX_LABELS = {"equal": "Equal weight", "inverse_vol": "Inverse volatility", "trend": "Equal + trend",
              "hold_mix": "Buy & hold mix", "btc_only": "BTC only"}


def align(candles: Dict[str, Sequence[Dict[str, float]]]) -> Dict[str, object]:
    """Closes on the dates every asset has, oldest first: {"times": [...], "closes": {asset: [...]}}."""
    by_asset = {a: {int(b["open_time"]): float(b["close"]) for b in c} for a, c in candles.items()}
    common = sorted(set.intersection(*(set(d) for d in by_asset.values()))) if by_asset else []
    return {"times": common, "closes": {a: [d[t] for t in common] for a, d in by_asset.items()}}


def _is_rebalance_day(rule: str, t_prev: int, t: int) -> bool:
    a, b = datetime.fromtimestamp(t_prev, timezone.utc), datetime.fromtimestamp(t, timezone.utc)
    if rule == "weekly":
        return b.isocalendar()[:2] != a.isocalendar()[:2]
    if rule == "monthly":
        return (b.year, b.month) != (a.year, a.month)
    if rule == "quarterly":
        return (b.year, (b.month - 1) // 3) != (a.year, (a.month - 1) // 3)
    return False


def _sd(xs: Sequence[float]) -> float:
    if len(xs) < 2:
        return 0.0
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def target_weights(mix: str, assets: List[str], closes: Dict[str, List[float]], i: int, cash: float) -> Dict[str, float]:
    """Target weights at day i using closes[: i + 1] only."""
    sleeve = 1.0 - cash
    if mix == "btc_only":
        return {a: (1.0 if a == "BTC" else 0.0) for a in assets}
    if mix == "inverse_vol":
        inv = {}
        for a in assets:
            lo = max(1, i - VOL_DAYS + 1)
            rets = [math.log(closes[a][k] / closes[a][k - 1]) for k in range(lo, i + 1) if closes[a][k - 1] > 0]
            sd = _sd(rets)
            inv[a] = 1.0 / sd if sd > 0 else 0.0
        total = sum(inv.values())
        if total <= 0:
            return {a: sleeve / len(assets) for a in assets}
        return {a: sleeve * v / total for a, v in inv.items()}
    if mix == "trend":
        return {a: (sleeve / len(assets) if i >= TREND_DAYS and closes[a][i] > closes[a][i - TREND_DAYS] else 0.0)
                for a in assets}
    return {a: sleeve / len(assets) for a in assets}     # equal / hold_mix


def simulate(times: List[int], closes: Dict[str, List[float]], mix: str, rebalance: str, cash: float,
             fee_bps: float) -> Dict[str, object]:
    assets, n, fee = list(closes), len(times), fee_bps / 10000
    w = target_weights(mix, assets, closes, 0, cash)
    equity, fees, turnover, rebalances = 1.0, 0.0, sum(abs(v) for v in w.values()), 1
    fees += equity * turnover * fee
    equity -= equity * turnover * fee
    curve, rets = [equity], []
    for i in range(1, n):
        port_r = sum(w[a] * (closes[a][i] / closes[a][i - 1] - 1) for a in assets)
        new_eq = equity * (1 + port_r)
        # weights drift with prices; cash = 1 - sum(w)
        grown = {a: w[a] * closes[a][i] / closes[a][i - 1] for a in assets}
        total = (1 - sum(w.values())) + sum(grown.values())
        w = {a: g / total for a, g in grown.items()}
        rets.append(new_eq / equity - 1)
        equity = new_eq
        if mix not in ("hold_mix", "btc_only"):
            tgt = target_weights(mix, assets, closes, i, cash)
            due = (rebalance == "band" and any(abs(w[a] - tgt[a]) > BAND for a in assets)) or \
                  _is_rebalance_day(rebalance, times[i - 1], times[i]) or \
                  (mix == "trend" and any((tgt[a] == 0) != (w[a] < 1e-12) for a in assets) and rebalance != "never")
            if due:
                traded = sum(abs(tgt[a] - w[a]) for a in assets)
                if traded > 1e-9:
                    cost = equity * traded * fee
                    fees += cost
                    equity -= cost
                    rets[-1] = equity / (curve[-1]) - 1
                    turnover += traded
                    rebalances += 1
                    w = tgt
        curve.append(equity)
    years = (n - 1) / 365 if n > 1 else 0
    peak, mdd = 1.0, 0.0
    for v in curve:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    mean = sum(rets) / len(rets) if rets else 0.0
    sd = _sd(rets)
    cagr = curve[-1] ** (1 / years) - 1 if years > 0 and curve[-1] > 0 else None
    return {"mix": mix, "label": MIX_LABELS[mix], "total_return": curve[-1] - 1, "cagr": cagr,
            "vol": sd * math.sqrt(365), "sharpe": mean / sd * math.sqrt(365) if sd else 0.0, "max_drawdown": mdd,
            "calmar": cagr / -mdd if cagr is not None and mdd < 0 else None, "rebalances": rebalances,
            "turnover_per_year": turnover / years if years else None, "fees_paid": fees,
            "final_weights": {**{a: round(v, 4) for a, v in w.items()}, "CASH": round(1 - sum(w.values()), 4)},
            "curve": curve}


def run_portfolio_lab(candles: Dict[str, Sequence[Dict[str, float]]], rebalance: str = "monthly", cash: float = 0.0,
                      fee_bps: float = 10.0, min_days: int = 120) -> Dict[str, object]:
    if rebalance not in REBALANCE:
        raise ValueError(f"rebalance must be one of {', '.join(REBALANCE)}")
    if not 0.0 <= cash <= 0.95:
        raise ValueError("cash must be between 0 and 0.95")
    if not 1 <= len(candles) <= 8:
        raise ValueError("choose 1 to 8 assets")
    data = align(candles)
    times, closes = data["times"], data["closes"]
    if len(times) < min_days:
        return {"status": "INSUFFICIENT_DATA", "days": len(times), "required": min_days}
    mixes = ["equal", "inverse_vol", "trend", "hold_mix"] + (["btc_only"] if "BTC" in closes else [])
    results = [simulate(times, closes, m, rebalance, cash, fee_bps) for m in mixes]
    step = max(1, len(times) // 300)
    return {"status": "OK", "assets": list(closes), "rebalance": rebalance, "cash": cash, "fee_bps": fee_bps,
            "days": len(times), "from": times[0], "to": times[-1], "times": times[::step],
            "results": [{**r, "curve": r["curve"][::step]} for r in results],
            "method": __doc__.split("Mixes", 1)[1].strip()}


def load_candles(assets: List[str], fetch: Callable[[str, str, int], list], days: int = 1000) -> Dict[str, list]:
    """Daily candles for each asset's USDT pair (fetch = cryptoscope.desk.feed.fetch_klines)."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=min(8, len(assets))) as pool:
        got = list(pool.map(lambda a: fetch(f"{a}USDT", "1d", days), assets))
    return dict(zip(assets, got))


def parse_assets(text: Optional[str]) -> List[str]:
    assets = []
    for a in (text or "BTC,ETH").upper().replace(" ", "").split(","):
        a = a[:-4] if a.endswith("USDT") and len(a) > 4 else a
        if not a.isalnum() or not 2 <= len(a) <= 12:
            raise ValueError(f"invalid asset {a!r}")
        if a not in assets and a != "USDT":
            assets.append(a)
    if not 1 <= len(assets) <= 8:
        raise ValueError("choose 1 to 8 assets")
    return assets
