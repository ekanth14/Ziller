"""Which coins the fleet trades: operator-pinned coins + the scanner's top picks.

work/runtime/fleet_coins.json = {"pinned": ["XRPUSDT", ...], "scanner_picks": 10, "min_volume": 10000000, "updated_by": ...}
- pinned: always traded (operator exclusions, ZILLERS_EXCLUDE_SYMBOLS, still apply).
- scanner_picks: how many scanner picks to add (0-100).
- min_volume: the least 24 h volume in USDT a coin needs before the scanner looks at it (1 M or more, default 10 M):
      python -m cryptoscope.desk.fleet_coins --picks 100 --min-volume 1000000
  The scanner still drops coins with a wide spread or a thin order book, and RiskBot refuses a trade whose target cannot
  pay its costs, so a lower minimum adds coins without letting expensive ones trade.
The autopilot merges them (pinned first) up to max_fleet_symbols(); the dashboard changes them only with
admin session + password, and pushes additions to a running fleet live (CommandBot ADD_SYMBOLS).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

PATH = Path(__file__).resolve().parents[2] / "work" / "runtime" / "fleet_coins.json"
SYMBOL = re.compile(r"^[A-Z0-9]{2,15}USDT$")
MAX_COINS = 100                                      # Binance has about 70 coins that pass the scanner's filters
DEFAULT_MIN_VOLUME, LOWEST_MIN_VOLUME = 10_000_000.0, 1_000_000.0


def max_fleet_symbols() -> int:
    try:
        return max(1, min(MAX_COINS, int(os.environ.get("ZILLERS_MAX_FLEET_SYMBOLS", MAX_COINS))))
    except ValueError:
        return MAX_COINS


def load(path: Optional[Path] = None) -> Dict[str, Any]:
    try:
        d = json.loads(Path(path or PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    pinned = [s for s in d.get("pinned", []) if isinstance(s, str) and SYMBOL.match(s)]
    try:
        picks = max(0, min(MAX_COINS, int(d.get("scanner_picks", 10))))
    except (TypeError, ValueError):
        picks = 10
    volume = d.get("min_volume")
    if not isinstance(volume, (int, float)) or not LOWEST_MIN_VOLUME <= volume < float("inf"):
        volume = DEFAULT_MIN_VOLUME
    return {"pinned": pinned, "scanner_picks": picks, "min_volume": float(volume), "updated_by": d.get("updated_by"),
            "updated_at": d.get("updated_at")}


def save(pinned: List[str], scanner_picks: int, actor: str, path: Optional[Path] = None,
         min_volume: Optional[float] = None) -> Dict[str, Any]:
    """Save the coin choice. Without `min_volume` (the Live page does not send it) the saved minimum stays."""
    clean = []
    for s in pinned:
        s = str(s).strip().upper()
        if not SYMBOL.match(s):
            raise ValueError(f"Not a USDT spot symbol: {s!r}")
        if s not in clean:
            clean.append(s)
    if not 0 <= int(scanner_picks) <= MAX_COINS:
        raise ValueError(f"scanner_picks must be 0-{MAX_COINS}")
    volume = load(path)["min_volume"] if min_volume is None else float(min_volume)
    if not LOWEST_MIN_VOLUME <= volume < float("inf"):
        raise ValueError(f"the minimum 24 h volume must be at least {LOWEST_MIN_VOLUME:,.0f} USDT")
    if len(clean) > max_fleet_symbols():
        raise ValueError(f"At most {max_fleet_symbols()} pinned coins")
    doc = {"pinned": clean, "scanner_picks": int(scanner_picks), "min_volume": volume, "updated_by": actor,
           "updated_at": time.time()}
    p = Path(path or PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    return doc


def set_min_volume(usdt: float, actor: str, path: Optional[Path] = None) -> Dict[str, Any]:
    d = load(path)
    return save(d["pinned"], d["scanner_picks"], actor, path, min_volume=usdt)


def merge(pinned: List[str], scanner_top: List[str], picks: int, memes: Optional[List[str]] = None) -> List[str]:
    """Pinned coins first, then the meme sleeve (desk/meme_coins.py), then the scanner's best `picks`, no duplicates,
    capped at max_fleet_symbols()."""
    out = list(dict.fromkeys(list(pinned) + list(memes or [])))
    for s in scanner_top[:picks]:
        if s not in out:
            out.append(s)
    return out[:max_fleet_symbols()]


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="How many coins the scanner may give the fleet, and how liquid they must be")
    ap.add_argument("--picks", type=int, help=f"how many scanner picks to trade (0-{MAX_COINS})")
    ap.add_argument("--min-volume", type=float, help=f"least 24 h volume in USDT ({LOWEST_MIN_VOLUME:,.0f} or more)")
    args = ap.parse_args(argv)
    d = load()
    if args.picks is not None or args.min_volume is not None:
        try:
            d = save(d["pinned"], d["scanner_picks"] if args.picks is None else args.picks, "command line",
                     min_volume=args.min_volume)
        except ValueError as err:
            print(err)
            return 2
    print(f"Up to {min(d['scanner_picks'], max_fleet_symbols())} scanner picks with at least {d['min_volume']:,.0f} USDT of "
          f"24 h volume, {len(d['pinned'])} pinned. The autopilot uses this at its next scan.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
