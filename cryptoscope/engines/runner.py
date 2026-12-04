"""Run an engine worker in its own environment: JSON in, JSON out, no credentials, bounded time."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Optional

ROOT = Path(__file__).resolve().parents[2]
ENV_ROOT = Path(os.environ.get("ZILLERS_ENGINE_ENVS") or ROOT / "work" / "environments")
JOBS = ROOT / "work" / "engines" / "jobs"
WORKERS = Path(__file__).resolve().parent / "workers"

# name -> (pip requirements, import that proves the compiled parts load, what it is for)
ENGINES: Dict[str, Dict[str, Any]] = {
    "vectorbt": {"packages": ["vectorbt==1.2.2"], "probe": "import vectorbt",
                 "title": "VectorBT parameter-grid sweep (walk-forward)"},
    "nautilus": {"packages": ["nautilus_trader==1.231.0"], "probe": "from nautilus_trader.backtest.engine import BacktestEngine",
                 "title": "NautilusTrader event-driven cross-check"},
    "hftbacktest": {"packages": ["hftbacktest==2.4.4"], "probe": "import hftbacktest",
                    "title": "HftBacktest market making (Avellaneda-Stoikov)"},
    "tensortrade": {"packages": ["tensortrade==1.0.4", "stable-baselines3==2.9.2", "gymnasium==1.4.0"],
                    "probe": "import tensortrade.env.default, stable_baselines3",
                    "title": "TensorTrade + PPO reinforcement learning"},
    # Amazon Chronos-Bolt (Hugging Face amazon/chronos-bolt-small, Apache-2.0): zero-shot forecasts, CPU torch
    "chronos": {"packages": ["chronos-forecasting==2.3.2", "torch==2.15.0"], "probe": "from chronos import BaseChronosPipeline",
                "title": "Chronos-Bolt time-series foundation model (Hugging Face)"},
}
HF_HOME = ROOT / "work" / "engines" / "hf"      # model weights stay inside the project (git-ignored)
# never handed to a worker: exchange keys, Telegram, the sidecar token
SECRET_PREFIXES = ("BINANCE", "EXCHANGE", "TELEGRAM", "ZILLERS_SIDECAR_TOKEN", "ADMIN_")


class EngineError(RuntimeError):
    pass


def python_for(name: str) -> Path:
    base = ENV_ROOT / name
    return base / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def installed(name: str) -> bool:
    return name in ENGINES and python_for(name).is_file()


def status() -> Dict[str, Any]:
    return {name: {"installed": installed(name), "title": spec["title"], "packages": spec["packages"],
                   "env": str(ENV_ROOT / name)} for name, spec in ENGINES.items()}


def child_env() -> Dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(SECRET_PREFIXES)}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = str(ROOT)          # workers may import the stdlib-only helpers in cryptoscope/engines
    env["TF_CPP_MIN_LOG_LEVEL"] = "2"
    env["HF_HOME"] = str(HF_HOME)
    env["HF_HUB_DISABLE_TELEMETRY"] = "1"
    return env


def run(name: str, worker: str, payload: Dict[str, Any], timeout: float = 600.0,
        progress: Callable[[str], None] = lambda _t: None, keep: bool = False) -> Dict[str, Any]:
    """Run workers/<worker> with the engine's Python. The worker reads in.json and writes out.json in its job folder;
    lines it prints that start with "PROGRESS " are passed to `progress`."""
    if name not in ENGINES:
        raise EngineError(f"Unknown engine {name!r}")
    py = python_for(name)
    if not py.is_file():
        raise EngineError(f"{ENGINES[name]['title']} is not installed: run `python scripts/setup_engines.py {name}`")
    script = WORKERS / worker
    if not script.is_file():
        raise EngineError(f"Missing worker {worker}")
    job = JOBS / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    job.mkdir(parents=True, exist_ok=True)
    (job / "in.json").write_text(json.dumps(payload), encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    started = time.time()
    proc = subprocess.Popen([str(py), "-B", str(script), str(job / "in.json"), str(job / "out.json")], cwd=str(job),
                            env=child_env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", creationflags=flags)
    tail: list = []

    def read() -> None:
        for line in proc.stdout:                     # type: ignore[union-attr]
            line = line.rstrip()
            if line.startswith("PROGRESS "):
                progress(line[9:])
            elif line:
                tail.append(line)
                del tail[:-40]
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        shutil.rmtree(job, ignore_errors=True)
        raise EngineError(f"{name} took longer than {timeout:.0f} s") from None
    reader.join(timeout=5)
    out = job / "out.json"
    try:
        if proc.returncode != 0 or not out.is_file():
            raise EngineError(f"{name} worker failed (exit {proc.returncode}): " + " | ".join(tail[-6:])[-600:])
        result = json.loads(out.read_text(encoding="utf-8"))
    finally:
        if not keep:
            shutil.rmtree(job, ignore_errors=True)
    result.setdefault("engine", name)
    result["took_s"] = round(time.time() - started, 1)
    return result


def setup(name: str, python: str = "3.12", log: Callable[[str], None] = print) -> bool:
    """Create work/environments/<name> with uv (pip fallback) and install the pinned packages."""
    spec = ENGINES[name]
    env = ENV_ROOT / name
    uv = shutil.which("uv")
    if uv:
        subprocess.run([uv, "venv", "-q", "--python", python, str(env)], check=True)
        subprocess.run([uv, "pip", "install", "-q", "--python", str(python_for(name)), *spec["packages"]], check=True)
    else:
        subprocess.run([sys.executable, "-m", "venv", str(env)], check=True)
        subprocess.run([str(python_for(name)), "-m", "pip", "install", "-q", *spec["packages"]], check=True)
    ok = subprocess.run([str(python_for(name)), "-c", spec["probe"]], env=child_env(), capture_output=True).returncode == 0
    log(f"{name}: {'ready' if ok else 'installed, but its compiled parts do not load here'}")
    return ok
