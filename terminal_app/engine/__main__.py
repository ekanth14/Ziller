"""The engine of ZILLERS Terminal. It runs inside the Windows sandbox and talks only to the window, over two private pipes:
one JSON message per line in, one per line out. It opens no port and reads no settings from outside its folder.
"""
from __future__ import annotations

import json
import sys
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, Optional, TextIO

from .terminal import Problem, Terminal

LOG_BYTES = 200_000


def _log(term: Terminal) -> None:
    """Keep the details of a bug in the sandbox folder; the window only gets its name."""
    try:
        path = term.folder / "engine.log"
        if path.exists() and path.stat().st_size > LOG_BYTES:
            path.write_text("", encoding="utf-8")
        with path.open("a", encoding="utf-8") as f:
            f.write(traceback.format_exc() + "\n")
    except OSError:
        pass


def answer(term: Terminal, msg: Dict[str, Any]) -> Dict[str, Any]:
    try:
        if msg.get("do") == "run":
            reply = {"view": term.run(str(msg.get("text") or "")[:200], msg.get("coin"))}
        else:
            reply = term.act(str(msg.get("do")), msg)
        json.dumps(reply, allow_nan=False)
        return reply
    except Problem as exc:
        return {"error": str(exc)}
    except Exception as exc:                               # noqa: BLE001 - one bug must not take the terminal down
        _log(term)
        return {"error": f"something went wrong inside the terminal ({type(exc).__name__})"}


def serve(term: Terminal, inp: TextIO, out: TextIO, every: Optional[float] = 10.0, workers: int = 6) -> None:
    """Answer until the window closes its end of the pipe."""
    lock, stop = threading.Lock(), threading.Event()

    def say(msg: Dict[str, Any]) -> None:
        line = json.dumps(msg, allow_nan=False)
        with lock:
            out.write(line + "\n")
            out.flush()

    def reply(msg: Dict[str, Any]) -> None:
        say({"id": msg.get("id"), **answer(term, msg)})

    def watch() -> None:
        while not stop.wait(every):
            try:
                fills = term.check_waiting()
                if fills:
                    say({"event": "fills", "fills": fills})
            except Exception:                              # noqa: BLE001 - look again next time
                _log(term)
    if every:
        threading.Thread(target=watch, daemon=True, name="waiting-orders").start()
    try:
        with ThreadPoolExecutor(workers) as pool:
            for line in inp:
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    pool.submit(reply, msg)
    finally:
        stop.set()


def main() -> None:
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8")
    term = Terminal(Path(sys.argv[1]))
    print(json.dumps({"event": "ready"}), flush=True)
    serve(term, sys.stdin, sys.stdout)


if __name__ == "__main__":
    main()
