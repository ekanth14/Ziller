"""Meme-coin sleeve: the most-traded meme coins on Binance spot join the fleet's coin list.

Selection (refreshed by the autopilot every cycle, cached 1 h):
  candidates  a curated list of well-known meme coins (MEMES below) that trade against USDT on Binance spot
  liquidity   24 h quote volume >= ZILLERS_MEME_MIN_VOLUME (default 5 M USDT; the spread and thin-book guards still check every order): bulk volume, tight spreads
  ranking     by 24 h quote volume; the top `meme_picks` (work/runtime/meme_coins.json, default 4, 0 = off)
Risk: meme coins move 2-5x more than large caps, so RiskBot trades them at ZILLERS_MEME_SIZE_MULT (default 0.5) of
the normal size; every other gate (debate, analysts, lessons, controllers, open-risk cap) applies unchanged.
ZILLERS_MEMES=0 switches the sleeve off. Paper only, like the rest of the fleet.
"""
from __future__ import annotations

import json
import os
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

PATH = Path(__file__).resolve().parents[2] / "work" / "runtime" / "meme_coins.json"
MEMES = ("DOGE", "SHIB", "PEPE", "FLOKI", "BONK", "WIF", "BOME", "MEME", "PEOPLE", "TURBO", "NEIRO", "PNUT", "ACT",
         "TRUMP", "1000SATS", "1MBABYDOGE", "DOGS", "MEW", "BRETT", "POPCAT", "MOG", "SPX", "FARTCOIN", "PENGU", "WLFI")
HOSTS = ("https://api.binance.com", "https://data-api.binance.vision")
_cache: Dict[str, Any] = {}


def _tickers() -> List[Dict[str, Any]]:
    err = None
    for h in HOSTS:
        try:
            req = urllib.request.Request(h + "/api/v3/ticker/24hr", headers={"User-Agent": "ZILLERS-Memes/1.0"})
            with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310 - fixed public hosts
                return json.loads(r.read().decode("utf-8"))
        except Exception as exc:
            err = exc
    raise RuntimeError(f"tickers unavailable: {type(err).__name__}")


def load(path: Optional[Path] = None) -> Dict[str, Any]:
    try:
        d = json.loads(Path(path or PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    try:
        picks = max(0, min(10, int(d.get("meme_picks", 4))))
    except (TypeError, ValueError):
        picks = 4
    return {**d, "meme_picks": picks, "selected": [s for s in d.get("selected", []) if isinstance(s, str)]}


def _save(doc: Dict[str, Any], path: Optional[Path] = None) -> None:
    p = Path(path or PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def set_picks(n: int, path: Optional[Path] = None) -> Dict[str, Any]:
    if not 0 <= int(n) <= 10:
        raise ValueError("meme_picks must be 0-10")
    doc = load(path)
    doc["meme_picks"] = int(n)
    _save(doc, path)
    return doc


def discover(fetch: Callable[[], List[Dict[str, Any]]] = _tickers, path: Optional[Path] = None,
             now: Optional[float] = None, max_age: float = 3600.0) -> Dict[str, Any]:
    """Rank the meme coins by 24 h USDT volume, keep the liquid ones, save the top `meme_picks`."""
    now = time.time() if now is None else now
    doc = load(path)
    if os.environ.get("ZILLERS_MEMES", "1") == "0":       # sleeve switched off
        return {**doc, "selected": [], "disabled": True}
    if doc.get("at") and now - float(doc["at"]) < max_age and path is None and _cache.get("at") == doc.get("at"):
        return doc
    min_vol = float(os.environ.get("ZILLERS_MEME_MIN_VOLUME", "5000000"))
    want = {m + "USDT" for m in MEMES}
    rows = [{"symbol": t["symbol"], "volume_usdt": float(t.get("quoteVolume") or 0),
             "change_24h": float(t.get("priceChangePercent") or 0) / 100}
            for t in fetch() if t.get("symbol") in want]
    rows.sort(key=lambda r: -r["volume_usdt"])
    liquid = [r for r in rows if r["volume_usdt"] >= min_vol]
    doc.update(at=now, min_volume=min_vol, ranked=rows, selected=[r["symbol"] for r in liquid[:doc["meme_picks"]]])
    _save(doc, path)
    _cache["at"] = now
    return doc


def is_meme(symbol: str) -> bool:
    s = str(symbol).upper()
    return s.endswith("USDT") and s[:-4] in MEMES


def size_mult(symbol: str) -> float:
    if not is_meme(symbol):
        return 1.0
    try:
        return min(1.0, max(0.0, float(os.environ.get("ZILLERS_MEME_SIZE_MULT", "0.5"))))
    except ValueError:
        return 0.5
