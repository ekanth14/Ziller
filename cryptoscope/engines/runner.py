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
    # Amazon Chronos-Bolt (amazon/chronos-bolt-small) and Google TimesFM 2.5 (google/timesfm-2.5-200m-pytorch), both
    # Apache-2.0 weights from Hugging Face: zero-shot forecasts on CPU torch. They share numpy / torch / safetensors /
    # huggingface_hub, so one environment holds both. (TimesFM 3.0 weights are non-commercial only: not used.)
    "chronos": {"packages": ["chronos-forecasting==2.3.2", "timesfm==3.0.2", "torch==2.15.0"],
                "probe": "from chronos import BaseChronosPipeline; from timesfm import TimesFM_2p5_200M_torch",
                "title": "Chronos-Bolt + TimesFM time-series foundation models (Hugging Face)"},
    # Kronos (shiyu-coder/Kronos, MIT; weights NeoQuasar/Kronos-* on Hugging Face, MIT): a K-line foundation model
    # over OHLCV. The repo is not a pip package, so setup() unpacks its model/ folder at a pinned commit into
    # <env>/kronos_src; pins follow the repo's requirements.txt.
    "kronos": {"packages": ["torch==2.15.0", "numpy", "pandas==2.2.2", "einops==0.8.1", "huggingface_hub==0.33.1",
                            "safetensors==0.6.2", "tqdm==4.67.1"],
               "sources": [{"url": "https://codeload.github.com/shiyu-coder/Kronos/zip/"
                                   "67b630e67f6a18c9e9be918d9b4337c960db1e9a",
                            "member": "model", "into": "kronos_src"}],
               "probe": "import sys, os; sys.path.insert(0, os.path.join(sys.prefix, 'kronos_src')); "
                        "from model import Kronos, KronosTokenizer, KronosPredictor",
               "title": "Kronos K-line foundation model (GitHub shiyu-coder/Kronos + Hugging Face weights)"},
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


def unpack_source(src: Dict[str, str], env: Path, log: Callable[[str], None] = print,
                  fetch: Optional[Callable[[str], bytes]] = None) -> Path:
    """Download a GitHub zip at a pinned commit and copy one folder of it to <env>/<into>/<member>. Only that
    folder is kept; paths are checked so an archive cannot write outside the target (zip-slip)."""
    import io
    import zipfile
    from urllib.request import Request, urlopen
    if not src["url"].startswith("https://codeload.github.com/"):
        raise EngineError("sources must be pinned GitHub archives")
    if fetch is None:
        def fetch(url: str) -> bytes:
            with urlopen(Request(url, headers={"User-Agent": "ZILLERS-engines/1.0"}), timeout=120) as r:  # noqa: S310
                return r.read()
    data = fetch(src["url"])
    target = (env / src["into"]).resolve()
    dest = target / src["member"]
    shutil.rmtree(dest, ignore_errors=True)
    n = 0
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            parts = info.filename.split("/", 1)          # "<repo>-<sha>/model/kronos.py"
            if len(parts) < 2 or not parts[1].startswith(src["member"] + "/") or info.is_dir():
                continue
            out = (target / parts[1]).resolve()
            if target not in out.parents:
                raise EngineError(f"Unsafe path in archive: {info.filename}")
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(z.read(info))
            n += 1
    if not n:
        raise EngineError(f"{src['member']}/ not found in {src['url']}")
    log(f"unpacked {n} files to {dest}")
    return dest


def setup(name: str, python: str = "3.12", log: Callable[[str], None] = print) -> bool:
    """Create work/environments/<name> with uv (pip fallback) and install the pinned packages."""
    spec = ENGINES[name]
    env = ENV_ROOT / name
    uv = shutil.which("uv")
    if uv:
        subprocess.run([uv, "venv", "-q", "--allow-existing", "--python", python, str(env)], check=True)
        subprocess.run([uv, "pip", "install", "-q", "--python", str(python_for(name)), *spec["packages"]], check=True)
    else:
        subprocess.run([sys.executable, "-m", "venv", str(env)], check=True)
        subprocess.run([str(python_for(name)), "-m", "pip", "install", "-q", *spec["packages"]], check=True)
    for src in spec.get("sources", []):
        unpack_source(src, env, log)
    ok = subprocess.run([str(python_for(name)), "-c", spec["probe"]], env=child_env(), capture_output=True).returncode == 0
    log(f"{name}: {'ready' if ok else 'installed, but its compiled parts do not load here'}")
    return ok
