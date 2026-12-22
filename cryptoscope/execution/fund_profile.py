"""Fund-size profile: fit the fleet's trading to how much money it trades.

The same strategy is a different business at $100, $25,000 and $5,000,000:
  * a small account cannot split itself into many positions: Binance refuses orders under 5 USDT, and a position
    that scales out half at the halfway point needs both halves above that minimum;
  * a large account moves the price it trades at: market impact grows with the square root of the order's share of
    the coin's daily volume (Almgren et al. 2005; Tóth et al. 2011), so thin coins and short-horizon targets stop
    paying for themselves.

This module turns the fund size (NAV, USDT) plus each coin's 24 h quote volume, bid/ask spread and daily volatility
into a profile, recomputed at every entry from the CURRENT NAV:

  tier             micro < $500 · small < $5k · medium < $50k · large < $500k · institutional
  min_position     the smallest position worth opening: 2.2 x the exchange minimum when scale-out is on, else 1.1 x
  max_positions    min(the tier's diversification target, what 90 % of the NAV can fund at min_position, coins)
  order_share      90 % of NAV / max_positions, capped by the tier (micro 30 % ... institutional 5 %)
  risk_per_trade   fixed-fractional risk to the stop by tier (1 % ... 0.25 %)
  per coin         the largest order the coin's liquidity allows (participation x 24 h quote volume, by tier),
                   and the round-trip cost at the order size: 2 fees + spread + 2 x impact,
                   impact = 0.7 x daily volatility x sqrt(order / 24 h volume)
  per trade        a trade is only worth taking if its target is at least 2.5 x its round-trip cost at this size
                   (cost_to_target <= 0.4: with the stop as far as the target, break-even needs a 70 % win rate).
                   A 4 x bar was measured first on the fleet's 74 latest approved trades (1 % targets, median cost
                   24 % of the target): it would have vetoed 35 of them, 2.5 x vetoes the worst 4
  capacity         how much of the fund the coins can absorb at max_positions orders within their liquidity caps

How it is applied (RiskBot, every entry; ZILLERS_FUND_PROFILE=report turns all of it into display only):
  * it can only VETO or SHRINK a trade: FUND_MAX_POSITIONS, FUND_LIQUIDITY (coin too thin for the minimum
    position at this size), FUND_COST (target too close for the costs at this size); order size is capped by
    order_share, the coin's liquidity cap and the tier's risk per trade;
  * the one exception is a fund too small to trade at all: when the operator's per-order cap is below
    min_position, the fleet start raises it just enough (never above the tier's order_share) so that orders
    clear the exchange minimum. Everything else stays the operator's call;
  * in paper test mode (one position per coin, 1/N each, chosen by the operator) the position count and per-order
    share are left to test mode; liquidity and cost checks still apply, since a trade the fund could not do at
    that cost is not a real test.
The profile and its reasons are on the P&L page (FUND PROFILE) and in /api/fund/profile.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
MARKET_FILE = ROOT / "work" / "runtime" / "fund_market.json"
INTERVAL_S = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400}

TIERS: Tuple[Tuple[str, float], ...] = (("micro", 500.0), ("small", 5_000.0), ("medium", 50_000.0),
                                        ("large", 500_000.0), ("institutional", math.inf))
TIER: Dict[str, Dict[str, float]] = {
    #                 target positions, largest order share, risk to stop per trade, share of 24 h volume per order
    "micro":         {"target_positions": 3, "max_order_share": 0.30, "risk_per_trade": 0.010, "participation": 0.002},
    "small":         {"target_positions": 6, "max_order_share": 0.18, "risk_per_trade": 0.0075, "participation": 0.001},
    "medium":        {"target_positions": 10, "max_order_share": 0.10, "risk_per_trade": 0.005, "participation": 0.0005},
    "large":         {"target_positions": 15, "max_order_share": 0.07, "risk_per_trade": 0.0035, "participation": 0.0002},
    "institutional": {"target_positions": 20, "max_order_share": 0.05, "risk_per_trade": 0.0025, "participation": 0.0001},
}
DEPLOY = 0.90               # keep 10 % cash for fees, partial fills and rounding
IMPACT_Y = 0.7              # square-root-law coefficient (order-of-one in the literature; 0.5-1 for crypto majors)
MAX_COST_TO_TARGET = 0.40   # a target must be >= 2.5 x its round-trip cost
MOVE_K = 1.5                # a typical target is ~1.5 x the interval's volatility (for the per-interval table)


def tier_of(nav: float) -> str:
    return next(name for name, top in TIERS if nav < top)


def min_position_usd(min_notional: float = 5.0, scale_out: bool = True) -> float:
    return round(min_notional * (2.2 if scale_out else 1.1), 2)


def impact_bps(order_usd: float, quote_vol_24h: float, sigma_daily: float) -> float:
    if order_usd <= 0:
        return 0.0
    if quote_vol_24h <= 0:
        return math.inf
    return 1e4 * IMPACT_Y * max(sigma_daily, 0.0) * math.sqrt(order_usd / quote_vol_24h)


def round_trip_bps(order_usd: float, coin: Dict[str, float], fee: float) -> float:
    """Two fees + the full spread (in at the ask, out at the bid) + impact on both legs."""
    return 2 * fee * 1e4 + float(coin.get("spread_bps") or 0.0) + 2 * impact_bps(
        order_usd, float(coin.get("quote_volume") or 0.0), float(coin.get("sigma") or 0.0))


def typical_move_bps(sigma_daily: float, interval: str) -> float:
    return 1e4 * MOVE_K * sigma_daily * math.sqrt(INTERVAL_S[interval] / 86400)


def build(nav: float, coins: Dict[str, Dict[str, float]], fee: float = 0.001, min_notional: float = 5.0,
          scale_out: bool = True, intervals: Sequence[str] = ("1m", "5m", "15m", "1h", "4h"),
          universe: Optional[int] = None) -> Dict[str, Any]:
    """The profile for a fund of `nav` USDT trading `coins` ({symbol: quote_volume, spread_bps, sigma}).
    `universe` = how many coins the fleet trades; a coin without market data still counts towards the position cap,
    so a failed market refresh can never shrink the cap (and block entries) on its own."""
    nav = float(nav)
    if not nav > 0 or not math.isfinite(nav):
        raise ValueError("NAV must be a positive number")
    tier = tier_of(nav)
    t = TIER[tier]
    min_pos = min_position_usd(min_notional, scale_out)
    affordable = int(nav * DEPLOY // min_pos)
    n_coins = max(len(coins), int(universe or 0)) or int(t["target_positions"])
    positions = max(0, min(int(t["target_positions"]), affordable, n_coins))
    order_share = round(min(DEPLOY / positions, t["max_order_share"]), 4) if positions else 0.0
    order_usd = nav * order_share
    notes: List[str] = [f"{tier} fund: ${nav:,.0f}"]
    if affordable < 1:
        notes.append(f"too small to trade: one position needs ${min_pos:.2f} (Binance minimum {min_notional:g} USDT"
                     + (", x2 so a half scale-out still clears it)" if scale_out else ")"))
    elif positions < t["target_positions"] and positions == affordable:
        notes.append(f"only {positions} position(s) fit: each needs at least ${min_pos:.2f}")
    per_coin: Dict[str, Dict[str, Any]] = {}
    for sym, c in sorted(coins.items()):
        liq_cap = float(c.get("quote_volume") or 0.0) * t["participation"]
        cap = min(order_usd, liq_cap)
        tradable = positions > 0 and cap >= min_pos
        cost = round_trip_bps(cap if tradable else min_pos, c, fee)
        moves = {iv: typical_move_bps(float(c.get("sigma") or 0.0), iv) for iv in intervals}
        per_coin[sym] = {"tradable": tradable, "max_order_usd": round(cap, 2), "liquidity_cap_usd": round(liq_cap, 2),
                         "round_trip_bps": round(cost, 2),
                         "impact_bps": round(impact_bps(cap, float(c.get("quote_volume") or 0.0), float(c.get("sigma") or 0.0)), 2),
                         "intervals_ok": [iv for iv, m in moves.items() if m > 0 and cost <= MAX_COST_TO_TARGET * m],
                         "why": None if tradable else (f"24 h volume ${float(c.get('quote_volume') or 0):,.0f} allows only "
                                                       f"${liq_cap:,.2f} per order (< ${min_pos:.2f})")}
    thin = [s for s, p in per_coin.items() if not p["tradable"]]
    if thin and positions:
        notes.append(f"{len(thin)} coin(s) too thin for this size: {', '.join(thin[:8])}")
    capped = [s for s, p in per_coin.items() if p["tradable"] and p["max_order_usd"] < order_usd - 0.01]
    if capped:
        notes.append(f"{len(capped)} coin(s) cap the order below ${order_usd:,.0f} for liquidity")
    caps = sorted((p["max_order_usd"] for p in per_coin.values() if p["tradable"]), reverse=True)[:positions]
    capacity = round(sum(caps), 2) if per_coin else round(order_usd * positions, 2)
    if per_coin and positions and capacity < 0.5 * order_usd * positions:
        notes.append(f"these coins absorb only ${capacity:,.0f} of the ${order_usd * positions:,.0f} the fund would "
                     f"deploy: add more liquid coins or accept idle cash")
    by_iv = {iv: sum(1 for p in per_coin.values() if p["tradable"] and iv in p["intervals_ok"]) for iv in intervals}
    tradable_n = sum(1 for p in per_coin.values() if p["tradable"])
    ok_iv = [iv for iv in intervals if tradable_n and by_iv[iv] >= max(1, tradable_n // 2)]
    if tradable_n and len(ok_iv) < len(intervals):
        notes.append("short timeframes cost too much here: " + ", ".join(iv for iv in intervals if iv not in ok_iv)
                     + f" targets are under {1 / MAX_COST_TO_TARGET:g}x the round-trip cost on most coins")
    return {"nav": round(nav, 2), "tier": tier, "min_position_usd": min_pos, "max_positions": positions,
            "order_share": order_share, "order_usd": round(order_usd, 2), "capacity_usd": capacity,
            "risk_per_trade": t["risk_per_trade"],
            "participation": t["participation"], "fee": fee, "intervals_ok": ok_iv, "coins_by_interval": by_iv,
            "coins": per_coin, "notes": notes, "max_cost_to_target": MAX_COST_TO_TARGET}


def check(profile: Dict[str, Any], symbol: str, entry: float, target: Optional[float], usd: float, open_positions: int,
          coin: Optional[Dict[str, float]], stop_distance: float = 0.0, current_risk_fraction: Optional[float] = None,
          test_mode: bool = False) -> Tuple[Optional[str], float, List[str]]:
    """(veto reason or None, the largest USD size allowed, notes). Restriction only: the cap is never above `usd`."""
    notes: List[str] = []
    if not test_mode and open_positions >= profile["max_positions"]:
        return (f"FUND_MAX_POSITIONS: a ${profile['nav']:,.0f} {profile['tier']} fund holds at most "
                f"{profile['max_positions']} positions"), 0.0, notes
    cap = usd if test_mode else min(usd, profile["nav"] * profile["order_share"])
    pc = (profile.get("coins") or {}).get(symbol)
    if pc is not None:
        if not pc["tradable"]:
            return f"FUND_LIQUIDITY: {symbol} {pc['why']}", 0.0, notes
        # test mode keeps its own 1/N order size, so only the coin's liquidity caps it (not the fund's order share)
        coin_cap = pc["liquidity_cap_usd"] if test_mode else pc["max_order_usd"]
        if coin_cap < cap:
            notes.append(f"liquidity cap ${coin_cap:,.0f}")
            cap = coin_cap
    if current_risk_fraction and stop_distance > 0 and profile["risk_per_trade"] < current_risk_fraction:
        risk_cap = profile["nav"] * profile["risk_per_trade"] / stop_distance
        if risk_cap < cap:
            notes.append(f"risk {profile['risk_per_trade']:.2%} to the stop")
            cap = risk_cap
    if coin and target and entry > 0:
        move = abs(target - entry) / entry * 1e4
        cost = round_trip_bps(max(cap, 0.0), coin, profile["fee"])
        if move > 0 and cost > MAX_COST_TO_TARGET * move:
            return (f"FUND_COST: target {move:.0f} bp is under {1 / MAX_COST_TO_TARGET:g}x the {cost:.0f} bp round trip "
                    f"at ${cap:,.0f} ({profile['tier']} fund)"), 0.0, notes
    return None, max(0.0, min(cap, usd)), notes


# --------------------------------------------------------------------------- market data (public, no keys)
def _get_json(url: str, timeout: float = 10.0) -> Any:
    from urllib.request import Request, urlopen
    with urlopen(Request(url, headers={"User-Agent": "ZILLERS-Fund/1.0"}), timeout=timeout) as r:  # noqa: S310 - fixed host
        return json.loads(r.read().decode("utf-8"))


def fetch_market(symbols: Sequence[str], get: Callable[[str], Any] = _get_json) -> Dict[str, Dict[str, float]]:
    """24 h quote volume, top-of-book spread and a daily volatility estimate (Parkinson, from the 24 h high/low)."""
    base = "https://data-api.binance.vision/api/v3"
    want = set(symbols)
    stats = {r["symbol"]: r for r in get(base + "/ticker/24hr") if r.get("symbol") in want}
    out: Dict[str, Dict[str, float]] = {}
    for sym in symbols:
        r = stats.get(sym)
        if not r:
            continue
        hi, lo = float(r.get("highPrice") or 0), float(r.get("lowPrice") or 0)
        bid, ask = float(r.get("bidPrice") or 0), float(r.get("askPrice") or 0)
        sigma = math.log(hi / lo) / (2 * math.sqrt(math.log(2))) if hi > 0 and lo > 0 else 0.0
        out[sym] = {"quote_volume": float(r.get("quoteVolume") or 0), "sigma": round(sigma, 6),
                    "spread_bps": round((ask - bid) / ((ask + bid) / 2) * 1e4, 3) if bid > 0 and ask >= bid else 0.0}
    return out


def save_market(market: Dict[str, Dict[str, float]], path: Path = MARKET_FILE, now: Optional[float] = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"at": now or time.time(), "coins": market}, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def load_market(path: Path = MARKET_FILE, max_age_s: float = 3 * 86400) -> Dict[str, Dict[str, float]]:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if time.time() - float(doc.get("at", 0)) > max_age_s:
        return {}
    return doc.get("coins") or {}


class FundGate:
    """RiskBot's view: the profile at the current NAV (cached per 1 % NAV step), from the market file on disk."""

    def __init__(self, path: Path = MARKET_FILE, fee: float = 0.001, min_notional: float = 5.0):
        self.path = Path(path)
        self.fee, self.min_notional = fee, min_notional
        self.mode = os.environ.get("ZILLERS_FUND_PROFILE", "apply").lower()
        self._mtime: Optional[float] = None
        self._market: Dict[str, Dict[str, float]] = {}
        self._cache: Dict[Tuple[int, bool, int], Dict[str, Any]] = {}
        self._lock = threading.Lock()

    def market(self) -> Dict[str, Dict[str, float]]:
        try:
            m = os.path.getmtime(self.path)
        except OSError:
            return self._market
        if m != self._mtime:
            self._market, self._mtime, self._cache = load_market(self.path), m, {}
        return self._market

    def profile(self, nav: float, scale_out: bool = True, coins: Optional[Sequence[str]] = None) -> Dict[str, Any]:
        market = self.market()
        sub = {s: market[s] for s in coins if s in market} if coins else market
        key = (int(round(math.log(max(nav, 1e-9)) * 100)), bool(scale_out), hash(tuple(sorted(sub))))
        with self._lock:
            if key not in self._cache:
                self._cache = {key: build(nav, sub, self.fee, self.min_notional, scale_out,
                                          universe=len(coins) if coins else None)}
            return self._cache[key]

    def check(self, nav: float, symbol: str, entry: float, target: Optional[float], usd: float, open_positions: int,
              stop_distance: float = 0.0, current_risk_fraction: Optional[float] = None, test_mode: bool = False,
              scale_out: bool = True, coins: Optional[Sequence[str]] = None) -> Tuple[Optional[str], float, List[str]]:
        if self.mode in ("report", "off", "0") or nav <= 0:
            return None, usd, []
        prof = self.profile(nav, scale_out, coins)
        why, cap, notes = check(prof, symbol, entry, target, usd, open_positions, self.market().get(symbol),
                                stop_distance, current_risk_fraction, test_mode)
        return why, cap, notes


