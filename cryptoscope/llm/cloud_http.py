"""Bounded HTTPS POST to an allow-listed cloud LLM provider, in a disposable process.

Same design as providers/deadline_http.py (which only talks to local Ollama): a socket timeout alone does not bound a
slow-streaming server, so the request runs in a child process that is killed at the deadline. The API key travels to
the child on stdin, never on the command line or in its environment, and the child's environment is a short
allow-list. Results carry only a kind, an HTTP status and a Retry-After value: provider error bodies are dropped, so
nothing a provider echoes back (which could include the key) reaches a log or an API response.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

MAX_DEADLINE_SEC = 120.0
MAX_BODY = 2 * 1024 * 1024


def check_url(url: str) -> None:
    from cryptoscope.llm.providers import ALLOWED_HOSTS
    u = urllib.parse.urlsplit(url)
    if (u.scheme != "https" or u.hostname not in ALLOWED_HOSTS or u.username or u.password or u.query
            or not u.path.endswith("/chat/completions")):
        raise ValueError("Cloud LLM transport only posts to an allow-listed provider's /chat/completions over HTTPS")


class CloudHTTPError(Exception):
    """A provider answered with an HTTP error. `status` and `retry_after` are the only details kept."""

    def __init__(self, status: int, retry_after: float | None = None):
        super().__init__(f"HTTP {status}")
        self.status, self.retry_after = status, retry_after


def post_chat(url: str, api_key: str, payload: dict, timeout_sec: float) -> dict:
    """POST `payload` to `url` with a bearer key; return the decoded JSON body. Raises TimeoutError, CloudHTTPError,
    or OSError("Cloud transport failed")."""
    check_url(url)
    if not math.isfinite(timeout_sec) or not 0 < timeout_sec <= MAX_DEADLINE_SEC:
        raise ValueError(f"Cloud deadline must be positive and at most {MAX_DEADLINE_SEC:.0f} seconds")
    if not api_key:
        raise ValueError("no API key")
    deadline = time.monotonic() + timeout_sec
    allowed = {"SYSTEMROOT", "WINDIR", "PATH", "PYTHONPATH", "TEMP", "TMP", "SSL_CERT_FILE", "SSL_CERT_DIR",
               "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "PYTHONDONTWRITEBYTECODE", "PYTHONIOENCODING"}
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    process = subprocess.Popen([sys.executable, "-B", "-m", __name__, "--worker"], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
    try:
        remaining = deadline - time.monotonic() - 0.15
        if remaining <= 0:
            raise subprocess.TimeoutExpired("cloud-worker", timeout_sec)
        request = json.dumps({"url": url, "key": api_key, "payload": payload, "timeout": remaining}).encode()
        output, _ = process.communicate(request, timeout=remaining)
        if time.monotonic() >= deadline:
            raise TimeoutError("Cloud deadline exceeded")
        if process.returncode != 0:
            raise OSError("Cloud worker failed")
        result = json.loads(output)
        kind = result.get("kind")
        if kind == "timeout":
            raise TimeoutError("Cloud deadline exceeded")
        if kind == "http":
            raise CloudHTTPError(int(result.get("status") or 0), result.get("retry_after"))
        if kind != "success":
            raise OSError("Cloud transport failed")
        return result["body"]
    except subprocess.TimeoutExpired:
        raise TimeoutError("Cloud deadline exceeded") from None
    finally:
        if process.poll() is None:
            process.kill()
            try:
                process.communicate(timeout=0.1)
            except subprocess.TimeoutExpired:
                threading.Thread(target=process.communicate, daemon=True).start()


def _retry_after(headers) -> float | None:
    try:
        v = float(headers.get("Retry-After") or headers.get("retry-after") or "")
        return v if math.isfinite(v) and v >= 0 else None
    except (TypeError, ValueError):
        return None


def _worker() -> None:
    request = json.load(sys.stdin)
    check_url(request["url"])
    try:
        req = urllib.request.Request(request["url"], data=json.dumps(request["payload"]).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "Accept": "application/json",
                                              "Authorization": "Bearer " + request["key"],
                                              "User-Agent": "zillers-desk/1.0", "X-Title": "ZILLERS desk"})
        with urllib.request.urlopen(req, timeout=request["timeout"]) as response:  # noqa: S310 - allow-listed https
            body = response.read(MAX_BODY + 1)
            if len(body) > MAX_BODY:
                raise ValueError("response too large")
        result = {"kind": "success", "body": json.loads(body)}
    except urllib.error.HTTPError as error:
        result = {"kind": "http", "status": error.code, "retry_after": _retry_after(error.headers or {})}
    except TimeoutError:
        result = {"kind": "timeout"}
    except Exception:  # noqa: BLE001 - details may contain request data; only the kind leaves this process
        result = {"kind": "transport"}
    sys.stdout.write(json.dumps(result))


if __name__ == "__main__":
    if sys.argv[1:] != ["--worker"]:
        raise SystemExit("Internal cloud LLM worker only")
    _worker()
