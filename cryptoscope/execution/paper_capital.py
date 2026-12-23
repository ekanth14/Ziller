"""The paper account's starting capital.

Set in rupees; converted to USDT once, at the USD/INR rate of the day it is set, and stored in
work/runtime/paper_capital.json so the account does not change size with the exchange rate. Without that
file the fleet keeps its original 10,000 USDT paper account.

    python -m cryptoscope.execution.paper_capital --inr 3000     # start a new paper account
    python -m cryptoscope.execution.paper_capital                # show the current one

Setting it starts a NEW account from that moment: the P&L page counts trades opened after `set_at` towards
it; earlier trades stay in the history as the previous account. Paper money only.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parents[2]
FILE = ROOT / "work" / "runtime" / "paper_capital.json"
DEFAULT_USDT = 10_000.0
MIN_ORDER_USDT = 5.0            # Binance spot minimum order value (NOTIONAL filter) on most USDT pairs


def load(path: Path = FILE) -> Optional[Dict[str, Any]]:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return d if float(d.get("usdt", 0)) > 0 else None
    except (OSError, ValueError, TypeError):
        return None


def capital_usdt(path: Path = FILE) -> float:
    d = load(path)
    return float(d["usdt"]) if d else DEFAULT_USDT


def account_start(path: Path = FILE) -> Optional[float]:
    """When the current paper account started (None = the original account, since the beginning)."""
    d = load(path)
    return float(d["set_at"]) if d and d.get("set_at") else None


def limit(name: str, default: float, path: Path = FILE) -> float:
    """A per-account risk limit chosen by the operator (max_order_pct / max_per_coin_pct). An environment variable
    ZILLERS_<NAME> overrides the file; otherwise the RiskBot default applies."""
    env = os.environ.get("ZILLERS_" + name.upper())
    if env:
        return float(env)
    d = load(path) or {}
    v = d.get(name)
    return float(v) if isinstance(v, (int, float)) and 0 < float(v) <= 1 else default


def set_limits(path: Path = FILE, **limits: float) -> Dict[str, Any]:
    d = load(path)
    if not d:
        raise ValueError("set the capital first (--inr)")
    for k, v in limits.items():
        if k not in ("max_order_pct", "max_per_coin_pct") or not (0 < float(v) <= 0.5):
            raise ValueError(f"{k} must be between 0 and 0.5")
        d[k] = float(v)
    tmp = Path(path).with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return d


def no_position_limit(mode: str, path: Path = FILE) -> bool:
    """The operator lifted the limit on the number of trades (--position-limit off). PAPER and TESTNET only."""
    return str(mode).upper() in ("PAPER", "TESTNET") and (load(path) or {}).get("position_limit") is False


def set_options(path: Path = FILE, **opts: Any) -> Dict[str, Any]:
    """Options kept with the account: bnb_fee_discount (bool), entry_mode (maker/taker), maker_wait_s, position_limit
    (False = no limit on the number of trades, see no_position_limit)."""
    d = load(path)
    if not d:
        raise ValueError("set the capital first (--inr)")
    for k, v in opts.items():
        if k in ("bnb_fee_discount", "position_limit"):
            d[k] = bool(v)
        elif k == "entry_mode" and v in ("maker", "taker"):
            d[k] = v
        elif k == "maker_wait_s" and 5 <= float(v) <= 900:
            d[k] = float(v)
        else:
            raise ValueError(f"invalid option {k}={v}")
    tmp = Path(path).with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return d


def set_inr(inr: float, usd_inr: float, path: Path = FILE, now: Optional[float] = None) -> Dict[str, Any]:
    if not (inr > 0 and usd_inr > 0):
        raise ValueError("capital and exchange rate must be positive")
    d = {"inr": float(inr), "usd_inr": float(usd_inr), "usdt": round(inr / usd_inr, 4),
         "set_at": time.time() if now is None else now}
    previous = load(path) or {}
    d.update({k: previous[k] for k in ("max_order_pct", "max_per_coin_pct", "bnb_fee_discount", "entry_mode", "maker_wait_s",
                                       "test_mode", "position_limit")
              if k in previous})                                       # keep the operator's limits and cost options
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return d


def set_usdt(usdt: float, usd_inr: float, path: Path = FILE, now: Optional[float] = None) -> Dict[str, Any]:
    """Start a new paper account sized in USDT (the rupee figure is kept for the P&L page's INR view)."""
    if not (usdt > 0 and usd_inr > 0):
        raise ValueError("capital and exchange rate must be positive")
    d = set_inr(round(usdt * usd_inr, 2), usd_inr, path, now)
    d["usdt"] = float(usdt)
    tmp = Path(path).with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return d


def is_test_mode(path: Path = FILE) -> bool:
    """Paper test mode (cryptoscope/execution/paper_test_mode.py): entry caps and filters lifted in PAPER only.
    ZILLERS_PAPER_TEST_MODE=1/0 overrides the stored switch."""
    env = os.environ.get("ZILLERS_PAPER_TEST_MODE")
    if env in ("0", "1"):
        return env == "1"
    return bool((load(path) or {}).get("test_mode"))


def set_test_mode(on: bool, path: Path = FILE) -> Dict[str, Any]:
    d = load(path)
    if not d:
        raise ValueError("set the capital first (--usdt or --inr)")
    d["test_mode"] = bool(on)
    tmp = Path(path).with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return d


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Paper account capital")
    ap.add_argument("--inr", type=float, help="start a new paper account with this many rupees")
    ap.add_argument("--usdt", type=float, help="start a new paper account with this many USDT")
    ap.add_argument("--test-mode", choices=["on", "off"],
                    help="paper test mode: lift entry caps, filters, loss breakers and debate vetoes in PAPER (each trade's stop, kill switch and LIVE lock stay)")
    ap.add_argument("--max-order-pct", type=float, help="largest single order as a fraction of capital (default 0.05)")
    ap.add_argument("--max-per-coin-pct", type=float, help="largest exposure to one coin (default 0.15)")
    ap.add_argument("--bnb-fees", choices=["on", "off"], help="pay fees in BNB: 0.075 %% per side instead of 0.10 %%")
    ap.add_argument("--entry", choices=["maker", "taker"], help="maker = rest a limit order at the bid; taker = market order")
    ap.add_argument("--maker-wait", type=float, help="seconds a maker entry may rest before it is skipped (default 60)")
    ap.add_argument("--position-limit", choices=["on", "off"],
                    help="off = PAPER and TESTNET may hold and open any number of trades that the account's own money can "
                         "pay for; stops, loss limits and the open-risk cap stay (default on)")
    args = ap.parse_args(argv)
    if args.usdt:
        from cryptoscope.fx.rate_service import FxRateService
        fx = FxRateService().get_rate("INR")
        if not fx.get("rate"):
            print("USD/INR rate unavailable right now; try again in a minute.")
            return 1
        d = set_usdt(args.usdt, float(fx["rate"]))
        print(f"New paper account: {d['usdt']:,.2f} USDT (Rs {d['inr']:,.0f} at Rs {d['usd_inr']:.2f}/USD)")
    elif args.inr:
        from cryptoscope.fx.rate_service import FxRateService
        fx = FxRateService().get_rate("INR")
        if not fx.get("rate"):
            print("USD/INR rate unavailable right now; try again in a minute.")
            return 1
        d = set_inr(args.inr, float(fx["rate"]))
        print(f"New paper account: Rs {d['inr']:,.0f} = {d['usdt']:.2f} USDT at Rs {d['usd_inr']:.2f}/USD")
    lim = {k: v for k, v in (("max_order_pct", args.max_order_pct), ("max_per_coin_pct", args.max_per_coin_pct)) if v}
    if lim:
        set_limits(**lim)
    opts = {}
    if args.bnb_fees:
        opts["bnb_fee_discount"] = args.bnb_fees == "on"
    if args.entry:
        opts["entry_mode"] = args.entry
    if args.maker_wait:
        opts["maker_wait_s"] = float(args.maker_wait)
    if args.position_limit:
        opts["position_limit"] = args.position_limit == "on"
    if opts:
        set_options(**opts)
    if args.test_mode:
        set_test_mode(args.test_mode == "on")
    d = load()
    if d:
        print("Paper test mode: " + ("ON - caps, filters, loss breakers and debate vetoes lifted in PAPER "
                                     "(each trade's stop, the kill switch and the LIVE lock stay)" if is_test_mode() else "off"))
    if d and is_test_mode():
        from cryptoscope.desk.fleet_coins import max_fleet_symbols
        n = max_fleet_symbols()
        print(f"PAPER limits (test mode): one position per coin, each 1/N of the account; with up to {n} coins that is "
              f"{capital_usdt() / n:,.0f} USDT per trade; TESTNET keeps {limit('max_order_pct', 0.05):.0%} / "
              f"{limit('max_per_coin_pct', 0.15):.0%}. Restart the fleet to apply changes.")
    elif d:
        print(f"Limits: {limit('max_order_pct', 0.05):.0%} per order, {limit('max_per_coin_pct', 0.15):.0%} per coin "
              f"= up to Rs {d['inr'] * limit('max_order_pct', 0.05):,.0f} per trade")
    if no_position_limit("TESTNET"):
        print("Number of trades: no limit in PAPER and TESTNET; the account's own money is the limit. Restart the fleet to apply.")
    print(f"Paper capital: {capital_usdt():.2f} USDT" + (f" (Rs {d['inr']:,.0f}, since {time.ctime(d['set_at'])})" if d else
                                                       " (original account)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
