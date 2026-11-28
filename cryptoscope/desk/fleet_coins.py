"""Which coins the fleet trades: operator-pinned coins + the scanner's top picks.

work/runtime/fleet_coins.json = {"pinned": ["XRPUSDT", ...], "scanner_picks": 10, "updated_by": ..., "updated_at": ...}
- pinned: always traded (operator exclusions such as BTC/ETH/SOL still apply).
- scanner_picks: how many scanner picks to add (0-20).
The autopilot merges them (pinned first) up to MAX_FLEET_SYMBOLS; the dashboard changes them only with
admin session + password, and pushes additions to a running fleet live (CommandBot ADD_SYMBOLS).
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

PATH = Path(__file__).resolve().parents[2] / "work" / "runtime" / "fleet_coins.json"
SYMBOL = re.compile(r"^[A-Z0-9]{2,15}USDT$")


def max_fleet_symbols() -> int:
    try:
        return max(1, min(40, int(os.environ.get("ZILLERS_MAX_FLEET_SYMBOLS", "25"))))
    except ValueError:
        return 25


def load(path: Optional[Path] = None) -> Dict[str, Any]:
    try:
        d = json.loads(Path(path or PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    pinned = [s for s in d.get("pinned", []) if isinstance(s, str) and SYMBOL.match(s)]
    try:
        picks = max(0, min(20, int(d.get("scanner_picks", 10))))
    except (TypeError, ValueError):
        picks = 10
    return {"pinned": pinned, "scanner_picks": picks, "updated_by": d.get("updated_by"), "updated_at": d.get("updated_at")}


def save(pinned: List[str], scanner_picks: int, actor: str, path: Optional[Path] = None) -> Dict[str, Any]:
    clean = []
    for s in pinned:
        s = str(s).strip().upper()
        if not SYMBOL.match(s):
            raise ValueError(f"Not a USDT spot symbol: {s!r}")
        if s not in clean:
            clean.append(s)
    if not 0 <= int(scanner_picks) <= 20:
        raise ValueError("scanner_picks must be 0-20")
    if len(clean) > max_fleet_symbols():
        raise ValueError(f"At most {max_fleet_symbols()} pinned coins")
    doc = {"pinned": clean, "scanner_picks": int(scanner_picks), "updated_by": actor, "updated_at": time.time()}
    p = Path(path or PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    return doc


def merge(pinned: List[str], scanner_top: List[str], picks: int, memes: Optional[List[str]] = None) -> List[str]:
    """Pinned coins first, then the meme sleeve (desk/meme_coins.py), then the scanner's best `picks`, no duplicates,
    capped at MAX_FLEET_SYMBOLS."""
    out = list(dict.fromkeys(list(pinned) + list(memes or [])))
    for s in scanner_top[:picks]:
        if s not in out:
            out.append(s)
    return out[:max_fleet_symbols()]
