"""Market microstructure and HFT analytics, measured on Binance (catalog: docs/QUANT_CATALOG.md).

Research only: nothing here places an order. It answers "what does this market cost to trade, how fast are we,
and could a high-frequency style work from here?" with measurements, not assumptions.

Estimators (each follows its paper):
  Roll (1984)                 spread = 2 sqrt(-cov(dp_t, dp_{t-1}))  (None when the covariance is positive)
  Corwin & Schultz (2012)     spread from two-bar high/low ranges
  Abdi & Ranaldo (2017)       spread from close and mid-range: 4 (c_t - eta_t)(c_t - eta_{t+1})
  Amihud (2002)               illiquidity = mean(|return| / dollar volume)
  Kyle (1985) lambda          price impact per unit of signed volume (OLS slope of dmid on signed volume)
  Cont, Kukanov & Stoikov (2014) order flow imbalance (OFI) from best bid/ask price and size changes
  Effective / realised spread, price impact (SEC Rule 605 style, 5-second horizon)
  Trade-sign autocorrelation and arrival burstiness (clustering of market orders; cf. Hawkes processes)
  Microprice (Stoikov 2018 approximation) and order book imbalance
Execution and market making:
  Almgren & Chriss (2001)     risk-averse liquidation trajectory x_k = X sinh(kappa (T - t_k)) / sinh(kappa T)
  POV / TWAP schedules
  Avellaneda & Stoikov (2008) reservation price and optimal spread (core/quant/levels/level9_microstructure.py)
Feasibility: our REST round-trip latency, the quoted spread and fees against the typical 1-second move.
"""
from __future__ import annotations

import json
import math
import statistics
import time
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

HOSTS = ("https://api.binance.com", "https://data-api.binance.vision")
TAKER_FEE = 0.001
MAKER_FEE = 0.001


# --------------------------------------------------------------------------- low-frequency spread / liquidity estimators
def roll_spread(prices: Sequence[float]) -> Optional[float]:
    """Relative Roll spread from serial covariance of price changes."""
    p = np.asarray(prices, float)
    if len(p) < 4:
        return None
    dp = np.diff(p)
    cov = float(np.cov(dp[1:], dp[:-1])[0, 1])
    return 2 * math.sqrt(-cov) / float(p.mean()) if cov < 0 else None


def corwin_schultz(highs: Sequence[float], lows: Sequence[float]) -> Optional[float]:
    """Corwin-Schultz high-low spread (average over consecutive bar pairs; negative estimates set to 0)."""
    h, l_ = np.asarray(highs, float), np.asarray(lows, float)
    if len(h) < 3:
        return None
    k = 3 - 2 * math.sqrt(2)
    out = []
    for t in range(1, len(h)):
        beta = math.log(h[t] / l_[t]) ** 2 + math.log(h[t - 1] / l_[t - 1]) ** 2
        gamma = math.log(max(h[t], h[t - 1]) / min(l_[t], l_[t - 1])) ** 2
        alpha = (math.sqrt(2 * beta) - math.sqrt(beta)) / k - math.sqrt(gamma / k)
        out.append(max(0.0, 2 * (math.exp(alpha) - 1) / (1 + math.exp(alpha))))
    return float(np.mean(out))


def abdi_ranaldo(closes: Sequence[float], highs: Sequence[float], lows: Sequence[float]) -> Optional[float]:
    """Abdi-Ranaldo (2017) close/high/low spread estimator on log prices."""
    c, h, l_ = (np.log(np.asarray(x, float)) for x in (closes, highs, lows))
    if len(c) < 3:
        return None
    eta = (h + l_) / 2
    s2 = 4 * (c[:-1] - eta[:-1]) * (c[:-1] - eta[1:])
    m = float(s2.mean())
    return math.sqrt(m) if m > 0 else 0.0


def amihud(returns: Sequence[float], dollar_volume: Sequence[float]) -> Optional[float]:
    """Amihud illiquidity: average |return| per dollar traded (x 1e6 = per million)."""
    pairs = [(abs(r), v) for r, v in zip(returns, dollar_volume) if v > 0]
    return float(np.mean([r / v for r, v in pairs])) if pairs else None


