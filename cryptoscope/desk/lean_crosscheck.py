"""ZILLERS crypto <-> QuantConnect LEAN cross-check.

The Strategy Lab decides WHEN a strategy is long on a Binance pair. LEAN, an independent open-source engine
(github.com/QuantConnect/Lean, Apache-2.0) built locally, executes the same position changes with its own Binance
brokerage model (cash account), BinanceFeeModel, market-order fills and portfolio bookkeeping. The two trade lists
are compared trade by trade: a large gap means a cost, fill or bookkeeping assumption in one of the engines needs
a look. Paper research only: the LEAN algorithm has no brokerage connection.

Lab execution: decided on bar t's close, filled at bar t+1's open, `fee_bps` per side.
LEAN execution: the market order placed when bar t closes is filled by LEAN's own fill model on the next price it
sees; on a 24/7 market that is bar t+1's open. Fees come from LEAN's BinanceFeeModel (taken in the coin on buys,
as Binance does on a cash account), so the trade's net result is LEAN's own change in portfolio value.

On Windows LEAN runs inside WSL (~/lean); on macOS/Linux it runs natively from ~/lean. Supports 1h and 1d bars
(LEAN's hour and daily crypto resolutions).
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "cryptoscope" / "lean"
RUN = ROOT / "work" / "lean-run"
DISTRO = os.environ.get("ZILLERS_WSL_DISTRO", "Ubuntu")
NATIVE = os.name != "nt"
LEAN_DATA = Path.home() if NATIVE else Path("//wsl.localhost") / DISTRO / "home"
LEAN_DATA_SUB = "lean/Data"
NOTIONAL = 10_000.0
RESOLUTION = {"1h": "hour", "1d": "daily"}

Candles = Sequence[Dict[str, float]]


def wsl(path) -> str:
    """Windows path -> WSL path (/mnt/c/...); unchanged on macOS/Linux."""
    p = Path(path).resolve()
    if NATIVE:
        return str(p)
    return "/mnt/" + p.drive[0].lower() + p.as_posix()[2:]


def stamp(t: float) -> str:
    return datetime.fromtimestamp(float(t), timezone.utc).strftime("%Y%m%d %H:%M")


def lean_installed() -> bool:
    homes = [LEAN_DATA] if NATIVE else (list(LEAN_DATA.iterdir()) if LEAN_DATA.exists() else [])
    return any((h / LEAN_DATA_SUB / "market-hours").exists() for h in homes)


def prepare_data() -> Path:
    """LEAN data folder: market hours, symbol properties and interest rates copied once from the LEAN clone."""
    data = RUN / "data"
    for sub in ("market-hours", "symbol-properties", "alternative/interest-rate/usa"):
        if not (data / sub).exists():
            homes = [LEAN_DATA] if NATIVE else (list(LEAN_DATA.iterdir()) if LEAN_DATA.exists() else [])
            src = next((h / LEAN_DATA_SUB / sub for h in homes if (h / LEAN_DATA_SUB / sub).exists()), None)
            if src is None:
                raise ValueError("LEAN is not installed (~/lean" + ("" if NATIVE else " in WSL") +
                                 "). See docs/LEAN_CROSSCHECK.md")
            shutil.copytree(src, data / sub)
    (data / "equity" / "usa" / "map_files").mkdir(parents=True, exist_ok=True)   # LEAN probes it at start-up
    return data


def export_bars(symbol: str, c: Candles, interval: str, data: Path) -> Path:
    """Binance bars in LEAN's crypto trade-bar format: one zip per pair, raw prices, UTC bar start times."""
    sym = symbol.lower()
    folder = data / "crypto" / "binance" / RESOLUTION[interval]
    folder.mkdir(parents=True, exist_ok=True)
    lines = [f"{stamp(b['open_time'])},{b['open']!r},{b['high']!r},{b['low']!r},{b['close']!r},{b['volume']!r}" for b in c]
    out = folder / f"{sym}_trade.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{sym}.csv", "\n".join(lines) + "\n")
    return out


