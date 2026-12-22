"""Which local Ollama chat model ZILLERS asks for.

Qwen3 8B is the chat model on this machine. Gemma 4 was retired (5 Dec 2026): it is not installed, and an
OLLAMA_MODEL=gemma4:12b left in .env made the fleet debate, the Laya provider and the autotrader ask Ollama for a
model it does not have, so START ALL failed "Fleet debate model (gemma4:12b)". A retired name in the environment
now means the default Qwen model; any other name is used as given.
"""
from __future__ import annotations

import os

DEFAULT_CHAT_MODEL = "qwen3:8b"
RETIRED_PREFIXES = ("gemma4", "laya-")          # gemma4:12b, gemma4-quant:12b, laya-crypto, laya-quant ...
RETIRED_NAMES = {"laya", "laya-crypto", "laya-crypto:latest"}


def is_retired(name: str) -> bool:
    n = (name or "").strip().lower()
    return n in RETIRED_NAMES or n.startswith(RETIRED_PREFIXES)


def chat_model(name: str, fallback: str = DEFAULT_CHAT_MODEL) -> str:
    """`name` unless it is empty (-> fallback) or retired (-> the default Qwen model)."""
    name = (name or "").strip()
    if not name:
        return fallback
    return DEFAULT_CHAT_MODEL if is_retired(name) else name


def configured_chat_model(fallback: str = DEFAULT_CHAT_MODEL, env: str = "OLLAMA_MODEL") -> str:
    """The model named by an environment variable (OLLAMA_MODEL by default), with retired names replaced."""
    return chat_model(os.environ.get(env, ""), fallback)


_SECRET_MARKERS = ("TOKEN", "SECRET", "API_KEY", "PASSWORD", "PASSPHRASE", "CHAT_ID", "USER_ID", "PRIVATE")


def _answers(host: str, timeout: float = 2.0) -> bool:
    from urllib.request import urlopen
    try:
        with urlopen(host.rstrip("/") + "/api/version", timeout=timeout):  # noqa: S310 - local Ollama only
            return True
    except Exception:  # noqa: BLE001
        return False


def _launch_command() -> list:
    import shutil
    import sys
    if sys.platform == "win32":
        # the server itself, not "ollama app.exe": the tray app installs any downloaded update when it starts and
        # exits (5 Dec: it ran a 0.40.19 -> 0.40.21 upgrade, so START ALL would still have found no server)
        exe = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe")
        if os.path.isfile(exe):
            return [exe, "serve"]
    exe = shutil.which("ollama")
    return [exe, "serve"] if exe else []


def start_ollama(host: str, wait_s: float = 45.0, launch=None, answers=None) -> bool:
    """Start the local Ollama server when `host` is this machine and nothing answers there.

    Returns True when this call started it and it now answers; False when it was already up or `host` is another
    machine. Raises RuntimeError when Ollama is not installed or does not come up in `wait_s`. 5 Dec: START ALL failed
    "Ollama server: connection refused" because nothing ever started it after a reboot. The child gets this
    process's environment minus anything that looks like a credential (.env is loaded into os.environ)."""
    import subprocess
    import sys
    import time
    from urllib.parse import urlparse
    answers = answers or _answers
    u = urlparse(host if "://" in host else "http://" + host)
    if u.hostname not in ("127.0.0.1", "localhost", "::1") or answers(host):
        return False
    cmd = launch() if launch else _launch_command()
    if not cmd:
        raise RuntimeError("Ollama is not installed (no ollama.exe or 'ollama' on PATH)")
    env = {k: v for k, v in os.environ.items() if not any(m in k.upper() for m in _SECRET_MARKERS)}
    env["OLLAMA_HOST"] = f"{u.hostname}:{u.port or 11434}"
    kw = {"creationflags": 0x00000008 | 0x00000200} if sys.platform == "win32" else {"start_new_session": True}
    subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,  # noqa: S603
                     stderr=subprocess.DEVNULL, close_fds=True, **kw)
    deadline = time.time() + wait_s
    while time.time() < deadline:
        if answers(host):
            return True
        time.sleep(1.0)
    raise RuntimeError(f"started Ollama but it did not answer within {wait_s:.0f} s")
