"""TradingView alert webhook -> paper trade idea (idea from TradingView-webhook bots; independent implementation).

A TradingView alert can POST a JSON message to /api/webhook/tradingview. The signal is NOT an order: it becomes an
ordinary trade idea (strategy "tradingview:<name>") that goes through the same pre-trade checks, the LLM debate, the
news / fundamental analysts, the strategy controller and RiskBot's limits as any bot idea, and it is paper-traded.

Setup (once):  python -m cryptoscope.desk.tradingview --new-secret      prints a secret ONCE; only its SHA-256 is stored
               python -m cryptoscope.desk.tradingview --host abc.ngrok-free.app   allow a public tunnel's host name
               python -m cryptoscope.desk.tradingview --off                 refuse all webhooks
TradingView only calls public https URLs on port 80/443, so the dashboard needs a tunnel (ngrok, cloudflared) to be
reachable; without a --host entry only localhost requests are accepted.

Alert message (JSON):
  {"secret": "<the secret>", "action": "buy" | "close", "symbol": "{{ticker}}", "strategy": "my_rsi",
   "stop_pct": 2, "target_pct": 4}
stop_pct 0.5-20 (default 2), target_pct 0.2-100 (default 4). "close" only closes a position that the same
TradingView strategy opened. The same signal repeated within 60 s is ignored (TradingView retries).
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parents[2]
FILE = ROOT / "work" / "runtime" / "tradingview.json"
DEDUP_S = 60.0
_recent: Dict[tuple, float] = {}
_lock = threading.Lock()


def load(path: Optional[Path] = None) -> Dict[str, Any]:
    try:
        return json.loads(Path(path or FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(cfg: Dict[str, Any], path: Optional[Path] = None) -> None:
    path = Path(path or FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def new_secret(path: Optional[Path] = None) -> str:
    secret = secrets.token_urlsafe(24)
    cfg = load(path)
    cfg.update({"secret_sha256": hashlib.sha256(secret.encode()).hexdigest(), "enabled": True, "created_at": time.time()})
    _save(cfg, path)
    return secret


def configured(path: Optional[Path] = None) -> bool:
    cfg = load(path)
    return bool(cfg.get("enabled") and cfg.get("secret_sha256"))


def verify(secret: Any, path: Optional[Path] = None) -> bool:
    cfg = load(path)
    want = cfg.get("secret_sha256")
    if not (cfg.get("enabled") and want and isinstance(secret, str) and secret):
        return False
    return hmac.compare_digest(hashlib.sha256(secret.encode()).hexdigest(), want)


def allowed_hosts(port: int, path: Optional[Path] = None) -> set:
    return {f"localhost:{port}", f"127.0.0.1:{port}", *[str(h).lower() for h in load(path).get("hosts", [])]}


def parse(body: Dict[str, Any]) -> Dict[str, Any]:
    """Validate an alert message; raises ValueError with a short reason. Never returns the secret."""
    action = str(body.get("action", "")).strip().lower()
    if action not in {"buy", "close"}:
        raise ValueError("action must be buy or close")
    sym = re.sub(r"^BINANCE:|\.P$", "", str(body.get("symbol", "")).strip().upper())
    if not re.fullmatch(r"[A-Z0-9]{2,15}USDT", sym):
        raise ValueError("symbol must be a USDT pair such as BTCUSDT")
    name = str(body.get("strategy", "alert")).strip().lower()
    if not re.fullmatch(r"[a-z0-9_\-]{1,30}", name):
        raise ValueError("strategy: 1-30 letters, digits, _ or -")
    out = {"action": action, "symbol": sym, "strategy": name}
    if action == "buy":
        stop, target = float(body.get("stop_pct", 2)), float(body.get("target_pct", 4))
        if not (0.5 <= stop <= 20 and 0.2 <= target <= 100):
            raise ValueError("stop_pct 0.5-20, target_pct 0.2-100")
        out.update(stop_pct=stop / 100, target_pct=target / 100)
    return out


def is_duplicate(sig: Dict[str, Any], now: Optional[float] = None) -> bool:
    now = time.time() if now is None else now
    key = (sig["strategy"], sig["symbol"], sig["action"])
    with _lock:
        for k, t in list(_recent.items()):
            if now - t > DEDUP_S:
                _recent.pop(k, None)
        if key in _recent:
            return True
        _recent[key] = now
    return False


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="TradingView webhook setup (paper ideas only)")
    ap.add_argument("--new-secret", action="store_true", help="create a new secret (shown once) and enable the webhook")
    ap.add_argument("--host", action="append", default=[], help="allow a public tunnel host name, e.g. abc.ngrok-free.app")
    ap.add_argument("--clear-hosts", action="store_true")
    ap.add_argument("--off", action="store_true", help="refuse all webhooks")
    a = ap.parse_args(argv)
    if a.new_secret:
        print("TradingView webhook secret (copy it into the alert message; it is not stored and cannot be shown again):")
        print(new_secret())
    cfg = load()
    if a.clear_hosts:
        cfg["hosts"] = []
    for h in a.host:
        h = h.strip().lower().removeprefix("https://").removeprefix("http://").rstrip("/")
        if not re.fullmatch(r"[a-z0-9.\-]{3,120}(:\d{2,5})?", h):
            raise SystemExit(f"invalid host {h}")
        cfg.setdefault("hosts", []).append(h)
    if a.off:
        cfg["enabled"] = False
    if a.host or a.clear_hosts or a.off:
        _save(cfg)
    cfg = load()
    print(json.dumps({"enabled": bool(cfg.get("enabled")), "secret_set": bool(cfg.get("secret_sha256")),
                      "hosts": cfg.get("hosts", [])}, indent=1))


if __name__ == "__main__":
    main()
