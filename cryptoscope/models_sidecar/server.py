"""Decision-model sidecar: real THX-02 and Laya behind a token-protected HTTP endpoint on 127.0.0.1.

Runs ONLY in the isolated `.venv-models` (torch + laya + thx02), never in the dashboard process:

    .venv-models/Scripts/python.exe cryptoscope/models_sidecar/server.py

Environment
    ZILLERS_SIDECAR_TOKEN   required; every request must send `Authorization: Bearer <token>`
    ZILLERS_SIDECAR_PORT    default 8950 (the server always binds 127.0.0.1, never all interfaces)
    ZILLERS_MODELS_DIR      default work/models (weights downloaded by scripts/download_decision_models.py)
    ZILLERS_SIDECAR_MODELS  default "thx02,laya"
    ZILLERS_SIDECAR_PRELOAD "1" loads every model at start-up instead of on first use
    ZILLERS_SIDECAR_DEVICE  "cpu" (default for both models), "auto" (Intel Arc GPU via PyTorch XPU when visible,
                            else CPU) or "xpu"; ZILLERS_SIDECAR_DEVICE_THX02 / _LAYA override one model (see
                            DEFAULT_DEVICE for why the GPU is opt-in). Measured on
                            the Arc 140T in WSL, warm decision: Laya 0.64 s CPU -> 0.21 s GPU, THX-02 5.5 s -> 1.2 s.

API
    GET  /health  -> {"models": {name: {loaded, loading, error, load_s}}}
    POST /decide  {"state": str|dict, "questions": {...}, "models": [optional subset]}
               -> {"models": {name: {"answers": {...}, "latency_ms": float} | {"error": str}}}

Both models answer the same typed questions ("noul" yes/no, "score", "choice") with probabilities over
the options they are given. Neither writes free text here: THX-02 runs with think=False (its thinker
needs a GPU vLLM server), Laya never generates text.
"""
from __future__ import annotations

import hmac
import json
import os
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = Path(os.path.expanduser(os.environ.get("ZILLERS_MODELS_DIR") or str(ROOT / "work" / "models")))
HOST = "127.0.0.1"
MAX_BODY = 64 * 1024


# Both models run on the CPU by default, as they did until 28 Nov (THX-02 + Laya answered every trade beside Ollama).
# The Arc 140T shares system RAM with Windows and Ollama's fleet debate model (qwen3:8b on the iGPU, 6.3 GB): THX-02
# (~9 GB) does not fit on it, and Laya on the GPU holds ~6.5 GB of RAM (process + GPU memory) instead of 2.6 GB on the
# CPU, which left no room for THX-02; a GPU Laya starting up beside THX-02 also froze THX-02's load at 0 %. On the CPU
# THX-02's bfloat16 weights are read from the safetensors file through the page cache, so both load in ~8 s and a
# decision takes ~6 s. ZILLERS_SIDECAR_DEVICE(_LAYA/_THX02)=auto|xpu opts into the GPU (Laya 0.6 s -> 0.2 s).
DEFAULT_DEVICE = {"thx02": "cpu", "laya": "cpu"}


def pick_device(name: str = "") -> str:
    """Where a model runs: ZILLERS_SIDECAR_DEVICE_<NAME> or ZILLERS_SIDECAR_DEVICE ("auto", "xpu" or "cpu").

    auto = the Intel Arc GPU through PyTorch XPU when torch.xpu sees one (WSL needs Intel's GPU runtime:
    intel-opencl-icd, libze-intel-gpu1, libze1), otherwise the CPU. The Intel NPU is not visible inside WSL.
    A per-model variable wins over the global one, which wins over DEFAULT_DEVICE.
    """
    want = (os.environ.get(f"ZILLERS_SIDECAR_DEVICE_{name.upper()}") or os.environ.get("ZILLERS_SIDECAR_DEVICE")
            or DEFAULT_DEVICE.get(name, "auto")).strip().lower()
    if want == "cpu":
        return "cpu"
    try:
        import torch
        has_xpu = hasattr(torch, "xpu") and torch.xpu.is_available()
    except Exception:  # noqa: BLE001 - no torch / broken driver: CPU
        has_xpu = False
    return "xpu" if has_xpu and want in ("auto", "xpu", "gpu") else "cpu"


DEVICES: dict = {}   # model name -> device it was loaded on (reported by /health)


