"""How late the trading loop runs. All bots share one asyncio loop: when something blocks it, price checks, stops and
heartbeats all wait, and nothing else would say so.

A small task asks to be woken every 0.25 s and measures how much later it is. Under a few ms is normal on Windows
(timer steps of ~16 ms); 250 ms means some bot is doing slow work inside the loop; over 2 s delays stops for real.
"""
from __future__ import annotations

import asyncio
import collections
import logging
import time
from typing import Any, Awaitable, Callable, Deque, Dict, Optional, Tuple

logger = logging.getLogger("cryptoscope.orchestrator.loop_lag")
SLOW, BLOCKED = 0.25, 2.0


class LoopLag:
    def __init__(self, every: float = 0.25, keep_s: float = 300.0, clock: Callable[[], float] = time.monotonic,
                 alert: Optional[Callable[[float], Awaitable[None]]] = None, quiet_s: float = 600.0):
        self.every, self.clock, self.alert, self.quiet_s = every, clock, alert, quiet_s
        self.samples: Deque[Tuple[float, float]] = collections.deque(maxlen=int(keep_s / every))
        self.worst = 0.0
        self.blocked = 0
        self._alerted: Optional[float] = None

    async def note(self, lag: float) -> None:
        now = self.clock()
        self.samples.append((now, lag))
        self.worst = max(self.worst, lag)
        if lag >= BLOCKED:
            self.blocked += 1
            if self._alerted is None or now - self._alerted >= self.quiet_s:
                self._alerted = now
                logger.warning("the trading loop was blocked for %.1f s: stops and price checks waited", lag)
                if self.alert:
                    await self.alert(lag)

    async def run(self) -> None:
        while True:
            t = self.clock()
            await asyncio.sleep(self.every)
            await self.note(max(0.0, self.clock() - t - self.every))

    def report(self) -> Dict[str, Any]:
        lags = sorted(x for _, x in self.samples)
        if not lags:
            return {"status": "STARTING"}
        p99 = lags[min(len(lags) - 1, int(0.99 * len(lags)))]
        top = lags[-1]
        return {"status": "BLOCKED" if top >= BLOCKED else "SLOW" if p99 >= SLOW else "OK",
                "median_ms": round(lags[len(lags) // 2] * 1e3, 1), "p99_ms": round(p99 * 1e3, 1),
                "max_ms": round(top * 1e3, 1), "worst_ms": round(self.worst * 1e3, 1), "blocked": self.blocked}
