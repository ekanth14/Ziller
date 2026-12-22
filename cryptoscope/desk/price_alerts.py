"""Price alerts (idea from trader-skill's `trader-alerts`; independent implementation).

An alert fires once when a coin's last price crosses a level: "above" fires at price >= level, "below" at
price <= level. Checked every 30 s against Binance's public last price; a fired alert is sent to the owner's
Telegram chat (when configured) and kept in the history. Alerts only notify: they never place or change an
order. Stored in work/runtime/price_alerts.json so a restart keeps them.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

MAX_ACTIVE = 50
MAX_HISTORY = 100


class PriceAlerts:
    def __init__(self, path: Path, price: Callable[[str], float], notify: Optional[Callable[[str], Any]] = None,
                 interval: float = 30.0):
        self.path, self.price, self.notify, self.interval = Path(path), price, notify, interval
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._data = self._load()

    # ------------------------------------------------------------------ storage
    def _load(self) -> Dict[str, List[Dict[str, Any]]]:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return {"active": list(d.get("active", [])), "fired": list(d.get("fired", []))}
        except (OSError, ValueError):
            return {"active": [], "fired": []}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    # ------------------------------------------------------------------ API
    def list(self) -> Dict[str, Any]:
        with self._lock:
            return {"active": list(self._data["active"]), "fired": list(self._data["fired"][-20:])[::-1],
                    "interval_s": self.interval, "max_active": MAX_ACTIVE}

    def add(self, symbol: str, direction: str, level: float, note: str = "", by: str = "admin") -> Dict[str, Any]:
        symbol = str(symbol).upper().strip()
        if not re.fullmatch(r"[A-Z0-9]{5,20}", symbol):
            raise ValueError("Invalid symbol")
        if direction not in ("above", "below"):
            raise ValueError("direction must be 'above' or 'below'")
        level = float(level)
        if not (level > 0 and level < 1e9):
            raise ValueError("level must be a positive price")
        alert = {"id": secrets.token_hex(4), "symbol": symbol, "direction": direction, "level": level,
                 "note": str(note)[:80], "created_at": time.time(), "by": str(by)[:80]}
        with self._lock:
            if len(self._data["active"]) >= MAX_ACTIVE:
                raise ValueError(f"At most {MAX_ACTIVE} active alerts")
            self._data["active"].append(alert)
            self._save()
        return alert

    def remove(self, alert_id: str) -> bool:
        with self._lock:
            before = len(self._data["active"])
            self._data["active"] = [a for a in self._data["active"] if a["id"] != alert_id]
            changed = len(self._data["active"]) != before
            if changed:
                self._save()
        return changed

    # ------------------------------------------------------------------ checking
    @staticmethod
    def crossed(alert: Dict[str, Any], price: float) -> bool:
        return price >= alert["level"] if alert["direction"] == "above" else price <= alert["level"]

    def check(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        """One pass: fire every alert whose level is crossed (one price request per symbol)."""
        now = time.time() if now is None else now
        with self._lock:
            active = list(self._data["active"])
        prices: Dict[str, Optional[float]] = {}
        for a in active:
            if a["symbol"] not in prices:
                try:
                    prices[a["symbol"]] = float(self.price(a["symbol"]))
                except Exception:
                    prices[a["symbol"]] = None             # unavailable now; try again next pass
        fired = [{**a, "price": prices[a["symbol"]], "fired_at": now} for a in active
                 if prices.get(a["symbol"]) is not None and self.crossed(a, prices[a["symbol"]])]
        if not fired:
            return []
        ids = {f["id"] for f in fired}
        with self._lock:
            self._data["active"] = [a for a in self._data["active"] if a["id"] not in ids]
            self._data["fired"] = (self._data["fired"] + fired)[-MAX_HISTORY:]
            self._save()
        for f in fired:
            if self.notify:
                try:
                    f["sent"] = bool((self.notify(self.message(f)) or {}).get("ok"))
                except Exception:
                    f["sent"] = False
        return fired

    @staticmethod
    def message(f: Dict[str, Any]) -> str:
        arrow = "▲" if f["direction"] == "above" else "▼"
        note = f" — {f['note']}" if f.get("note") else ""
        return (f"🔔 <b>{f['symbol']}</b> {arrow} {f['direction']} {f['level']:g}: last price {f['price']:g}{note}\n"
                f"ZILLERS price alert (notification only; no order was placed).")

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return

        def loop() -> None:
            while True:
                try:
                    self.check()
                except Exception:
                    pass
                time.sleep(self.interval)
        self._thread = threading.Thread(target=loop, name="price-alerts", daemon=True)
        self._thread.start()