def plan(c: Candles, key: str, interval: str, fee_bps: float = 10.0) -> Dict[str, Any]:
    """The Lab's own position changes and closed trades for one strategy (same rules as strategy_lab.backtest)."""
    from cryptoscope.desk.strategy_lab import all_strategies
    strategies = all_strategies()
    if key not in strategies:
        raise ValueError("Unknown strategy")
    if interval not in RESOLUTION:
        raise ValueError("The LEAN cross-check supports 1h and 1d bars")
    label, _family, fn = strategies[key]
    pos = list(fn(c))
    fee = fee_bps / 10000
    enter, exit_, trades = [], [], []
    open_at: Optional[int] = None
    for t in range(1, len(c)):
        want, before = pos[t - 1], pos[t - 2] if t >= 2 else 0
        if want == 1 and before == 0:
            enter.append(stamp(c[t - 1]["open_time"]))           # signal bar: decided on its close
            open_at = t
        elif want == 0 and before == 1 and open_at is not None:
            exit_.append(stamp(c[t - 1]["open_time"]))
            o_in, o_out = c[open_at]["open"], c[t]["open"]
            trades.append({"signal": stamp(c[open_at - 1]["open_time"]), "entry_time": stamp(c[open_at]["open_time"]),
                           "exit_time": stamp(c[t]["open_time"]), "entry": o_in, "exit": o_out,
                           "net": o_out / o_in * (1 - fee) ** 2 - 1})
            open_at = None
    return {"label": label, "enter": enter, "exit": exit_, "trades": trades,
            "open_trade": stamp(c[open_at - 1]["open_time"]) if open_at else None}


