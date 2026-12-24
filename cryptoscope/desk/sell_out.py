"""Ask the running fleet to sell everything it holds, and wait until it has.

Used before the fleet program is ended on purpose: STOP on the System page, Off on the phone, HALT + FLATTEN, and
scripts/zillers_stop.ps1 (`python -m cryptoscope.desk.sell_out`). The selling itself is ExecutionBot.sell_everything."""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import psutil

from cryptoscope.orchestrator.commands import CommandQueue

QUIET_S = 90.0              # give up after this long without any news from the fleet; one coin can take a while
FRESH_S = 30.0              # a fleet writes its health file every five seconds


def sell_out(queue: CommandQueue, alive: Callable[[], bool], actor: str) -> Dict[str, Any]:
    """{"ok": whether nothing is held any more, "message": one line for the owner}."""
    cid, seen, until = queue.submit("SELL_ALL", {}, actor), None, 0.0
    while True:
        row = queue.get(cid)
        if row["status"] in ("DONE", "FAILED"):
            return {"ok": row["status"] == "DONE", "message": row["result"]}
        if (row["status"], row["result"]) != seen:
            seen, until = (row["status"], row["result"]), time.monotonic() + QUIET_S
        ended = not alive()
        if ended or time.monotonic() > until:
            break
        time.sleep(0.1)
    if queue.claim(cid):                                # nobody took it, and the next fleet must not find it either
        message = "Nothing was sold: the fleet did not answer"
    else:
        message = "The fleet ended before everything was sold" if ended else "The sale did not finish in time"
    queue.mark(cid, "FAILED", message)
    return {"ok": False, "message": message}


def running(pid: int) -> bool:
    """False for a program that has ended, also while Linux still lists it until its parent collects it."""
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False
    except psutil.Error:                                # there, but not ours to look at
        return True


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Let the running fleet sell everything it holds")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    runtime = parser.parse_args(argv).root / "work" / "runtime"
    try:
        age = time.time() - float(json.loads((runtime / "fleet_health.json").read_text(encoding="utf-8"))["updated_at"])
        pid = int(json.loads((runtime / "fleet_control.json").read_text(encoding="utf-8"))["pid"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0
    if age > FRESH_S or not running(pid):               # no fleet is running, so there is nobody to ask
        return 0
    out = sell_out(CommandQueue(runtime / "fleet_commands.db"), lambda: running(pid), "Stop ZILLERS")
    print(out["message"])
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
