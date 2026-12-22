"""Minimal one-shot Telegram sender, run as a child process.

Usage:  python -m cryptoscope.telegram.notify --test
        python -m cryptoscope.telegram.notify --text "Fleet stopped"

The dashboard deliberately runs without Telegram credentials in its environment. It calls this
module in a short-lived subprocess that reads TELEGRAM_BOT_TOKEN / TELEGRAM_OWNER_CHAT_ID from the
environment or the project .env, sends one message to the owner chat, and prints a JSON status.
The token is never printed, logged or returned.

ntfy (Bloomberg ALRT idea, https://ntfy.sh): when NTFY_TOPIC is set (environment or .env), every message is also
pushed to that topic as plain text, so alerts reach a phone with no Telegram. NTFY_SERVER defaults to https://ntfy.sh;
set it to a self-hosted server to keep messages private. Anyone who knows a topic name on the public server can read
it: pick a long random topic. Not set = no ntfy traffic at all.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request

from cryptoscope.telegram.net import urlopen   # IPv4 to api.telegram.org: see telegram/net.py

ROOT = Path(__file__).resolve().parents[2]
KEYS = ("TELEGRAM_BOT_TOKEN", "TELEGRAM_OWNER_CHAT_ID", "NTFY_TOPIC", "NTFY_SERVER")
IST = timezone(timedelta(hours=5, minutes=30))


def read_config(env_file: Path = ROOT / ".env") -> dict:
    cfg = {k: (os.environ.get(k) or "").strip() for k in KEYS}
    if env_file.is_file() and not all(cfg.values()):
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            if k in KEYS and not cfg[k]:
                cfg[k] = v.strip().strip("\"'")
    return cfg


def configured(env_file: Path = ROOT / ".env") -> dict:
    """Presence only, never values."""
    cfg = read_config(env_file)
    chat_ok = cfg["TELEGRAM_OWNER_CHAT_ID"].lstrip("-").isdigit()
    return {"token_set": bool(cfg["TELEGRAM_BOT_TOKEN"]), "owner_chat_set": chat_ok,
            "configured": bool(cfg["TELEGRAM_BOT_TOKEN"]) and chat_ok, "ntfy_set": bool(ntfy_topic(cfg))}


def ntfy_topic(cfg: dict) -> str:
    import re
    t = (cfg.get("NTFY_TOPIC") or "").strip()
    return t if re.fullmatch(r"[A-Za-z0-9_-]{6,64}", t) else ""


def send_ntfy(text: str, cfg: dict, timeout: float = 10.0) -> dict:
    """Push `text` (HTML tags stripped) to the configured ntfy topic. Never raises; the topic is not returned."""
    import re
    from urllib.request import urlopen as _plain_urlopen
    topic = ntfy_topic(cfg)
    if not topic:
        return {"ok": False, "error": "ntfy is not configured (NTFY_TOPIC in .env)"}
    server = (cfg.get("NTFY_SERVER") or "https://ntfy.sh").strip().rstrip("/")
    if not server.startswith("https://"):
        return {"ok": False, "error": "NTFY_SERVER must be an https:// URL"}
    plain = re.sub(r"<[^>]+>", "", text)
    title = plain.splitlines()[0][:80] if plain else "ZILLERS"
    req = Request(f"{server}/{topic}", data=plain.encode("utf-8")[:4000],
                  headers={"Title": title.encode("ascii", "ignore").decode() or "ZILLERS", "Tags": "chart_with_upwards_trend"})
    try:
        with _plain_urlopen(req, timeout=timeout) as resp:  # noqa: S310 - operator-configured https server
            return {"ok": 200 <= resp.status < 300}
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__}


def send(text: str, cfg: dict | None = None, timeout: float = 10.0) -> dict:
    cfg = cfg or read_config()
    if ntfy_topic(cfg):
        pushed = send_ntfy(text, cfg, timeout)
        out = _send_telegram(text, cfg, timeout)
        out["ntfy"] = pushed
        out["ok"] = bool(out.get("ok") or pushed.get("ok"))
        return out
    return _send_telegram(text, cfg, timeout)


def _send_telegram(text: str, cfg: dict, timeout: float = 10.0) -> dict:
    if not cfg.get("TELEGRAM_BOT_TOKEN") or not str(cfg.get("TELEGRAM_OWNER_CHAT_ID", "")).lstrip("-").isdigit():
        return {"ok": False, "error": "Telegram is not configured (TELEGRAM_BOT_TOKEN and TELEGRAM_OWNER_CHAT_ID in .env)"}
    body = urlencode({"chat_id": cfg["TELEGRAM_OWNER_CHAT_ID"], "text": text, "parse_mode": "HTML",
                      "disable_web_page_preview": "true"}).encode()
    url = f"https://api.telegram.org/bot{cfg['TELEGRAM_BOT_TOKEN']}/sendMessage"
    try:
        with urlopen(Request(url, data=body), timeout=timeout) as resp:  # noqa: S310 - fixed Telegram host
            out = json.loads(resp.read())
        return {"ok": bool(out.get("ok")), "message_id": (out.get("result") or {}).get("message_id")}
    except HTTPError as exc:
        # Telegram's description (e.g. "chat not found") is safe; the URL with the token is not echoed.
        try:
            desc = json.loads(exc.read()).get("description", "")
        except Exception:
            desc = ""
        return {"ok": False, "error": f"Telegram HTTP {exc.code}: {desc}"[:200]}
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--test", action="store_true")
    group.add_argument("--text")
    args = ap.parse_args(argv)
    stamp = datetime.now(IST).strftime("%d %b %Y %H:%M:%S IST")
    text = ("✅ <b>ZILLERS test message</b>\nTelegram notifications are working. You will get a message for every "
            f"bot fill, closed position and halt.\n<i>{stamp}</i>") if args.test else f"{args.text}\n<i>{stamp}</i>"
    result = send(text)
    print(json.dumps(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