def compare(lab: List[Dict[str, Any]], lean: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Trade-by-trade comparison keyed by the signal bar."""
    by_signal = {t["signal"]: t for t in lean}
    pairs, gaps, entry_gaps = [], [], []
    for z in lab:
        l = by_signal.get(z["signal"])
        pairs.append({"signal": z["signal"], "lab_net": z["net"], "lean_net": l and float(l["net"]),
                      "lab_entry": z["entry"], "lean_entry": l and float(l["entry"]),
                      "lab_exit": z["exit"], "lean_exit": l and float(l["exit"]), "lean_fees": l and float(l["fees"])})
        if l:
            gaps.append(float(l["net"]) - z["net"])
            entry_gaps.append(float(l["entry"]) / z["entry"] - 1)

    def total(xs):
        return math.prod(1 + x for x in xs) - 1 if xs else 0.0
    matched = [p for p in pairs if p["lean_net"] is not None]
    return {
        "trades": {"lab": len(lab), "lean": len(lean), "matched": len(matched)},
        "return": {"lab": total([z["net"] for z in lab]), "lean": total([float(t["net"]) for t in lean])},
        "win_rate": {"lab": sum(z["net"] > 0 for z in lab) / len(lab) if lab else None,
                     "lean": sum(float(t["net"]) > 0 for t in lean) / len(lean) if lean else None},
        "lean_fees": sum(float(t["fees"]) for t in lean),
        "mean_gap": sum(gaps) / len(gaps) if gaps else None,
        "max_gap": max(abs(g) for g in gaps) if gaps else None,
        "mean_entry_gap": sum(entry_gaps) / len(entry_gaps) if entry_gaps else None,
        "same_sign": sum(1 for p in matched if (p["lab_net"] > 0) == (p["lean_net"] > 0)) / len(matched) if matched else None,
        "pairs": pairs[-60:],
    }


def statistics(text: str) -> Dict[str, str]:
    """LEAN's STATISTICS:: lines -> dict ("Compounding Annual Return 12.3%")."""
    out = {}
    for line in text.splitlines():
        name, _, value = line.strip().rpartition(" ")
        if name:
            out[name] = value
    return out


def scrub_logs(job_dir: Path) -> int:
    """LEAN's engine logs are third-party text kept under work/: pass them through the project's report redactor so
    they can never hold a fragment of a configured secret (security/report_secrets.py). Returns files changed."""
    from cryptoscope.security.report_secrets import configured_secrets, redact
    secrets, n = configured_secrets(ROOT), 0
    for f in Path(job_dir).rglob("*"):
        if f.is_file() and f.suffix.lower() in {".log", ".txt"}:
            text = f.read_text(encoding="utf-8", errors="replace")
            clean = redact(text, secrets)
            if clean != text:
                f.write_text(clean, encoding="utf-8")
                n += 1
    return n


def run(c: Candles, symbol: str, key: str, interval: str, fee_bps: float = 10.0,
        runner: Optional[Callable[[Path, Dict[str, Any]], str]] = None,
        progress: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """Export the bars and the Lab's signals, run LEAN, and compare. `runner` replaces the LEAN call in tests."""
    say = progress or (lambda _t: None)
    # LEAN backtests end yesterday at the latest, so today's (UTC) bars - including the unfinished one - are left
    # out for both engines; otherwise the newest trades could only ever appear on the Lab side.
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    dropped = sum(1 for b in c if b["open_time"] >= today)
    c = [b for b in c if b["open_time"] < today]
    if len(c) < 150:
        raise ValueError(f"Need 150 bars; have {len(c)}")
    say("planning the Lab's trades")
    p = plan(c, key, interval, fee_bps)
    if not p["trades"]:
        raise ValueError("This strategy closes no trades on this coin and interval")
    job_dir = RUN / "jobs" / f"{symbol}-{interval}-{key}-{time.strftime('%Y%m%d-%H%M%S')}"
    job_dir.mkdir(parents=True, exist_ok=True)
    data = RUN / "data" if runner else prepare_data()
    export_bars(symbol, c, interval, data)
    output = job_dir / "lean-trades.json"
    first = datetime.fromtimestamp(c[0]["open_time"], timezone.utc).strftime("%Y%m%d")
    # LEAN's end date is exclusive of that day's intraday bars: end the day after the last bar
    last = (datetime.fromtimestamp(c[-1]["open_time"], timezone.utc) + timedelta(days=1)).strftime("%Y%m%d")
    job = {"symbol": symbol, "resolution": RESOLUTION[interval], "start": first, "end": last, "notional": NOTIONAL,
           "output": wsl(output), "enter": p["enter"], "exit": p["exit"]}
    (job_dir / "job.json").write_text(json.dumps(job), encoding="utf-8")
    started = time.time()
    say("running LEAN (first run builds the algorithm, about a minute)")
    if runner:
        stats_text = runner(job_dir, job)
    else:
        cmd = (["bash"] if NATIVE else ["wsl.exe", "-d", DISTRO, "--", "bash"]) + [
            wsl(HERE / "run_lean.sh"), wsl(job_dir / "job.json"), wsl(data), wsl(job_dir / "results")]
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=900,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        scrub_logs(job_dir)
        if done.returncode != 0 or not output.exists():
            tail = (done.stderr or done.stdout or "").strip().splitlines()[-3:]
            raise ValueError("LEAN run failed: " + (" | ".join(tail) or f"exit {done.returncode}")[:300])
        stats_text = done.stdout
    lean = json.loads(output.read_text(encoding="utf-8"))
    result = {"status": "OK", "symbol": symbol, "interval": interval, "strategy": key, "label": p["label"],
              "fee_bps": fee_bps, "seconds": round(time.time() - started, 1), "period": [first, last],
              "engine": "QuantConnect LEAN (local" + ("" if NATIVE else ", WSL") + ") · Binance brokerage + fee model",
              "lean_statistics": statistics(stats_text), "comparison": compare(p["trades"], lean["trades"]),
              "open_trade": {"lab": p["open_trade"], "lean": lean.get("open_trade")}, "bars": len(c),
              "excluded_today": dropped, "method": __doc__.strip()}
    (job_dir / "result.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result