def apply_start(risk_bot: Any, profile: Dict[str, Any], test_mode: bool = False) -> List[str]:
    """At fleet start: the one raise (a fund too small for its own per-order cap), and the position count when the
    profile is tighter. Returns what changed, for the log."""
    changed: List[str] = []
    nav = float(profile["nav"])
    if profile["max_positions"] and nav * float(risk_bot.max_order_pct) < profile["min_position_usd"]:
        need = min(profile["order_share"], max(profile["min_position_usd"] / nav, float(risk_bot.max_order_pct)))
        if need > risk_bot.max_order_pct:
            changed.append(f"max_order_pct {risk_bot.max_order_pct:.2%} -> {need:.2%} (orders must clear "
                           f"${profile['min_position_usd']:.2f})")
            risk_bot.max_order_pct = need
            risk_bot.max_per_coin_pct = max(float(risk_bot.max_per_coin_pct), need)
    if not test_mode and profile["max_positions"] < int(risk_bot.max_open_positions):
        changed.append(f"max_open_positions {risk_bot.max_open_positions} -> {profile['max_positions']}")
        risk_bot.max_open_positions = max(1, int(profile["max_positions"]))
    return changed


def refresh(symbols: Sequence[str], path: Path = MARKET_FILE, get: Callable[[str], Any] = _get_json) -> Dict[str, Any]:
    market = fetch_market(symbols, get)
    if market:
        save_market(market, path)
    return {"coins": len(market), "at": time.time()}


