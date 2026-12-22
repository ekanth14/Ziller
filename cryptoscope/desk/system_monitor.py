"""Device hardware, process, network latency and market-data delay snapshot for the System page."""
from __future__ import annotations

import os
import platform
import shutil
import socket
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional
from urllib.request import Request, urlopen

import psutil

# Public endpoints only; each probe is a single lightweight GET.
PING_TARGETS = (
    ("Binance REST", "https://api.binance.com/api/v3/ping"),
    ("Binance data", "https://data-api.binance.vision/api/v3/ping"),
    ("Binance testnet", "https://testnet.binance.vision/api/v3/ping"),
    ("Coinbase", "https://api.exchange.coinbase.com/time"),
    ("Kraken", "https://api.kraken.com/0/public/Time"),
    ("CoinPaprika", "https://api.coinpaprika.com/v1/global"),
)
BINANCE_TIME = "https://api.binance.com/api/v3/time"
# CoinPaprika's free tier allows 20,000 calls a month per IP and the System page polls every few seconds, so the
# latency probe runs at most every 30 minutes (1,440 calls a month) and leaves the rest for the market snapshot.
SLOW_PROBES = {"CoinPaprika": 1800.0}


def _gecko_backoff() -> float:
    from cryptoscope.market_data.coin_markets import backoff_remaining
    return backoff_remaining("api.coinpaprika.com")


DISK_TTL = 60.0   # seconds between disk-usage refreshes
DISK_WAIT = 2.0   # longest a request waits for a refresh before using the cached list
DRIVE_FIXED = 3   # GetDriveTypeW: local hard disk / SSD


def _unique_volumes(drives: List[str], is_subst: Callable[[str], bool],
                    serial_of: Callable[[str], Optional[int]]) -> List[str]:
    """One drive letter per physical volume. A `subst` letter (e.g. Y: -> C:\\...\\Android\\Sdk, made by Android
    Studio) reports its host volume's size, so it showed C: twice; a second letter with the same volume serial
    number is the same disk too. Drives whose serial cannot be read are kept."""
    seen, out = set(), []
    for d in drives:
        if is_subst(d):
            continue
        serial = serial_of(d)
        if serial is not None:
            if serial in seen:
                continue
            seen.add(serial)
        out.append(d)
    return out


def _win_is_subst(drive: str) -> bool:
    import ctypes
    buf = ctypes.create_unicode_buffer(1024)
    if not ctypes.windll.kernel32.QueryDosDeviceW(drive.rstrip("\\"), buf, 1024):
        return False
    return buf.value.startswith("\\??\\")          # subst targets are DOS paths; real volumes are \Device\...


def _win_serial(drive: str) -> Optional[int]:
    import ctypes
    serial = ctypes.c_uint32(0)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(ctypes.c_wchar_p(drive), None, 0, ctypes.byref(serial),
                                                      None, None, None, 0)
    return int(serial.value) if ok else None


def _fixed_mounts() -> List[tuple]:
    """(mount, filesystem) for local fixed disks, one per volume, without querying removable, CD-ROM or network
    volumes (only fixed drives get the volume-serial lookup)."""
    if os.name == "nt":
        import ctypes
        drives = os.listdrives() if hasattr(os, "listdrives") else [f"{c}:\\" for c in "CDEFGHIJKLMNOPQRSTUVWXYZ"]
        get_type = ctypes.windll.kernel32.GetDriveTypeW
        fixed = [d for d in drives if get_type(d) == DRIVE_FIXED]
        return [(d, "") for d in _unique_volumes(fixed, _win_is_subst, _win_serial)]
    return [(p.mountpoint, p.fstype) for p in psutil.disk_partitions(all=False) if p.fstype]


def _http_rtt(url: str, timeout: float = 3.0) -> Dict[str, Any]:
    started = time.perf_counter()
    try:
        req = Request(url, headers={"User-Agent": "ZILLERS-Monitor/1.0"})
        with urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed public hosts
            resp.read(2048)
            status = resp.status
        return {"ok": 200 <= status < 300, "status": status, "ms": round((time.perf_counter() - started) * 1000, 1)}
    except Exception as exc:
        return {"ok": False, "status": None, "ms": None, "error": type(exc).__name__}


