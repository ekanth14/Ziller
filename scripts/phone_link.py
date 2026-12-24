"""Waits for the paired phone (see cryptoscope/phone_link). Windows starts it when you sign in:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\\schedule_phone_link.ps1
Without a paired phone it contacts nobody. Log: work/logs/phone_link.log"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def open_zillers(root: Path = ROOT, run=subprocess.Popen) -> bool:
    """Open the app the way a double-click does: Windows owns it then, so it does not end with this program."""
    app = next((p for p in (root / "dist" / "ZILLERS.exe", root / "ZILLERS.exe") if p.is_file()), None)   # built here, or downloaded
    if app is None:
        return False
    run(["explorer.exe", str(app)])
    return True


def main() -> int:
    from cryptoscope.phone_link import only_one
    if not only_one():
        return 0
    from cryptoscope.desk.live_view import PriceCache
    from cryptoscope.desk.phone_books import PhoneBooks
    from cryptoscope.fx.rate_service import FxRateService
    from cryptoscope.phone_link.link import Desk, PhoneLink
    from cryptoscope.phone_link.relay import Relay
    (ROOT / "work" / "logs").mkdir(parents=True, exist_ok=True)
    out = RotatingFileHandler(ROOT / "work" / "logs" / "phone_link.log", maxBytes=200_000, backupCount=1, encoding="utf-8")
    out.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    log = logging.getLogger("zillers.phone_link")
    log.addHandler(out)
    log.setLevel(logging.INFO)
    log.info("waiting for the phone")
    runtime = ROOT / "work" / "runtime"
    books = PhoneBooks.of_account(runtime, PriceCache(), FxRateService(), every=60)     # while ZILLERS is closed only prices move
    PhoneLink(runtime / "phone_link.key", Desk(int(os.environ.get("ZILLERS_PORT", "8900"))), open_zillers, Relay,
              books.state).run(threading.Event())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
