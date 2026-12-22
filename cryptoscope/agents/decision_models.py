"""THX-02 + Laya meta-label filter: client, trade-state builder and sidecar process manager.

The models run in a separate process (`cryptoscope/models_sidecar/server.py`, in `.venv-models`), so
the dashboard and the bot fleet never import torch. This module only speaks HTTP to 127.0.0.1.

Role (meta-labeling, López de Prado): a strategy has already chosen a trade; the models answer
"take or skip?" with a probability. They can only VETO, and only when the operator enforces it
(`ZILLERS_META_ENFORCE=1`). Until then every answer is journalled in shadow so the P&L page can show
whether skipped trades really did worse than taken ones. Any error means "no opinion": the filter
never blocks a trade because a model is down, and never adds a trade or raises a size.

Both models are general decision classifiers (ticket routing / moderation), not trained on markets.
"""
from __future__ import annotations

import json
import logging
import math
import os
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

logger = logging.getLogger("cryptoscope.agents.decision_models")

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_FILE = ROOT / "work" / "runtime" / "models_sidecar.json"
MODELS_DIR = ROOT / "work" / "models"
VENV_PY = ROOT / ".venv-models" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
SERVER = ROOT / "cryptoscope" / "models_sidecar" / "server.py"
MODEL_NAMES = ("thx02", "laya")

QUESTIONS: Dict[str, Dict[str, Any]] = {
    "take": {
        "type": "noul",
        "instructions": ("You review one proposed long (buy) crypto spot trade. Will the price reach the "
                         "take-profit level before the stop-loss level within the time limit?"),
        "criteria": {"true": "Yes: target is hit first", "false": "No: stop is hit first or time runs out"},
    },
    "quality": {
        "type": "score",
        "instructions": "Rate the quality of this long trade setup given trend, momentum, volatility and liquidity.",
        "criteria": ["very poor", "poor", "average", "good", "excellent"],
    },
}


def enforce_enabled() -> bool:
    env = os.environ.get("ZILLERS_META_ENFORCE")
    if env in ("0", "1"):                            # the operator's explicit choice wins
        return env == "1"
    try:                                             # else: the learning agent's evidence (learning/decision_model.py)
        return bool(json.loads((RUNTIME_FILE.parent / "meta_enforce.json").read_text(encoding="utf-8")).get("enforce"))
    except (OSError, ValueError):
        return False


def min_probability() -> float:
    try:
        return min(0.95, max(0.05, float(os.environ.get("ZILLERS_META_MIN_P", "0.5"))))
    except ValueError:
        return 0.5


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def build_state(symbol: str, direction: str, entry: float, stop: float, target: float, horizon_hours: float,
                features: Optional[Mapping[str, Any]] = None) -> str:
    """A short, model-readable description of the trade. Only facts known at decision time."""
    up = (target / entry - 1) if entry else 0.0
    down = (1 - stop / entry) if entry else 0.0
    fee = 0.002  # ~0.1% per side round trip
    lines = [
        f"Coin: {symbol} (spot, long only). Direction: {direction}.",
        f"Entry {entry:.8g}; take-profit {target:.8g} (+{up:.2%}); stop-loss {stop:.8g} (-{down:.2%}); "
        f"time limit {horizon_hours:g} h.",
        f"After ~0.2% round-trip fees a win nets {up - fee:+.2%} and a loss costs {-(down + fee):.2%}; "
        f"break-even win rate {(down + fee) / ((up - fee) + (down + fee)):.0%}." if up > fee else
        "The target is smaller than round-trip fees.",
    ]
    feats = []
    for key, label, fmt in (
        ("tier", "Scanner tier", "{}"), ("rsi", "RSI(14)", "{:.0f}"), ("rsi1h", "RSI 1h", "{:.0f}"),
        ("atr_pct", "ATR % of price", "{:.2%}"), ("r4h", "Return last 4h", "{:+.2%}"),
        ("r24h", "Return last 24h", "{:+.2%}"), ("ema_trend", "EMA trend", "{}"),
        ("spread_pct", "Bid-ask spread", "{:.3%}"), ("depth_usd", "Order book within 0.2%", "${:,.0f}"),
        ("book_imbalance", "Order-book imbalance within 0.5% (+1 all bids)", "{:+.2f}"),
        ("vpin", "VPIN toxicity", "{:.2f}"), ("vpin_pctile", "VPIN percentile vs own history", "{:.0%}"),
        ("regime", "Market regime", "{}"), ("market_median_24h", "Median coin 24h", "{:+.2%}"),
        ("confidence", "Strategy confidence", "{:.2f}"), ("strategy", "Strategy", "{}"),
    ):
        if not features or key not in features or features[key] is None:
            continue
        val = features[key]
        try:
            feats.append(f"{label}: {fmt.format(val) if isinstance(val, str) else fmt.format(float(val))}")
        except (TypeError, ValueError):
            continue
    if feats:
        lines.append("; ".join(feats) + ".")
    return "\n".join(lines)


