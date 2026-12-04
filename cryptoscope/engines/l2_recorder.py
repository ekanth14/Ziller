"""Record Binance spot order-book diffs and trades for the HftBacktest market-making backtest.

Public data only (no keys). Writes work/engines/l2/<SYMBOL>-<UTC stamp>.jsonl.gz, one line per message:
    <local receive time, ns> <json>
- combined-stream messages: {"stream": "<sym>@depth@100ms", "data": depthUpdate} and {"stream": "<sym>@trade", ...}
- one REST snapshot (GET /api/v3/depth?limit=1000) taken after the stream starts, as {"snapshot": {...}}
plus <same name>.json with the pair's tick size, lot size and the recording window. The HftBacktest worker drops
diffs older than the snapshot (Binance's lastUpdateId rule) and builds its event file from the rest.
"""
from __future__ import annotations

import asyncio
import gzip
import json
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Optional

ROOT = Path(__file__).resolve().parents[2]
L2_DIR = ROOT / "work" / "engines" / "l2"
WS = "wss://stream.binance.com:9443/stream?streams={s}@depth@100ms/{s}@trade"
REST = "https://api.binance.com"


def _get(path: str, timeout: float = 10.0) -> Any:
    req = urllib.request.Request(REST + path, headers={"User-Agent": "ZILLERS-L2/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed public host
        return json.loads(r.read().decode("utf-8"))


def filters(symbol: str) -> Dict[str, float]:
    info = _get(f"/api/v3/exchangeInfo?symbol={symbol}")["symbols"][0]
    f = {x["filterType"]: x for x in info["filters"]}
    return {"tick_size": float(f["PRICE_FILTER"]["tickSize"]), "lot_size": float(f["LOT_SIZE"]["stepSize"]),
            "min_notional": float((f.get("NOTIONAL") or f.get("MIN_NOTIONAL") or {}).get("minNotional", 0) or 0)}


async def _record(symbol: str, seconds: float, out, progress: Callable[[str], None]) -> Dict[str, int]:
    import websockets  # in the app's .venv
    counts = {"depth": 0, "trade": 0}
    started = time.time()
    snap_task: Optional[asyncio.Task] = None
    async with websockets.connect(WS.format(s=symbol.lower()), ping_interval=20, ping_timeout=10,
                                  max_size=2 ** 22) as ws:
        while time.time() - started < seconds:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=5)
            except asyncio.TimeoutError:
                continue
            out.write(f"{time.time_ns()} {raw}\n".encode())
            kind = "trade" if "@trade" in raw[:60] else "depth"
            counts[kind] += 1
            if snap_task is None and counts["depth"] >= 3:         # snapshot after the diff stream is buffering
                snap_task = asyncio.get_running_loop().run_in_executor(
                    None, _get, f"/api/v3/depth?symbol={symbol}&limit=1000")
            if snap_task is not None and snap_task.done() and "snapshot" not in counts:
                out.write(f"{time.time_ns()} {json.dumps({'snapshot': snap_task.result()})}\n".encode())
                counts["snapshot"] = 1
            n = counts["depth"] + counts["trade"]
            if n % 500 == 0:
                progress(f"recording {symbol}: {time.time() - started:.0f}/{seconds:.0f} s, {n} messages")
    if "snapshot" not in counts:
        raise RuntimeError("no order-book snapshot was received")
    return counts


def record(symbol: str, seconds: float = 300.0, progress: Callable[[str], None] = lambda _t: None,
           out_dir: Path = L2_DIR) -> Dict[str, Any]:
    symbol = symbol.upper()
    if not symbol.isalnum() or not 5 <= len(symbol) <= 20:
        raise ValueError("Invalid symbol")
    seconds = max(30.0, min(float(seconds), 3600.0))
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = {"symbol": symbol, **filters(symbol), "seconds": seconds, "started": time.time()}
    path = out_dir / f"{symbol}-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}.jsonl.gz"
    with gzip.open(path, "wb") as out:
        counts = asyncio.run(_record(symbol, seconds, out, progress))
    meta.update(counts, ended=time.time(), file=str(path))
    path.with_suffix("").with_suffix(".json").write_text(json.dumps(meta), encoding="utf-8")
    return meta


def recordings(symbol: Optional[str] = None, out_dir: Path = L2_DIR) -> list:
    """Recorded files, newest first, with their metadata."""
    rows = []
    for meta in sorted(out_dir.glob("*.json"), reverse=True):
        try:
            m = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (symbol is None or m.get("symbol") == symbol.upper()) and Path(m.get("file", "")).is_file():
            rows.append(m)
    return rows
