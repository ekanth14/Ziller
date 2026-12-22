import asyncio
import time

from cryptoscope.orchestrator.bots.supervisor_bot import SupervisorBot
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.loop_lag import LoopLag


def test_a_blocking_call_inside_the_loop_is_measured():
    async def go():
        lag = LoopLag(every=0.02)
        task = asyncio.create_task(lag.run())
        await asyncio.sleep(0.1)
        time.sleep(0.4)                        # what a bot must never do
        await asyncio.sleep(0.05)
        task.cancel()
        return lag.report()
    r = asyncio.run(go())
    assert r["max_ms"] > 300 and r["median_ms"] < 100


def test_one_alert_per_quiet_period():
    clock, sent = [0.0], []

    async def alert(x):
        sent.append(x)

    async def go():
        lag = LoopLag(clock=lambda: clock[0], alert=alert)
        for t, x in ((1, 3.0), (2, 4.0), (700, 5.0), (701, 0.01)):
            clock[0] = t
            await lag.note(x)
        return lag.report()
    r = asyncio.run(go())
    assert sent == [3.0, 5.0] and r["status"] == "BLOCKED" and r["blocked"] == 3 and r["worst_ms"] == 5000


def test_the_supervisor_reports_it_and_stops_cleanly():
    async def go():
        s = SupervisorBot(EventBus(), heartbeat_interval=0.05)
        await s.start()
        await asyncio.sleep(0.7)
        h = s.get_system_health()["loop_lag"]
        await s.stop()
        await asyncio.sleep(0.05)
        return h, [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    h, left = asyncio.run(go())
    assert h["status"] == "OK" and left == []