def kyle_lambda(mid_changes: Sequence[float], signed_volume: Sequence[float]) -> Optional[Dict[str, float]]:
    """OLS dmid = lambda * signed volume + e. Returns lambda and its t-statistic."""
    y, x = np.asarray(mid_changes, float), np.asarray(signed_volume, float)
    if len(y) < 10 or x.std() == 0:
        return None
    X = np.c_[x, np.ones_like(x)]
    beta, res, *_ = np.linalg.lstsq(X, y, rcond=None)
    resid = y - X @ beta
    se = math.sqrt(float(resid @ resid) / max(1, len(y) - 2) / float(((x - x.mean()) ** 2).sum()))
    return {"lambda": float(beta[0]), "t": float(beta[0] / se) if se > 0 else 0.0}


# --------------------------------------------------------------------------- order book and trades
def order_flow_imbalance(snapshots: Sequence[Tuple[float, float, float, float]]) -> List[float]:
    """Cont-Kukanov-Stoikov OFI per step from (bid_px, bid_qty, ask_px, ask_qty) snapshots."""
    out = []
    for (pb0, qb0, pa0, qa0), (pb, qb, pa, qa) in zip(snapshots, snapshots[1:]):
        e = (qb if pb >= pb0 else 0) - (qb0 if pb <= pb0 else 0) - (qa if pa <= pa0 else 0) + (qa0 if pa >= pa0 else 0)
        out.append(float(e))
    return out


def microprice(bid: float, bid_qty: float, ask: float, ask_qty: float) -> float:
    """Size-weighted mid: leans towards the side with LESS size (it is likely to move first)."""
    return (bid * ask_qty + ask * bid_qty) / (bid_qty + ask_qty) if bid_qty + ask_qty > 0 else (bid + ask) / 2


def trade_metrics(trades: Sequence[Dict[str, Any]], mids: Sequence[Tuple[float, float]], horizon: float = 5.0) -> Dict[str, Any]:
    """Spread and impact of each trade against the mid at trade time and `horizon` seconds later.

    trades: {"t": seconds, "price", "qty", "buy": True if the buyer was the aggressor}
    mids: (t, mid) observations, time-ordered."""
    if not trades or len(mids) < 2:
        return {}
    mt = np.array([m[0] for m in mids])
    mv = np.array([m[1] for m in mids])

    def mid_at(t):
        i = int(np.searchsorted(mt, t, side="right")) - 1
        return float(mv[i]) if i >= 0 else None
    eff, real, imp = [], [], []
    for tr in trades:
        m0, m1 = mid_at(tr["t"]), mid_at(tr["t"] + horizon)
        if not m0 or not m1 or tr["t"] + horizon > mt[-1]:
            continue
        d = 1 if tr["buy"] else -1
        eff.append(2 * d * (tr["price"] - m0) / m0)
        real.append(2 * d * (tr["price"] - m1) / m0)
        imp.append(2 * d * (m1 - m0) / m0)
    signs = [1 if tr["buy"] else -1 for tr in trades]
    ac = float(np.corrcoef(signs[1:], signs[:-1])[0, 1]) if len(signs) > 10 and np.std(signs) > 0 else None
    gaps = np.diff([tr["t"] for tr in trades])
    burst = float(gaps.std() / gaps.mean()) if len(gaps) > 5 and gaps.mean() > 0 else None
    buy_vol = sum(tr["qty"] for tr in trades if tr["buy"])
    sell_vol = sum(tr["qty"] for tr in trades if not tr["buy"])
    return {"effective_spread": float(np.mean(eff)) if eff else None,
            "realized_spread": float(np.mean(real)) if real else None,
            "price_impact": float(np.mean(imp)) if imp else None,
            "trade_sign_autocorr": ac, "burstiness": burst,
            "buy_share": buy_vol / (buy_vol + sell_vol) if buy_vol + sell_vol > 0 else None,
            "trades": len(trades), "scored": len(eff)}


