"""Background jobs for the slow Lab tools (bias check, parameter map, LEAN cross-check).

A request starts a job (one per kind at a time) and returns at once; the page polls the same URL until the
result is ready. Finished results are kept for `ttl` seconds per parameter set.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple


class LabJobs:
    def __init__(self, ttl: float = 3600.0):
        self.ttl = ttl
        self._lock = threading.Lock()
        self._done: Dict[Tuple, Tuple[float, Dict[str, Any]]] = {}
        self._running: Dict[str, Dict[str, Any]] = {}

    def peek(self, kind: str, key: Tuple) -> Optional[Dict[str, Any]]:
        """The finished result or the progress of exactly this job, or None. Never starts work."""
        full = (kind,) + tuple(key)
        with self._lock:
            run = self._running.get(kind)
            if run and run["key"] == full:
                return {"job": "RUNNING", "progress": run["progress"], "started_at": run["started"]}
            hit = self._done.get(full)
            if hit and time.time() - hit[0] < self.ttl:
                return {**hit[1], "job": "DONE", "finished_at": hit[0]}
        return None

    def get(self, kind: str, key: Tuple, work: Callable[[Callable[[str], None]], Dict[str, Any]],
            refresh: bool = False) -> Dict[str, Any]:
        """Cached result, the running job's progress, or a newly started job. `work(progress)` returns the result."""
        full = (kind,) + tuple(key)
        with self._lock:
            hit = self._done.get(full)
            if hit and not refresh and time.time() - hit[0] < self.ttl:
                return {**hit[1], "job": "DONE", "finished_at": hit[0]}
            run = self._running.get(kind)
            if run:
                same = run["key"] == full
                return {"job": "RUNNING", "same_request": same, "progress": run["progress"],
                        "started_at": run["started"], "for": list(run["key"][1:])}
            run = self._running[kind] = {"key": full, "progress": "starting", "started": time.time()}

        def progress(text: str) -> None:
            run["progress"] = str(text)[:120]

        def body() -> None:
            try:
                result = work(progress)
            except ValueError as err:
                result = {"status": "ERROR", "error": str(err)[:300]}
            except Exception as err:                       # surfaced to the page, never swallowed
                result = {"status": "ERROR", "error": type(err).__name__ + ": " + str(err)[:200]}
            with self._lock:
                self._done[full] = (time.time(), result)
                self._running.pop(kind, None)

        threading.Thread(target=body, name=f"lab-{kind}", daemon=True).start()
        return {"job": "RUNNING", "same_request": True, "progress": "starting", "started_at": run["started"],
                "for": list(full[1:])}