def _load_thx02():
    from thx02 import THX02
    DEVICES["thx02"] = dev = pick_device("thx02")
    return THX02.load(str(MODELS_DIR / "thx02"), device=dev)


def _load_laya():
    import laya
    DEVICES["laya"] = dev = pick_device("laya")
    # typed-decisions is the checkpoint fine-tuned for noul/score/choice questions (card: 0.766 vs 0.362 base)
    return laya.load(str(MODELS_DIR / "laya"), device=dev, subfolder="typed-decisions")


def _ask_thx02(model, state, questions):
    out = model.decide(state, questions, think=False)
    return out.get("answers", {})


def _ask_laya(model, state, questions):
    out = model.predict(state, questions)
    return out.get("answers", out)


LOADERS = {"thx02": (_load_thx02, _ask_thx02), "laya": (_load_laya, _ask_laya)}


class Slot:
    """One model: loaded once, used by one request at a time (neither runtime is documented thread-safe)."""

    def __init__(self, name):
        self.name, self.model, self.error, self.load_s, self.note = name, None, None, None, None
        self.loading = False
        self._load_lock, self._use_lock = threading.Lock(), threading.Lock()

    def get(self):
        if self.model is not None:
            return self.model
        with self._load_lock:
            if self.model is None:
                self.loading, t0 = True, time.time()
                try:
                    model = LOADERS[self.name][0]()
                    _warm_up(self.name, model)
                    self.model, self.error = model, None
                except Exception as exc:  # report, do not crash the server
                    first = f"{type(exc).__name__}: {exc}"[:300]
                    traceback.print_exc()
                    if DEVICES.get(self.name) != "xpu":
                        self.error = first
                    else:
                        # GPU load failed. On the Arc iGPU that is almost always memory: the GPU shares ~16 GB with
                        # Windows and Ollama's debate model (qwen3:8b ~6.3 GB), and THX-02 needs ~9 GB. Free what the
                        # failed attempt holds and run this model on the CPU instead. A fallback is not an error:
                        # the model works, so /health reports it as a note.
                        del exc
                        _free_gpu()
                        os.environ[f"ZILLERS_SIDECAR_DEVICE_{self.name.upper()}"] = "cpu"
                        try:
                            self.model = LOADERS[self.name][0]()
                            self.error = None
                            self.note = ("GPU memory full (shared with Windows and Ollama), running on CPU"
                                         if "free memory" in first or "MEMORY" in first.upper() else
                                         f"GPU load failed, running on CPU ({first})")[:300]
                        except Exception as exc2:  # noqa: BLE001
                            self.error = f"{type(exc2).__name__}: {exc2}"[:300]
                            traceback.print_exc()
                finally:
                    self.loading, self.load_s = False, round(time.time() - t0, 1)
        if self.model is None:
            raise RuntimeError(self.error or "model failed to load")
        return self.model

    def ask(self, state, questions):
        model = self.get()
        with self._use_lock:
            t0 = time.time()
            answers = LOADERS[self.name][1](model, state, questions)
            return {"answers": answers, "latency_ms": round((time.time() - t0) * 1000, 1)}

    def health(self):
        return {"loaded": self.model is not None, "loading": self.loading, "error": self.error, "load_s": self.load_s,
                "device": DEVICES.get(self.name), "note": self.note}


def make_handler(slots, token):
    class Handler(BaseHTTPRequestHandler):
        server_version = "zillers-models/1"

        def log_message(self, fmt, *args):  # quiet: one line per request on stderr is enough
            sys.stderr.write("%s %s\n" % (self.command, self.path))

        def _send(self, code, body):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _authorised(self):
            got = self.headers.get("Authorization", "")
            return hmac.compare_digest(got.encode(), f"Bearer {token}".encode())

        def do_GET(self):
            if not self._authorised():
                return self._send(401, {"error": "unauthorised"})
            if self.path == "/health":
                return self._send(200, {"models": {n: s.health() for n, s in slots.items()}, "pid": os.getpid()})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._authorised():
                return self._send(401, {"error": "unauthorised"})
            if self.path != "/decide":
                return self._send(404, {"error": "not found"})
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > MAX_BODY:
                return self._send(413, {"error": "body must be 1..65536 bytes"})
            try:
                req = json.loads(self.rfile.read(n))
                state, questions = req["state"], req["questions"]
                if not isinstance(questions, dict) or not 1 <= len(questions) <= 16:
                    raise ValueError("questions must be an object with 1..16 entries")
            except (ValueError, KeyError, TypeError) as exc:
                return self._send(400, {"error": str(exc)[:200]})
            wanted = [m for m in (req.get("models") or list(slots)) if m in slots]
            out = {}
            for name in wanted:
                try:
                    out[name] = slots[name].ask(state, questions)
                except Exception as exc:
                    out[name] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
            self._send(200, {"models": out})

    return Handler