# --------------------------------------------------------------------------- execution and market making
def almgren_chriss(shares: float, steps: int, sigma: float, eta: float, risk_aversion: float, tau: float = 1.0) -> Dict[str, Any]:
    """Optimal liquidation of `shares` over `steps` periods of length tau (no permanent-impact term).
    sigma: price volatility per unit time (price units); eta: temporary impact per (share / time);
    risk_aversion lambda. kappa from cosh(kappa tau) = 1 + lambda sigma^2 tau^2 / (2 eta)."""
    if steps < 1 or shares <= 0:
        raise ValueError("need shares > 0 and at least one step")
    arg = 1 + risk_aversion * sigma ** 2 * tau ** 2 / (2 * eta) if eta > 0 else 1.0
    kappa = math.acosh(arg) / tau if arg > 1 else 0.0
    T = steps * tau
    if kappa * T < 1e-9:
        hold = [shares * (1 - k / steps) for k in range(steps + 1)]        # risk-neutral: TWAP
    else:
        hold = [shares * math.sinh(kappa * (T - k * tau)) / math.sinh(kappa * T) for k in range(steps + 1)]
    trades = [hold[k] - hold[k + 1] for k in range(steps)]
    cost = sum(eta / tau * n * n for n in trades)
    var = sigma ** 2 * tau * sum(x * x for x in hold[1:])
    return {"kappa": kappa, "holdings": hold, "trades": trades, "expected_cost": cost, "cost_variance": var}


def pov_schedule(order_qty: float, market_volumes: Sequence[float], participation: float) -> List[float]:
    """Percentage-of-volume: in each interval trade `participation` x that interval's market volume until done."""
    left, out = order_qty, []
    for v in market_volumes:
        q = min(left, participation * v)
        out.append(q)
        left -= q
        if left <= 0:
            break
    return out


