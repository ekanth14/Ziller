"""What the paired phone sees of ZILLERS (how it stands, open trades, results), and what it can do: START ALL, stop, and
sign its owner in on this PC.

The rules are those of the buttons: PAPER or TESTNET only, no start during a halt, and nothing here resumes, changes a
setting or places an order. Whether a command really came from the phone is checked first (auth/phone.py)."""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, Optional

from cryptoscope.auth.phone import PhoneAuth, PhoneRefused

MARKS = {"pending": ".", "running": ">", "ok": "+", "warn": "!", "fail": "x", "skipped": "-"}
HALTED = "Emergency halt is on. Resume it on the PC with your password"
FAILED_FOR_S = 600.0        # how long a failed start is still explained


class PhoneControl:
    def __init__(self, auth: PhoneAuth, startup, autopilot, fleet, kill_switch, books, clock: Callable[[], float] = time.time):
        self.auth, self.startup, self.autopilot, self.fleet = auth, startup, autopilot, fleet
        self.kill_switch, self.books, self.clock = kill_switch, books, clock

    def do(self, payload: Any, signature: Any) -> str:
        """Carry out a signed command. Raises PhoneRefused with the reason."""
        cmd = self.auth.accept(payload, signature)
        if cmd["a"] == "signin":
            self.auth.approve_signin(cmd)
            return "Signed in on the PC"
        if cmd["a"] == "stop":
            self.startup.cancel()
            self.autopilot.stop()
            sale = threading.Thread(target=self.fleet.stop, kwargs={"reason": "stopped from the phone", "sell": True}, daemon=True)
            sale.start()                                # the phone does not wait for the last coin; state() says when it is sold
            sale.join(1.0)
            return "Selling your open trades" if sale.is_alive() else "Stopped"
        if self.kill_switch.halted:
            raise PhoneRefused(HALTED)
        if self.fleet.status().get("running"):
            raise PhoneRefused("ZILLERS is already trading. Turn to Off first")
        try:
            self.startup.start(cmd["m"], f"{cmd['phone']} (phone)")
        except (RuntimeError, ValueError) as err:
            raise PhoneRefused(str(err)) from None
        return "Starting"

    def state(self) -> Dict[str, Any]:
        start, fleet = self.startup.status(), self.fleet.status()
        steps, cancelled = start.get("steps") or [], bool(start.get("cancelled"))
        if start.get("running"):
            on, mode = "stopping" if cancelled else "checks", start.get("mode")
        elif fleet.get("selling"):
            on, mode, steps = "stopping", fleet.get("mode"), []
        elif fleet.get("running"):
            on, mode = "trading", fleet.get("mode")
        elif self.autopilot.enabled:
            on, mode = "waiting", self.autopilot.mode
        else:
            on, mode = "off", None
        bad = next((s for s in steps if s["status"] == "fail" and (s["critical"] or s["launch"])), None)
        failed = (on == "off" and not cancelled and bad is not None
                  and self.clock() - (start.get("finished_at") or 0) < FAILED_FOR_S)
        halted = bool(self.kill_switch.halted)
        signin = self.auth.signin()
        return {"on": on, "mode": mode, "halt": halted,
                "coins": len(fleet.get("symbols") or []) if on == "trading" else 0,
                "marks": "".join(MARKS.get(s["status"], ".") for s in steps) if failed or (on != "off" and not (cancelled and on != "stopping")) else "",
                "step": next((s["label"] for s in steps if s["status"] == "running"), ""),
                "why": self._why(on, halted, bad if failed or on == "waiting" else None, fleet)[:160],
                **self.books.state(),
                "signin": {"id": signin["id"], "num": signin["number"]} if signin else None}

    def _why(self, on: str, halted: bool, bad: Optional[Dict[str, Any]], fleet: Dict[str, Any]) -> str:
        """One line about what is not as it should be, "" when all is well."""
        if halted:
            return HALTED
        if on == "waiting" and fleet.get("exit_code"):
            return "The trading program ended by itself. Turn to Off, then start again"
        if bad:
            return f"{bad['label']}: {bad['detail']}"
        if on == "waiting" and (self.autopilot.last or {}).get("action") == "no eligible symbols":
            return "No coin fits right now. ZILLERS looks again every 4 hours"
        if on == "trading" and fleet.get("paused"):
            return f"No new buys: {fleet.get('pause_reason') or 'paused'}"
        return ""