def main():
    token = os.environ.get("ZILLERS_SIDECAR_TOKEN", "")
    if len(token) < 16:
        sys.exit("ZILLERS_SIDECAR_TOKEN (>= 16 chars) is required")
    port = int(os.environ.get("ZILLERS_SIDECAR_PORT", "8950"))
    names = [n.strip() for n in os.environ.get("ZILLERS_SIDECAR_MODELS", "thx02,laya").split(",") if n.strip() in LOADERS]
    os.environ.setdefault("USE_TF", "0")             # Laya card: transformers can hang if TensorFlow is present
    os.environ.setdefault("HF_HUB_OFFLINE", "1")     # weights are local; never fetch at run time
    # THX-02 loads in float32 on CPU unless told otherwise: 4.5 B params x 4 bytes ~ 18 GB, more than
    # WSL's default memory. bfloat16 halves that (~9 GB), as the THX-02 card's CPU figures assume.
    os.environ.setdefault("THX02_CPU_DTYPE", "bfloat16")
    # Intel GPUs cap one allocation at ~4 GB unless relaxed; THX-02 needs larger buffers on the Arc iGPU. Must be set
    # before torch initialises Level Zero. (Under WSL the driver cannot report free memory, so a real out-of-memory
    # shows up as "doesn't support querying the available free memory"; Slot.get then falls back to the CPU.)
    os.environ.setdefault("UR_L0_ENABLE_RELAXED_ALLOCATION_LIMITS", "1")
    try:
        import torch
        torch.set_num_threads(max(1, min(8, (os.cpu_count() or 4) - 2)))
    except Exception:
        pass
    slots = {n: Slot(n) for n in names}
    if os.environ.get("ZILLERS_SIDECAR_PRELOAD", "1") == "1":
        # One after the other (smallest first): loading both at once can double the peak memory.
        order = sorted(slots.values(), key=lambda s: s.name != "laya")
        threading.Thread(target=lambda: [_safe(s.get) for s in order], daemon=True, name="preload").start()
    httpd = ThreadingHTTPServer((HOST, port), make_handler(slots, token))
    print(f"zillers decision-model sidecar on http://{HOST}:{port} models={names}", flush=True)
    httpd.serve_forever()


WARM_UP_QUESTIONS = {
    "take": {"type": "noul", "instructions": "Warm-up request: will the price reach the target before the stop?",
             "criteria": {"true": "Yes: target is hit first", "false": "No: stop is hit first or time runs out"}},
    "quality": {"type": "score", "instructions": "Warm-up request: rate this setup.",
                "criteria": ["very poor", "poor", "average", "good", "excellent"]},
}
WARM_UP_STATE = ("Warm-up request, not a trade. Symbol BTCUSDT, direction BUY, entry 100000, stop 98000, target 104000, "
                 "horizon 4 hours, trend up, RSI 55, ATR 1.2 percent, volume 1.1x average.")


def _free_gpu():
    """Release GPU memory a failed load left behind (its tensors stay referenced until collected)."""
    import gc
    gc.collect()
    try:
        import torch
        torch.xpu.empty_cache()
    except Exception:  # noqa: BLE001
        pass


def _warm_up(name, model):
    """One throw-away decision before a GPU model reports loaded: its first call compiles kernels (~10 s), which
    would otherwise land on the first live trade. Failures are ignored (the model still works, just slower once)."""
    if DEVICES.get(name) != "xpu":
        return
    try:
        LOADERS[name][1](model, WARM_UP_STATE, WARM_UP_QUESTIONS)
    except Exception:  # noqa: BLE001
        traceback.print_exc()


def _safe(fn):
    try:
        fn()
    except Exception:
        pass


if __name__ == "__main__":
    main()