def report(nav: float, symbols: Sequence[str], fee: float = 0.001, scale_out: bool = True,
           path: Path = MARKET_FILE, get: Optional[Callable[[str], Any]] = None) -> Dict[str, Any]:
    """The dashboard's view: profile at this NAV plus the same profile at other fund sizes, for comparison."""
    market = load_market(path)
    missing = [s for s in symbols if s not in market]
    if missing and get is not None:
        try:
            market.update(fetch_market(symbols, get))
            save_market(market, path)
        except Exception:
            pass
    sub = {s: market[s] for s in symbols if s in market}
    prof = build(nav, sub, fee, 5.0, scale_out, universe=len(symbols))
    ladder = []
    for size in (100, 1_000, 10_000, 100_000, 1_000_000, 10_000_000):
        p = build(size, sub, fee, 5.0, scale_out, universe=len(symbols))
        ladder.append({"nav": size, "tier": p["tier"], "max_positions": p["max_positions"], "order_usd": p["order_usd"],
                       "risk_per_trade": p["risk_per_trade"], "capacity_usd": p["capacity_usd"], "tradable_coins": sum(1 for c in p["coins"].values() if c["tradable"]),
                       "intervals_ok": p["intervals_ok"]})
    return {"status": "OK", "profile": prof, "ladder": ladder, "market_coins": len(sub),
            "mode": os.environ.get("ZILLERS_FUND_PROFILE", "apply").lower(), "method": __doc__}