def _p_take(answer: Any) -> Optional[float]:
    if isinstance(answer, Mapping):
        return _num(answer.get("noul"))
    return None


def _quality(answer: Any) -> Optional[float]:
    if isinstance(answer, Mapping):
        return _num(answer.get("score"))
    return None


class MetaLabeler:
    """HTTP client for the sidecar. `assess()` never raises; on any problem it returns no opinion."""

    def __init__(self, url: Optional[str] = None, token: Optional[str] = None, timeout: float = 20.0,
                 runtime_file: Optional[Path] = None):
        # resolved at construction (not import) so tests can point the client away from a running sidecar
        self.url, self.token, self.timeout = url, token, timeout
        self.runtime_file = runtime_file or RUNTIME_FILE

    def _endpoint(self):
        if self.url and self.token:
            return self.url, self.token
        try:
            info = json.loads(Path(self.runtime_file).read_text(encoding="utf-8"))
            return info["url"], info["token"]
        except (OSError, ValueError, KeyError):
            return None, None

    def _call(self, method: str, path: str, body: Optional[dict] = None, timeout: Optional[float] = None) -> dict:
        url, token = self._endpoint()
        if not url:
            raise ConnectionError("decision-model sidecar is not running")
        from cryptoscope.netprobe import local_down
        if local_down(url):                     # a stale runtime file: fail in 0.3 s, not Windows' 2 s refusal
            raise ConnectionRefusedError("decision-model sidecar is not running")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url.rstrip("/") + path, data=data, method=method,
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
            return json.loads(resp.read())

    def health(self) -> dict:
        try:
            return {"running": True, **self._call("GET", "/health", timeout=3)}
        except Exception as exc:
            return {"running": False, "error": f"{type(exc).__name__}: {exc}"[:200]}

    def ask(self, state: str, questions: Optional[dict] = None, models=None, timeout: Optional[float] = None) -> dict:
        return self._call("POST", "/decide", {"state": state, "questions": questions or QUESTIONS,
                                               **({"models": list(models)} if models else {})}, timeout=timeout)

    def assess(self, symbol: str, direction: str, entry: float, stop: float, target: float,
               horizon_hours: float = 4.0, features: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        t0 = time.time()
        out: Dict[str, Any] = {"thx02_p": None, "laya_p": None, "mean_p": None, "quality": None,
                               "errors": {}, "latency_ms": None}
        try:
            res = self.ask(build_state(symbol, direction, entry, stop, target, horizon_hours, features))
        except Exception as exc:
            out["errors"]["sidecar"] = f"{type(exc).__name__}: {exc}"[:200]
            out["latency_ms"] = round((time.time() - t0) * 1000, 1)
            return out
        probs, quals = [], []
        for name in MODEL_NAMES:
            r = (res.get("models") or {}).get(name)
            if not r:
                continue
            if r.get("error"):
                out["errors"][name] = r["error"]
                continue
            answers = r.get("answers") or {}
            p = _p_take(answers.get("take"))
            q = _quality(answers.get("quality"))
            out[f"{name}_p"] = None if p is None else round(p, 4)
            if p is not None:
                probs.append(p)
            if q is not None:
                quals.append(q)
        if probs:
            out["mean_p"] = round(sum(probs) / len(probs), 4)
        if quals:
            out["quality"] = round(sum(quals) / len(quals), 3)   # 0 (very poor) .. 4 (excellent)
        out["latency_ms"] = round((time.time() - t0) * 1000, 1)
        return out


def veto_reason(meta: Optional[Mapping[str, Any]]) -> Optional[str]:
    """The RiskBot veto, or None. Only when enforcement is on AND the models gave an opinion."""
    if not enforce_enabled() or not meta:
        return None
    p = _num(meta.get("mean_p"))
    floor = min_probability()
    if p is None or p >= floor:
        return None
    return f"META_LABEL_SKIP: THX-02/Laya give {p:.0%} that target is hit before stop (minimum {floor:.0%})."


OLLAMA_RUNNERS = ("llama-server.exe", "ollama_llama_server.exe")


def trim_ollama_runners() -> float:
    """Hand Ollama's spare copy of its model file back to Windows; returns the GB trimmed.

    Ollama's runner memory-maps the model file and copies the weights to the GPU, then keeps the mapped pages
    resident: qwen3:8b showed 10.6 GB of working set on top of 6.1 GB of GPU memory, and Windows counts those
    pages as in use. They are clean file pages the GPU-resident model never reads again, so emptying the working
    set (what Windows does by itself under memory pressure) frees them at once: measured 28 Nov, ~4-10 GB back,
    next answer 0.66 s, no reload. Windows only; ZILLERS_TRIM_OLLAMA=0 turns it off."""
    if os.name != "nt" or os.environ.get("ZILLERS_TRIM_OLLAMA", "1") == "0":
        return 0.0
    try:
        import ctypes
        import psutil
    except Exception:  # noqa: BLE001
        return 0.0
    kernel32, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
    kernel32.OpenProcess.restype = ctypes.c_void_p
    psapi.EmptyWorkingSet.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    trimmed = 0
    for p in psutil.process_iter(["name", "exe", "memory_info"]):
        name = (p.info.get("name") or "").lower()
        if name not in OLLAMA_RUNNERS or "ollama" not in (p.info.get("exe") or "").lower():
            continue
        before = getattr(p.info.get("memory_info"), "rss", 0)
        handle = kernel32.OpenProcess(0x0100 | 0x0400, False, p.pid)  # PROCESS_SET_QUOTA | PROCESS_QUERY_INFORMATION
        if not handle:
            continue
        try:
            if psapi.EmptyWorkingSet(handle):
                try:
                    trimmed += max(0, before - p.memory_info().rss)
                except psutil.Error:
                    pass
        finally:
            kernel32.CloseHandle(handle)
    if trimmed:
        logger.info("Trimmed %.1f GB of Ollama's mapped model file before loading the decision models", trimmed / 1024 ** 3)
        time.sleep(0.5)
    return trimmed / 1024 ** 3


class SidecarManager:
    """Start/stop the model sidecar as a child process of the dashboard. Tokens are never logged.

    On Windows the sidecar runs inside WSL (Ubuntu): Windows Application Control blocks PyTorch's DLLs,
    exactly as it blocks the native C++ / OCaml builds. WSL forwards its 127.0.0.1 ports to Windows.
    Settings travel through WSLENV, so the token never appears on a command line.
    """

    WSL_VENV = os.environ.get("ZILLERS_MODELS_WSL_VENV", "~/.zillers-models-venv")
    WSL_MODELS = os.environ.get("ZILLERS_MODELS_WSL_DIR", "~/zillers-models")

    def __init__(self, port: int = 8950, python: Path = VENV_PY, server: Path = SERVER,
                 runtime_file: Optional[Path] = None, models_dir: Path = MODELS_DIR, wsl: Optional[bool] = None):
        self.port, self.python, self.server = port, Path(python), Path(server)
        # resolved now, not at import: tests point RUNTIME_FILE at a temp file and must never reach the live sidecar
        self.runtime_file, self.models_dir = Path(runtime_file or RUNTIME_FILE), Path(models_dir)
        self.wsl = (os.name == "nt") if wsl is None else wsl
        self.proc: Optional[subprocess.Popen] = None
        self.log_path = self.runtime_file.parent / "models_sidecar.log"
        self._installed_cache: Optional[tuple] = None
        self.skipped: Dict[str, str] = {}      # models left out at the last start, with the reason

    def _wsl_base(self):
        distro = os.environ.get("ZILLERS_WSL_DISTRO")
        return ["wsl.exe", *(["-d", distro] if distro else []), "--exec", "bash", "-lc"]

    def installed(self) -> Dict[str, Any]:
        if not self.wsl:
            weights = {n: (self.models_dir / n).is_dir() and any((self.models_dir / n).rglob("*.safetensors"))
                       for n in MODEL_NAMES}
            return {"venv": self.python.is_file(), "weights": weights, "runtime": "local"}
        if self._installed_cache and time.time() - self._installed_cache[0] < 60:
            return self._installed_cache[1]
        script = (f'ls -d {self.WSL_VENV}/lib/python3*/site-packages/thx02 {self.WSL_VENV}/lib/python3*/site-packages/laya'
                  f' >/dev/null 2>&1 && echo venv; '
                  f'for n in {" ".join(MODEL_NAMES)}; do '
                  f'find {self.WSL_MODELS}/$n -name "*.safetensors" -print -quit 2>/dev/null | grep -q . && echo $n; done')
        try:
            out = subprocess.run([*self._wsl_base(), script], capture_output=True, timeout=30).stdout
            lines = set(out.decode("utf-8", "replace").replace("\x00", "").split())
        except (OSError, subprocess.TimeoutExpired):
            lines = set()
        res = {"venv": "venv" in lines, "weights": {n: n in lines for n in MODEL_NAMES}, "runtime": "wsl"}
        self._installed_cache = (time.time(), res)
        return res

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def command(self) -> list:
        if not self.wsl:
            return [str(self.python), str(self.server)]
        from cryptoscope.execution.shadow_gate import wsl_path
        return [*self._wsl_base(), f'exec {self.WSL_VENV}/bin/python "$1"', "zillers-models", wsl_path(self.server)]

    def start(self) -> Dict[str, Any]:
        inst = self.installed()
        if not inst["venv"] or not any(inst["weights"].values()):
            return {"ok": False, "error": "model venv or weights missing (see scripts/download_decision_models.py)",
                    **inst}
        wanted = [n for n, ok in inst["weights"].items() if ok]
        health = MetaLabeler(runtime_file=self.runtime_file).health()
        # A sidecar already running (this dashboard's, or one from an earlier run that still answers our token) is
        # kept, unless it was started without a model that fits now: then it restarts with it (THX-02 skipped
        # at a busy moment is picked up by the next START ALL instead of never).
        if self.running() or health.get("running"):
            extra = {"already": True} if self.running() else {"already": True, "reused": True}
            have = [n for n in (health.get("models") or {}) if n in wanted] if health.get("running") else wanted
            missing = [n for n in wanted if n not in have]
            if not missing:
                self.skipped = {}
                return {"ok": True, **extra, "skipped": {}}
            models = health.get("models") or {}
            held = sum(self.LAYA_GPU_RAM_GB if n == "laya" and (models.get(n) or {}).get("device") == "xpu"
                       else self.MODEL_RAM_GB.get(n, 2.0) for n in have)
            load, skipped = self.plan(wanted, extra_gb=held)
            if not (self.wsl or self.running()) or not (set(load) - set(have)):
                self.skipped = {n: skipped.get(n, "not loaded") for n in missing}
                return {"ok": True, **extra, "models": have, "skipped": self.skipped}
            self.stop()          # restart below with the model(s) that now fit
        if self.wsl:
            try:
                subprocess.run([*self._wsl_base(), "pkill -f models_sidecar/server.py || true"], timeout=15,
                               capture_output=True)
            except (OSError, subprocess.TimeoutExpired):
                pass
        load, self.skipped = self.plan(wanted)
        if not load:
            return {"ok": False, "error": "; ".join(f"{n} {why}" for n, why in self.skipped.items()), "skipped": self.skipped}
        token = secrets.token_urlsafe(24)
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("BINANCE", "TELEGRAM"))}
        settings = {"ZILLERS_SIDECAR_TOKEN": token, "ZILLERS_SIDECAR_PORT": str(self.port),
                    "ZILLERS_MODELS_DIR": self.WSL_MODELS if self.wsl else str(self.models_dir),
                    "ZILLERS_SIDECAR_MODELS": ",".join(load)}
        # device choice (auto / xpu / cpu, optionally per model): models_sidecar/server.py pick_device
        if "thx02" in load and "laya" in load:
            # Laya on the GPU costs ~6.5 GB (3.6 GB of process memory plus 2.8 GB of GPU memory, which is system RAM
            # on this iGPU); on the CPU 2.6 GB at 0.6 s instead of 0.2 s. Beside THX-02 that difference decides
            # whether both fit. An explicit ZILLERS_SIDECAR_DEVICE(_LAYA) still wins (applied next).
            settings["ZILLERS_SIDECAR_DEVICE_LAYA"] = "cpu"
        settings.update({k: v for k, v in os.environ.items() if k.upper().startswith("ZILLERS_SIDECAR_DEVICE")})
        env.update(settings)
        if self.wsl:
            env["WSLENV"] = ":".join([*(x for x in env.get("WSLENV", "").split(":") if x), *settings])
        self.runtime_file.parent.mkdir(parents=True, exist_ok=True)
        log = open(self.log_path, "ab")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        self.proc = subprocess.Popen(self.command(), env=env, stdout=log, stderr=log,
                                     stdin=subprocess.DEVNULL, cwd=str(ROOT), creationflags=flags)
        info = {"url": f"http://127.0.0.1:{self.port}", "token": token, "pid": self.proc.pid,
                "started_at": time.time(), "runtime": inst.get("runtime")}
        tmp = self.runtime_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(info), encoding="utf-8")
        os.replace(tmp, self.runtime_file)
        return {"ok": True, "pid": self.proc.pid, "runtime": inst.get("runtime"), "models": load, "skipped": self.skipped}

    # RAM each model needs while it loads and runs, in GB (bfloat16 weights plus working memory). On this machine
    # the GPU shares system RAM, so a model "on the GPU" needs the same RAM; the WSL VM takes it from Windows.
    MODEL_RAM_GB = {"thx02": 9.5, "laya": 1.5}
    LAYA_CPU_EXTRA_GB = 1.2        # Laya moves to the CPU beside THX-02: 2.6 GB of RAM instead of 1.5 (measured)
    LAYA_GPU_RAM_GB = 6.5          # what a running GPU Laya really holds (process + GPU memory); freed by a restart
    RAM_HEADROOM_GB = 1.5          # left for Windows, the dashboard and Ollama to grow into

    def plan(self, names, available_gb: Optional[float] = None, extra_gb: float = 0.0):
        """(models to load, {skipped model: reason}). Off by default (ZILLERS_SIDECAR_RAM_CHECK=1 turns it on).

        28 Nov: this check, on by default, skipped THX-02 at every START ALL ("needs ~9.5 GB, Windows has 4 GB free")
        although THX-02 + Laya had answered every trade beside Ollama until then. On the CPU THX-02's bfloat16 weights
        are read from its safetensors file through WSL's page cache (measured: 3 GB used + 10 GB cache in the VM with
        both models loaded), so Windows' "available" figure says nothing about whether it fits; it loaded in 6 s with
        4 GB available. The 0 % freeze the check was added for came from Laya starting on the GPU beside it, and both
        models now default to the CPU (models_sidecar/server.py DEFAULT_DEVICE). With the check on, a model that does
        not fit in the RAM free right now is skipped (smallest first are kept); `extra_gb` is RAM a restart frees."""
        if os.environ.get("ZILLERS_SIDECAR_RAM_CHECK", "0") != "1":
            return list(names), {}
        if available_gb is None:
            trim_ollama_runners()
            try:
                import psutil
                available_gb = psutil.virtual_memory().available / 1024 ** 3
            except Exception:  # noqa: BLE001 - cannot measure: do not block
                return list(names), {}
        free_gb = available_gb
        budget = available_gb + extra_gb - self.RAM_HEADROOM_GB
        load, skipped = [], {}
        for n in sorted(names, key=lambda n: self.MODEL_RAM_GB.get(n, 2.0)):
            need = self.MODEL_RAM_GB.get(n, 2.0) + (self.LAYA_CPU_EXTRA_GB if n == "thx02" and "laya" in load else 0.0)
            if need <= budget:
                load.append(n)
                budget -= need
            else:
                short = need - budget
                skipped[n] = (f"skipped: needs ~{need:.1f} GB of RAM, Windows has {free_gb:.1f} GB free "
                              f"(close apps to free ~{short:.1f} GB more, then START ALL again)")
        return load, skipped

    def stop(self) -> None:
        """Stop the sidecar this manager started, or the one its runtime file names (started by an earlier dashboard
        run). A manager that knows of no sidecar leaves WSL alone: 28 Nov, the master-kill test built a dashboard
        whose stop() ran `pkill -f models_sidecar/server.py` in WSL and took down the live THX-02 + Laya sidecar
        on every full test run ("connection refused" in the fleet, models missing at START ALL)."""
        owned = self.running() or self.runtime_file.is_file()
        if self.running():
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.wsl and owned:   # ending wsl.exe does not always end the Linux process
            try:
                subprocess.run([*self._wsl_base(), "pkill -f models_sidecar/server.py || true"], timeout=15,
                               capture_output=True)
            except (OSError, subprocess.TimeoutExpired):
                pass
        self.proc = None
        try:
            self.runtime_file.unlink()
        except OSError:
            pass

    def status(self) -> Dict[str, Any]:
        return {"process": self.running(), **self.installed(), "skipped": dict(self.skipped),
                "health": MetaLabeler(runtime_file=self.runtime_file).health()}