# --------------------------------------------------------------------------- live measurement on Binance
def _get(path: str, params: Dict[str, Any], timeout: float = 5.0) -> Tuple[Any, float]:
    q = urllib.parse.urlencode(params)
    last = None
    for host in HOSTS:
        t0 = time.perf_counter()
        try:
            req = urllib.request.Request(f"{host}{path}?{q}" if q else f"{host}{path}", headers={"User-Agent": "ZILLERS-Micro/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed public hosts
                return json.loads(r.read().decode("utf-8")), (time.perf_counter() - t0) * 1000
        except Exception as exc:
            last = exc
    raise RuntimeError(f"Binance unavailable: {type(last).__name__}")


def measure(symbol: str, seconds: int = 15, get: Callable = _get, progress: Callable[[str], None] = lambda _t: None,
            sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.time) -> Dict[str, Any]:
    """Sample the book once a second for `seconds`, read the trades of that window, and compute everything."""
    lat = []
    for _ in range(5):
        _, ms = get("/api/v3/ping", {})
        lat.append(ms)
    srv, ms = get("/api/v3/time", {})
    clock_offset_ms = srv["serverTime"] - (clock() * 1000 - ms / 2)
    snaps, mids, books, start = [], [], [], clock()
    for k in range(seconds):
        progress(f"sampling the order book {k + 1}/{seconds}")
        d, ms = get("/api/v3/depth", {"symbol": symbol, "limit": 20})
        lat.append(ms)
        bids = [(float(p), float(q)) for p, q in d["bids"]]
        asks = [(float(p), float(q)) for p, q in d["asks"]]
        t = clock()
        snaps.append((bids[0][0], bids[0][1], asks[0][0], asks[0][1]))
        mids.append((t, (bids[0][0] + asks[0][0]) / 2))
        books.append((bids, asks))
        sleep(max(0.0, 1.0 - (clock() - t)))
    end = clock()
    raw, _ = get("/api/v3/aggTrades", {"symbol": symbol, "startTime": int(start * 1000), "endTime": int(end * 1000), "limit": 1000})
    trades = [{"t": x["T"] / 1000, "price": float(x["p"]), "qty": float(x["q"]), "buy": not x["m"]} for x in raw]
    bid, bq, ask, aq = snaps[-1]
    mid = (bid + ask) / 2
    spread = (ask - bid) / mid
    bids, asks = books[-1]
    depth_bid = sum(p * q for p, q in bids if p >= mid * 0.999)
    depth_ask = sum(p * q for p, q in asks if p <= mid * 1.001)
    ofi = order_flow_imbalance(snaps)
    dmid = [b[1] - a[1] for a, b in zip(mids, mids[1:])]
    signed = []
    for (t0, _), (t1, _) in zip(mids, mids[1:]):
        signed.append(sum((tr["qty"] if tr["buy"] else -tr["qty"]) for tr in trades if t0 <= tr["t"] < t1))
    one_sec_moves = [abs(x) / mid for x in dmid]
    typical_1s = float(np.mean(one_sec_moves)) if one_sec_moves else None          # mean |move|: generous to HFT
    median_1s = float(statistics.median(one_sec_moves)) if one_sec_moves else None
    taker_round_trip = 2 * TAKER_FEE + spread
    from core.quant.levels.level9_microstructure import compute_avellaneda_stoikov
    sigma_1s = float(np.std([x / mid for x in dmid])) if len(dmid) > 2 else 0.0
    a_s = compute_avellaneda_stoikov(mid_price=mid, inventory=0.0, gamma=0.1, sigma=sigma_1s * mid, time_horizon=60.0, kappa=1.5)
    return {
        "status": "OK", "symbol": symbol, "seconds": seconds, "measured_at": end,
        "latency_ms": {"median": float(statistics.median(lat)), "p95": float(np.percentile(lat, 95)), "min": float(min(lat)),
                       "samples": len(lat)},
        "clock_offset_ms": float(clock_offset_ms),
        "book": {"bid": bid, "ask": ask, "mid": mid, "spread": spread, "microprice": microprice(bid, bq, ask, aq),
                 "l1_imbalance": (bq - aq) / (bq + aq) if bq + aq else None,
                 "depth_usd_10bp": {"bid": depth_bid, "ask": depth_ask}},
        "ofi": {"sum": float(sum(ofi)), "per_step": ofi[-10:]},
        "kyle": kyle_lambda(dmid, signed) if len(dmid) >= 10 else None,
        "trades": trade_metrics(trades, mids),
        "typical_1s_move": typical_1s, "median_1s_move": median_1s,
        "almgren_chriss_example": _ac_example(mid, sigma_1s * mid, kyle_lambda(dmid, signed) if len(dmid) >= 10 else None),
        "avellaneda_stoikov": {k: float(v) for k, v in a_s.items()} if isinstance(a_s, dict) else None,
        "feasibility": feasibility(spread, typical_1s, float(statistics.median(lat))),
        "method": __doc__.strip(),
    }


def _ac_example(mid: float, sigma_px: float, kyle: Optional[Dict[str, float]], notional: float = 10_000.0) -> Optional[Dict[str, Any]]:
    """Illustration: selling `notional` USDT of the coin over 10 one-second steps. Temporary impact eta is taken from
    the measured Kyle lambda (price move per unit of signed volume), sigma from the 1-second mid changes."""
    if not kyle or kyle["lambda"] <= 0 or sigma_px <= 0:
        return None
    shares = notional / mid
    out = {}
    for name, lam in (("risk_neutral", 0.0), ("risk_averse", 1e-2 / max(sigma_px ** 2, 1e-12))):
        ac = almgren_chriss(shares, 10, sigma_px, kyle["lambda"], lam)
        out[name] = {"trades": [round(x, 8) for x in ac["trades"]], "expected_cost_usdt": ac["expected_cost"],
                     "cost_sd_usdt": math.sqrt(ac["cost_variance"])}
    out.update(notional=notional, shares=shares, eta=kyle["lambda"], sigma_px=sigma_px)
    return out


def feasibility(spread: float, typical_1s: Optional[float], latency_ms: float) -> Dict[str, Any]:
    """Can a high-frequency style work from this machine? Plain arithmetic against measured numbers."""
    taker_rt = 2 * TAKER_FEE + spread
    maker_rt = 2 * MAKER_FEE
    checks = [
        {"item": "Taker round trip (2 x 0.10 % fee + spread)", "value": taker_rt,
         "verdict": "too costly" if typical_1s is not None and taker_rt > 10 * typical_1s else "check",
         "note": f"a typical 1-second move is {typical_1s * 100:.4f}%" if typical_1s is not None else ""},
        {"item": "Maker round trip at the default VIP0 fee", "value": maker_rt,
         "verdict": "too costly", "note": "market makers need near-zero or negative (rebate) maker fees"},
        {"item": "Our REST round-trip latency (ms)", "value": latency_ms,
         "verdict": "far too slow for HFT" if latency_ms > 5 else "fast",
         "note": "co-located HFT reacts in microseconds; latency rank, not size, decides who earns (arXiv 2006.08682)"},
    ]
    viable = typical_1s is not None and taker_rt < typical_1s and latency_ms <= 5
    return {"hft_viable": viable, "checks": checks,
            "summary": ("Costs and latency would allow sub-second trading." if viable else
                        "Measured here: the round-trip cost is larger than a typical 1-second move and the latency is far "
                        "from co-located speeds, so sub-second trading from this machine loses money. The microstructure "
                        "numbers serve research and execution-cost estimates.")}