def _clock_offset_ms() -> Optional[float]:
    """Exchange clock minus local clock (NTP-style midpoint estimate)."""
    try:
        t0 = time.time()
        with urlopen(Request(BINANCE_TIME, headers={"User-Agent": "ZILLERS-Monitor/1.0"}), timeout=3) as resp:  # noqa: S310
            import json
            server = json.loads(resp.read())["serverTime"] / 1000.0
        t1 = time.time()
        return round((server - (t0 + t1) / 2) * 1000, 1)
    except Exception:
        return None


class SystemMonitor:
    """Thread-safe sampler. Network probes are cached (default 5 s) so polling never floods hosts."""

    def __init__(self, ping_ttl: float = 5.0, feed_status: Optional[Callable[[], Dict[str, Any]]] = None,
                 extra_targets: tuple = (), history: int = 60):
        self.ping_ttl = ping_ttl
        self.feed_status = feed_status
        self.targets = PING_TARGETS + tuple(extra_targets)
        self.history_len = history
        self._lock = threading.Lock()
        self._ping_cache: tuple[float, Dict[str, Any]] | None = None
        self._last_net: tuple[float, Any] | None = None
        self._history: Dict[str, List[Any]] = {}
        self._slow_cache: Dict[str, tuple] = {}
        self._disk_cache: tuple[float, List[Dict[str, Any]]] | None = None
        self._disk_worker: Optional[threading.Thread] = None
        psutil.cpu_percent(interval=None)  # prime the counter
        self._proc = psutil.Process(os.getpid())
        self._proc.cpu_percent(interval=None)

    # ---------------------------------------------------------- disks
    def disks(self) -> List[Dict[str, Any]]:
        """Fixed-disk usage, refreshed in a worker thread and cached for DISK_TTL seconds.

        psutil.disk_partitions() asks Windows for every volume's details, including an empty or
        stuck CD-ROM drive, and that call can block forever while holding the GIL, which froze the
        whole dashboard. Here only fixed drives are listed (os.listdrives + GetDriveTypeW touch no
        volume), usage comes from shutil.disk_usage (it releases the GIL), and a request waits at
        most DISK_WAIT seconds; a slow drive only makes the disk list stale, never the page.
        """
        with self._lock:
            fresh = self._disk_cache is not None and time.time() - self._disk_cache[0] < DISK_TTL
            if fresh or (self._disk_worker is not None and self._disk_worker.is_alive()):
                return list(self._disk_cache[1]) if self._disk_cache else []
            worker = threading.Thread(target=self._refresh_disks, daemon=True, name="disk-usage")
            self._disk_worker = worker
            worker.start()
        worker.join(DISK_WAIT)
        with self._lock:
            return list(self._disk_cache[1]) if self._disk_cache else []

    def _refresh_disks(self) -> None:
        rows = []
        for mount, fs in _fixed_mounts():
            try:
                u = shutil.disk_usage(mount)
            except OSError:
                continue
            rows.append({"mount": mount, "fs": fs, "total_gb": round(u.total / 1e9, 1),
                         "used_gb": round(u.used / 1e9, 1), "percent": round(100 * u.used / u.total, 1) if u.total else 0.0})
        with self._lock:
            self._disk_cache = (time.time(), rows)

    # ---------------------------------------------------------- hardware
    def hardware(self) -> Dict[str, Any]:
        vm, sw = psutil.virtual_memory(), psutil.swap_memory()
        freq = psutil.cpu_freq()
        disks = self.disks()
        now, io = time.time(), psutil.net_io_counters()
        rates = {"sent_kbps": None, "recv_kbps": None}
        with self._lock:
            if self._last_net:
                dt = max(1e-6, now - self._last_net[0])
                rates = {"sent_kbps": round((io.bytes_sent - self._last_net[1].bytes_sent) / dt / 1024, 1),
                         "recv_kbps": round((io.bytes_recv - self._last_net[1].bytes_recv) / dt / 1024, 1)}
            self._last_net = (now, io)
        battery = None
        try:
            b = psutil.sensors_battery()
            if b is not None:
                battery = {"percent": b.percent, "plugged": b.power_plugged,
                           "secs_left": None if b.secsleft in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN) else b.secsleft}
        except Exception:
            pass
        with self._proc.oneshot():
            proc = {"pid": self._proc.pid, "cpu_percent": self._proc.cpu_percent(interval=None),
                    "rss_mb": round(self._proc.memory_info().rss / 1e6, 1), "threads": self._proc.num_threads(),
                    "connections": len(self._proc.net_connections(kind="inet")) if hasattr(self._proc, "net_connections") else None,
                    "uptime_s": round(now - self._proc.create_time())}
        return {
            "host": socket.gethostname(), "os": f"{platform.system()} {platform.release()}", "machine": platform.machine(),
            "cpu_model": platform.processor(), "python": sys.version.split()[0],
            "boot_time": psutil.boot_time(), "uptime_s": round(now - psutil.boot_time()),
            "cpu": {"percent": psutil.cpu_percent(interval=None), "per_core": psutil.cpu_percent(interval=None, percpu=True),
                    "cores_logical": psutil.cpu_count(), "cores_physical": psutil.cpu_count(logical=False),
                    "freq_mhz": None if freq is None else round(freq.current)},
            "memory": {"total_gb": round(vm.total / 1e9, 1), "used_gb": round(vm.used / 1e9, 1), "percent": vm.percent,
                       "swap_percent": sw.percent},
            "disks": disks,
            "network": {**rates, "sent_mb": round(io.bytes_sent / 1e6, 1), "recv_mb": round(io.bytes_recv / 1e6, 1),
                        "errors": io.errin + io.errout, "drops": io.dropin + io.dropout},
            "battery": battery,
            "process": proc,
        }

    # ---------------------------------------------------------- network
    def pings(self) -> Dict[str, Any]:
        now = time.time()
        with self._lock:
            if self._ping_cache and now - self._ping_cache[0] < self.ping_ttl:
                return self._ping_cache[1]
        results: Dict[str, Any] = {}
        threads = []

        def run(name, url):
            results[name] = _http_rtt(url)

        for name, url in self.targets:
            if name in SLOW_PROBES:          # rate-limited host: probe rarely, never during a 429 back-off
                with self._lock:
                    hit = self._slow_cache.get(name)
                if hit and now - hit[0] < SLOW_PROBES[name]:
                    results[name] = hit[1]
                    continue
                if _gecko_backoff() > 0:
                    results[name] = {**(hit[1] if hit else {"ok": None, "status": None, "ms": None}),
                                     "note": "CoinPaprika rate-limit back-off: not probed"}
                    continue
            th = threading.Thread(target=run, args=(name, url), daemon=True)
            th.start()
            threads.append(th)
        for th in threads:
            th.join(4.0)
        with self._lock:
            for name in SLOW_PROBES:
                r = results.get(name)
                if r is not None and "note" not in r and (name not in self._slow_cache or self._slow_cache[name][1] is not r):
                    self._slow_cache[name] = (now, r)
        rows = [{"name": n, "url": u, **results.get(n, {"ok": False, "ms": None, "error": "Timeout"})} for n, u in self.targets]
        snap = {"targets": rows, "clock_offset_ms": _clock_offset_ms(), "measured_at": now}
        with self._lock:
            self._ping_cache = (now, snap)
            for r in rows:
                h = self._history.setdefault(r["name"], [])
                h.append(r["ms"])
                del h[:-self.history_len]
        return snap

    def snapshot(self) -> Dict[str, Any]:
        feeds = {}
        if self.feed_status:
            try:
                feeds = self.feed_status()
            except Exception as exc:
                feeds = {"error": type(exc).__name__}
        pings = self.pings()
        with self._lock:
            history = {k: list(v) for k, v in self._history.items()}
        return {"generated_at": time.time(), "hardware": self.hardware(), "latency": pings,
                "latency_history": history, "feeds": feeds}
